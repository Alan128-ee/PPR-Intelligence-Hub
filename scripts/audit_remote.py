"""Проверяет публичный DEMO Codespaces без сессии GitHub. Пароли только из локальных файлов."""
import argparse
import base64
import json
import re
import time
from pathlib import Path
from secrets import token_hex
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def audit(base, password, origin=None, administrator=None):
    origin = origin or base
    if not re.fullmatch(r'https://[a-z0-9]+(?:-[a-z0-9]+)*-3000\.app\.github\.dev', origin):
        raise ValueError('Нужен точный HTTPS-origin Codespaces.')
    if base != origin and not re.fullmatch(r'http://127\.0\.0\.1:[1-9][0-9]{0,4}', base):
        raise ValueError('Разрешена только локальная репетиция или тот же HTTPS-origin.')
    opener = build_opener(ProxyHandler({}), NoRedirect())
    team = 'Basic ' + base64.b64encode(('team:' + password).encode()).decode()
    checks = []
    session = {}

    def call(path, expected, *, body=None, method=None, authenticated=True, admin=False, headers=None):
        output = {'Host': urlsplit(origin).netloc, 'Origin': origin}
        if authenticated:
            output['Authorization'] = team
        if admin:
            output.update(session)
        data = None
        if isinstance(body, dict):
            output['Content-Type'] = 'application/json'
            data = json.dumps(body).encode()
        elif body is not None:
            data = body
        output.update(headers or {})
        request = Request(base + path, data=data, headers=output, method=method)
        try:
            response = opener.open(request, timeout=40)
        except HTTPError as error:
            response = error
        with response:
            raw = response.read()
            status = response.code
            response_headers = response.headers
        accepted = (expected,) if isinstance(expected, int) else expected
        if status not in accepted:
            raise AssertionError(f'{method or ("POST" if body is not None else "GET")} {path}: HTTP {status}, ожидалось {accepted}; содержимое скрыто')
        checks.append({'path': path, 'method': method or ('POST' if body is not None else 'GET'), 'status': status})
        return raw, response_headers

    for path in ['/', '/api/status', '/_next/static/test.js']:
        call(path, 401, authenticated=False)
    call('/api/status', 401, headers={'Authorization': 'Basic ' + base64.b64encode(b'team:fixture-wrong-password').decode()})
    raw, _ = call('/api/status', 200)
    state = json.loads(raw)
    assert state['mode'] == 'DEMO' and state['paid_enabled'] is False
    call('/', 200)
    for path in ['/.git/config', '/.env', '/.env.local', '/compose.yaml', '/compose.codespaces.yaml',
                 '/backend/main.py', '/backend/config.py', '/.devcontainer/prepare.py', '/package.json',
                 '/storage/demo.sqlite3', '/backups/backup.zip', '/materials/private.pdf', '/data/secret/credential.key',
                 '/%2e%2e/.env', '/%252eenv', '/_next/static/test.js.map', '/_next/server/app/page.js', '/docs', '/openapi.json']:
        call(path, (400, 404) if '%' in path else 404)
    for path in ['/settings', '/providers', '/documents', '/prompts', '/templates', '/backups', '/logs', '/usage']:
        call('/api/admin' + path, 401)
    call('/api/search', 403, body={'query': 'DEMO'}, headers={'Origin': 'https://example.org'})
    call('/api/admin/settings', 401, body={'budget_rub': 500}, method='PATCH')

    if administrator:
        raw, response_headers = call('/api/admin/login', 200, body=administrator)
        csrf = json.loads(raw)['csrf']
        cookie = next((item for item in response_headers.get_all('Set-Cookie', []) if item.startswith('ppr_admin=')), '')
        assert all(flag in cookie.lower() for flag in ['httponly', 'secure', 'samesite=strict'])
        session.update({'Cookie': cookie.split(';', 1)[0], 'X-CSRF-Token': csrf})
        call('/api/admin/settings', 403, method='PATCH', body={'budget_rub': 500}, admin=True, headers={'X-CSRF-Token': ''})
        settings_raw, _ = call('/api/admin/settings', 200, admin=True)
        assert json.loads(settings_raw)['paid_enabled'] is False
        raw, _ = call('/api/admin/usage', 200, admin=True)
        usage = json.loads(raw)
        assert usage['calls'] == 0 and usage['cost_rub'] == 0
        marker = 'DEMO-private-canary-' + token_hex(16)
        boundary = 'ppr' + token_hex(12)
        payload = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="DEMO-private.txt"\r\n'
                   f'Content-Type: text/plain\r\n\r\n{marker}\r\n--{boundary}--\r\n').encode()
        raw, _ = call('/api/admin/documents', 201, body=payload, admin=True, headers={'Content-Type': f'multipart/form-data; boundary={boundary}'})
        document = json.loads(raw)
        assert document['classification'] == 'private'
        call('/api/admin/documents', 401)
        call('/documents/' + document['id'] + '.txt', 404)
        call('/api/documents/' + document['id'], 404)
        for path in ['/', '/api/news', '/api/search']:
            data, _ = call(path, 200, body={'query': marker} if path == '/api/search' else None)
            assert marker.encode() not in data
        raw, _ = call('/api/admin/backups', 202, body={}, admin=True)
        job = json.loads(raw)['job_id']
        call('/api/jobs/' + job, 404)
        call('/api/admin/jobs/' + job, 401)
        deadline = time.monotonic() + 90
        while True:
            raw, _ = call('/api/admin/jobs/' + job, 200, admin=True)
            record = json.loads(raw)
            if record['status'] == 'ready':
                backup = record['result']['backup_id']
                call('/api/admin/backups/' + backup + '/file', 401)
                break
            if record['status'] in ('failed', 'cancelled') or time.monotonic() > deadline:
                raise AssertionError('Тестовая резервная копия не завершилась.')
            time.sleep(1)
        call('/api/admin/logout', 200, body={}, admin=True)
        call('/api/admin/settings', 401, admin=True)
    return {'mode': 'DEMO', 'paid_enabled': False, 'github_session_used': False, 'admin_checked': bool(administrator), 'checks': checks}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base')
    parser.add_argument('--origin')
    parser.add_argument('--password-file', required=True, type=Path)
    parser.add_argument('--admin-file', type=Path)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    result = audit(args.base, args.password_file.read_text().strip(), args.origin,
                   json.loads(args.admin_file.read_text()) if args.admin_file else None)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'mode': result['mode'], 'paid_enabled': result['paid_enabled'], 'github_session_used': False,
                      'admin_checked': result['admin_checked'], 'checks_passed': len(result['checks'])}, ensure_ascii=False))
