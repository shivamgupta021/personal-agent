"""The only two web tools: search, and read one public page.

Both use the local Firecrawl. A page it cannot read is tried once with Tavily, if a key is set.
"""

import ipaddress
import json
import re
from typing import Any
from urllib.parse import urlsplit

import httpx2

from redress import constants
from redress.tracing import tracing


class Web:
    def __init__(self, client: httpx2.AsyncClient, tavily_key: str = '') -> None:
        self.client = client
        self.tavily_key = tavily_key
        self.successes = 0

    async def search(self, query: str) -> list[dict[str, str]] | None:
        with tracing.span('web.search', kind='tool', inputs=query) as span:
            data = await self._post('/v2/search', {'query': query[:300], 'limit': constants.SEARCH_RESULTS})
            results = data.get('web') if data else None
            span.set_attribute('web.ok', isinstance(results, list))
            if not isinstance(results, list):
                return None
            span.set_attribute('web.results', len(results))
            tracing.output(span, [item.get('url') for item in results if isinstance(item, dict)])
        self.successes += 1
        return [{'url': str(item.get('url', '')), 'title': str(item.get('title', ''))[:200],
                 'description': str(item.get('description', ''))[:500]}
                for item in results[:constants.SEARCH_RESULTS] if isinstance(item, dict)]

    async def read(self, url: str) -> str | None:
        if not self.is_public(url):
            return None
        with tracing.span('web.read', kind='tool', inputs=url) as span:
            reader, text = 'firecrawl', await self._read_firecrawl(url)
            if text is None and self.tavily_key:
                reader, text = 'tavily', await self._read_tavily(url)
            span.set_attribute('web.ok', text is not None)
            if text is None:
                return None
            span.set_attribute('web.reader', reader)
            span.set_attribute('web.characters', len(text))
        self.successes += 1
        return text[:constants.PAGE_CHARS]

    async def _read_firecrawl(self, url: str) -> str | None:
        data = await self._post('/v2/scrape', {'url': url, 'formats': ['markdown'], 'onlyMainContent': True})
        text = data.get('markdown') if data else None
        if data is None or not isinstance(text, str) or not text.strip() or self.is_error_page(data, text):
            return None
        return text

    async def _read_tavily(self, url: str) -> str | None:
        payload = await self._request(constants.TAVILY_EXTRACT_URL, {'urls': [url]},
                                      {'Authorization': f'Bearer {self.tavily_key}'})
        results = payload.get('results') if payload else None
        first = results[0] if isinstance(results, list) and results else None
        text = first.get('raw_content') if isinstance(first, dict) else None
        # A blocked site can come back as just its page header, which is not a read.
        if not isinstance(text, str) or len(text.strip()) < constants.MIN_BACKUP_PAGE_CHARS:
            return None
        return text

    @staticmethod
    def is_error_page(data: dict[str, Any], text: str) -> bool:
        """Sites that block automated readers often answer 200 with a short apology."""
        metadata = data.get('metadata')
        status = metadata.get('statusCode') if isinstance(metadata, dict) else None
        if isinstance(status, int) and status >= 400:
            return True
        return len(text) < 600 and bool(re.search(
            r'something went wrong|access denied|enable javascript|captcha|forbidden|page not found', text, re.IGNORECASE))

    @staticmethod
    def is_public(url: str) -> bool:
        try:
            parsed = urlsplit(url)
            host = parsed.hostname or ''
        except ValueError:
            return False
        if (parsed.scheme not in ('http', 'https') or '.' not in host or parsed.username
                or host.endswith(('.local', '.localhost'))):
            return False
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            return True

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any] | None:
        """Call Firecrawl and return the data of a successful answer."""
        payload = await self._request(path, body)
        if payload is None or payload.get('success') is not True:
            return None
        data = payload.get('data')
        return data if isinstance(data, dict) else None

    async def _request(self, url: str, body: dict[str, Any],
                       headers: dict[str, str] | None = None) -> dict[str, Any] | None:
        try:
            async with self.client.stream('POST', url, json=body, headers=headers,
                                          timeout=constants.WEB_TIMEOUT_SECONDS) as response:
                response.raise_for_status()
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content) > constants.WEB_RESPONSE_MAX_BYTES:
                        return None
            payload = json.loads(content)
        except (httpx2.HTTPError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None
