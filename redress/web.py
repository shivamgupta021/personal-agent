"""The only two web tools: search, and read one public page.

A hidden local Chrome (agent-browser) reads pages. Tavily searches, and reads what the browser cannot.
"""

import asyncio
import ipaddress
import os
import socket
from urllib.parse import urlsplit

import httpx2

from redress import constants
from redress.tracing import tracing


class Browser:
    """One agent-browser session with no saved logins. Pages are read one at a time."""

    def __init__(self) -> None:
        self.session = f'redress-{os.getpid()}'
        self.lock = asyncio.Lock()

    async def read(self, url: str) -> str | None:
        async with self.lock:
            if await self._run('open', url) is None:
                return None
            # A redirect must not lead the browser to something on this machine or network.
            if not await Web.is_public((await self._run('get', 'url') or '').strip()):
                return None
            return await self._run('get', 'text', 'body')

    async def close(self) -> None:
        await self._run('close')

    async def _run(self, *args: str) -> str | None:
        process = await asyncio.create_subprocess_exec('agent-browser', '--session', self.session, *args,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            output, _ = await asyncio.wait_for(process.communicate(), constants.WEB_TIMEOUT_SECONDS)
        except TimeoutError:
            process.kill()
            await process.wait()
            return None
        return output.decode('utf-8', errors='replace') if process.returncode == 0 else None


class Tavily:
    def __init__(self, client: httpx2.AsyncClient, key: str) -> None:
        self.client = client
        self.headers = {'Authorization': f'Bearer {key}'}

    async def search(self, query: str) -> list[dict[str, str]] | None:
        results = await self._post('search', {'query': query[:300], 'max_results': constants.SEARCH_RESULTS})
        if results is None:
            return None
        return [{'url': str(item.get('url', '')), 'title': str(item.get('title', ''))[:200],
                 'description': str(item.get('content', ''))[:500]} for item in results]

    async def read(self, url: str) -> str | None:
        results = await self._post('extract', {'urls': [url]})
        return str(results[0].get('raw_content') or '') if results else None

    async def _post(self, path: str, body: dict[str, object]) -> list[dict[str, object]] | None:
        try:
            response = await self.client.post(f'{constants.TAVILY_URL}/{path}', json=body,
                                              headers=self.headers, timeout=constants.WEB_TIMEOUT_SECONDS)
            response.raise_for_status()
            results = response.json()['results']
        except (httpx2.HTTPError, ValueError, KeyError):
            return None
        return [item for item in results if isinstance(item, dict)]


class Web:
    def __init__(self, browser: Browser, tavily: Tavily) -> None:
        self.browser = browser
        self.tavily = tavily
        self.successes = 0

    async def search(self, query: str) -> list[dict[str, str]] | None:
        with tracing.span('web.search', kind='tool', inputs=query) as span:
            results = await self.tavily.search(query)
            span.set_attribute('web.ok', results is not None)
            tracing.output(span, [item['url'] for item in results or []])
        if results is not None:
            self.successes += 1
        return results

    async def read(self, url: str) -> str | None:
        if not await self.is_public(url):
            return None
        with tracing.span('web.read', kind='tool', inputs=url) as span:
            for reader, source in (('browser', self.browser), ('tavily', self.tavily)):
                text = (await source.read(url) or '').strip()
                # A blocked site answers with an error line or just its menu, which is not a read.
                if len(text) >= constants.MIN_PAGE_CHARS:
                    span.set_attribute('web.ok', True)
                    span.set_attribute('web.reader', reader)
                    span.set_attribute('web.characters', len(text))
                    self.successes += 1
                    return text[:constants.PAGE_CHARS]
            span.set_attribute('web.ok', False)
            return None

    @staticmethod
    async def is_public(url: str) -> bool:
        """A web address whose name does not lead to this machine or its network."""
        try:
            parsed = urlsplit(url)
            host = parsed.hostname or ''
            if (parsed.scheme not in ('http', 'https') or '.' not in host or parsed.username
                    or host.endswith(('.local', '.localhost'))):
                return False
            found = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
            return all(ipaddress.ip_address(entry[4][0]).is_global for entry in found)
        except (ValueError, OSError):
            return False
