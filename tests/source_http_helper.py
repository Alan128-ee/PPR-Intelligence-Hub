from html import escape
from backend.publication import publication_day

class FakeSourceHttp:
    """HTTP-страницы, построенные исключительно из ответа fake в изолированном тесте."""
    def __init__(self,provider):self.provider=provider
    def get(self,url):
        value=self.provider.request('/v1/tools/fetch',{'url':url});content=value.get('content','')
        if '<article' in content or '<main' in content:return url,'text/html',content
        day=publication_day(content)
        meta=f'<meta property="article:published_time" content="{day}">' if day else ''
        return url,'text/html',meta+'<article><h1>DEMO fixture</h1><p>'+escape(content)+'</p></article>'
