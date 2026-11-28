from concurrent.futures import ThreadPoolExecutor
from time import time
from uuid import uuid4

from kombu.exceptions import OperationalError
from sqlalchemy import or_, select, text, update
from sqlalchemy.exc import IntegrityError

from backend import db
from backend.config import MODE, REDIS_URL
from backend.models_jobs import Job

TERMINAL = frozenset({'ready', 'partial', 'failed', 'cancelled'})
LEASE = 90
local_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='ppr-job')


class JobStopped(Exception):
    pass


def job_record(job):
    value={key: getattr(job, key) for key in ('id', 'kind', 'status', 'stage', 'counts', 'progress', 'result', 'errors', 'paid', 'cancellation_requested')}
    if job.paid and job.kind=='manual_refresh':
        from backend.manual_live import recovery_state
        value['recovery']=recovery_state(job)
        value['date_from']=(job.payload or {}).get('date_from')
        value['date_to']=(job.payload or {}).get('date_to')
        value['run_budget_usd']=0.50
    return value


def enqueue(kind, key, payload):
    with db.Sessions() as database:
        existing = select(Job).where(Job.dataset == MODE, Job.kind == kind, Job.idempotency_key == key)
        job = database.scalar(existing)
        if job:
            return job
        now = time()
        job = Job(id=str(uuid4()), dataset=MODE, kind=kind, idempotency_key=key, payload=payload,
                  status='queued', stage='queued', created=now, updated=now)
        database.add(job)
        try:
            database.commit()
        except IntegrityError:
            database.rollback()
            return database.scalars(existing).one()
    return job


def dispatch(job_id):
    if REDIS_URL:
        from backend.workers import execute
        try:
            execute.apply_async(args=[job_id], retry=False)
        except (OSError, OperationalError):
            return
    else:
        local_pool.submit(run, job_id)


def recover():
    with db.Sessions() as database:
        jobs = database.scalars(select(Job.id).where(Job.dataset == MODE, Job.paid.is_(False), Job.status.not_in(TERMINAL),
                                or_(Job.lease_until.is_(None), Job.lease_until < time())).order_by(Job.created).limit(20)).all()
    for job_id in jobs:
        dispatch(job_id)


def claim(job_id, token):
    with db.Sessions.begin() as database:
        now = time()
        if database.bind.dialect.name == 'postgresql':
            database.execute(text('SELECT pg_advisory_xact_lock(87602466)'))
        else:
            database.execute(text('BEGIN IMMEDIATE'))
        active = database.scalar(select(Job.id).where(Job.status == 'running', Job.lease_until >= now, Job.id != job_id).limit(1))
        if active:
            return False
        return database.execute(update(Job).where(Job.id == job_id, Job.dataset == MODE, Job.paid.is_(False),
                    Job.status.not_in(TERMINAL), or_(Job.lease_until.is_(None), Job.lease_until < now))
                    .values(lease_token=token, lease_until=now + LEASE, updated=now, status='running')).rowcount == 1


def tick(database, job_id, token, stage, **values):
    now = time()
    result = database.execute(update(Job).where(Job.id == job_id, Job.lease_token == token,
              Job.lease_until >= now, Job.cancellation_requested.is_(False)).values(
              stage=stage, lease_until=now + LEASE, updated=now, **values))
    if result.rowcount != 1:
        raise JobStopped


def run(job_id):
    token = str(uuid4())
    if not claim(job_id, token):
        return
    with db.Sessions() as database:
        job = database.get(Job, job_id)
        kind, payload, checkpoint = job.kind, job.payload, job.checkpoint
    try:
        if kind == 'refresh':
            from backend.collectors import collect
            status, result = collect(job_id, token, payload, checkpoint)
        elif kind in ('digest', 'export'):
            from backend.exports import process_digest
            status, result = process_digest(job_id, token, payload)
        elif kind == 'backup':
            from backend.backups import process_backup
            status, result = process_backup(job_id, token, payload)
        else:
            raise ValueError('Неизвестная задача')
        errors = []
    except JobStopped:
        status, result, errors = 'cancelled', {}, []
    except Exception:
        status, result, errors = 'failed', {}, ['Задача завершилась ошибкой. Запустите ее повторно.']
    with db.Sessions.begin() as database:
        job = database.scalar(select(Job).where(Job.id == job_id, Job.lease_token == token).with_for_update())
        if not job:
            return
        if job.cancellation_requested:
            status = 'cancelled'
        job.status = job.stage = status
        job.result, job.errors, job.payload = result, errors, {}
        job.lease_token = job.lease_until = None
        job.updated = time()
        if status in ('ready', 'partial'):
            job.progress = 100
