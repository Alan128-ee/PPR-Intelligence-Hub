from datetime import datetime
from pathlib import Path
from time import time
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import func, select

from backend import db, storage
from backend.admin_auth import administrator, audit
from backend.backups import BACKUP_ID, list_backups
from backend.collection_api import CatalogImport, cancel_job, find_job, import_catalog, source_data
from backend.collectors import normalized_url
from backend.config import MODE, MOSCOW, ROOT
from backend.exports import render_pptx, validate_template
from backend.jobs import dispatch, enqueue, job_record
from backend.knowledge import LIMIT, extract
from backend.models import Setting, Source
from backend.models_admin import Audit, DocumentRecord, PromptVersion
from backend.shared import fail

router = APIRouter(prefix='/api/admin', dependencies=[Depends(administrator)])
PROMPTS = ('classifier', 'fact_checker', 'business_analyst', 'competitor_analyst', 'digest_editor', 'smart_search')
DEFAULTS = {'budget_rub': 500, 'schedule_enabled': False, 'schedule_time': '06:00', 'active_provider': 'deepseek'}
DEEPSEEK = {'endpoint': 'https://api.deepseek.com', 'model': 'deepseek-flash', 'advanced_model': 'deepseek-v4-pro', 'capabilities': ['chat', 'search', 'fetch', 'web_tools']}


def setting(database, key, default):
    record = database.get(Setting, key)
    return record.value if record else default


def write(database, key, data, action):
    database.merge(Setting(key=key, value=data))
    audit(database, action)
    database.commit()


def cipher():
    from backend.credentials import credential_cipher
    return credential_cipher()

class SettingsPatch(BaseModel):
    budget_rub: int | None = Field(None, ge=1, le=1_000_000)
    schedule_enabled: bool | None = None
    active_provider: Literal['deepseek', 'custom'] | None = None
    mode: Literal['DEMO', 'LIVE', 'PRODUCTION'] | None = None
    paid_enabled: bool | None = None


@router.get('/settings')
def settings(database=Depends(db.session)):
    return {**DEFAULTS, **setting(database, 'app_settings', {}), 'mode': MODE, 'paid_enabled': False, 'manual_paid_enabled':bool(setting(database,'manual_paid_enabled',{}).get('enabled')), 'schedule_enabled': False}


@router.patch('/settings')
def patch_settings(value: SettingsPatch, database=Depends(db.session)):
    if value.schedule_enabled:
        fail(409, 'SCHEDULE_DISABLED', 'Автообновление отключено владельцем.')
    if value.mode not in (None, MODE) or value.paid_enabled:
        fail(409, 'PAID_DISABLED', 'Автоматический LIVE-транспорт отключён. Доступ к ручному сбору настраивается отдельно.')
    if value.active_provider == 'custom' and not database.get(Setting, 'provider:custom'):
        fail(422, 'PROVIDER_NOT_CONFIGURED', 'Сначала настройте совместимый провайдер.')
    write(database, 'app_settings', {**DEFAULTS, **setting(database, 'app_settings', {}),
        **value.model_dump(exclude_none=True, exclude={'mode', 'paid_enabled'})}, 'settings_update')
    return settings(database)


def provider_record(name, value):
    return {'id': name, **{key: value[key] for key in ('endpoint', 'model', 'advanced_model', 'capabilities') if key in value},
            'secret_mask': '••••••••' if value.get('encrypted_secret') else None}


@router.get('/providers')
def providers(database=Depends(db.session)):
    custom = setting(database, 'provider:custom', None)
    values = [provider_record('deepseek', setting(database, 'provider:deepseek', DEEPSEEK))]
    if custom:
        values.append(provider_record('custom', custom))
    return {'items': values}


class ProviderInput(BaseModel):
    endpoint: str = Field(min_length=8, max_length=300)
    model: str = Field(min_length=1, max_length=100, pattern=r'^[A-Za-z0-9_./:-]+$')
    advanced_model: str | None = Field(None, max_length=100, pattern=r'^[A-Za-z0-9_./:-]+$')
    secret: SecretStr | None = Field(None, min_length=1, max_length=1024)
    confirm_host: bool = False


