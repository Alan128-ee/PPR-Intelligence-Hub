"""Запускается на изолированном DEMO-профиле Windows или CI."""
import argparse
import base64
import hashlib
import json
import re
import time
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4
from pathlib import Path
import os

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('base', nargs='?', default='http://127.0.0.1:3000')
parser.add_argument('--require-semantic', action='store_true')
parser.add_argument('--timeout', type=int, default=80, help='Максимальное ожидание задачи в секундах')
parser.add_argument('--origin', help='Точный HTTPS-origin Codespaces для локальной репетиции шлюза')
parser.add_argument('--team-password-file', type=Path, help='Локальный файл пароля шлюза (либо PPR_TEAM_PASSWORD)')
args = parser.parse_args()
BASE = args.base
if not re.fullmatch(r'http://127\.0\.0\.1:[1-9][0-9]{0,4}', BASE):
    raise SystemExit('Проверка допускает только локальный адрес.')
HEADERS = {'Content-Type': 'application/json'}
if args.origin:
    if not re.fullmatch(r'https://[a-z0-9]+(?:-[a-z0-9]+)*-3000\.app\.github\.dev', args.origin):
        raise SystemExit('Некорректный HTTPS-origin Codespaces.')
    password = args.team_password_file.read_text().strip() if args.team_password_file else os.environ.get('PPR_TEAM_PASSWORD')
    if not password:
        raise SystemExit('Нужен пароль команды для проверки шлюза.')
    HEADERS.update({'Host': args.origin.removeprefix('https://'), 'Origin': args.origin,
                    'Authorization': 'Basic ' + base64.b64encode(f'team:{password}'.encode()).decode()})


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *arguments, **options):
        return None


opener = build_opener(ProxyHandler({}), NoRedirect())


def get(path, payload=None):
    with opener.open(Request(BASE + '/api/' + path, json.dumps(payload).encode() if payload is not None else None,
                         headers=HEADERS), timeout=10) as result:
        return result.read()


def api(path, payload=None):
    return json.loads(get(path, payload))


def task(path, payload, expected):
    start = time.monotonic()
    job_id = api(path, payload)['job_id']
    while time.monotonic() - start < args.timeout:
        job = api('jobs/' + job_id)
        assert job['paid'] is False
        if job['status'] in ('ready', 'partial', 'failed', 'cancelled'):
            assert job['status'] == expected, job
            print(f'{path}: {job["status"]}, {time.monotonic() - start:.2f} с')
            return job['result']
        time.sleep(0.25)
    raise TimeoutError(path)


assert api('status')['mode'] == 'DEMO' and not api('status')['paid_enabled']
dates = {'date_from': '2026-11-10', 'date_to': '2026-11-16'}
task('news/refresh', {**dates, 'idempotency_key': str(uuid4())}, 'partial')
assert len(api('news')['items']) >= 5
assert len(api('coverage')['items']) >= 4
search = api('search', {**dates, 'query': 'стоимость топлива', 'topics': ['fuel']})
hits = search['items']
assert hits and all(item['topic'] == 'fuel' for item in hits)
if args.require_semantic:
    assert search['semantic'] and any('semantic' in item['match'] for item in hits), 'Семантический поиск не выполнен.'
    assert any('text' in item['match'] for item in hits), 'Нет совпадения по тексту.'
digest = task('digests', {**dates, 'formats': ['html', 'pptx']}, 'ready')['digest_id']
html = get(f'digests/{digest}/files/html')
pptx = get(f'digests/{digest}/files/pptx')
assert b'DEMO' in html
assert pptx[:4] == b'PK\x03\x04'
print(f'Снимок {digest}: {api(f"digests/{digest}")["snapshot_hash"]}')
print(f'SHA-256 HTML: {hashlib.sha256(html).hexdigest()}, PPTX: {hashlib.sha256(pptx).hexdigest()}')
print('Проверены сбор, покрытие, поиск и оба файла DEMO.')
