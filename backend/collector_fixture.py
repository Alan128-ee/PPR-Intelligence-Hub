from html import escape

import httpx

from backend.catalog import FIXTURE_HOST

FIXTURES = {
    'company': ('2026-11-11', 'Учебное изменение лимитов автопарка', 'В учебной модели лимит применяется к отдельной группе автомобилей.', 'fleet'),
    'fuel': ('2026-11-13', 'Учебное изменение расходов на дизель', 'Учебный пример показывает, как изменение стоимости дизеля влияет на расходы автопарка.', 'fuel-cards'),
    'competitors': ('2026-11-14', 'Учебное сравнение функций топливных карт', 'В учебном сценарии условный оператор добавил выгрузку отчетов о заправках.', 'fuel-cards'),
    'law': ('2026-11-15', 'Учебный срок для транспортного отчета', 'В вымышленном правовом сценарии опубликован срок перехода на новый формат отчета.', 'fleet'),
    'fuel-copy': ('2026-11-13', 'Учебное изменение расходов на дизель', 'Учебный пример показывает, как изменение стоимости дизеля влияет на расходы автопарка.', 'fuel-cards'),
    'fuel-independent': ('2026-11-13', 'Учебное изменение расходов на дизель', 'Независимый учебный обзор подтверждает сценарий изменения затрат на дизель.', 'fuel-cards'),
    'old': ('2025-11-01', 'Старый учебный пример', 'Этот пример находится вне последнего периода.', 'fleet'),
    'missing': ('', 'Учебная публикация без даты', 'Этот факт не проходит проверку даты.', 'fleet'),
}


def page(key):
    published, title, claim, product = FIXTURES[key]
    objective = 'fuel' if key.startswith('fuel-') else key
    group = 'independent' if key == 'fuel-independent' else 'publisher'
    when = f'<time datetime="{published}">{published}</time>' if published else ''
    return (f'<!doctype html><title>DEMO</title><article data-event="{objective}" data-group="{group}" data-product="{product}">'
            f'<h1>{escape(title)}</h1>{when}<p data-claim>{escape(claim)}</p><script>ignored()</script></article>')


def response(request):
    if request.url.host != FIXTURE_HOST:
        return httpx.Response(403)
    path = request.url.path.strip('/')
    if path.endswith('.rss'):
        topic = path.removesuffix('.rss')
        if topic not in ('company', 'fuel', 'competitors', 'law'):
            return httpx.Response(404)
        keys = ['fuel', 'fuel-copy', 'fuel-independent', 'old', 'missing', 'missing-page'] if topic == 'fuel' else [topic]
        items = ''.join(f'<item><link>https://{FIXTURE_HOST}/{key}</link></item>' for key in keys)
        return httpx.Response(200, text=f'<rss version="2.0"><channel>{items}</channel></rss>', headers={'Content-Type': 'application/rss+xml'})
    if path in FIXTURES:
        return httpx.Response(200, text=page(path), headers={'Content-Type': 'text/html'})
    return httpx.Response(404)
