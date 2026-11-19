"""Готовит проверяемую копию исходников для закрытого GitHub без локальных данных."""
import hashlib
import json
import re
from pathlib import Path
from shutil import copy2

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = ('backend', 'frontend', 'ai_prompts', 'knowledge', 'templates', 'scripts', 'tests', 'docs', 'prompts', '.github', '.devcontainer')
ROOT_FILES = ('AGENTS.md', 'MASTER_PROMPT.md', 'README.md', 'CODEX_START.md', 'alembic.ini', '.gitignore', '.gitattributes', '.dockerignore', '.env.example',
              'compose.yaml', 'compose.offline.yaml', 'compose.codespaces.yaml', 'compose.tunnel.yaml',
              'start.bat', 'stop.bat', 'offline-start.bat', 'backup.bat', 'restore.bat', 'start-tunnel.bat', 'stop-tunnel.bat')
SKIP = {'node_modules', '.next', '__pycache__', 'test-results', 'playwright-report', '.pytest_cache', '.venv', '.git', '.local', 'storage', 'backups', 'materials', 'dist'}
SECRET = re.compile(rb'(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|sk-[A-Za-z0-9_-]{24,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)')
FORBIDDEN = {'.key', '.pem', '.pfx', '.p12', '.sqlite', '.sqlite3', '.db', '.docx', '.pptx', '.pdf', '.zip', '.tar', '.onnx', '.exe'}


def files():
    selected = [ROOT / name for name in ROOT_FILES]
    for name in FOLDERS:
        selected.extend(path for path in (ROOT / name).rglob('*') if path.is_file() and not set(path.relative_to(ROOT).parts) & SKIP)
    result = []
    for path in sorted(set(selected)):
        relative = path.relative_to(ROOT)
        if path.suffix in ('.pyc', '.tsbuildinfo'):
            continue
        if not path.is_file() or path.resolve() != path or any(parent.is_symlink() for parent in (path, *path.parents) if parent != ROOT.parent):
            raise ValueError(f'Недопустимый файл исходников: {relative}')
        if path.suffix.lower() in FORBIDDEN or (path.name.startswith('.env') and path.name != '.env.example'):
            raise ValueError(f'Закрытый или бинарный файл в исходниках: {relative}')
        data = path.read_bytes()
        if len(data) > 2_000_000 or SECRET.search(data):
            raise ValueError(f'Файл слишком большой или похож на секрет: {relative}')
        data.decode('utf-8')
        result.append((relative, path, hashlib.sha256(data).hexdigest(), len(data)))
    return result


if __name__ == '__main__':
    destination = ROOT / '.local' / 'publish'
    selected = files()
    expected = {str(relative.as_posix()) for relative, *_ in selected}
    if destination.exists():
        unexpected = [p.relative_to(destination).as_posix() for p in destination.rglob('*') if p.is_file() and '.git' not in p.relative_to(destination).parts and p.relative_to(destination).as_posix() not in expected]
        if unexpected:
            raise SystemExit('В копии публикации есть посторонние файлы; они не будут загружены.')
    for relative, path, _, _ in selected:
        output = destination / relative
        output.parent.mkdir(parents=True, exist_ok=True)
        copy2(path, output)
    manifest = [{'path': relative.as_posix(), 'sha256': checksum, 'size': size} for relative, _, checksum, size in selected]
    folder = ROOT / '.local' / 'deployment'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'publish-manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'Подготовлено {len(selected)} файлов, {sum(item[3] for item in selected)} байт. Секреты, оригиналы, базы, модель и кэши исключены.')
    print(destination)
