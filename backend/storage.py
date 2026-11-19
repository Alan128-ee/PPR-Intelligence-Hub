import hashlib
import os
import tempfile
from pathlib import Path

from backend.config import DATA


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(prefix='.write-', dir=path.parent)
    try:
        with os.fdopen(handle, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def store_blob(data, section, suffix):
    checksum = hashlib.sha256(data).hexdigest()
    path = blob_path(checksum, section, suffix)
    if not path.is_file():
        atomic_write(path, data)
    return checksum


def blob_path(checksum, section, suffix):
    if len(checksum) != 64 or any(char not in '0123456789abcdef' for char in checksum):
        raise ValueError('Некорректный идентификатор файла.')
    path = (DATA / section / f'{checksum}.{suffix}').resolve()
    if not path.is_relative_to(DATA):
        raise ValueError('Файл находится за пределами хранилища.')
    return path
