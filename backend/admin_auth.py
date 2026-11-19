import hashlib
import hmac
import re
from getpass import getpass
from secrets import token_hex
from time import time
from uuid import uuid4

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, text

from backend import db
from backend.config import PUBLIC_ORIGIN
from backend.models import Setting
from backend.models_admin import AdminSession, Audit
from backend.shared import fail

router = APIRouter(prefix='/api/admin')
COOKIE = 'ppr_admin'
TIMEOUT = 8 * 3600
hasher = PasswordHasher()


def audit(database, action):
    database.add(Audit(id=str(uuid4()), action=action, created=time()))


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def check_origin(request):
    if request.headers.get('origin') != PUBLIC_ORIGIN:
        fail(403, 'CSRF', 'Откройте панель с настроенного адреса приложения.')


def administrator(request: Request, database=Depends(db.session)):
    token = request.cookies.get(COOKIE, '')
    value = database.get(AdminSession, digest(token)) if len(token) == 64 else None
    if not value or value.expires <= time():
        fail(401, 'ADMIN_REQUIRED', 'Войдите как администратор.')
    if request.method not in ('GET', 'HEAD'):
        check_origin(request)
        if not hmac.compare_digest(value.csrf, request.headers.get('x-csrf-token', '')):
            fail(403, 'CSRF', 'Обновите страницу и повторите действие.')
    return value


class Credentials(BaseModel):
    login: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


def create_admin(database, login, password):
    if database.get(Setting, 'administrator'):
        raise ValueError('Администратор уже настроен.')
    if not re.fullmatch(r'[A-Za-z0-9._-]{3,64}', login) or not 12 <= len(password) <= 128:
        raise ValueError('Логин: 3–64 латинских символа, цифры, точка, дефис или подчеркивание. Пароль: 12–128 символов.')
    database.add(Setting(key='administrator', value={'login': login, 'password_hash': hasher.hash(password)}))
    audit(database, 'admin_setup')


@router.get('/setup-status')
def setup_status(database=Depends(db.session)):
    return {'configured': database.get(Setting, 'administrator') is not None}


@router.post('/login')
def login(value: Credentials, request: Request, response: Response, database=Depends(db.session)):
    check_origin(request)
    current = database.get(Setting, 'administrator')
    if not current:
        fail(409, 'SETUP_REQUIRED', 'Сначала задайте пароль локальной командой установки.')
    if database.bind.dialect.name == 'postgresql':
        database.execute(text('SELECT pg_advisory_xact_lock(87602465)'))
    else:
        database.execute(text('BEGIN IMMEDIATE'))
    attempts = database.scalar(select(func.count()).select_from(Audit).where(Audit.created >= time() - 60, Audit.action == 'login_failed'))
    if attempts >= 5:
        fail(429, 'RATE_LIMITED', 'Слишком много попыток. Повторите через минуту.')
    try:
        valid = hasher.verify(current.value['password_hash'], value.password) and current.value['login'] == value.login
    except VerificationError:
        valid = False
    if not valid:
        audit(database, 'login_failed')
        database.commit()
        fail(401, 'INVALID_CREDENTIALS', 'Неверный логин или пароль.')
    now = time()
    database.execute(delete(AdminSession).where(AdminSession.expires < now))
    token, csrf = token_hex(32), token_hex(32)
    database.add(AdminSession(token_hash=digest(token), csrf=csrf, expires=now + TIMEOUT))
    audit(database, 'login_ok')
    database.commit()
    response.set_cookie(COOKIE, token, httponly=True, samesite='strict', secure=PUBLIC_ORIGIN.startswith('https://'), max_age=TIMEOUT, path='/api/admin')
    return {'csrf': csrf, 'expires': now + TIMEOUT}


@router.get('/me')
def me(value=Depends(administrator)):
    return {'csrf': value.csrf, 'expires': value.expires}


@router.post('/logout')
def logout(response: Response, value=Depends(administrator), database=Depends(db.session)):
    database.delete(value)
    audit(database, 'logout')
    database.commit()
    response.delete_cookie(COOKIE, path='/api/admin', httponly=True, samesite='strict', secure=PUBLIC_ORIGIN.startswith('https://'))
    return {'status': 'ok'}


if __name__ == '__main__':
    try:
        username = input('Логин администратора: ').strip()
        password = getpass('Новый пароль: ')
        if password != getpass('Повторите пароль: '):
            raise ValueError('Пароли не совпадают.')
        with db.Sessions.begin() as database:
            create_admin(database, username, password)
        print('Администратор настроен.')
    except (ValueError, EOFError) as exc:
        raise SystemExit(str(exc)) from exc
