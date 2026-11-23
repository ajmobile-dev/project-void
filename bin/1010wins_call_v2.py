#!/usr/bin/env python

from typing import TypedDict
from urllib.parse import urljoin, urlparse
import requests
from bs4 import BeautifulSoup, Tag
import trafilatura


class ArticleRecord(TypedDict):
    headline: str
    url: str
    content: str


def is_article_url(full_url: str) -> bool:
    """
    Filters out navigation links, category pages, and non-article URLs.
    """
    parsed = urlparse(full_url)
    if "audacy.com" not in parsed.netloc:
        return False

    path = parsed.path.rstrip("/")
    if path == "/1010wins/news/local":
        return False

    return "/articles/" in path or path.startswith("/1010wins/news/local/")


def extract_headline(anchor: Tag) -> str:
    """Extracts the cleanest headline text from an anchor tag or its heading children."""
    heading = anchor.find(["h1", "h2", "h3", "h4", "span"])
    if heading and heading.get_text(strip=True):
        return heading.get_text(strip=True)
    return anchor.get_text(" ", strip=True)


def extract_article_body(article_url: str) -> str:
    """Fetches and extracts the main article text using trafilatura."""
    downloaded = trafilatura.fetch_url(article_url)
    if not downloaded:
        return ""

    extracted = trafilatura.extract(
        downloaded,
        include_comments=False,
        include_tables=False,
    )
    return extracted or ""


def fetch_1010wins_local_news(
    target_url: str = "https://www.audacy.com/1010wins/news/local",
    max_articles: int | None = None,
) -> list[dict[str, str]]:
    """
    Scrapes headlines, URLs, and full article text from 1010 WINS Local News.
    Returns a list of dicts with keys: 'headline', 'url', 'content'.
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
    articles: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    for anchor in soup.find_all("a", href=True):
        raw_href = str(anchor["href"]).strip()
        full_url = urljoin(target_url, raw_href)

        if not is_article_url(full_url) or full_url in seen_urls:
            continue

        headline = extract_headline(anchor)
        if len(headline) < 15:
            continue

        seen_urls.add(full_url)
        content = extract_article_body(full_url)

        articles.append({
            "headline": headline,
            "url": full_url,
            "content": content,
        })

        if max_articles is not None and len(articles) >= max_articles:
            break

    return articles


if __name__ == "__main__":
    # Example usage: fetch the first 5 articles as a list[dict]
    results = fetch_1010wins_local_news(max_articles=5)

    for result in results:
        print(result)