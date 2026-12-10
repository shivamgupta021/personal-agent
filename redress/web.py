"""The only two web tools: search, and read one public page. Both use Firecrawl."""

import ipaddress
import json
import re
from typing import Any
from urllib.parse import urlsplit

import httpx2

from redress import constants
from redress.tracing import tracing


class Web:
    def __init__(self, client: httpx2.AsyncClient) -> None:
        self.client = client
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
            data = await self._post('/v2/scrape', {'url': url, 'formats': ['markdown'], 'onlyMainContent': True})
            text = data.get('markdown') if data else None
            ok = data is not None and isinstance(text, str) and bool(text.strip()) and not self.is_error_page(data, text)
            span.set_attribute('web.ok', ok)
            if not isinstance(text, str) or not ok:
                return None
            span.set_attribute('web.characters', len(text))
        self.successes += 1
        return text[:constants.PAGE_CHARS]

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
        try:
            async with self.client.stream('POST', path, json=body, timeout=constants.WEB_TIMEOUT_SECONDS) as response:
                response.raise_for_status()
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content) > constants.WEB_RESPONSE_MAX_BYTES:
                        return None
            payload = json.loads(content)
        except (httpx2.HTTPError, ValueError):
            return None
        if not isinstance(payload, dict) or payload.get('success') is not True:
            return None
        data = payload.get('data')
        return data if isinstance(data, dict) else None