@router.patch('/providers/{name}')
def edit_provider(name: Literal['deepseek', 'custom'], value: ProviderInput, database=Depends(db.session)):
    from urllib.parse import urlsplit
    try:
        url = normalized_url(value.endpoint).rstrip('/')
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or parsed.query or parsed.port is not None or (name == 'deepseek' and url != DEEPSEEK['endpoint']):
            raise ValueError
    except ValueError:
        fail(422, 'INVALID_PROVIDER', 'Укажите разрешенный публичный адрес HTTPS без параметров.')
    key = f'provider:{name}'
    current = setting(database, key, DEEPSEEK if name == 'deepseek' else {})
    previous_host = urlsplit(current.get('endpoint', '')).hostname
    changed = parsed.hostname != previous_host
    if changed and not value.confirm_host:
        fail(422, 'HOST_CONFIRMATION', 'Подтвердите новый хост провайдера.')
    secret = None if changed else current.get('encrypted_secret')
    if value.secret:
        secret = cipher().encrypt(value.secret.get_secret_value().encode()).decode()
    result = {'endpoint': url, 'model': value.model, 'advanced_model': value.advanced_model,
              'capabilities': DEEPSEEK['capabilities'] if name == 'deepseek' else ['chat'], 'encrypted_secret': secret}
    write(database, key, result, 'provider_update')
    return provider_record(name, result)


@router.delete('/providers/{name}')
def clear_provider(name: Literal['deepseek', 'custom'], database=Depends(db.session)):
    item = database.get(Setting, f'provider:{name}')
    if item:
        database.delete(item)
    if name == 'custom' and setting(database, 'app_settings', {}).get('active_provider') == 'custom':
        database.merge(Setting(key='app_settings', value={**setting(database, 'app_settings', {}), 'active_provider': 'deepseek'}))
    audit(database, 'provider_remove')
    database.commit()
    return providers(database)


@router.post('/ai/test')
def test_connection():
    fail(409, 'PAID_DISABLED', 'Тест подключения отключен в DEMO. К провайдеру не обращались.')


def budget_status(cost, budget):
    return 'exceeded' if cost >= budget else 'near_limit' if cost >= budget * 0.8 else None


@router.get('/usage')
def usage(database=Depends(db.session)):
    from backend.live_pilot import report
    budget = settings(database)['budget_rub']
    return {'month': datetime.now(MOSCOW).strftime('%Y-%m'), 'budget_rub': budget, 'mode': MODE,
            'calls': 0, 'cost_rub': 0, 'warning': budget_status(0, budget), 'items': [],
            'live_pilot': report(database)}


@router.post('/sources/import')
def source_import(value: CatalogImport, database=Depends(db.session)):
    return import_catalog(value, database)


class SourceAdmin(BaseModel):
    trust: int = Field(ge=0, le=3)
    enabled: bool


@router.patch('/sources/{source_id}')
def edit_source(source_id: str, value: SourceAdmin, database=Depends(db.session)):
    source = database.get(Source, source_id)
    if not source or source.dataset not in (MODE,'LIVE'):
        fail(404, 'NOT_FOUND', 'Источник не найден.')
    if value.enabled and source.status!='fixture':
        if source.status!='verified':fail(409,'SOURCE_PENDING','Сначала подтвердите внешний источник; непроверенный адрес нельзя активировать.')
        from backend.manual_live import enabled
        if not enabled(database):fail(409,'PAID_DISABLED','Для активного LIVE-источника сначала настройте ручной сбор. Расписание не включается.')
    source.trust, source.enabled = value.trust, value.enabled
    audit(database, 'source_update')
    database.commit()
    return source_data(source)


