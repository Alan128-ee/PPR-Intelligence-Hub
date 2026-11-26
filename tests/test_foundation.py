import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend import bootstrap, db
from backend.ai import FakeProvider, require_paid_access
from backend.main import app
from backend.models import Event, EventVersion, Source
from backend.workers import daily_refresh


def test_demo_restart_and_health(client):
    assert client.get('/health/live').json()['mode'] == 'DEMO'
    assert client.get('/health/ready').status_code == 200
    event = client.get('/api/news').json()['items'][0]
    assert client.get(event['evidence'][0]['url']).json()['mode'] == 'DEMO'
    db.engine.dispose()
    bootstrap.initialize()
    with db.Sessions() as database:
        assert len(database.scalars(select(Event)).all()) == 1
        assert len(database.scalars(select(EventVersion)).all()) == 1
    assert client.get(f'/api/news/{event["id"]}').json() == event


def test_catalog_seed_preserves_verified_source_with_updated_url(client):
    from backend.catalog import seed_catalog
    with db.Sessions.begin() as database:
        source=database.scalar(select(Source).where(Source.name=='Банк России'))
        identifier=source.id
        source.section_url='https://www.cbr.ru/rss/eventrss'
        source.name='Банк России — RSS новостей'
        source.kind='rss';source.status='verified';source.enabled=True
    with db.Sessions.begin() as database:
        seed_catalog(database)
    with db.Sessions() as database:
        rows=list(database.scalars(select(Source).where(Source.id==identifier)))
        assert len(rows)==1 and rows[0].section_url=='https://www.cbr.ru/rss/eventrss'


def test_demo_policy_is_local_even_with_key(client, monkeypatch):
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'not-a-real-key')
    assert client.get('/api/status').json()['paid_enabled'] is False
    assert daily_refresh()['status'] == 'skipped'
    assert FakeProvider().analyze({'claim': 'Учебный факт', 'evidence_ids': ['a']})['mode'] == 'DEMO'
    with pytest.raises(PermissionError, match='PAID_DISABLED'):
        require_paid_access()


def test_compose_only_publishes_loopback():
    spec = yaml.safe_load((bootstrap.ROOT / 'compose.yaml').read_text(encoding='utf-8'))
    assert {key for key, value in spec['services'].items() if value.get('ports')} == {'frontend'}
    assert spec['services']['frontend']['ports'][0].startswith('127.0.0.1:')
    assert spec['networks']['demo']['internal'] is True
    assert {key for key, value in spec['services'].items() if 'entry' in value['networks']} == {'frontend'}
    assert spec['networks']['entry']['driver_opts']['com.docker.network.bridge.enable_ip_masquerade'] == 'false'


def test_fixture_pipeline_versions_coverage_and_idempotence(client, monkeypatch):
    from backend import collection_api
    from backend.jobs import run
    monkeypatch.setattr(collection_api, 'dispatch', run)
    payload = {'date_from': '2026-11-10', 'date_to': '2026-11-16', 'idempotency_key': 'fixture'}
    job_id = client.post('/api/news/refresh', json=payload).json()['job_id']
    job = client.get(f'/api/jobs/{job_id}').json()
    assert job['status'] == 'partial' and job['counts']['checked']==9 and job['counts']['saved']==4
    assert job['counts']['sources_checked']==4 and job['counts']['found']>=9
    assert job['counts']['rejected']>0 and job['result']['rejection_reasons']
    assert client.post('/api/news/refresh', json=payload).json()['job_id'] == job_id
    assert client.get('/api/coverage').json()['items'][0]['status'] in ('partial', 'success')
    events = client.get('/api/news').json()['items']
    assert len(events) == 5
    important, = [item for item in events if item['important']]
    assert len(important['evidence']) == 2
    assert all(client.get(item['url']).status_code == 200 for item in important['evidence'])
    result = client.post('/api/news/refresh', json={**payload, 'idempotency_key': 'repeat'}).json()
    assert client.get(f'/api/jobs/{result["job_id"]}').json()['counts']['saved'] == 0


