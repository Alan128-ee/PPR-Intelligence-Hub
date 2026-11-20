"""Серверный ключ шифрования. Значения никогда не включаются в сообщения ошибок."""
import os
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet

from backend import storage


def credential_cipher():
    folder = storage.DATA / 'secret'
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.is_symlink():
        raise ValueError('Недопустимый каталог ключа шифрования.')
    if os.name == 'posix':
        folder.chmod(0o700)
    key = folder / 'credential.key'
    # Публикуется только полностью записанный ключ; конкурирующие процессы
    # используют победителя. При сбое уже существующий ключ не заменяется.
    if not key.exists():
        from sqlalchemy import select
        from backend import db
        from backend.models import Setting
        with db.Sessions() as database:
            if any(row.value.get('encrypted_secret') for row in database.scalars(
                    select(Setting).where(Setting.key.like('provider:%')))):
                raise ValueError('Ключ шифрования отсутствует; восстановите его защищённую копию.')
        fd, name = tempfile.mkstemp(prefix='.credential-', dir=folder)
        temporary = Path(name)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(Fernet.generate_key())
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temporary, key)
            except FileExistsError:
                pass
        finally:
            temporary.unlink(missing_ok=True)
    if key.is_symlink() or not key.is_file():
        raise ValueError('Недопустимый файл ключа шифрования.')
    if os.name == 'posix':
        key.chmod(0o600)
    try:
        return Fernet(key.read_bytes())
    except (ValueError, TypeError):
        raise ValueError('Ключ шифрования повреждён; восстановите защищённую копию ключа.') from None
