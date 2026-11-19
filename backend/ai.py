import json
from typing import Protocol
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError


class Answer(BaseModel):
    model_config = ConfigDict(extra='forbid')
    summary: str = Field(min_length=1, max_length=600)
    evidence_ids: list[str] = Field(min_length=1, max_length=15)
    scores: tuple[int, int, int, int, int]

    def score(self):
        if any(not 0 <= value <= 10 for value in self.scores):
            raise ValueError('Оценки должны быть от 0 до 10.')
        return round(sum(value * weight for value, weight in zip(self.scores, (30, 25, 20, 15, 10))) / 10)


def validate(answer, available):
    value = Answer.model_validate(answer, strict=True)
    if not set(value.evidence_ids) <= set(available) or len(set(value.evidence_ids)) != len(value.evidence_ids):
        raise ValueError('Ссылки не подтверждены сервером.')
    value.score()
    return value


class AnalysisProvider(Protocol):
    def analyze(self, candidate: dict) -> dict: ...


class FakeProvider:
    def analyze(self, candidate):
        return {'mode': 'DEMO', 'summary': candidate['claim'], 'evidence_ids': candidate['evidence_ids'],
                'scores': (8, 8, 9, 8, 8) if candidate.get('independent') else (7, 6, 8, 5, 6)}


def require_paid_access():
    raise PermissionError('PAID_DISABLED: платные обращения отключены в этой сборке')


class ProviderError(ValueError):
    pass


class CompatibleAdapter:
    def __init__(self, base_url, model, approved_host, transport=None, deepseek=False):
        endpoint = urlsplit(base_url)
        if (endpoint.scheme != 'https' or endpoint.hostname != approved_host or endpoint.port not in (None, 443)
                or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment):
            raise ProviderError('Адрес провайдера не совпадает с разрешенным HTTPS-хостом.')
        self.base_url, self.model, self.deepseek = base_url.rstrip('/'), model, deepseek
        self.transport = transport

    def _request(self, path, payload):
        if type(self.transport) is not httpx.MockTransport:
            require_paid_access()
        try:
            with httpx.Client(transport=self.transport, trust_env=False, follow_redirects=False, timeout=6) as client:
                response = client.post(self.base_url + path, headers={'Authorization': 'Bearer demo-mock'}, json=payload)
        except httpx.TimeoutException as exc:
            raise ProviderError('PROVIDER_TIMEOUT') from exc
        if response.status_code != 200:
            raise ProviderError({402: 'PROVIDER_BALANCE', 429: 'RATE_LIMITED'}.get(response.status_code, 'PROVIDER_ERROR'))
        try:
            value = response.json()
            if not isinstance(value, dict):
                raise ValueError
            return value
        except ValueError as exc:
            raise ProviderError('INVALID_PROVIDER_JSON') from exc

    def analyze(self, evidence, instructions, private=False):
        if private:
            raise ProviderError('PRIVATE_DATA: закрытый документ не отправляется провайдеру.')
        public = [{'id': item['id'], 'claim': item['claim'], 'date': item['date']} for item in evidence if item.get('public') is True]
        if not public:
            raise ProviderError('NO_PUBLIC_EVIDENCE')
        result = self._request('/chat/completions', {'model': self.model, 'stream': False, 'max_tokens': 1000,
            'response_format': {'type': 'json_object'}, 'messages': [{'role': 'system', 'content': instructions + '\nВерни только JSON.'},
            {'role': 'user', 'content': json.dumps(public, ensure_ascii=False)}]})
        try:
            answer = json.loads(result['choices'][0]['message']['content'])
            if isinstance(answer['scores'], list):
                answer['scores'] = tuple(answer['scores'])
            return validate(answer, [item['id'] for item in public])
        except (ValueError, TypeError, KeyError, IndexError, ValidationError) as exc:
            raise ProviderError('INVALID_ANALYSIS') from exc

    def search(self, query):
        if not self.deepseek:
            raise ProviderError('UNSUPPORTED_CAPABILITY')
        value = self._request('/v1/tools/search', {'query': query[:128], 'count': 5, 'need_content': False})
        results = value.get('results')
        if not isinstance(results, list) or any(not isinstance(item, dict) or not isinstance(item.get('url'), str) for item in results):
            raise ProviderError('MISSING_CITATIONS')
        return results[:5]

    def fetch(self, url):
        if not self.deepseek:
            raise ProviderError('UNSUPPORTED_CAPABILITY')
        from backend.collectors import normalized_url
        value = self._request('/v1/tools/fetch', {'url': normalized_url(url)})
        if not isinstance(value.get('content'), str):
            raise ProviderError('INVALID_PROVIDER_JSON')
        return value

    def web_tools(self, query):
        if not self.deepseek or self.model != 'deepseek-flash':
            raise ProviderError('UNSUPPORTED_CAPABILITY')
        result = self._request('/responses', {'model': self.model, 'input': query[:300], 'reasoning': {'effort': 'none'},
            'tools': [{'type': 'deepseek_web_search'}], 'stream': False})
        output = result.get('output')
        if not isinstance(output, list):
            raise ProviderError('MISSING_CITATIONS')
        citations = [annotation for item in output if isinstance(item, dict) and item.get('type') == 'message'
                     for part in item.get('content', []) if isinstance(part, dict)
                     for annotation in part.get('annotations', []) if isinstance(annotation, dict) and annotation.get('url')]
        if not citations:
            raise ProviderError('MISSING_CITATIONS')
        return citations