def test_source_redirect_and_cancel(client, monkeypatch):
    import httpx
    from backend import collection_api
    from backend.collectors import FixtureHttp
    from backend.jobs import run
    monkeypatch.setattr(collection_api, 'dispatch', lambda _job: None)
    with FixtureHttp(lambda _request: httpx.Response(307, headers={'Location': 'http://127.0.0.1/'})) as http:
        with pytest.raises(ValueError):
            http.get('https://fixture.ppr.invalid/fuel', {'text/html'})
    assert client.post('/api/sources', json={'name': 'Тест', 'topic': 'fuel', 'section_url': 'http://127.0.0.1/'}).status_code == 422
    source = client.post('/api/sources', json={'name': 'Тест', 'topic': 'fuel', 'section_url': 'https://example.org/?utm_source=x'}).json()
    assert source['section_url'] == 'https://example.org/' and source['status'] == 'pending'
    job_id = client.post('/api/news/refresh', json={}).json()['job_id']
    assert client.post(f'/api/jobs/{job_id}/cancel').json()['status'] == 'cancelled'
    run(job_id)
    assert client.get(f'/api/jobs/{job_id}').json()['status'] == 'cancelled'


def test_provider_mock_boundaries(monkeypatch):
    import httpx
    from backend.ai import CompatibleAdapter, ProviderError
    host = 'api.deepseek.com'
    endpoint = f'https://{host}'
    evidence = [{'id': 'valid', 'date': '2026-11-12', 'claim': 'Учебный факт', 'public': True}]
    with pytest.raises(PermissionError, match='PAID_DISABLED'):
        CompatibleAdapter(endpoint, 'deepseek-flash', host).analyze(evidence, 'Дай JSON')
    for code, error in [(429, 'RATE_LIMITED'), (402, 'PROVIDER_BALANCE'), (307, 'PROVIDER_ERROR')]:
        adapter = CompatibleAdapter(endpoint, 'deepseek-flash', host, httpx.MockTransport(lambda request: httpx.Response(code)), True)
        with pytest.raises(ProviderError, match=error):
            adapter.search('тест')
    adapter = CompatibleAdapter(endpoint, 'deepseek-flash', host, httpx.MockTransport(lambda request: httpx.Response(200, json={
        'choices': [{'message': {'content': '{"summary":"DEMO","evidence_ids":["unverified"],"scores":[8,8,8,8,8]}'}}]})), True)
    with pytest.raises(ProviderError, match='INVALID_ANALYSIS'):
        adapter.analyze(evidence, 'JSON')
    with pytest.raises(ProviderError, match='PRIVATE_DATA'):
        adapter.analyze(evidence, 'JSON', private=True)
    with pytest.raises(ProviderError, match='MISSING_CITATIONS'):
        adapter.web_tools('тест')


def test_knowledge_file_validation():
    from backend.knowledge import extract
    assert extract('Учебное описание'.encode(), 'txt')[1][0]['page'] == 1
    with pytest.raises(ValueError):
        extract(b'not a document', 'pdf')


