from backend.public_data import dataset
from datetime import date
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from backend.config import MODE, TOPICS
from backend.db import session
from backend.jobs import dispatch, enqueue
from backend.models_digest import Digest
from backend.shared import Topic, fail, period
from backend.storage import blob_path

router = APIRouter(prefix='/api/digests')
Format = Literal['html', 'pptx']


class ExportInput(BaseModel):
    formats: list[Format] = Field(min_length=1, max_length=2)
    idempotency_key: str = Field(default_factory=lambda: str(uuid4()), min_length=1, max_length=128)


class DigestInput(ExportInput):
    date_from: date
    date_to: date
    topics: list[Topic] = Field(default_factory=lambda: list(TOPICS), min_length=1, max_length=4)
    max_events: Literal[5, 10, 15, 20] = 10
    detail: Literal['brief', 'standard', 'detailed'] = 'standard'
    allow_web: bool = False


def get_digest(database, record_id):
    record = database.get(Digest, record_id)
    if not record or record.dataset not in ('DEMO','LIVE'):
        fail(404, 'NOT_FOUND', 'Выпуск не найден.')
    return record


def digest_data(record, preview=False):
    result = {'id': record.id, 'mode': record.dataset, 'version': record.version, 'date_from': record.date_from, 'date_to': record.date_to,
              'topics': record.snapshot['topics'], 'coverage': record.snapshot['coverage'], 'formats': list(record.assets),
              'status': 'ready' if record.assets else 'snapshot', 'snapshot_hash': record.snapshot_hash}
    if preview:
        result.update(events=record.snapshot['events'], important=record.snapshot['important'], template=record.snapshot['template'], overall_analysis=record.snapshot.get('overall_analysis'))
    return result


@router.post('', status_code=202)
def generate(value: DigestInput):
    period(value.date_from, value.date_to)
    payload = value.model_dump(mode='json', exclude={'idempotency_key', 'allow_web'})
    payload['topics'] = [topic for topic in TOPICS if topic in value.topics]
    payload['formats'] = sorted(set(value.formats))
    job = enqueue('digest', value.idempotency_key, payload)
    dispatch(job.id)
    return {'job_id': job.id}


@router.get('')
def archive(date_from: date | None = Query(None, alias='from'), date_to: date | None = Query(None, alias='to'),
            topic: Topic | None = None, database=Depends(session)):
    query = select(Digest).where(Digest.dataset == dataset(database))
    if date_from or date_to:
        start, end = period(date_from, date_to)
        query = query.where(Digest.date_to >= start, Digest.date_from <= end)
    rows = database.scalars(query.order_by(Digest.created.desc()).limit(100))
    return {'items': [digest_data(record) for record in rows if not topic or topic in record.snapshot['topics']]}


@router.get('/{record_id}')
def detail(record_id: str, database=Depends(session)):
    return digest_data(get_digest(database, record_id), True)


@router.post('/{record_id}/export', status_code=202)
def export(record_id: str, value: ExportInput, database=Depends(session)):
    get_digest(database, record_id)
    job = enqueue('export', value.idempotency_key, {'digest_id': record_id, 'formats': sorted(set(value.formats))})
    dispatch(job.id)
    return {'job_id': job.id}


@router.get('/{record_id}/files/{format}')
def download(record_id: str, format: Format, database=Depends(session)):
    record = get_digest(database, record_id)
    checksum = record.assets.get(format)
    if not checksum or not blob_path(checksum, 'exports', format).is_file():
        fail(404, 'NOT_FOUND', 'Формат еще не сформирован.')
    media = 'text/html; charset=utf-8' if format == 'html' else 'application/vnd.openxmlformats-officedocument.presentationml.presentation'
    return FileResponse(blob_path(checksum, 'exports', format), media_type=media,
                        filename=f'{record.dataset}-PPR-{record.date_from}-{record.date_to}-v{record.version}.{format}')
