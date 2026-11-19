"""Проверяет службы и индексы в запущенном изолированном DEMO Compose."""
import json
import subprocess
import sys


def compose(*arguments):
    command = ['docker', 'compose', *sys.argv[1:], *arguments]
    return subprocess.check_output(command, encoding='utf-8').strip()


def service(name, *arguments):
    return compose('exec', '-T', name, *arguments)


def sql(query):
    return service('postgres', 'psql', '-XAt', '-v', 'ON_ERROR_STOP=1', '-U', 'ppr', '-d', 'ppr', '-c', query)


health = json.loads(service('backend', 'python', '-c',
    "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=5).read().decode())"))
if health != {'status': 'ok', 'mode': 'DEMO', 'queue': 'redis'}:
    raise SystemExit('Backend не подтвердил готовность DEMO с Redis.')
if service('redis', 'redis-cli', 'ping') != 'PONG':
    raise SystemExit('Redis не ответил PONG.')
if service('redis', 'redis-cli', '--raw', 'CONFIG', 'GET', 'appendonly').splitlines() != ['appendonly', 'yes']:
    raise SystemExit('Redis запущен без AOF.')
if 'pong' not in service('worker', 'celery', '-A', 'backend.workers:queue', 'inspect', 'ping', '-d', 'celery@worker', '-t', '10'):
    raise SystemExit('Celery worker не ответил.')
extensions = sql("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
if not extensions:
    raise SystemExit('Отсутствует pgvector.')
indexes = sql("SELECT indexname FROM pg_indexes WHERE indexname IN ('ix_events_russian_fts', 'ix_event_vector') ORDER BY indexname")
if indexes.splitlines() != ['ix_event_vector', 'ix_events_russian_fts']:
    raise SystemExit('Отсутствует индекс поиска.')
if int(sql('SELECT count(*) FROM event_embeddings')) < 1:
    raise SystemExit('Нет сохранённых в pgvector векторов: сначала выполните smoke.py --require-semantic.')
print(f'PostgreSQL {sql("SHOW server_version")}, pgvector {extensions}, русскоязычный FTS и векторы: OK.')
print('Health DEMO, Redis PONG/AOF и Celery через Redis: OK.')
