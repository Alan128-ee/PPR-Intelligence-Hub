from backend.public_data import dataset
import asyncio
from contextlib import asynccontextmanager, suppress
from datetime import date

from fastapi import Depends, FastAPI, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import select, text

from backend.config import MODE, REDIS_URL, TOPICS, today
from backend.db import session
from backend.fixtures import event_record
from backend.models import Event, Setting, Source
from backend.shared import fail
from backend.collection_api import router as collection_router
from backend.jobs import recover
from backend.search import router as search_router
from backend.digest_api import router as digest_router
from backend.admin_auth import router as auth_router
from backend.admin_api import router as admin_router

@asynccontextmanager
async def lifespan(_app):
    async def recover_periodically():
        while True:
            await asyncio.sleep(15)
            await asyncio.to_thread(recover)
    task = asyncio.create_task(recover_periodically()) if not REDIS_URL else None
    try:
        await asyncio.to_thread(recover)
        if REDIS_URL:
            from backend.workers import schedule_backup
            await asyncio.to_thread(schedule_backup)
        yield
    finally:
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(title='ППР Intelligence Hub', version='0.1.0', lifespan=lifespan)


@app.exception_handler(RequestValidationError)
async def invalid_request(_request, exc):
    return JSONResponse(status_code=422, content={'detail': {'code': 'INVALID_INPUT', 'message': 'Проверьте поля запроса.',
                        'fields': ['.'.join(map(str, item['loc'])) for item in exc.errors()]}})


@app.get('/health/live')
def live():
    return {'status': 'ok', 'mode': MODE}


@app.get('/health/ready')
def ready(database=Depends(session)):
    try:
        database.execute(text('SELECT 1 FROM events LIMIT 1'))
        if REDIS_URL:
            from redis import Redis
            with Redis.from_url(REDIS_URL, socket_connect_timeout=2, socket_timeout=2) as redis:
                redis.ping()
    except Exception:
        fail(503, 'NOT_READY', 'Хранилище или очередь недоступны.')
    return {'status': 'ok', 'mode': MODE, 'queue': 'redis' if REDIS_URL else 'local'}


@app.get('/api/status')
def status(database=Depends(session)):
    refresh = database.get(Setting, 'last_live_refresh' if dataset(database)=='LIVE' else 'last_refresh')
    from backend.manual_live import enabled
    from backend.live_pilot import MANUAL_RUN_LIMIT_MICRO
    from backend.models_live import LiveBudget
    budget=database.get(LiveBudget,1)
    return {'mode': dataset(database), 'run_budget_usd':MANUAL_RUN_LIMIT_MICRO/1000000,'max_publications_per_run':30, 'paid_enabled': enabled(database), 'topics': TOPICS, 'today': today().isoformat(),
            'last_refresh': refresh.value if refresh else None}


@app.get('/api/news')
def news(topic: str = '', date_from: date | None = Query(None, alias='from'), date_to: date | None = Query(None, alias='to'),
         q: str = Query('', max_length=300), source: str = Query('', max_length=200), product: str = Query('', max_length=80),
         importance: str = '', sort: str = 'date', page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
         archive: bool = False, database=Depends(session)):
    if (topic and topic not in TOPICS) or sort not in ('date', 'importance') or importance not in ('', 'high', 'medium', 'low'):
        fail(422, 'INVALID_FILTER', 'Указан неподдерживаемый фильтр.')
    if (date_from and date_to and date_from > date_to) or any(day > today() for day in (date_from, date_to) if day):
        fail(422, 'INVALID_PERIOD', 'Проверьте даты периода. Будущие даты не допускаются.')
    query = select(Event).where(Event.dataset == dataset(database))
    if not archive:
        query = query.where(Event.status == 'published')
    if topic:
        query = query.where(Event.topic == topic)
    if date_from:
        query = query.where(Event.publication_date >= date_from)
    if date_to:
        query = query.where(Event.publication_date <= date_to)
    if sort == 'importance':
        query = query.order_by(Event.score.desc())
    events = database.scalars(query.order_by(Event.publication_date.desc(), Event.id)).all()
    items = [event_record(event) for event in events]
    levels = {'high': (80, 100), 'medium': (60, 79), 'low': (40, 59)}
    items = [item for item in items if (not product or product in item['products']) and
             (not q or q.casefold() in f'{item["title"]} {item["summary"]}'.casefold()) and
             (not source or any(source.casefold() in entry['name'].casefold() for entry in item['evidence'])) and
             (not importance or levels[importance][0] <= item['score'] <= levels[importance][1])]
    offset = (page - 1) * page_size
    return {'items': items[offset:offset + page_size], 'total': len(items), 'coverage': 'partial' if dataset(database)=='LIVE' else 'fixture',
            'counts': {key: sum(item['topic'] == key for item in items) for key in TOPICS}}


@app.get('/api/news/{event_id}')
def detail(event_id: str, database=Depends(session)):
    event = database.get(Event, event_id)
    if not event or event.dataset != dataset(database):
        fail(404, 'NOT_FOUND', 'Событие не найдено.')
    return event_record(event)


@app.get('/api/demo/evidence/seed-fuel')
def seed_evidence():
    return {'mode': MODE, 'date': '2026-11-12', 'text': 'В учебном примере опубликован обзор стоимости топлива.'}


@app.get('/api/sources')
def sources(database=Depends(session)):
    fields = ('id', 'name', 'section_url', 'topic', 'kind', 'trust', 'enabled', 'status', 'last_checked', 'last_success', 'access_policy', 'frequency')
    return {'items': [{key: getattr(source, key) for key in fields} for source in
                      database.scalars(select(Source).where(Source.dataset.in_(['DEMO','LIVE']) if dataset(database)=='LIVE' else Source.dataset=='DEMO').order_by(Source.name)) if dataset(database)=='DEMO' or 'fixture.ppr.invalid' not in source.section_url]}


@app.get('/api/competitors')
def competitors(database=Depends(session)):
    return {'items': [event_record(event) for event in database.scalars(select(Event).where(
        Event.dataset == dataset(database), Event.topic == 'competitors', Event.status == 'published').order_by(Event.publication_date.desc()))]}


@app.get('/api/calendar')
def calendar(database=Depends(session)):
    return {'items': [event_record(event) for event in database.scalars(select(Event).where(
        Event.dataset == dataset(database), Event.status == 'published').order_by(Event.publication_date.desc()))
        if event.data.get('calendar')]}


app.include_router(collection_router)
app.include_router(search_router)
app.include_router(digest_router)
app.include_router(auth_router)
app.include_router(admin_router)
