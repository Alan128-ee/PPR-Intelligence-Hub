"""Проверка ключа-canary внутри backend контейнера. Только DEMO, без вызовов ИИ."""
import base64
import copy
import json
import secrets
import sys
from io import BytesIO
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from zipfile import ZipFile


def audit(config):
    from backend import db, storage
    from backend.admin_api import cipher
    from backend.backups import build_backup
    from backend.models import Setting
    from backend.ai import require_paid_access
    marker = 'fixture-security-' + secrets.token_hex(24)
    opener = build_opener(ProxyHandler({}))
    checks = []
    session = {}
    def call(path, expected=200, method='GET', payload=None, admin=False):
        headers = {'Origin': config['origin']}
        if config.get('team_password'):
            headers['Host'] = config['origin'].split('://', 1)[1]
            headers['Authorization'] = 'Basic ' + base64.b64encode(('team:'+config['team_password']).encode()).decode()
        if admin:
            headers.update(session)
        body = None
        if payload is not None:
            headers['Content-Type'] = 'application/json'
            body = json.dumps(payload).encode()
        try:
            response = opener.open(Request(config['base']+path, headers=headers, data=body, method=method), timeout=30)
        except HTTPError as error:
            response = error
        with response:
            raw, response_headers, status = response.read(), response.headers, response.code
        assert status == expected, f'{method} {path}: {status}, ожидался {expected}'
        assert marker.encode() not in raw, 'Ключ обнаружен в ответе'
        checks.append(method+' '+path)
        return json.loads(raw), response_headers
    with db.Sessions() as database:
        before = database.get(Setting, 'provider:deepseek')
        original = copy.deepcopy(before.value) if before else None
        assert not (original or {}).get('encrypted_secret'), 'Существующий ключ не будет изменён'
    state, _ = call('/api/status')
    assert state['mode'] == 'DEMO' and state['paid_enabled'] is False
    for path in ['/providers', '/logs', '/settings', '/usage', '/backups']:
        call('/api/admin'+path, 401)
    call('/api/admin/providers/deepseek', 401, 'PATCH', {'endpoint': 'https://api.deepseek.com', 'model': 'deepseek-flash', 'secret': marker})
    result, headers = call('/api/admin/login', method='POST', payload=config['administrator'])
    cookies = headers.get_all('Set-Cookie', [])
    cookie = next(item for item in cookies if item.startswith('ppr_admin='))
    assert 'httponly' in cookie.lower() and 'samesite=strict' in cookie.lower()
    if config['origin'].startswith('https:'):
        assert 'secure' in cookie.lower()
    session.update({'Cookie': cookie.split(';', 1)[0], 'X-CSRF-Token': result['csrf']})
    encrypted = None
    try:
        provider, _ = call('/api/admin/providers/deepseek', method='PATCH', admin=True,
                            payload={'endpoint': 'https://api.deepseek.com', 'model': 'deepseek-flash', 'secret': marker})
        assert provider['secret_mask'] and 'encrypted_secret' not in provider
        with db.Sessions() as database:
            saved = database.get(Setting, 'provider:deepseek').value
            encrypted = saved['encrypted_secret']
            assert marker not in json.dumps(saved)
            assert cipher().decrypt(encrypted.encode()).decode() == marker
            backup = build_backup(database)
        with ZipFile(BytesIO(storage.blob_path(backup, 'backups', 'zip').read_bytes())) as archive:
            data = archive.read('database.json')
            assert marker.encode() not in data and encrypted.encode() not in data
            assert 'secret/credential.key' not in archive.namelist()
        checks.extend(['ciphertext_only_database', 'decrypt_after_reopen', 'no_api_key_in_backup'])
        for path in ['/api/admin/providers', '/api/admin/logs', '/api/admin/settings', '/api/admin/usage']:
            data, _ = call(path, admin=True)
            assert encrypted not in json.dumps(data)
        call('/api/admin/providers/deepseek', 422, 'PATCH', admin=True,
             payload={'endpoint': 'https://api.deepseek.com', 'model': '$invalid', 'secret': marker})
        for path in ['/api/news', '/api/status']:
            call(path)
        try:
            require_paid_access()
        except PermissionError:
            checks.append('paid_transport_unconditionally_disabled')
        else:
            raise AssertionError('Платный транспорт не заблокирован')
        state, _ = call('/api/status')
        assert state['mode'] == 'DEMO' and state['paid_enabled'] is False
    finally:
        if encrypted:
            with db.Sessions.begin() as database:
                current = database.get(Setting, 'provider:deepseek')
                assert current.value['encrypted_secret'] == encrypted, 'Настройки изменены другим оператором; восстановление остановлено'
                if original is None:
                    database.delete(current)
                else:
                    current.value = original
        call('/api/admin/logout', method='POST', payload={}, admin=True)
    return {'mode': 'DEMO', 'paid_requests': 0, 'test_key_removed': True, 'checks': checks}


if __name__ == '__main__':
    try:
        report = audit(json.load(sys.stdin))
    except Exception as error:
        # В отчёт не включаются тела ответов и значения конфигурации.
        raise SystemExit('Проверка ключей не завершена: '+type(error).__name__) from None
    print(json.dumps(report, ensure_ascii=False))
