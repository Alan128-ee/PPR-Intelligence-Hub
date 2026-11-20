import importlib.util
import json
import os
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import httpx
import pytest
from cryptography.fernet import InvalidToken

from backend import admin_api, db, storage
from backend.admin_auth import create_admin
from backend.credentials import credential_cipher
from backend.models import Setting


@pytest.fixture
def signed(client, monkeypatch, tmp_path):
    monkeypatch.setattr(storage, 'DATA', tmp_path)
    with db.Sessions.begin() as database:
        create_admin(database, 'security-admin', 'fixture-only-security-password')
    response = client.post('/api/admin/login', json={'login': 'security-admin', 'password': 'fixture-only-security-password'},
                           headers={'Origin': 'http://127.0.0.1:3000'})
    assert response.status_code == 200
    return {'Origin': 'http://127.0.0.1:3000', 'X-CSRF-Token': response.json()['csrf']}


def test_key_encryption_restart_backup_and_no_leaks(client, signed, monkeypatch, caplog):
    from backend.backups import build_backup
    secret = 'fixture-' + 'private-provider-marker-123456789'
    payload = {'endpoint': 'https://api.deepseek.com', 'model': 'deepseek-flash', 'secret': secret}
    response = client.patch('/api/admin/providers/deepseek', json=payload, headers=signed)
    assert response.status_code == 200
    with db.Sessions() as database:
        saved = database.get(Setting, 'provider:deepseek').value
        encrypted = saved['encrypted_secret']
        assert secret not in json.dumps(saved)
        assert credential_cipher().decrypt(encrypted.encode()).decode() == secret
        # Повторное открытие ключа не меняет его и позволяет расшифровать БД.
        assert credential_cipher().decrypt(encrypted.encode()).decode() == secret
        backup = build_backup(database)
    with ZipFile(BytesIO(storage.blob_path(backup, 'backups', 'zip').read_bytes())) as archive:
        raw = archive.read('database.json')
        assert secret.encode() not in raw and encrypted.encode() not in raw
        assert b'credential.key' not in ' '.join(archive.namelist()).encode()
    for path in ['/api/admin/providers', '/api/admin/logs', '/api/admin/settings', '/api/status', '/api/news']:
        raw = client.get(path).text
        assert secret not in raw and encrypted not in raw
    bad = client.patch('/api/admin/providers/deepseek', json={**payload, 'model': '$invalid'}, headers=signed)
    assert bad.status_code == 422 and secret not in bad.text
    assert secret not in caplog.text
    tampered = bytearray(encrypted.encode()); tampered[-5] ^= 1
    with pytest.raises(InvalidToken):
        credential_cipher().decrypt(bytes(tampered))
    if os.name == 'posix':
        assert (storage.DATA/'secret').stat().st_mode & 0o777 == 0o700
        assert (storage.DATA/'secret/credential.key').stat().st_mode & 0o777 == 0o600
    key = storage.DATA/'secret/credential.key'
    original = key.read_bytes(); key.unlink()
    with pytest.raises(ValueError, match='отсутствует'):
        credential_cipher()
    assert not key.exists()
    key.write_bytes(original)


def test_concurrent_cipher_initialization(client, monkeypatch, tmp_path):
    monkeypatch.setattr(storage, 'DATA', tmp_path)
    with ThreadPoolExecutor(max_workers=8) as pool:
        values = list(pool.map(lambda _: credential_cipher(), range(16)))
    encrypted = values[0].encrypt(b'fixture-secret')
    assert all(value.decrypt(encrypted) == b'fixture-secret' for value in values)
    assert list((tmp_path/'secret').iterdir()) == [tmp_path/'secret/credential.key']


