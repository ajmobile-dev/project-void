"""NewsService: Google News RSS (topics, search, location) and 1010 WINS local news.

Pegasus service 3 (News). Consolidates custom_libs/google_rss_call.py,
custom_libs/news1010wins.py and bin/1010wins_call_v2.py.

Fixed: fetch_1010wins_local_news had no default limit and downloaded the full
text of every article on the page for each local_news() tool call; the
limit is now 5 and article bodies are optional.

Author: Beck (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import urllib.parse
from urllib.parse import urljoin, urlparse

from pegasus.common import BeckService, expose, service_method

TOPICS = ("WORLD", "NATION", "BUSINESS", "TECHNOLOGY", "ENTERTAINMENT", "SPORTS", "SCIENCE", "HEALTH")
RSS = "https://news.google.com/rss"
SUFFIX = "hl=en-US&gl=US&ceid=US:en"
WINS_URL = "https://www.audacy.com/1010wins/news/local"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128 Safari/537.36",
      "Accept-Language": "en-US,en;q=0.9"}


def topic_url(topic: str) -> str:
    topic = topic.upper()
    if topic not in TOPICS:
        raise ValueError(f"[bad_argument] topic must be one of {TOPICS}")
    return f"{RSS}/headlines/section/topic/{topic}?{SUFFIX}"


def search_url(query: str) -> str:
    return f"{RSS}/search?q={urllib.parse.quote_plus(query)}&{SUFFIX}"


def location_url(place: str) -> str:
    return f"{RSS}/headlines/section/geo/{urllib.parse.quote(place)}?{SUFFIX}"


def entries_to_items(entries, limit: int) -> list[dict]:
    out = []
    for e in list(entries)[:limit]:
        out.append({"title": e.get("title"), "link": e.get("link"), "published": e.get("published"),
                    "source": (e.get("source") or {}).get("title") if isinstance(e.get("source"), dict) else None})
    return out


def is_wins_article(url: str) -> bool:
    parsed = urlparse(url)
    if "audacy.com" not in parsed.netloc:
        return False
    path = parsed.path.rstrip("/")
    return path != "/1010wins/news/local" and ("/articles/" in path or path.startswith("/1010wins/news/local/"))


@expose
class NewsService(BeckService):
    object_id = "pegasus.news"

    def _rss(self, url: str, limit: int) -> list[dict]:
        import feedparser

        return entries_to_items(feedparser.parse(url).entries, limit)

    @service_method
    def topics(self) -> list[str]:
        return list(TOPICS)

    @service_method
    def top_stories(self, limit: int = 10) -> list[dict]:
        """Google News top stories."""
        return self._rss(f"{RSS}?{SUFFIX}", limit)

    @service_method
    def headlines(self, topic: str, limit: int = 10) -> list[dict]:
        """Headlines for one topic: WORLD, NATION, BUSINESS, TECHNOLOGY, ENTERTAINMENT, SPORTS, SCIENCE, HEALTH."""
        return self._rss(topic_url(topic), limit)

    @service_method
    def all_topics(self, limit: int = 5) -> dict:
        """Headlines for every topic (the old top_stories tool)."""
        return {t: self._rss(topic_url(t), limit) for t in TOPICS}

    @service_method
    def search(self, query: str, limit: int = 5) -> list[dict]:
        return self._rss(search_url(query), limit)

    @service_method
    def local(self, place: str, limit: int = 10) -> list[dict]:
        """Google News for a city, state or country."""
        return self._rss(location_url(place), limit)

    @service_method
    def wins_local(self, limit: int = 5, with_text: bool = False) -> list[dict]:
        """1010 WINS (New York) local headlines; with_text also fetches article bodies (slow)."""
        import requests
        from bs4 import BeautifulSoup

        resp = requests.get(WINS_URL, headers=UA, timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        seen, out = set(), []
        for a in soup.find_all("a", href=True):
            url = urljoin(WINS_URL, str(a["href"]).strip())
            if not is_wins_article(url) or url in seen:
                continue
            heading = a.find(["h1", "h2", "h3", "h4", "span"])
            title = heading.get_text(strip=True) if heading else ""
            title = title or a.get_text(" ", strip=True)
            if len(title) < 15:
                continue
            seen.add(url)
            item = {"title": title, "link": url}
            if with_text:
                import trafilatura

                html = trafilatura.fetch_url(url)
                text = trafilatura.extract(html, include_comments=False, include_tables=False) if html else ""
                item["text"] = text or ""
            out.append(item)
            if len(out) >= limit:
                break
        return out
