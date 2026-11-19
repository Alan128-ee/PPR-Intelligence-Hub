"""Локальные секреты Codespaces. Не читает ключи провайдеров и рабочие .env."""
import argparse
import hashlib
import json
import os
import re
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / '.local' / 'codespaces'
HOST = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*-3000\.app\.github\.dev')


def write_private(path, value, mode=0o600):
    temporary = path.with_name(path.name + '.tmp')
    with temporary.open('w', encoding='utf-8', newline='\n') as stream:
        stream.write(value)
    temporary.chmod(mode)
    if os.name == 'nt' and path.exists():
        path.chmod(0o600)
    temporary.replace(path)


def prepare(test_origin=None, port=3000):
    if test_origin is not None:
        if not re.fullmatch(r'https://ppr-test-[a-z0-9-]+-3000\.app\.github\.dev', test_origin):
            raise ValueError('Неверный адрес локальной репетиции Codespaces.')
        origin = test_origin
    else:
        name = os.environ.get('CODESPACE_NAME', '')
        domain = os.environ.get('GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN', 'app.github.dev')
        if os.environ.get('CODESPACES') != 'true' or domain != 'app.github.dev' or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', name):
            raise ValueError('Запускайте профиль внутри GitHub Codespaces. Для локальных проверок используйте явный --test-origin.')
        origin = f'https://{name}-3000.{domain}'
    if not HOST.fullmatch(origin.removeprefix('https://')) or not 1024 <= port <= 65535:
        raise ValueError('Некорректный адрес или порт Codespaces.')
    FOLDER.mkdir(parents=True, exist_ok=True, mode=0o700)
    FOLDER.chmod(0o700)
    database = FOLDER / 'database-password'
    if not database.exists():
        # Каталог 0700 защищает файл на хосте; 0444 нужен разным UID внутри secret mounts.
        write_private(database, secrets.token_urlsafe(36), 0o444)
    access = FOLDER / 'team-access.json'
    password = os.environ.get('PPR_TEAM_PASSWORD')
    if password is not None and (not 20 <= len(password) <= 128 or any(ord(char) < 33 or ord(char) > 126 for char in password) or ':' in password):
        raise ValueError('Пароль команды: 20–128 печатных ASCII-символов без пробелов и двоеточия.')
    if not access.exists() or password is not None:
        if password is None:
            password = secrets.token_urlsafe(24)
            write_private(FOLDER / 'team-password.txt', password)
        else:
            (FOLDER / 'team-password.txt').unlink(missing_ok=True)
        salt = secrets.token_hex(16)
        hashed = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()
        write_private(access, json.dumps({'username': 'team', 'salt': salt, 'hash': hashed}) + '\n', 0o444)
    write_private(FOLDER / 'runtime.env', f'PPR_CODESPACES_ORIGIN={origin}\nPPR_CODESPACES_PORT={port}\n')
    print('Локальные секреты подготовлены, DEMO. Логин команды: team.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--test-origin')
    parser.add_argument('--port', type=int, default=3000)
    parser.add_argument('--show-password', action='store_true')
    args = parser.parse_args()
    if args.show_password:
        path = FOLDER / 'team-password.txt'
        if path.is_file():
            print(path.read_text())
        else:
            print('Пароль задан секретом PPR_TEAM_PASSWORD в настройках GitHub Codespaces.')
    else:
        prepare(args.test_origin, args.port)
