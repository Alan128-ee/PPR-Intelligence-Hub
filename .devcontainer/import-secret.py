"""Явно импортирует Codespaces Secret через stdin backend, без платного вызова."""
import argparse
import os
import subprocess
from pathlib import Path


def import_secret(source='PPR_DEEPSEEK_API_KEY'):
    if os.environ.get('CODESPACES') != 'true':
        raise SystemExit('Команда предназначена только для GitHub Codespaces.')
    value = os.environ.get(source, '')
    if not value or len(value) > 1024 or any(ord(c) < 33 or ord(c) > 126 for c in value):
        raise SystemExit('Задайте корректный PPR_DEEPSEEK_API_KEY в Codespaces Secrets.')
    root = Path(__file__).resolve().parents[1]
    # Секрет только в stdin: не argv, environment контейнера или Compose config.
    allowed = ('PATH', 'HOME', 'USER', 'LOGNAME', 'SHELL', 'LANG', 'LC_ALL', 'DOCKER_HOST',
               'DOCKER_CONTEXT', 'DOCKER_CONFIG', 'XDG_RUNTIME_DIR', 'SSL_CERT_FILE', 'SSL_CERT_DIR')
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    result = subprocess.run(['bash', '.devcontainer/compose.sh', 'exec', '-T', 'backend',
                             'python', '-m', 'backend.credential_import'],
                            input=value, text=True, cwd=root, env=env, capture_output=True, timeout=60)
    if result.returncode:
        raise SystemExit('Импорт не выполнен. Проверьте готовность backend и наличие администратора; содержимое ошибки скрыто.')
    print('Ключ сохранён в зашифрованном виде. DEMO сохранён, обращения к DeepSeek не выполнялись.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--confirm', action='store_true', required=True, help='Явно сохранить секрет в backend')
    parser.add_argument('--source', choices=['PPR_DEEPSEEK_API_KEY', 'DEEPSEEK_API_KEY'], default='PPR_DEEPSEEK_API_KEY')
    args=parser.parse_args()
    import_secret(args.source)
