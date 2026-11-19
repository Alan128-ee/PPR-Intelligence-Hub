from celery import Celery
from celery.schedules import crontab

from backend.config import MOSCOW, REDIS_URL, today

queue = Celery('ppr', broker=REDIS_URL or 'memory://')
queue.conf.update(timezone='Europe/Moscow', task_ignore_result=True, broker_connection_retry_on_startup=True,
                  broker_transport_options={'socket_connect_timeout': 2, 'socket_timeout': 3}, task_acks_late=True,
                  worker_prefetch_multiplier=1,
                  beat_schedule={'daily-refresh': {'task': 'ppr.daily_refresh', 'schedule': crontab(hour=6, minute=0)},
                                 'daily-maintenance': {'task': 'ppr.maintenance', 'schedule': crontab(hour=3, minute=0)},
                                 'recover-jobs': {'task': 'ppr.recover', 'schedule': 60.0}})


@queue.task(name='ppr.daily_refresh')
def daily_refresh():
    from backend import db
    from backend.jobs import dispatch, enqueue
    from backend.models import Setting
    from backend.shared import period
    with db.Sessions() as database:
        settings = database.get(Setting, 'app_settings')
        if not settings or not settings.value.get('schedule_enabled'):
            return {'mode': 'DEMO', 'status': 'skipped', 'reason': 'Учебный сбор по расписанию отключен.'}
    start, end = period(None, today(), 7)
    job = enqueue('refresh', f'scheduled-{end}', {'date_from': start.isoformat(), 'date_to': end.isoformat()})
    dispatch(job.id)
    return {'mode': 'DEMO', 'job_id': job.id}


@queue.task(name='ppr.execute')
def execute(job_id):
    from backend.jobs import run
    run(job_id)


@queue.task(name='ppr.recover')
def recover_jobs():
    from backend.jobs import recover
    recover()


@queue.task(name='ppr.maintenance')
def maintenance():
    from sqlalchemy import delete, update
    from time import time
    from backend import db
    from backend.models import Event
    from backend.models_admin import Audit
    from backend.models_search import SearchStat
    limit = time() - 90 * 86400
    with db.Sessions.begin() as database:
        database.execute(delete(Audit).where(Audit.created < limit))
        database.execute(delete(SearchStat).where(SearchStat.created < limit))
        day = today()
        cutoff = day.replace(year=day.year - 3, day=min(day.day, 28) if day.month == 2 else day.day)
        database.execute(update(Event).where(Event.status == 'published', Event.publication_date < cutoff).values(status='archived'))
    return schedule_backup()


def schedule_backup(now=None):
    from datetime import datetime, timedelta
    from backend.jobs import TERMINAL, dispatch, enqueue
    local = now or datetime.now(MOSCOW)
    day = local.date() - timedelta(days=local.hour < 3)
    job = enqueue('backup', f'daily-{day}', {'scheduled': day.isoformat()})
    if job.status not in TERMINAL:
        dispatch(job.id)
    return job.id
