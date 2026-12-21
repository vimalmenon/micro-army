"""Bounded HTML crawls for the sites Hestia reviews."""

import logging
import re
from collections import deque
from contextvars import ContextVar
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

logger = logging.getLogger(__name__)

SITES = {
    "home.completeautomate.com": "https://home.completeautomate.com/",
    "vimalmenon.com": "https://vimalmenon.com/",
}
MAX_PAGES = 12
REQUEST_TIMEOUT = 10.0
USER_AGENT = "CompleteAutomateSiteReview/1.0 (+https://completeautomate.com)"
# Carry crawl rules into httpx's redirect hooks without sharing them across crawls.
_crawl_robots: ContextVar[RobotFileParser | None] = ContextVar(
    "site_review_robots", default=None
)


class SiteFetchError(RuntimeError):
    pass


class UnsupportedSiteError(ValueError):
    pass


def _web_url(base: str, href: str) -> str:
    try:
        parts = urlsplit(urljoin(base, href.strip()))
        if parts.scheme in ("http", "https") and parts.hostname:
            credentials, separator, host = parts.netloc.rpartition("@")
            return parts._replace(
                netloc=credentials + separator + host.lower(),
                path=parts.path or "/",
                fragment="",
            ).geturl()
    except ValueError:
        pass
    return ""


