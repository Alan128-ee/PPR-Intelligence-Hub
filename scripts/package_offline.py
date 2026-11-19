import hashlib
import json
import sys
from pathlib import Path
from tarfile import open as open_tar
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile


def digest(path):
    with path.open('rb') as data:
        return hashlib.file_digest(data, 'sha256').hexdigest()


root = Path(__file__).resolve().parents[1]
stage = Path(sys.argv[1]).resolve()
if stage.parent != root / 'dist' or not (stage / 'images.tar').is_file():
    raise SystemExit('Сначала сохраните четыре Docker-образа через build-offline.ps1.')
with open_tar(stage / 'images.tar', 'r:') as images:
    metadata = images.getmember('manifest.json')
    if metadata.size > 1_000_000 or not metadata.isfile():
        raise SystemExit('Не удалось проверить манифест образов.')
    with images.extractfile(metadata) as stream:
        manifest_images = json.load(stream)
    tags = {tag for image in manifest_images for tag in (image.get('RepoTags') or [])}
    expected = {'ppr-hub-frontend:0.1.0', 'ppr-hub-backend:0.1.0', 'pgvector/pgvector:0.8.7-pg16-trixie', 'redis:7.4.12-alpine'}
    if tags != expected:
        raise SystemExit('Состав Docker-образов не совпадает с ожидаемым DEMO.')
files = {name: root / name for name in ('compose.yaml', 'compose.offline.yaml', 'offline-start.bat', 'stop.bat',
                                        'scripts/smoke.py', 'scripts/check_compose.py',
                                        'backup.bat', 'restore.bat', 'scripts/backup-files.ps1', 'README.md', 'docs/MODEL_NOTICE.md',
                                        'docs/OFFLINE.md', 'docs/CASE_ACCEPTANCE.md', 'docs/CASE_PROMPT.md',
                                        '.local/model/model.onnx', '.local/model/tokenizer.json')}
files['images.tar'] = stage / 'images.tar'
source_files = (
    '.dockerignore', '.env.example', '.gitignore', 'alembic.ini', 'start.bat',
    'frontend/.dockerignore', 'frontend/Dockerfile', 'frontend/package.json', 'frontend/package-lock.json',
    'frontend/next.config.ts', 'frontend/tsconfig.json', 'frontend/next-env.d.ts',
    'frontend/eslint.config.mjs', 'frontend/postcss.config.mjs', 'frontend/playwright.config.ts',
    'backend/Dockerfile', 'backend/requirements.txt', 'backend/requirements-test.txt', 'backend/constraints.txt',
    'knowledge/products.json', 'templates/digest.html',
    'scripts/build-offline.ps1', 'scripts/prepare-model.ps1', 'scripts/package_offline.py',
    'compose.tunnel.yaml', 'start-tunnel.bat', 'stop-tunnel.bat', 'docs/TUNNEL.md',
    'scripts/tunnel.mjs', 'scripts/tunnel-gateway.mjs', 'scripts/tunnel-gateway.test.mjs',
    'compose.codespaces.yaml', '.gitattributes', 'docs/CODESPACES.md', 'scripts/prepare-model.py',
    '.devcontainer/devcontainer.json', '.devcontainer/prepare.py', '.devcontainer/compose.sh',
    '.devcontainer/start.sh', '.devcontainer/share.sh', '.devcontainer/gateway.mjs', '.devcontainer/gateway.test.mjs',
    'scripts/test-codespaces-tls.py',
)
source_patterns = (
    'backend/*.py', 'backend/migrations/*.py', 'backend/migrations/versions/*.py',
    'frontend/app/**/*.tsx', 'frontend/app/**/route.ts', 'frontend/components/*.tsx',
    'frontend/services/*.ts', 'frontend/styles/*.css', 'frontend/e2e/*.spec.ts',
    'ai_prompts/*.md', 'tests/test_*.py', 'tests/conftest.py',
)
sources = {root / name for name in source_files}
for pattern in source_patterns:
    sources.update(root.glob(pattern))
for path in sources:
    if not path.is_file() or path.resolve() != path:
        raise SystemExit(f'Файл исходников не найден или ведёт за пределы исходного дерева: {path.name}')
    files[path.relative_to(root).as_posix()] = path

# В комплект входят только файлы из разрешённого списка; локальные данные и оригиналы исключены.
manifest = '\n'.join(f'{digest(path)}  {name}' for name, path in sorted(files.items())) + '\n'
archive = stage / 'ppr-demo-windows-linux-amd64.zip'
with ZipFile(archive, 'x', compression=ZIP_DEFLATED, compresslevel=3) as package:
    for name, path in sorted(files.items()):
        package.write(path, name, compress_type=ZIP_STORED if name == 'images.tar' else ZIP_DEFLATED)
    package.writestr('SHA256SUMS.txt', manifest)
with ZipFile(archive) as package:
    for line in manifest.splitlines():
        expected, name = line.split('  ', 1)
        with package.open(name) as member:
            if hashlib.file_digest(member, 'sha256').hexdigest() != expected:
                raise SystemExit(f'Контрольная сумма файла в ZIP не совпала: {name}')
archive.with_suffix('.zip.sha256').write_text(f'{digest(archive)}  {archive.name}\n', encoding='ascii')
print(archive)
