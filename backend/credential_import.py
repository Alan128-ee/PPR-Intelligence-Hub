"""Локальный операторский импорт: без HTTP-запросов и автоматической активации."""
import sys

from backend import db
from backend.admin_api import DEEPSEEK, cipher, setting, write
from backend.models import Setting


def import_deepseek(value):
    if not value or len(value) > 1024 or any(ord(c) < 33 or ord(c) > 126 for c in value):
        raise ValueError('Недопустимый формат ключа.')
    with db.Sessions() as database:
        if not database.get(Setting, 'administrator'):
            raise ValueError('Сначала настройте администратора.')
        current = setting(database, 'provider:deepseek', DEEPSEEK)
        if current.get('endpoint') != DEEPSEEK['endpoint']:
            raise ValueError('Не разрешён адрес DeepSeek.')
        write(database, 'provider:deepseek', {**current, 'encrypted_secret': cipher().encrypt(value.encode()).decode()}, 'provider_secret_import')


if __name__ == '__main__':
    try:
        import_deepseek(sys.stdin.read(1025))
    except Exception:
        raise SystemExit('Импорт ключа не выполнен; значения скрыты.') from None
    print('Секрет зашифрован. DEMO, платные вызовы отключены.')
