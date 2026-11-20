import hashlib
import json
import re
from datetime import date
from time import time
from zipfile import ZIP_DEFLATED, ZipFile
from io import BytesIO

from sqlalchemy import Date, delete, insert, select, text

from backend import db, storage
from backend.config import MODE, today
from backend.jobs import TERMINAL, tick
from backend.models import Event, EventVersion, Setting, Source
from backend.models_admin import Audit, DocumentRecord, PromptVersion
from backend.models_digest import Digest
from backend.models_jobs import Article, Coverage, Job

TABLES = (Source, Event, EventVersion, Setting, Article, Coverage, Digest, Audit, DocumentRecord, PromptVersion)
BACKUP_ID = re.compile(r'[0-9a-f]{64}')


def manifest_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=lambda item: item.isoformat()).encode()


def blobs(rows):
    for record in rows['digests']:
        for kind, checksum in record['assets'].items():
            if kind not in ('html', 'pptx'):
                raise ValueError('Неизвестный тип выпуска в копии.')
            yield 'exports', kind, checksum
        template = record['snapshot']['template']
        if template != 'temporary-v1':
            yield 'templates', 'pptx', template
    for record in rows['documents']:
        if record['format'] not in ('txt', 'docx', 'pdf'):
            raise ValueError('Неизвестный формат документа в копии.')
        yield 'documents', record['format'], record['id']
    for record in rows['settings']:
        if record['key']=='live_pilot_exports':
            for item in record['value']['items']:
                for kind in ('html','pptx'): yield 'exports',kind,item[kind]
        if record['key']=='live_pilot_archive_before_v4':
            for item in record['value'].get('live_pilot_exports',{}).get('items',[]):
                for kind in ('html','pptx'): yield 'exports',kind,item[kind]
        if record['key'].startswith('template:') or record['key'] == 'active_template':
            yield 'templates', 'pptx', record['value']['hash']


def build_backup(database):
    rows = {}
    for model in TABLES:
        query = select(model.__table__)
        if model is Setting:
            query = query.where(Setting.key != 'administrator')
        rows[model.__tablename__] = [dict(row) for row in database.execute(query).mappings()]
    # Переносимая копия не должна содержать даже ciphertext ключей API.
    for record in rows['settings']:
        if record['key'].startswith('provider:'):
            record['value'] = {key: value for key, value in record['value'].items() if key != 'encrypted_secret'}
    data = manifest_bytes({'version': 1, 'mode': MODE, 'date': today().isoformat(), 'rows': rows})
    output = BytesIO()
    with ZipFile(output, 'w', compression=ZIP_DEFLATED) as archive:
        archive.writestr('database.json', data)
        archive.writestr('database.sha256', hashlib.sha256(data).hexdigest())
        for section, suffix, checksum in sorted(set(blobs(rows))):
            file = storage.blob_path(checksum, section, suffix)
            raw = file.read_bytes()
            if hashlib.sha256(raw).hexdigest() != checksum:
                raise ValueError('Контрольная сумма сохраненного файла не совпала.')
            archive.writestr(f'{section}/{checksum}.{suffix}', raw)
    return storage.store_blob(output.getvalue(), 'backups', 'zip')


def read_backup(identifier):
    path = storage.blob_path(identifier, 'backups', 'zip')
    with path.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != identifier:
            raise ValueError('Контрольная сумма копии не совпала.')
    with ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > 10_000 or sum(entry.file_size for entry in entries) > 500_000_000 or archive.testzip():
            raise ValueError('Копия превышает лимит или повреждена.')
        content = archive.read('database.json')
        if archive.read('database.sha256').decode() != hashlib.sha256(content).hexdigest():
            raise ValueError('Данные резервной копии повреждены.')
        package = json.loads(content)
        if package['version'] != 1 or package['mode'] != MODE or set(package['rows']) != {model.__tablename__ for model in TABLES}:
            raise ValueError('Несовместимая версия резервной копии.')
        rows = package['rows']
        for section, suffix, checksum in sorted(set(blobs(rows))):
            raw = archive.read(f'{section}/{checksum}.{suffix}')
            if hashlib.sha256(raw).hexdigest() != checksum:
                raise ValueError('Файл резервной копии поврежден.')
            storage.store_blob(raw, section, suffix)
    return rows


def process_backup(job_id, token, payload):
    identifier = payload.get('restore')
    with db.Sessions.begin() as database:
        if database.bind.dialect.name == 'postgresql':
            database.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ'))
        tick(database, job_id, token, 'persisting')
        if identifier:
            active = database.scalar(select(Job.id).where(Job.status == 'running', Job.lease_until >= time(), Job.id != job_id).limit(1))
            if active:
                raise ValueError('Для восстановления завершите остальные задачи.')
            rows = read_backup(identifier)
            # Старые копии также не могут импортировать ключи с другого хоста.
            for record in rows['settings']:
                if record['key'].startswith('provider:'):
                    current = database.get(Setting, record['key'])
                    value = {key: value for key, value in record['value'].items() if key != 'encrypted_secret'}
                    if current and current.value.get('endpoint') == value.get('endpoint'):
                        value['encrypted_secret'] = current.value.get('encrypted_secret')
                    record['value'] = value
            safety = build_backup(database)
            for model in reversed(TABLES):
                statement = delete(model.__table__)
                database.execute(statement.where(Setting.key != 'administrator') if model is Setting else statement)
            for model in TABLES:
                table = model.__table__
                for record in rows[model.__tablename__]:
                    if model is Setting and record['key'] == 'administrator':
                        continue
                    for column in table.columns:
                        if isinstance(column.type, Date) and record.get(column.name):
                            record[column.name] = date.fromisoformat(record[column.name])
                    database.execute(insert(table).values(record))
            return 'ready', {'restored': identifier, 'safety_backup': safety}
        identifier = build_backup(database)
        if payload.get('scheduled'):
            database.merge(Setting(key='last_backup', value={'day': payload['scheduled'], 'at': time(), 'backup_id': identifier}))
        return 'ready', {'backup_id': identifier}


def list_backups():
    return [{'id': path.stem, 'size': path.stat().st_size, 'created': path.stat().st_mtime} for path in
            sorted((storage.DATA / 'backups').glob('*.zip'), key=lambda file: file.stat().st_mtime, reverse=True)
            if BACKUP_ID.fullmatch(path.stem)][:50]
