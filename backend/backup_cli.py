import argparse
import sys
from pathlib import Path
from time import sleep, monotonic
from uuid import uuid4

from backend import db, storage
from backend.jobs import TERMINAL, enqueue, run
from backend.models_jobs import Job


def main():
    parser = argparse.ArgumentParser(description='Резервное копирование локального DEMO.')
    parser.add_argument('--restore-file', type=Path)
    args = parser.parse_args()
    payload = {}
    if args.restore_file:
        if not args.restore_file.is_file() or args.restore_file.stat().st_size > 500_000_000:
            parser.error('Архив отсутствует или превышает 500 МБ.')
        payload['restore'] = storage.store_blob(args.restore_file.read_bytes(), 'backups', 'zip')
    job = enqueue('backup', str(uuid4()), payload)
    deadline = monotonic() + 120
    while monotonic() < deadline:
        run(job.id)
        with db.Sessions() as session:
            current = session.get(Job, job.id)
            if current.status == 'ready':
                print(current.result['safety_backup' if args.restore_file else 'backup_id'])
                return 0
            if current.status in TERMINAL:
                print('Не удалось обработать резервную копию.', file=sys.stderr)
                return 1
        sleep(1)
    print(f'Время ожидания истекло. Проверьте задачу {job.id} в приложении.', file=sys.stderr)
    return 1


if __name__ == '__main__':
    sys.exit(main())