def test_local_search_has_filters_privacy_and_fallback(client, monkeypatch, tmp_path):
    from backend import search
    from backend.jobs import run
    from backend.models_search import SearchStat
    monkeypatch.setenv('PPR_MODEL_DIR', str(tmp_path / 'missing'))
    payload = {'query': 'топлива', 'date_from': '2026-11-10', 'date_to': '2026-11-16', 'topics': ['fuel'], 'allow_web': True}
    monkeypatch.setattr(search, 'dispatch', run)
    result = client.post('/api/search', json=payload).json()
    assert result['items'][0]['id'] == 'demo-fuel-prices' and not result['semantic']
    assert result['coverage'] == 'not_checked' and 'Поиск в сети отключен' in result['warning']
    refresh = client.get(f'/api/jobs/{result["job_id"]}').json()
    assert refresh['status'] == 'partial' and refresh['paid'] is False
    again = client.post('/api/search', json=payload).json()
    assert again['job_id'] == result['job_id'] and again['coverage'] == 'partial'
    assert not client.post('/api/search', json={**payload, 'topics': ['law'], 'allow_web': False}).json()['items']
    assert client.post('/api/search', json={**payload, 'date_to': '2099-12-31'}).status_code == 422
    assert len(client.get('/api/news/demo-fuel-prices/versions').json()['items']) == 1
    with db.Sessions() as database:
        assert len(database.scalars(select(SearchStat)).all()) == 3
        assert 'query' not in SearchStat.__table__.columns


def test_daily_demo_refresh_reuses_job_and_uses_fixture(client, monkeypatch):
    from datetime import date
    from backend import jobs, workers
    from backend.models import Setting
    with db.Sessions.begin() as database:
        database.merge(Setting(key='app_settings', value={'schedule_enabled': True}))
    monkeypatch.setattr(workers, 'today', lambda: date(2026, 11, 16))
    monkeypatch.setattr(jobs, 'dispatch', jobs.run)
    assert workers.daily_refresh()['status'] == 'skipped'
    assert workers.daily_refresh()['status'] == 'skipped'


def test_backup_recovery_schedules_latest_slot_once(client, monkeypatch, tmp_path):
    from datetime import datetime
    from backend import jobs, storage, workers
    from backend.config import MOSCOW
    from backend.models import Setting
    monkeypatch.setattr(storage, 'DATA', tmp_path)
    monkeypatch.setattr(jobs, 'dispatch', jobs.run)
    slot = datetime(2026, 11, 18, 1, 20, tzinfo=MOSCOW)
    job_id = workers.schedule_backup(slot)
    assert workers.schedule_backup(slot) == job_id
    with db.Sessions() as database:
        from backend.models_jobs import Job
        assert database.get(Job, job_id).status == 'ready'
        assert database.get(Setting, 'last_backup').value['day'] == '2026-11-17'


def test_digest_same_snapshot_original_template_and_both_files(client, monkeypatch, tmp_path):
    from io import BytesIO
    from zipfile import ZipFile

    from pptx import Presentation

    from backend import digest_api, storage
    from backend.jobs import run
    monkeypatch.setattr(digest_api, 'dispatch', run)
    monkeypatch.setattr(storage, 'DATA', tmp_path)
    payload = {'date_from': '2026-11-10', 'date_to': '2026-11-16', 'formats': ['html']}
    job = client.post('/api/digests', json=payload).json()['job_id']
    outcome = client.get(f'/api/jobs/{job}').json()
    assert outcome['status'] == 'ready', outcome
    identifier = outcome['result']['digest_id']
    before = client.get(f'/api/digests/{identifier}').json()
    assert before['formats'] == ['html']
    assert client.get(f'/api/digests/{identifier}/files/pptx').status_code == 404
    html = client.get(f'/api/digests/{identifier}/files/html')
    assert before['snapshot_hash'] in html.text and 'id="demo-fuel-prices"' in html.text
    assert '<script' not in html.text and 'default-src' in html.text
    again = client.post('/api/digests', json={**payload, 'formats': ['pptx']}).json()['job_id']
    outcome = client.get(f'/api/jobs/{again}').json()
    assert outcome['status'] == 'ready' and outcome['result']['digest_id'] == identifier, outcome
    file = client.get(f'/api/digests/{identifier}/files/pptx').content
    deck = Presentation(BytesIO(file))
    assert deck.core_properties.identifier == before['snapshot_hash']
    assert any('ID: demo-fuel-prices' in shape.text for slide in deck.slides for shape in slide.shapes if shape.has_text_frame)
    with ZipFile(BytesIO(file)) as archive:
        assert archive.testzip() is None
        assert any(b'/api/demo/evidence/seed-fuel' in archive.read(name) for name in archive.namelist() if name.endswith('.rels'))
    assert client.get(f'/api/digests/{identifier}/files/html').content == html.content
    db.engine.dispose()
    assert client.get(f'/api/digests/{identifier}').json()['snapshot_hash'] == before['snapshot_hash']


