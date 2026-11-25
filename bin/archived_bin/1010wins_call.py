#!/usr/bin/env python

from dataclasses import dataclass
from urllib.parse import urljoin, urlparse
import requests
from bs4 import BeautifulSoup, Tag


@dataclass(frozen=True, slots=True)
class NewsArticle:
    headline: str
    url: str


def is_article_url(full_url: str) -> bool:
    """
    Filters out navigation links, category pages, and non-article URLs.
    Audacy article URLs typically contain '/articles/' or '/news/local/' followed by a slug.
    """
    parsed = urlparse(full_url)
    if "audacy.com" not in parsed.netloc:
        return False

    path = parsed.path.rstrip("/")
    # Exclude the main index page itself
    if path == "/1010wins/news/local":
        return False

    # Audacy local news articles reside under /articles/ or have a slug under /news/local/
    return "/articles/" in path or path.startswith("/1010wins/news/local/")


def extract_headline(anchor: Tag) -> str:
    """Extracts the cleanest headline text from an anchor tag or its heading children."""
    heading = anchor.find(["h1", "h2", "h3", "h4", "span"])
    if heading and heading.get_text(strip=True):
        return heading.get_text(strip=True)
    return anchor.get_text(" ", strip=True)


def fetch_1010wins_local_news(
    target_url: str = "https://www.audacy.com/1010wins/news/local",
) -> list[NewsArticle]:
    """
    Scrapes headlines and article links from 1010 WINS Local News.
    """
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/128.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9",
    }

    response = requests.get(target_url, headers=headers, timeout=15)
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")
    articles: list[NewsArticle] = []
    seen_urls: set[str] = set()

    for anchor in soup.find_all("a", href=True):
        raw_href = str(anchor["href"]).strip()
        full_url = urljoin(target_url, raw_href)

        if not is_article_url(full_url) or full_url in seen_urls:
            continue

        headline = extract_headline(anchor)
        # Skip empty image-only anchors or short UI labels (e.g., "Read More")
        if len(headline) < 15:
            continue

        seen_urls.add(full_url)
        articles.append(NewsArticle(headline=headline, url=full_url))

    return articles


if __name__ == "__main__":
    try:
        news_items = fetch_1010wins_local_news()
        print(f"Found {len(news_items)} local news articles:\n")
        for idx, item in enumerate(news_items, start=1):
            print(f"{idx:2d}. {item.headline}")
            print(f"    {item.url}\n")
    except requests.HTTPError as http_err:
        print(f"HTTP Error {http_err.response.status_code}: Failed to retrieve page.")
    except requests.RequestException as req_err:
        print(f"Network Error: {req_err}")