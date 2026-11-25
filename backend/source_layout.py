"""Проверенные публичные разметки: дата публикации, а не last-modified."""
from urllib.parse import urlsplit
LAYOUTS={
    'www.cbr.ru':('main#content','.news-info-line_date'),
    'cbr.ru':('main#content','.news-info-line_date'),
    'www.petrolplus.ru':('main','.news-intro__date'),
    'petrolplus.ru':('main','.news-intro__date'),
    'fas.gov.ru':('.page_material_block','.date_block_content'),
    'www.fas.gov.ru':('.page_material_block','.date_block_content'),
}

def layout(soup,url):
    selectors=LAYOUTS.get(urlsplit(url or '').hostname)
    if not selectors:return None,[]
    root=soup.select_one(selectors[0])
    if root is None or root.find('h1') is None:return None,[]
    return root,[node.get_text(' ',strip=True) for node in root.select(selectors[1])]