def test_operator_import_never_enables_paid_transport(client, signed, monkeypatch):
    from backend.credential_import import import_deepseek
    from backend.ai import CompatibleAdapter, require_paid_access
    def forbidden(*_args, **_kwargs):
        raise AssertionError('Внешний HTTP-транспорт не должен запускаться')
    monkeypatch.setattr(httpx.HTTPTransport, 'handle_request', forbidden)
    import_deepseek('fixture-codespaces-provider-key')
    assert client.get('/api/admin/providers').json()['items'][0]['secret_mask']
    assert client.get('/api/status').json()['paid_enabled'] is False
    assert client.post('/api/admin/ai/test', headers=signed).status_code == 409
    with pytest.raises(PermissionError):
        require_paid_access()
    with pytest.raises(PermissionError):
        CompatibleAdapter('https://api.deepseek.com', 'deepseek-flash', 'api.deepseek.com')._request('/chat/completions', {})


def test_guest_and_csrf_cannot_change_keys(client, signed):
    payload = {'endpoint': 'https://api.deepseek.com', 'model': 'deepseek-flash', 'secret': 'fixture-private'}
    assert client.patch('/api/admin/providers/deepseek', json=payload).status_code == 403
    assert client.delete('/api/admin/providers/deepseek').status_code == 403
    assert client.patch('/api/admin/providers/deepseek', json=payload,
                        headers={**signed, 'Origin': 'https://evil.example.org'}).status_code == 403
    client.cookies.clear()
    for path in ['/providers', '/logs', '/usage', '/settings', '/backups', '/documents']:
        assert client.get('/api/admin'+path).status_code == 401
    assert client.patch('/api/admin/providers/deepseek', json=payload, headers=signed).status_code == 401
    assert client.post('/api/admin/ai/test', headers=signed).status_code == 401


def test_codespaces_secret_import_stdin_only(monkeypatch):
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location('import_secret', root/'.devcontainer/import-secret.py')
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    secret = 'fixture-codespaces-secret-stdin'
    monkeypatch.setenv('CODESPACES', 'true'); monkeypatch.setenv('PPR_DEEPSEEK_API_KEY', secret)
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'fixture-unrelated-secret')
    monkeypatch.setenv('GH_TOKEN', 'fixture-unrelated-token')
    def run(args, **kwargs):
        assert secret not in json.dumps(args) and secret not in json.dumps(kwargs['env'])
        assert 'DEEPSEEK_API_KEY' not in kwargs['env'] and 'GH_TOKEN' not in kwargs['env']
        assert kwargs['input'] == secret
        return type('Result', (), {'returncode': 0})()
    monkeypatch.setattr(module.subprocess, 'run', run)
    module.import_secret()
    monkeypatch.delenv('PPR_DEEPSEEK_API_KEY')
    with pytest.raises(SystemExit):
        module.import_secret()


def test_secret_record_allowlist():
    value = admin_api.provider_record('deepseek', {'endpoint': 'https://api.deepseek.com', 'model': 'fixture',
        'encrypted_secret': 'fixture-ciphertext', 'secret': 'fixture-unexpected-sensitive-field', 'future_token': 'fixture-token'})
    assert set(value) == {'id', 'endpoint', 'model', 'secret_mask'}


def test_corrupt_key_is_never_replaced(client, signed):
    key = storage.DATA/'secret/credential.key'
    credential_cipher()
    key.write_bytes(b'fixture-broken-key')
    with pytest.raises(ValueError, match='повреждён'):
        credential_cipher()
    assert key.read_bytes() == b'fixture-broken-key'


def test_admin_session_expiry_and_login_rate_limit(client, signed):
    from sqlalchemy import update
    from backend.models_admin import AdminSession
    with db.Sessions.begin() as database:
        database.execute(update(AdminSession).values(expires=0))
    assert client.get('/api/admin/me').status_code == 401
    origin = {'Origin': 'http://127.0.0.1:3000'}
    for _ in range(5):
        assert client.post('/api/admin/login', headers=origin,
                           json={'login':'security-admin','password':'fixture-invalid-password'}).status_code == 401
    assert client.post('/api/admin/login', headers=origin,
                       json={'login':'security-admin','password':'fixture-only-security-password'}).status_code == 429
