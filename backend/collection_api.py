from backend.public_data import dataset
import csv
import io
import json
from datetime import date
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from backend.catalog import FIXTURE_HOST
from backend.collectors import normalized_url
from backend.config import MODE
from backend.db import session
from backend.jobs import TERMINAL, dispatch, enqueue, job_record
from backend.models import Source
from backend.models_jobs import Article, Coverage, Job
from backend.shared import Topic, fail, period

router = APIRouter(prefix='/api')


class Refresh(BaseModel):
    date_from: date | None = None
    date_to: date | None = None
    initial_load: bool = False
    mode: Literal['DEMO','LIVE'] = 'DEMO'
    confirm_paid: bool = False
    idempotency_key: str = Field(default_factory=lambda: str(uuid4()), min_length=1, max_length=128)


class SourceInput(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    section_url: str = Field(min_length=1, max_length=2048)
    topic: Topic
    kind: Literal['rss', 'html', 'api'] = 'html'


def source_data(source):
    fields = ('id', 'name', 'section_url', 'topic', 'kind', 'trust', 'enabled', 'status', 'last_checked', 'last_success', 'access_policy', 'frequency')
    return {key: getattr(source, key) for key in fields}


def proposed_source(value, database):
    try:
        url = normalized_url(value.section_url)
    except ValueError as exc:
        fail(422, 'INVALID_SOURCE', str(exc))
    if not value.name.strip():
        fail(422, 'INVALID_SOURCE', 'Укажите название источника.')
    existing = database.scalar(select(Source).where(Source.dataset == dataset(database), Source.section_url == url))
    if existing:
        return existing
    if f'://{FIXTURE_HOST}/' in url:
        fail(422, 'INVALID_SOURCE', 'Адрес учебного канала зарезервирован.')
    return Source(id=str(uuid4()), dataset=dataset(database), name=value.name.strip(), section_url=url, topic=value.topic, kind=value.kind,
                  trust=0, enabled=False, status='pending', frequency='daily',
                  access_policy='Адрес принят. Внешняя проверка в DEMO отключена.')


@router.post('/sources', status_code=201)
def add_source(value: SourceInput, database=Depends(session)):
    source = proposed_source(value, database)
    database.add(source)
    try:
        database.commit()
    except IntegrityError:
        database.rollback()
        source = proposed_source(value, database)
    return source_data(source)


class CatalogImport(BaseModel):
    format: Literal['csv', 'json']
    content: str = Field(min_length=1, max_length=100_000)
    preview: bool = True


def import_catalog(value, database):
    try:
        rows = json.loads(value.content) if value.format == 'json' else list(csv.DictReader(io.StringIO(value.content)))
        if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
            raise ValueError
        sources = {}
        for row in rows:
            item = proposed_source(SourceInput.model_validate(row), database)
            sources[item.section_url] = item
    except ValueError:
        fail(422, 'INVALID_SOURCE_FILE', 'Нужен CSV или JSON с полями name, section_url, topic, kind (необязательно); максимум 100 строк.')
    if not value.preview:
        database.add_all(sources.values())
        database.commit()
    return {'preview': value.preview, 'items': [source_data(item) for item in sources.values()]}


@router.post('/news/refresh', status_code=202)
def refresh(value: Refresh, request: Request):
    start, end = period(value.date_from, value.date_to, 30 if value.initial_load else 7)
    if value.mode=='LIVE':
        from backend.admin_auth import check_origin
        from backend.manual_live import enqueue_manual
        check_origin(request)
        if not value.confirm_paid:fail(409,'PAID_CONFIRMATION','Подтвердите платный ручной сбор.')
        return {'job_id':enqueue_manual(start,end,idempotency_key=value.idempotency_key),'mode':'LIVE','paid':True}
    job = enqueue('refresh', value.idempotency_key, {'date_from': start.isoformat(), 'date_to': end.isoformat()})
    if job.status not in TERMINAL:
        dispatch(job.id)
    return {'job_id': job.id, 'mode': MODE, 'paid': False}


@router.get('/jobs')
def jobs(database=Depends(session)):
    return {'items': [job_record(job) for job in database.scalars(select(Job).where(Job.dataset == MODE, Job.kind != 'backup')
            .order_by(Job.created.desc()).limit(50))]}


def find_job(database, job_id, admin=False):
    job = database.get(Job, job_id)
    if not job or job.dataset != MODE or (job.kind == 'backup') != admin:
        fail(404, 'NOT_FOUND', 'Задача не найдена.')
    return job


@router.get('/jobs/{job_id}')
def get_job(job_id: str, database=Depends(session)):
    return job_record(find_job(database, job_id))


@router.post('/jobs/{job_id}/cancel')
def cancel(job_id: str, database=Depends(session)):
    return cancel_job(database, job_id)


def cancel_job(database, job_id, admin=False):
    find_job(database, job_id, admin=admin)
    database.execute(update(Job).where(Job.id == job_id, Job.status == 'queued').values(
        cancellation_requested=True, status='cancelled', stage='cancelled', payload={}))
    database.execute(update(Job).where(Job.id == job_id, Job.status.not_in(TERMINAL)).values(cancellation_requested=True))
    database.commit()
    return job_record(find_job(database, job_id, admin=admin))


@router.get('/coverage')
def coverage(limit: int = Query(60, ge=1, le=200), database=Depends(session)):
    rows = database.scalars(select(Coverage).where(Coverage.dataset == MODE).order_by(Coverage.updated.desc()).limit(limit)).all()
    return {'mode': MODE, 'items': [{key: getattr(row, key) for key in ('source_id', 'date_from', 'date_to', 'topic', 'status', 'reason', 'checked', 'cursor')} for row in rows]}


@router.get('/demo/evidence/{evidence_id}')
def evidence(evidence_id: str, database=Depends(session)):
    item = database.get(Article, evidence_id)
    if not item or item.dataset != MODE:
        fail(404, 'NOT_FOUND', 'Учебная публикация не найдена.')
    return {'mode': MODE, 'date': item.published_at, 'title': item.title, 'text': item.excerpt}


class ResumePaid(BaseModel):
    confirm_paid: bool = False


@router.post('/jobs/{job_id}/resume',status_code=202)
def resume_paid(job_id: str,value: ResumePaid,request: Request):
    from backend.admin_auth import check_origin
    from backend.manual_live import resume_manual
    check_origin(request)
    if not value.confirm_paid:fail(409,'PAID_CONFIRMATION','Подтвердите платное продолжение в прежнем бюджете.')
    return {'job_id':resume_manual(job_id),'paid':True,'mode':'LIVE'}


@router.post('/jobs/{job_id}/restart',status_code=202)
def restart_paid(job_id: str,value: ResumePaid,request: Request):
    from backend.admin_auth import check_origin
    from backend.manual_live import restart_manual
    check_origin(request)
    if not value.confirm_paid:fail(409,'PAID_CONFIRMATION','Подтвердите новый ручной запуск с бюджетом до $0.50.')
    return {'job_id':restart_manual(job_id),'paid':True,'mode':'LIVE'}
