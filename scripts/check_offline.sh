#!/bin/sh
# Запускается внутри отдельного Docker Engine без сетевого интерфейса.
set -eu
cd /bundle
if [ -e /sys/class/net/eth0 ] || ip route show | grep -q '^default '; then
    echo 'У проверочного Docker есть внешний сетевой интерфейс или маршрут.' >&2
    exit 1
fi
if wget -S -T 4 -O /dev/null https://registry-1.docker.io/v2/ 2>&1 | grep -q 'HTTP/'; then
    echo 'Реестр неожиданно доступен.' >&2
    exit 1
fi
test -z "$(docker image ls -aq)"
test -z "$(docker volume ls -q)"
echo 'Проверочный Docker: пустые хранилища и нет внешней сети.'
sha256sum -c SHA256SUMS.txt
docker load --input images.tar

compose() {
    docker compose -p ppr-offline-check -f compose.yaml -f compose.offline.yaml "$@"
}
smoke() {
    docker run --rm --pull never --network host \
        --mount type=bind,src=/bundle/scripts/smoke.py,dst=/smoke.py,readonly \
        --entrypoint python ppr-hub-backend:0.1.0 /smoke.py --require-semantic --timeout 180
}
compose config --quiet
start=$(date +%s)
compose up -d --no-build --pull never --wait --wait-timeout 240
echo "Первый запуск: $(($(date +%s) - start)) с"
compose ps --all
smoke > /tmp/ppr-before.txt
cat /tmp/ppr-before.txt
test "$(compose exec -T redis redis-cli ping)" = PONG
vector=$(compose exec -T postgres psql -XAt -v ON_ERROR_STOP=1 -U ppr -d ppr \
    -c "SELECT extversion FROM pg_extension WHERE extname = 'vector'")
test -n "$vector"
echo "pgvector: $vector"
backup=$(compose exec -T backend python -m backend.backup_cli)
test -n "$backup"
compose exec -T backend python -m backend.backup_cli --restore-file "/data/backups/$backup.zip"
echo 'Резервная копия создана и восстановлена.'
compose stop
compose up -d --no-build --pull never --wait --wait-timeout 240
smoke > /tmp/ppr-after.txt
cat /tmp/ppr-after.txt
grep -E '^(Снимок |SHA-256 HTML:)' /tmp/ppr-before.txt > /tmp/ppr-before-digests.txt
grep -E '^(Снимок |SHA-256 HTML:)' /tmp/ppr-after.txt > /tmp/ppr-after-digests.txt
cmp /tmp/ppr-before-digests.txt /tmp/ppr-after-digests.txt
echo 'Снимок и оба файла остались прежними после восстановления и перезапуска.'
docker stats --no-stream
compose stop
