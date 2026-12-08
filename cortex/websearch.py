"""Web search on DuckDuckGo's light page: no account, no key, no extra package. Only used when asked for.

shortcut: reads the page's HTML; a change of layout, or a block, raises instead of returning nothing.
"""

from __future__ import annotations

import urllib.parse
import urllib.request
from html.parser import HTMLParser

URL = "https://lite.duckduckgo.com/lite/"


class _Results(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.found: list[list[str]] = []  # [url, title, snippet]
        self.field = 0  # 1 inside a title, 2 inside a snippet

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        got = dict(attrs)
        if got.get("class") == "result-link":
            url = got.get("href") or ""
            # links back to duckduckgo.com are advertisements
            if url.startswith(("http://", "https://")) and "duckduckgo.com/" not in url:
                self.found.append([url, "", ""])
                self.field = 1
        elif got.get("class") == "result-snippet" and self.found and not self.found[-1][2]:
            self.field = 2

    def handle_endtag(self, tag: str) -> None:
        if (tag, self.field) in (("a", 1), ("td", 2)):
            self.field = 0

    def handle_data(self, data: str) -> None:
        if self.field:
            self.found[-1][self.field] += data


def search(query: str, k: int = 5, opener=urllib.request.urlopen) -> list[tuple[str, str]]:
    """(url, "title\\nsnippet") for the first k results. The query leaves this computer."""
    request = urllib.request.Request(URL, urllib.parse.urlencode({"q": query}).encode(), {"User-Agent": "cortexdrive"})
    with opener(request, timeout=15) as response:
        page = response.read(1 << 20).decode("utf-8", "replace")
    parser = _Results()
    parser.feed(page)
    if not parser.found:
        raise RuntimeError("DuckDuckGo returned no results (nothing found, or the request was blocked).")
    return [(url, f"{' '.join(title.split())}\n{' '.join(snippet.split())}") for url, title, snippet in parser.found[:k]]
