from backend.public_data import dataset
import re
from datetime import date
from time import monotonic, time
from uuid import uuid4

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, text

from backend.config import MODE, today
from backend.db import session
from backend.embeddings import REVISION, encode
from backend.fixtures import event_record
from backend.jobs import TERMINAL, dispatch, enqueue
from backend.models import Event, EventVersion
from backend.models_jobs import Coverage
from backend.models_search import EventEmbedding, SearchStat
from backend.shared import Topic, fail, period

router = APIRouter(prefix='/api')


class SearchInput(BaseModel):
    query: str = Field(min_length=2, max_length=300)
    date_from: date | None = None
    date_to: date | None = None
    topics: list[Topic] = Field(default_factory=list, max_length=4)
    product: str | None = Field(default=None, max_length=80)
    allow_web: bool = False


def embed_rank(database, rows, query):
    vector = encode([query], 'query')
    if not vector or not rows:
        return vector is not None, []
    ids = [row.id for row in rows]
    stored = {item.event_id: item for item in database.scalars(select(EventEmbedding).where(EventEmbedding.event_id.in_(ids)))}
    stale = [row for row in rows if row.id not in stored or stored[row.id].event_version != row.version or stored[row.id].revision != REVISION]
    if stale:
        passages = encode([f'{row.title}. {row.summary}' for row in stale], 'passage')
        for row, embedding in zip(stale, passages):
            stored[row.id] = database.merge(EventEmbedding(event_id=row.id, event_version=row.version, revision=REVISION, embedding=embedding))
        database.flush()
    if database.bind.dialect.name == 'postgresql':
        distance = EventEmbedding.embedding.cosine_distance(vector[0])
        scores = database.execute(select(EventEmbedding.event_id, distance).where(EventEmbedding.event_id.in_(ids)).order_by(distance)).all()
        return True, [event_id for event_id, cosine_distance in scores if 1 - cosine_distance >= 0.72]
    scores = {item.event_id: sum(left * right for left, right in zip(item.embedding, vector[0])) for item in stored.values()}
    return True, sorted((key for key in scores if scores[key] >= 0.72), key=lambda key: (-scores[key], key))


@router.post('/search')
def search(value: SearchInput, database=Depends(session)):
    started = monotonic()
    query = value.query.strip().casefold()
    if len(query) < 2:
        fail(422, 'INVALID_INPUT', 'Введите поисковый запрос.')
    start, end = period(value.date_from, value.date_to)
    filters = (Event.dataset == dataset(database), Event.status == 'published', Event.publication_date.between(start, end))
    statement = select(Event).where(*filters)
    if value.topics:
        statement = statement.where(Event.topic.in_(value.topics))
    rows = database.scalars(statement.order_by(Event.publication_date.desc(), Event.id).limit(500)).all()
    if value.product:
        rows = [row for row in rows if value.product in row.data['products']]
    ids = {row.id: row for row in rows}
    tokens = set(re.findall(r'[\w-]{3,}', query))
    if database.bind.dialect.name == 'postgresql':
        lex = database.execute(text("SELECT id FROM events WHERE dataset=:mode AND status='published' AND publication_date BETWEEN :start AND :end "
            "AND to_tsvector('russian', title || ' ' || summary) @@ websearch_to_tsquery('russian', :query) "
            "ORDER BY ts_rank_cd(to_tsvector('russian', title || ' ' || summary), websearch_to_tsquery('russian', :query)) DESC, id LIMIT 100"),
            {'mode': dataset(database), 'start': start, 'end': end, 'query': query}).scalars().all()
        lex = [key for key in lex if key in ids]
    else:
        frequencies = {row.id: sum(token in f'{row.title} {row.summary}'.casefold() for token in tokens) for row in rows}
        lex = sorted((key for key in frequencies if frequencies[key]), key=lambda key: (-frequencies[key], key))
    try:
        semantic, vector = embed_rank(database, rows, query)
    except (OSError, ValueError, ImportError):
        semantic, vector = False, []
    ranks = {}
    methods = {}
    for method, ordering in (('text', lex), ('semantic', vector)):
        for index, key in enumerate(ordering):
            ranks[key] = ranks.get(key, 0) + 1 / (60 + index)
            methods.setdefault(key, []).append(method)
    results = [{**event_record(ids[key]), 'match': methods[key]} for key in sorted(ranks, key=lambda key: (-ranks[key], key))[:30]]
    coverage = database.scalars(select(Coverage).where(Coverage.dataset == dataset(database), Coverage.date_from <= end, Coverage.date_to >= start)).all()
    statuses = {row.status for row in coverage if not value.topics or row.topic in value.topics}
    database.add(SearchStat(id=str(uuid4()), created=time(), topics=value.topics, period_days=(end - start).days + 1,
                            results=len(results), elapsed_ms=int((monotonic() - started) * 1000)))
    database.commit()
    messages = ['Поиск по сохранённым LIVE-публикациям; покрытие ограничено.' if dataset(database)=='LIVE' else 'Покрытие ограничено локальным учебным набором.']
    if not semantic:
        messages.append('Локальная модель недоступна: выполнен только текстовый поиск.')
    job_id = None
    if value.allow_web and dataset(database)=='DEMO':
        local_start = max(start, date.fromordinal(max(1, end.toordinal() - 29)))
        payload = {'date_from': local_start.isoformat(), 'date_to': end.isoformat()}
        job = enqueue('refresh', f'search-fixture:{today()}:{local_start}:{end}', payload)
        if job.status not in TERMINAL:
            dispatch(job.id)
        job_id = job.id
        messages.append('Поиск в сети отключен. Дополнительная проверка ограничена локальными источниками и 30 днями; повторите поиск после завершения задачи.')
    return {'items': results, 'coverage': 'partial' if statuses else 'not_checked',
            'semantic': semantic, 'warning': ' '.join(messages), 'mode': dataset(database), 'job_id': job_id}


@router.get('/news/{event_id}/versions')
def versions(event_id: str, limit: int = Query(40, ge=1, le=100), database=Depends(session)):
    event = database.get(Event, event_id)
    if not event or event.dataset != dataset(database):
        fail(404, 'NOT_FOUND', 'Событие не найдено.')
    return {'items': [item.snapshot for item in database.scalars(select(EventVersion).where(EventVersion.event_id == event_id)
                       .order_by(EventVersion.version.desc()).limit(limit))]}