@router.get('/prompts')
def prompts(database=Depends(db.session)):
    values = []
    for name in PROMPTS:
        items = [{'version': 1, 'content': (ROOT / 'ai_prompts' / f'{name}.md').read_text(encoding='utf-8')}]
        items += [{'version': row.version, 'content': row.content} for row in database.scalars(
            select(PromptVersion).where(PromptVersion.name == name).order_by(PromptVersion.version))]
        values.append({'name': name, 'active': setting(database, f'prompt:{name}', {'version': 1})['version'], 'versions': items})
    return {'items': values}


class PromptInput(BaseModel):
    content: str | None = Field(None, min_length=20, max_length=12_000)
    version: int | None = Field(None, ge=1)


@router.patch('/prompts/{name}')
def edit_prompt(name: str, value: PromptInput, database=Depends(db.session)):
    if name not in PROMPTS or (value.content is None) == (value.version is None):
        fail(422, 'INVALID_PROMPT', 'Укажите текст или версию для активации.')
    if value.content:
        number = (database.scalar(select(func.max(PromptVersion.version)).where(PromptVersion.name == name)) or 1) + 1
        database.add(PromptVersion(name=name, version=number, content=value.content, created=time()))
    else:
        number = value.version
        if number != 1 and not database.get(PromptVersion, (name, number)):
            fail(404, 'NOT_FOUND', 'Версия промпта не найдена.')
    write(database, f'prompt:{name}', {'version': number}, 'prompt_activate')
    return {'active': number}


@router.get('/documents')
def documents(database=Depends(db.session)):
    return {'items': [{'id': item.id, 'name': item.name, 'format': item.format, 'classification': item.classification,
                       'segments': len(item.chunks)} for item in database.scalars(select(DocumentRecord).order_by(DocumentRecord.created.desc()).limit(100))]}


@router.post('/documents', status_code=201)
async def add_document(file: UploadFile = File(), classification: Literal['private', 'public'] = Form('private'), database=Depends(db.session)):
    name = Path(file.filename or '').name[:200]
    suffix = Path(name).suffix.lower().removeprefix('.')
    data = await file.read(LIMIT + 1)
    try:
        checksum, chunks = extract(data, suffix)
        storage.store_blob(data, 'documents', suffix)
    except ValueError as exc:
        fail(422, 'INVALID_DOCUMENT', str(exc))
    old = database.get(DocumentRecord, checksum)
    if not old:
        database.add(DocumentRecord(id=checksum, name=name, format=suffix, classification=classification, chunks=chunks, created=time()))
    audit(database, 'document_add')
    database.commit()
    return {'id': checksum, 'classification': old.classification if old else classification, 'segments': len(chunks)}


@router.get('/templates')
def templates(database=Depends(db.session)):
    items = database.scalars(select(Setting).where(Setting.key.startswith('template:')).order_by(Setting.key)).all()
    return {'active': setting(database, 'active_template', None), 'items': [item.value for item in items]}


def dry_run(checksum):
    render_pptx({'template': checksum, 'events': [], 'important': [], 'topics': ['company'], 'date_from': '2026-11-10',
                 'date_to': '2026-11-16', 'coverage': 'Учебная проверка макета.'}, 1, 'dry-run')


@router.post('/templates', status_code=201)
async def upload_template(file: UploadFile = File(), database=Depends(db.session)):
    raw = await file.read(LIMIT + 1)
    try:
        if len(raw) > LIMIT:
            raise ValueError('Шаблон слишком большой.')
        validate_template(raw)
        checksum = storage.store_blob(raw, 'templates', 'pptx')
        dry_run(checksum)
    except Exception:
        fail(422, 'INVALID_TEMPLATE', 'Шаблон не прошел проверку структуры или пробный экспорт.')
    value = {'hash': checksum, 'name': Path(file.filename or 'template.pptx').name[:200], 'created': time()}
    database.merge(Setting(key=f'template:{checksum}', value=value))
    write(database, 'active_template', value, 'template_activate')
    return value


