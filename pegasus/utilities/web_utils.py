"""WebUtils: fetch pages, list links and download text files.

Consolidates web/scraper.py (archive.org .txt scraper), the
download_cleaned_text_file helper it relied on, and the file-name cleanup it
did inline.

Network access is limited to an allowlist of hosts (``BECK_WEB_ALLOWLIST``,
comma separated; default: archive.org and huggingface.co), because a Pyro5
method that fetches any URL would let any caller on the network use the host
as a proxy.

Merged with Gideon's WebScraperUtility (Luther, 2026-11-27):

* Redirects are followed one hop at a time and every hop is checked against
  the allowlist. ``requests`` followed redirects silently, so an allowlisted
  page that redirected elsewhere bypassed the allowlist.
* ``fetch_clean_text`` returns the page title and readable text with
  scripts, styles and markup removed (Gideon's fetch_page_text, without
  BeautifulSoup); RagService.ingest_url builds on it.
* hf.co is in the default allowlist because Hugging Face file downloads
  redirect to its CDN (cas-bridge.xethub.hf.co).

Author: Beck (Claude, Claude Code), 2026-11-26.
"""

from __future__ import annotations

import html.parser
import os
import re
import urllib.parse

from pegasus.common import BeckService, expose, paths, service_method

DEFAULT_ALLOWLIST = "archive.org,huggingface.co,datasets-server.huggingface.co,hf.co"
MAX_REDIRECTS = 5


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


def safe_get(url: str, timeout: float = 60.0, stream: bool = False, headers: dict | None = None):
    """GET an allowlisted URL, checking every redirect hop against the allowlist."""
    import requests

    current = check_url(url)
    origin = urllib.parse.urlparse(current).hostname
    for _ in range(MAX_REDIRECTS + 1):
        same_host = urllib.parse.urlparse(current).hostname == origin
        # credentials (Authorization) only go to the host they were meant for, as requests does
        hop_headers = dict(headers or {}) if same_host else {k: v for k, v in (headers or {}).items()
                                                               if k.lower() != "authorization"}
        resp = requests.get(current, timeout=timeout, stream=stream, headers=hop_headers, allow_redirects=False)
        if resp.is_redirect or resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("Location")
            resp.close()
            if not location:
                break
            current = check_url(urllib.parse.urljoin(current, location))
            continue
        resp.raise_for_status()
        return resp
    raise PermissionError(f"[url_not_allowed] more than {MAX_REDIRECTS} redirects from {url}")


class _TextParser(html.parser.HTMLParser):
    """Readable text and <title> from HTML, skipping script/style/noscript/template content."""

    SKIP = {"script", "style", "noscript", "template", "svg"}
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "pre"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._skip:
            return
        if self._in_title:
            self.title += data
        else:
            self.parts.append(data)


def html_to_text(page_html: str) -> tuple[str, str]:
    """(title, text) with whitespace normalised and blank-line runs collapsed."""
    parser = _TextParser()
    parser.feed(page_html)
    text = "".join(parser.parts).replace("\r", "")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return " ".join(parser.title.split()), text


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
        return safe_get(url, timeout=timeout)

    @service_method(risk="read", open_world=True)
    def fetch_clean_text(self, url: str, max_chars: int = 200_000) -> dict:
        """GET an allowlisted page and return its title and readable text (HTML markup, scripts and styles removed)."""
        resp = self._get(url)
        ctype = resp.headers.get("Content-Type", "")
        title, text = html_to_text(resp.text) if "html" in ctype or resp.text.lstrip().startswith("<") \
            else ("", resp.text.strip())
        return {"url": url, "final_url": resp.url, "title": title, "chars": len(text),
                "truncated": len(text) > max_chars, "text": text[:max_chars]}

    @service_method(risk="read", open_world=True)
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
