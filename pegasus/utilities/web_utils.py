"""WebUtils: fetch pages, list links and download text files.

Consolidates web/scraper.py (archive.org .txt scraper), the
download_cleaned_text_file helper it relied on, and the file-name cleanup it
did inline.

Network access is limited to an allowlist of hosts (``BECK_WEB_ALLOWLIST``,
comma separated; default: archive.org and huggingface.co), because a Pyro5
method that fetches any URL would let any caller on the network use the host
as a proxy.

Author: Beck (Claude, Claude Code), 2026-11-26.
"""

from __future__ import annotations

import html.parser
import os
import re
import urllib.parse

from pegasus.common import BeckService, expose, paths, service_method

DEFAULT_ALLOWLIST = "archive.org,huggingface.co,datasets-server.huggingface.co"


def allowed_hosts() -> set[str]:
    raw = os.environ.get("PEGASUS_WEB_ALLOWLIST") or os.environ.get("BECK_WEB_ALLOWLIST") or DEFAULT_ALLOWLIST
    return {h.strip().lower() for h in raw.split(",") if h.strip()}


def check_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https"):
        raise PermissionError(f"[url_not_allowed] scheme {parsed.scheme!r}")
    if not any(host == h or host.endswith("." + h) for h in allowed_hosts()):
        raise PermissionError(f"[url_not_allowed] host {host!r} is not in the web allowlist")
    return url


def clean_filename(name: str) -> str:
    """The same renaming scraper.py applied, as a pure function."""
    name = urllib.parse.unquote(name)
    name = name.replace("-", "").replace("'", "").replace(" ", "_").replace("__", "_")
    name = name.replace("_djvu", "").replace("_", "-").lower()
    return re.sub(r"[^a-z0-9.\-]", "", name)


class _LinkParser(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)


def extract_links(page_html: str, base_url: str, suffix: str = "") -> list[str]:
    parser = _LinkParser()
    parser.feed(page_html)
    base = base_url if base_url.endswith("/") else base_url + "/"
    out = []
    for href in parser.links:
        if suffix and not href.split("?")[0].endswith(suffix):
            continue
        out.append(urllib.parse.urljoin(base, href))
    return sorted(set(out))


@expose
class WebUtils(BeckService):
    object_id = "pegasus.web"

    def _get(self, url: str, timeout: float = 60.0):
        import requests

        resp = requests.get(check_url(url), timeout=timeout)
        resp.raise_for_status()
        return resp

    @service_method
    def fetch_text(self, url: str, max_chars: int = 200_000) -> dict:
        """GET an allowlisted URL and return its text (truncated)."""
        resp = self._get(url)
        return {"url": url, "status": resp.status_code, "text": resp.text[:max_chars]}

    @service_method
    def list_links(self, url: str, suffix: str = "") -> list[str]:
        """Absolute links on a page, optionally only those ending in suffix (e.g. '.txt')."""
        return extract_links(self._get(url).text, url, suffix)

    @service_method
    def download_text_files(self, index_url: str, output_dir: str, suffix: str = ".txt",
                            limit: int = 0, dry_run: bool = True) -> dict:
        """Download every <suffix> link on an index page (old scraper.py).

        ``dry_run`` defaults to True (the old script's ``enabled`` flag) and
        only returns the planned file names.
        """
        urls = self.list_links(index_url, suffix)
        if limit:
            urls = urls[:limit]
        out = paths.ensure_dir(output_dir) if not dry_run else paths.resolve(output_dir)
        planned = [{"url": u, "save_as": str(out / clean_filename(u.rsplit("/", 1)[-1]))} for u in urls]
        if dry_run:
            return {"dry_run": True, "files": planned}
        for item in planned:
            text = self._get(item["url"], timeout=300).text
            cleaned = "\n".join(line.rstrip() for line in text.splitlines() if line.strip())
            with open(item["save_as"], "w", encoding="utf-8") as fh:
                fh.write(cleaned + "\n")
        return {"dry_run": False, "files": planned}
