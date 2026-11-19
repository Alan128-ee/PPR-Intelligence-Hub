import importlib.util
import json
import os
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_model_download_readable_by_application_with_private_umask(tmp_path, monkeypatch):
    import hashlib
    from io import BytesIO
    spec = importlib.util.spec_from_file_location('prepare_model', ROOT / 'scripts' / 'prepare-model.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    data = b'fixture-public-model-file'
    monkeypatch.setattr(module, 'ASSETS', (('model.onnx', 'fixture', hashlib.sha256(data).hexdigest()),))
    monkeypatch.setattr(module, 'urlopen', lambda *args, **kwargs: BytesIO(data))
    folder = tmp_path / 'model'
    original = os.umask(0o077)
    try:
        module.prepare(folder)
        assert (folder / 'model.onnx').read_bytes() == data
        if os.name == 'posix':
            assert folder.stat().st_mode & 0o777 == 0o755
            assert (folder / 'model.onnx').stat().st_mode & 0o777 == 0o644
        def cannot_chmod(*_args, **_kwargs):
            raise PermissionError('fixture: bind mount принадлежит другому UID')
        monkeypatch.setattr(Path, 'chmod', cannot_chmod)
        module.prepare(folder)  # Уже доступную публичную модель не нужно chmod повторно.
    finally:
        os.umask(original)


def test_codespaces_secrets_and_resume(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location('codespaces_prepare', ROOT / '.devcontainer' / 'prepare.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'FOLDER', tmp_path)
    monkeypatch.delenv('PPR_TEAM_PASSWORD', raising=False)
    monkeypatch.setenv('CODESPACES', 'true')
    monkeypatch.setenv('CODESPACE_NAME', 'ppr-test-fixture')
    monkeypatch.setenv('GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN', 'app.github.dev')
    module.prepare()
    password = (tmp_path / 'team-password.txt').read_text()
    access = (tmp_path / 'team-access.json').read_text()
    database = (tmp_path / 'database-password').read_text()
    assert len(password) >= 20 and password not in access
    assert json.loads(access)['username'] == 'team'
    if os.name == 'posix':
        assert tmp_path.stat().st_mode & 0o777 == 0o700
        assert (tmp_path / 'team-access.json').stat().st_mode & 0o777 == 0o444
        assert (tmp_path / 'team-password.txt').stat().st_mode & 0o777 == 0o600
    assert database not in (tmp_path / 'runtime.env').read_text()
    module.prepare()
    assert (tmp_path / 'team-access.json').read_text() == access
    assert (tmp_path / 'database-password').read_text() == database
    monkeypatch.setenv('PPR_TEAM_PASSWORD', 'fixture-secret-from-codespaces')
    module.prepare()
    assert not (tmp_path / 'team-password.txt').exists()
    assert 'fixture-secret-from-codespaces' not in (tmp_path / 'team-access.json').read_text()
    monkeypatch.setenv('PPR_TEAM_PASSWORD', 'short')
    with pytest.raises(ValueError):
        module.prepare()
    monkeypatch.delenv('PPR_TEAM_PASSWORD')
    monkeypatch.setenv('CODESPACE_NAME', 'bad/name')
    with pytest.raises(ValueError):
        module.prepare()


def test_exact_cloud_origin_database_secret_and_secure_cookie(client, tmp_path, monkeypatch):
    from backend import admin_auth, db
    origin = 'https://ppr-test-fixture-3000.app.github.dev'
    monkeypatch.setenv('PPR_PUBLIC_ORIGIN', origin)
    monkeypatch.setenv('PPR_DATABASE_URL', 'postgresql+psycopg://ppr@postgres/ppr')
    password = tmp_path / 'database-password'
    password.write_text('fixture-db-password:@/')
    monkeypatch.setenv('PPR_DATABASE_PASSWORD_FILE', str(password))
    config = runpy.run_path(str(ROOT / 'backend' / 'config.py'))
    assert config['PUBLIC_ORIGIN'] == origin
    assert 'fixture-db-password%3A%40%2F' in config['DATABASE_URL']
    for invalid in ['https://example.org', origin + '.evil.com', origin + '/', origin + ':443',
                    'http://ppr-test-fixture-3000.app.github.dev', 'https://ppr-test-fixture-8000.app.github.dev']:
        monkeypatch.setenv('PPR_PUBLIC_ORIGIN', invalid)
        with pytest.raises(RuntimeError):
            runpy.run_path(str(ROOT / 'backend' / 'config.py'))
    monkeypatch.setattr(admin_auth, 'PUBLIC_ORIGIN', origin)
    with db.Sessions.begin() as database:
        admin_auth.create_admin(database, 'cloud-test', 'fixture-admin-password')
    creds = {'login': 'cloud-test', 'password': 'fixture-admin-password'}
    assert client.post('/api/admin/login', json=creds, headers={'Origin': 'https://other-3000.app.github.dev'}).status_code == 403
    response = client.post('/api/admin/login', json=creds, headers={'Origin': origin})
    assert response.status_code == 200
    assert all(item in response.headers['set-cookie'] for item in ['Secure', 'HttpOnly', 'SameSite=strict', 'Path=/api/admin'])


def test_both_exports_keep_snapshot_https_origin(client, monkeypatch):
    from io import BytesIO
    from zipfile import ZipFile
    from backend import exports
    origin = 'https://ppr-test-report-3000.app.github.dev'
    snapshot = {'date_from': '2026-11-10', 'date_to': '2026-11-16', 'topics': ['fuel'], 'coverage': 'DEMO',
                'detail': 'standard', 'events': client.get('/api/news').json()['items'], 'important': [],
                'template': 'temporary-v1', 'public_origin': origin, 'render_version': 2}
    monkeypatch.setattr(exports, 'PUBLIC_ORIGIN', 'http://127.0.0.1:3000')
    html = exports.render_html(snapshot, 1, 'fixture').decode()
    assert origin + '/api/demo/evidence/' in html
    assert 'http://127.0.0.1' not in html
    with ZipFile(BytesIO(exports.render_pptx(snapshot, 1, 'fixture'))) as archive:
        links = b''.join(archive.read(name) for name in archive.namelist() if name.endswith('.rels'))
        assert origin.encode() + b'/api/demo/evidence/' in links
        assert b'http://127.0.0.1' not in links