def test_empty_digest_and_autoescaping():
    from backend.exports import render_html, render_pptx
    snapshot = {'date_from': '2026-01-01', 'date_to': '2026-01-02', 'topics': ['fuel'], 'coverage': '<img src=https://example.org/>',
                'detail': 'brief', 'events': [], 'important': [], 'template': 'temporary-v1'}
    assert b'&lt;img' in render_html(snapshot, 1, 'check')
    assert render_pptx(snapshot, 1, 'check').startswith(b'PK')


def test_admin_csrf_mock_provider_and_checked_restore(client, monkeypatch, tmp_path):
    import json
    from io import BytesIO
    from zipfile import ZipFile

    from backend import admin_api, storage
    from backend.admin_auth import create_admin
    from backend.jobs import run
    from backend.models import Setting
    monkeypatch.setattr(storage, 'DATA', tmp_path)
    monkeypatch.setattr(admin_api, 'dispatch', run)
    assert client.get('/api/admin/settings').status_code == 401
    assert not client.get('/api/admin/setup-status').json()['configured']
    with db.Sessions.begin() as database:
        create_admin(database, 'tester', 'only-a-test-password')
    creds = {'login': 'tester', 'password': 'only-a-test-password'}
    origin = {'Origin': 'http://127.0.0.1:3000'}
    assert client.post('/api/admin/login', json=creds, headers={'Origin': 'https://example.org'}).status_code == 403
    assert client.post('/api/admin/login', json=creds, headers={'Origin': 'http://127.0.0.1:8080'}).status_code == 403
    login = client.post('/api/admin/login', json=creds, headers=origin)
    assert login.status_code == 200, login.text
    assert 'HttpOnly' in login.headers['set-cookie']
    auth = {**origin, 'X-CSRF-Token': login.json()['csrf']}
    assert client.patch('/api/admin/settings', json={'budget_rub': 350}, headers=origin).status_code == 403
    assert client.patch('/api/admin/settings', json={'mode': 'LIVE'}, headers=auth).status_code == 409
    assert client.post('/api/admin/ai/test', json={}, headers=auth).status_code == 409
    secret = 'not-a-real-provider-token'
    provider = client.patch('/api/admin/providers/deepseek', headers=auth, json={'endpoint': 'https://api.deepseek.com',
        'model': 'deepseek-flash', 'secret': secret})
    assert provider.status_code == 200 and provider.json()['secret_mask'] and secret not in provider.text
    with db.Sessions() as database:
        assert secret not in json.dumps(database.get(Setting, 'provider:deepseek').value)
    document = client.post('/api/admin/documents', headers=auth, files={'file': ('test.txt', 'Закрытый текст'.encode())})
    assert document.json()['classification'] == 'private'
    assert client.post('/api/admin/templates', headers=auth, files={'file': ('bad.pptx', b'Wrong')}).status_code == 422
    from backend.models_live import LiveBudget
    with db.Sessions.begin() as database:
        database.get(LiveBudget,1).charged_micro=123
    backup = client.post('/api/admin/backups', headers=auth).json()['job_id']
    assert client.get(f'/api/jobs/{backup}').status_code == 404
    assert client.post(f'/api/jobs/{backup}/cancel').status_code == 404
    assert client.post(f'/api/admin/jobs/{backup}/cancel', headers=origin).status_code == 403
    result = client.get(f'/api/admin/jobs/{backup}').json()
    assert result['status'] == 'ready', result
    checksum = result['result']['backup_id']
    with ZipFile(BytesIO(client.get(f'/api/admin/backups/{checksum}/file').content)) as archive:
        assert 'credential.key' not in ' '.join(archive.namelist())
        assert secret.encode() not in archive.read('database.json')
        assert b'password_hash' not in archive.read('database.json')
    assert client.patch('/api/admin/settings', json={'budget_rub': 350}, headers=auth).status_code == 200
    assert client.post(f'/api/admin/backups/{checksum}/restore', json={'confirmation': 'нет'}, headers=auth).status_code == 422
    restored = client.post(f'/api/admin/backups/{checksum}/restore', json={'confirmation': 'ВОССТАНОВИТЬ'}, headers=auth).json()['job_id']
    assert client.get(f'/api/admin/jobs/{restored}').json()['status'] == 'ready'
    assert client.get('/api/admin/settings').json()['budget_rub'] == 500
    with db.Sessions() as database:
        assert database.get(LiveBudget,1).charged_micro==123
    with db.Sessions() as database:
        assert admin_api.cipher().decrypt(database.get(Setting, 'provider:deepseek').value['encrypted_secret'].encode()).decode() == secret
    assert client.post('/api/admin/logout', json={}, headers=auth).status_code == 200
    assert client.get('/api/admin/settings').status_code == 401


