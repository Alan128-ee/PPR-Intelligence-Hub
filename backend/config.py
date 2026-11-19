import os
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get('PPR_DATA', ROOT / 'storage')).resolve()
DATABASE_URL = os.environ.get('PPR_DATABASE_URL', f'sqlite:///{(DATA / "demo.sqlite3").as_posix()}')
if password_file := os.getenv('PPR_DATABASE_PASSWORD_FILE'):
    DATABASE_URL = make_url(DATABASE_URL).set(password=Path(password_file).read_text().strip()).render_as_string(hide_password=False)
REDIS_URL = os.environ.get('PPR_REDIS_URL')
MOSCOW = ZoneInfo('Europe/Moscow')
MODE = 'DEMO'
PUBLIC_ORIGIN = os.getenv('PPR_PUBLIC_ORIGIN', 'http://127.0.0.1:3000')
if not re.fullmatch(r'http://127\.0\.0\.1:[1-9][0-9]{0,4}|https://[a-z0-9]+(?:-[a-z0-9]+)*-3000\.app\.github\.dev', PUBLIC_ORIGIN):
    raise RuntimeError('Нужен точный локальный адрес или HTTPS-адрес Codespaces на порту 3000.')
TOPICS = {'company': 'ППР', 'fuel': 'Топливный рынок', 'competitors': 'Конкуренты', 'law': 'Законодательство'}


def today():
    return datetime.now(MOSCOW).date()
