"""Подготовка той же локальной модели на Linux/Windows, без внешних AI API."""
import argparse
import hashlib
import time
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

REVISION = 'ae61bf0193ce3851dc8a45147e459b04ed783d8a'
ASSETS = (
    ('model.onnx', 'onnx/model_quantized.onnx', 'f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193'),
    ('tokenizer.json', 'tokenizer.json', '0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39'),
)


def checksum(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def prepare(directory):
    directory.mkdir(parents=True, exist_ok=True)
    # Модель публичная; её читает UID 10001 из контейнера, а готовит UID 1000.
    # Не меняем уже достаточные права bind mount Windows, которым владеет root.
    if directory.stat().st_mode & 0o055 != 0o055:
        directory.chmod(0o755)
    for name, remote, expected in ASSETS:
        target = directory / name
        if target.exists():
            if checksum(target) != expected:
                raise ValueError(f'Контрольная сумма {name} не совпала. Существующий файл сохранён.')
            if target.stat().st_mode & 0o044 != 0o044:
                target.chmod(0o644)
            continue
        for attempt in range(3):
            partial = None
            try:
                with NamedTemporaryFile(dir=directory, prefix='.download-', delete=False) as stream:
                    partial = Path(stream.name)
                    with urlopen(f'https://huggingface.co/Xenova/multilingual-e5-small/resolve/{REVISION}/{remote}', timeout=90) as response:
                        size = 0
                        while chunk := response.read(1024 * 1024):
                            size += len(chunk)
                            if size > 512 * 1024 * 1024:
                                raise ValueError('Размер файла модели превышает ограничение.')
                            stream.write(chunk)
                if checksum(partial) != expected:
                    raise ValueError(f'Неверная контрольная сумма загруженного {name}.')
                partial.chmod(0o644)
                partial.replace(target)
                break
            except OSError:
                if attempt == 2:
                    raise
                time.sleep(2 ** attempt)
            finally:
                if partial is not None:
                    partial.unlink(missing_ok=True)
    print('SHA-256 модели и токенизатора проверены; внешний AI API не использовался.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, default=Path(__file__).resolve().parents[1] / '.local' / 'model')
    prepare(parser.parse_args().directory)
