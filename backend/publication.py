"""Дата публикации из страницы: без поисковых дат, dateModified и дат законов в тексте."""
import json
import re
from datetime import date,datetime
from bs4 import BeautifulSoup

MONTHS=['января','февраля','марта','апреля','мая','июня','июля','августа','сентября','октября','ноября','декабря']
DATE_PATTERN=r'(?:20\d{2}-\d{2}-\d{2}|\d{1,2}[.\-]\d{2}[.\-]20\d{2}|\d{1,2}\s+(?:'+'|'.join(MONTHS)+r')\s+20\d{2})'

def parse(value):
    if not isinstance(value,str):return None
    value=value.strip()
    for pattern in [r'^(20\d{2})-(\d{2})-(\d{2})(?=$|[T\s])',r'^(\d{1,2})[.\-](\d{2})[.\-](20\d{2})(?=$|[\s,])',r'^(\d{1,2})\s+('+'|'.join(MONTHS)+r')\s+(20\d{2})(?=$|[\s,])']:
        match=re.search(pattern,value.lower(),re.I)
        if match:
            try:
                a,b,c=match.groups()
                if len(a)==4:
                    if len(value)>10:datetime.fromisoformat(value.replace('Z','+00:00').replace('t','T'))
                    return date(int(a),int(b),int(c))
                return date(int(c),MONTHS.index(b)+1 if b in MONTHS else int(b),int(a))
            except ValueError:return None
    return None


def publication_day(content,raw_html=None,source_url=None):
    if not isinstance(content,str):return None
    soup=BeautifulSoup((raw_html if isinstance(raw_html,str) else content)[:262144],'html.parser')
    dates=[]
    for tag in soup.find_all('meta'):
        if (tag.get('property') or tag.get('name') or tag.get('itemprop') or '').lower() in ('article:published_time','datepublished','pubdate','dc.date.issued','publish-date','publication_date'):
            dates.append(tag.get('content',''))
    for tag in soup.find_all(attrs={'itemprop':'datePublished'}):
        if tag.name!='meta':dates.append(tag.get('datetime') or tag.get('content') or tag.get_text(' ',strip=True))
    def walk(obj):
        if isinstance(obj,dict):
            kinds=obj.get('@type',[]);kinds=[kinds] if isinstance(kinds,str) else kinds
            if isinstance(kinds,list) and any(k in ('Article','NewsArticle','BlogPosting') for k in kinds) and 'datePublished' in obj:dates.append(obj['datePublished'])
            for v in obj.values():walk(v)
        elif isinstance(obj,list):
            for v in obj:walk(v)
    for script in soup.find_all('script',attrs={'type':'application/ld+json'}):
        try:walk(json.loads(script.string or ''))
        except (ValueError,TypeError,RecursionError):pass
    from backend.source_layout import layout
    _,visible_dates=layout(soup,source_url);dates.extend(visible_dates)
    if dates:
        parsed=[parse(v) for v in dates]
        return parsed[0] if parsed[0] is not None and all(v==parsed[0] for v in parsed) else None
    for tag in soup.find_all(['nav','footer','aside','script','style']):tag.decompose()
    root=soup.find('article') or soup.find('main') or soup
    for time in root.find_all('time'):
        # Свободный time допускается только с явным признаком публикации.
        if re.search('publish|pubdate',str(time.get('class',''))+' '+str(time.get('id','')),re.I):dates.append(time.get('datetime') or time.get_text(' ',strip=True))
    text=root.get_text(' ',strip=True)[:2000]
    for match in re.finditer(r'(?:дата публикации|опубликовано|опубликован(?![а-я])|published on|publication date)\s*[:—-]?\s*('+DATE_PATTERN+r')',text,re.I):dates.append(match[1])
    if not dates:
        # Явно выделенная строка даты в заголовке статьи/markdown Fetch.
        lines=[line.strip().lstrip('#').strip() for line in root.get_text('\n',strip=True).splitlines() if line.strip()]
        heading=root.find(['h1','h2'])
        heading_text=heading.get_text(' ',strip=True) if heading else None
        for i,line in enumerate(lines[:2]):
            if i and not ((heading_text and lines[0]==heading_text) or content.lstrip().startswith('#')):continue
            if re.fullmatch(DATE_PATTERN+r'(?:\s+(?:года|г[.]))?',line,re.I):dates.append(line)
        if not dates and re.match('^'+DATE_PATTERN,text,re.I):dates.append(re.match('^('+DATE_PATTERN+')',text,re.I)[1])
    parsed=[parse(v) for v in dates]
    return parsed[0] if parsed and parsed[0] is not None and all(v==parsed[0] for v in parsed) else None