def test_office_zip_unsafe_paths():
    from io import BytesIO
    from zipfile import ZipFile
    from backend.knowledge import validate_office
    data = BytesIO()
    with ZipFile(data, 'w') as archive:
        for name in ('[Content_Types].xml', 'word/document.xml', '../outside'):
            archive.writestr(name, 'unsafe')
    with pytest.raises(ValueError):
        validate_office(data.getvalue(), 'word/document.xml')


def test_job_lease_and_cooperative_cancel(client, monkeypatch):
    from sqlalchemy import update
    from backend import jobs
    from backend.models_jobs import Job
    from datetime import date
    monkeypatch.setattr(jobs, 'time', lambda: 1000)
    start, end = date(2026, 11, 10), date(2026, 11, 16)
    original = jobs.enqueue('refresh', 'lease-1', {'date_from': str(start), 'date_to': str(end)})
    queued = jobs.enqueue('refresh', 'lease-2', {'date_from': str(start), 'date_to': str(end)})
    assert jobs.claim(original.id, 'worker-one') and not jobs.claim(queued.id, 'worker-two')
    monkeypatch.setattr(jobs, 'time', lambda: 1100)
    assert jobs.claim(original.id, 'worker-two')
    with pytest.raises(jobs.JobStopped), db.Sessions.begin() as database:
        jobs.tick(database, original.id, 'worker-one', 'collecting')
    with db.Sessions.begin() as database:
        database.execute(update(Job).where(Job.id == original.id).values(cancellation_requested=True))
    with pytest.raises(jobs.JobStopped), db.Sessions.begin() as database:
        jobs.tick(database, original.id, 'worker-two', 'analyzing')


def test_demo_budget_signal_and_catalog_preview(client):
    from backend.admin_api import budget_status
    from backend.collection_api import CatalogImport, import_catalog
    assert [budget_status(cost, 500) for cost in (399, 400, 500)] == [None, 'near_limit', 'exceeded']
    data = 'name,section_url,topic\nDEMO,https://example.org/news,fuel\nDEMO,https://example.org/news,fuel'
    with db.Sessions() as session:
        preview = import_catalog(CatalogImport(format='csv', content=data), session)
        assert len(preview['items']) == 1 and preview['items'][0]['status'] == 'pending'
        assert not any(item['name'] == 'DEMO' for item in client.get('/api/sources').json()['items'])
        import_catalog(CatalogImport(format='csv', content=data, preview=False), session)
    assert len([item for item in client.get('/api/sources').json()['items'] if item['name'] == 'DEMO']) == 1