@router.post('/templates/{checksum}/activate')
def activate_template(checksum: str, database=Depends(db.session)):
    value = setting(database, f'template:{checksum}', None)
    if not value:
        fail(404, 'NOT_FOUND', 'Версия шаблона не найдена.')
    try:
        dry_run(checksum)
    except Exception:
        fail(422, 'INVALID_TEMPLATE', 'Версия шаблона не прошла пробный экспорт.')
    write(database, 'active_template', value, 'template_activate')
    return value


@router.get('/logs')
def logs(database=Depends(db.session)):
    return {'items': [{'action': row.action, 'created': row.created} for row in database.scalars(
        select(Audit).where(Audit.created >= time() - 90 * 86_400).order_by(Audit.created.desc()).limit(100))]}


@router.get('/backups')
def backups():
    return {'items': list_backups()}


@router.get('/jobs/{job_id}')
def admin_job(job_id: str, database=Depends(db.session)):
    return job_record(find_job(database, job_id, admin=True))


@router.post('/jobs/{job_id}/cancel')
def cancel_admin_job(job_id: str, database=Depends(db.session)):
    return cancel_job(database, job_id, admin=True)


@router.post('/backups', status_code=202)
def backup():
    from uuid import uuid4
    job = enqueue('backup', str(uuid4()), {})
    dispatch(job.id)
    return {'job_id': job.id}


class Restore(BaseModel):
    confirmation: Literal['ВОССТАНОВИТЬ']


@router.post('/backups/{identifier}/restore', status_code=202)
def restore(identifier: str, value: Restore):
    from uuid import uuid4
    if not BACKUP_ID.fullmatch(identifier) or not storage.blob_path(identifier, 'backups', 'zip').is_file():
        fail(404, 'NOT_FOUND', 'Резервная копия не найдена.')
    job = enqueue('backup', str(uuid4()), {'restore': identifier})
    dispatch(job.id)
    return {'job_id': job.id}


@router.get('/backups/{identifier}/file')
def download_backup(identifier: str):
    if not BACKUP_ID.fullmatch(identifier) or not storage.blob_path(identifier, 'backups', 'zip').is_file():
        fail(404, 'NOT_FOUND', 'Резервная копия не найдена.')
    return FileResponse(storage.blob_path(identifier, 'backups', 'zip'), media_type='application/zip', filename='ppr-backup.zip')


@router.get('/live')
def live_report(database=Depends(db.session)):
    from backend.live_pilot import report
    result=report(database)
    result['news']=setting(database,'live_pilot_news',{'items':[]})['items']
    result['exports']=setting(database,'live_pilot_exports',{'items':[]})['items']
    from backend.live_acceptance import summary
    result['acceptance']=summary(database)
    return result


@router.get('/live/files/{identifier}/{kind}')
def live_file(identifier: str, kind: Literal['html','pptx'], database=Depends(db.session)):
    allowed=list(setting(database,'live_pilot_exports',{'items':[]})['items'])
    archive=setting(database,'live_pilot_archive_before_v4',{})
    allowed+=archive.get('live_pilot_exports',{}).get('items',[])
    if not any(item.get(kind)==identifier for item in allowed):
        fail(404,'NOT_FOUND','Файл не найден.')
    return FileResponse(storage.blob_path(identifier,'exports',kind),media_type='text/html' if kind=='html' else 'application/vnd.openxmlformats-officedocument.presentationml.presentation',filename='ppr-live.'+kind)


class ManualAccess(BaseModel):
    enabled: bool


@router.patch('/manual-access')
def manual_access(value: ManualAccess,database=Depends(db.session)):
    from backend.models_live import LiveBudget
    if value.enabled:
        budget=database.get(LiveBudget,1);provider=database.get(Setting,'provider:deepseek')
        if not provider or not provider.value.get('encrypted_secret') or not budget:
            fail(409,'PAID_DISABLED','Для ручного сбора нужен подключённый ключ.')
    database.merge(Setting(key='manual_paid_enabled',value={'enabled':value.enabled}))
    audit(database,'manual_paid_access_changed');database.commit()
    return {'enabled':value.enabled,'schedule_enabled':False}