def _clean_text(value: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", "", value)).split())


class _PageParser(HTMLParser):
    _hidden_tags = {"script", "style", "noscript"}
    _block_tags = {
        "address",
        "article",
        "aside",
        "blockquote",
        "br",
        "dd",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "td",
        "th",
        "tr",
        "ul",
    }

    def __init__(self, url: str):
        super().__init__()
        self.url = url
        self.host = urlsplit(_web_url("", url)).hostname
        self.visible: list[str] = []
        self.links: dict[str, None] = {}
        self.hidden: list[str] = []
        self.capture = ""
        self.text: list[str] = []
        self.data = {
            "url": url,
            "title": "",
            "meta_description": "",
            "h1": [],
            "h2": [],
            "heading_outline": [],
            "internal_links": 0,
            "external_links": 0,
            "images_missing_alt": 0,
            "canonical": "",
            "og_tags": {},
            "viewport": "",
            "script_count": 0,
            "stylesheet_count": 0,
        }

    def parse_html_declaration(self, i):
        # Treat malformed/foreign marked sections as bogus HTML comments.
        if self.rawdata.startswith("<![", i):
            return self.parse_bogus_comment(i)
        return super().parse_html_declaration(i)

    def _finish_capture(self):
        if not self.capture:
            return
        text = _clean_text("".join(self.text))
        if self.capture == "title":
            self.data["title"] = text
        else:
            self.data[self.capture].append(text)
            self.data["heading_outline"].append(
                {"level": int(self.capture[1]), "text": text}
            )
        self.capture = ""
        self.text.clear()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script":
            self.data["script_count"] += 1
        if tag in self._hidden_tags:
            self.hidden.append(tag)
        if not self.hidden and tag in self._block_tags:
            self.visible.append(" ")
        if not self.hidden and tag in ("title", "h1", "h2"):
            self._finish_capture()
            self.capture = tag
        elif tag == "a" and attrs.get("href") is not None:
            href = _web_url(self.url, attrs["href"])
            if href:
                kind = (
                    "internal_links"
                    if urlsplit(href).hostname == self.host
                    else "external_links"
                )
                self.data[kind] += 1
                self.links[href] = None
        elif tag == "img" and not (attrs.get("alt") or "").strip():
            self.data["images_missing_alt"] += 1
        elif tag == "link":
            rel = (attrs.get("rel") or "").lower().split()
            if "canonical" in rel:
                self.data["canonical"] = (attrs.get("href") or "").strip()
            if "stylesheet" in rel:
                self.data["stylesheet_count"] += 1
        elif tag == "meta":
            name = (attrs.get("name") or "").lower()
            prop = (attrs.get("property") or "").lower()
            content = (attrs.get("content") or "").strip()
            if name == "description":
                self.data["meta_description"] = content
            if name == "viewport":
                self.data["viewport"] = content
            if prop.startswith("og:"):
                self.data["og_tags"][prop] = content

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
            return
        if tag == self.capture:
            self._finish_capture()
        if tag in self._block_tags:
            self.visible.append(" ")

    def handle_data(self, data):
        if self.hidden:
            return
        if self.capture:
            self.text.append(data)
        if self.capture != "title":
            self.visible.append(data)


def extract_page_data(html: str, url: str) -> dict:
    parser = _PageParser(url)
    try:
        parser.feed(html)
        parser.close()
    except ValueError as exc:
        logger.warning("could not fully parse HTML at %s: %s", url, exc)
    parser._finish_capture()
    return {
        **parser.data,
        "word_count": len("".join(parser.visible).split()),
        "has_viewport": bool(parser.data["viewport"]),
        "links": list(parser.links),
    }


async def fetch_url(url: str) -> tuple[str, str]:
    host = urlsplit(_web_url("", url)).hostname

    async def check_request(request: httpx.Request) -> None:
        if request.url.scheme not in ("http", "https") or request.url.host != host:
            raise SiteFetchError(f"off-site redirect while fetching {url}")
        if not _robots_allows(_crawl_robots.get(), str(request.url)):
            raise SiteFetchError(f"{request.url} disallowed by robots.txt")

    try:
        async with httpx.AsyncClient(
            timeout=REQUEST_TIMEOUT,
            follow_redirects=True,
            event_hooks={"request": [check_request]},
        ) as client:
            response = await client.get(url, headers={"User-Agent": USER_AGENT})
            response.raise_for_status()
            return response.text, str(response.url)
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise SiteFetchError(f"could not fetch {url}: {exc}") from exc


async def _fetch_robots(root: str) -> RobotFileParser | None:
    url = urljoin(root, "/robots.txt")
    try:
        text, _ = await fetch_url(url)
    except SiteFetchError:
        return None
    if text.lstrip("\ufeff \t\r\n").startswith("<"):
        return None
    robots = RobotFileParser(url)
    robots.parse(text.removeprefix("\ufeff").splitlines())
    return robots


def _robots_allows(robots: RobotFileParser | None, url: str) -> bool:
    return robots is None or robots.can_fetch(USER_AGENT, url)


async def crawl_site(site: str) -> list[dict]:
    if site not in SITES:
        raise UnsupportedSiteError(f"unsupported site: {site}")
    root = SITES[site]
    robots = await _fetch_robots(root)
    if not _robots_allows(robots, root):
        raise SiteFetchError("root disallowed by robots.txt")

    queue = deque([root])
    visited: set[str] = set()
    pages = []
    while queue and len(pages) < MAX_PAGES:
        url = queue.popleft()
        if url in visited:
            continue
        visited.add(url)
        token = _crawl_robots.set(robots)
        try:
            html, final = await fetch_url(url)
            final = _web_url(url, final)
            if urlsplit(final).hostname != site:
                raise SiteFetchError(f"off-site redirect while fetching {url}")
            if not _robots_allows(robots, final):
                page = "root" if url == root else final
                raise SiteFetchError(f"{page} disallowed by robots.txt")
            if not html.strip():
                raise SiteFetchError(f"empty page at {url}")
        except SiteFetchError:
            if url == root:
                raise
            continue
        finally:
            _crawl_robots.reset(token)
        if final != url and final in visited:
            continue
        visited.add(final)
        page = extract_page_data(html, final)
        pages.append(page)
        queue.extend(
            link
            for link in page["links"]
            if link not in visited
            and urlsplit(link).hostname == site
            and _robots_allows(robots, link)
        )
    if not pages:
        raise SiteFetchError("no pages fetched")
    return pages
