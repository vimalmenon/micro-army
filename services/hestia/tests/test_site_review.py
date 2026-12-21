import asyncio
from functools import partial
from unittest.mock import AsyncMock

import httpx
import pytest
import site_review as review

SITE = "home.completeautomate.com"
ROOT = review.SITES[SITE]
ROBOTS = ROOT + "robots.txt"


def test_extract_page_data():
    html = """
        <!doctype html><head><title> My <em>Garden</em> </title>
        <meta name="description" content=" Grow things. ">
        <meta property="og:title" content="Garden">
        <meta property="og:type" content="website">
        <meta name="viewport" content="width=device-width">
        <link rel="canonical" href="/garden">
        <link rel="alternate stylesheet" href="/garden.css">
        <style>not visible</style><script>not visible</script><script src="more.js"></script>
        </head><body><h1> Grow <em>herbs</em> </h1><h2> In <span>pots</span> </h2>
        <p>Use <strong>good</strong> soil.</p>
        <a href="../services/#one">Services</a> <a href="/services/#two">again</a>
        <a href="https://HOME.COMPLETEAUTOMATE.COM/services/#three">Services</a>
        <a href="//example.com/garden#here">Elsewhere</a>
        <a href="mailto:hi@example.com">Email</a>
        <img src="a"><img src="b" alt="  "><img src="c" alt="Herbs">
        <noscript>not visible <span>still hidden</span></noscript>
        </body>
    """
    assert review.extract_page_data(html, ROOT + "garden/index.html") == {
        "url": ROOT + "garden/index.html",
        "title": "My Garden",
        "meta_description": "Grow things.",
        "h1": ["Grow herbs"],
        "h2": ["In pots"],
        "heading_outline": [
            {"level": 1, "text": "Grow herbs"},
            {"level": 2, "text": "In pots"},
        ],
        "word_count": 12,
        "internal_links": 3,
        "external_links": 1,
        "images_missing_alt": 2,
        "canonical": "/garden",
        "og_tags": {"og:title": "Garden", "og:type": "website"},
        "viewport": "width=device-width",
        "has_viewport": True,
        "script_count": 2,
        "stylesheet_count": 1,
        "links": [
            ROOT + "services/",
            "https://example.com/garden",
        ],
    }


def test_malformed_html_keeps_parseable_evidence():
    data = review.extract_page_data(
        '<![bad]><h1>Still <em>here</em><a href="https://[invalid">', ROOT
    )
    assert data["h1"] == ["Still here"]
    assert data["links"] == []
    assert not data["has_viewport"]


def _stub_fetch(monkeypatch, responses):
    async def fetch(url):
        response = responses[url]
        if isinstance(response, Exception):
            raise response
        return response, url

    stub = AsyncMock(side_effect=fetch)
    monkeypatch.setattr(review, "fetch_url", stub)
    return stub


def test_crawl_is_breadth_first_and_skips_disallowed_or_failed_pages(monkeypatch):
    fetch = _stub_fetch(
        monkeypatch,
        {
            ROBOTS: "User-agent: *\nDisallow: /private",
            ROOT: """
                <a href="/services/#intro">Services</a><a href="/offline">Offline</a>
                <a href="/private">Private</a><a href="https://example.com">External</a>
                <a href="/about">About</a><a href="/services/#more">More services</a>
            """,
            ROOT + "services/": '<a href="/pricing">Pricing</a>',
            ROOT + "offline": review.SiteFetchError("404"),
            ROOT + "about": '<a href="/">Home</a>',
            ROOT + "pricing": "<h1>Pricing</h1>",
        },
    )
    pages = asyncio.run(review.crawl_site(SITE))
    assert [p["url"] for p in pages] == [
        ROOT,
        ROOT + "services/",
        ROOT + "about",
        ROOT + "pricing",
    ]
    assert [call.args[0] for call in fetch.await_args_list] == [
        ROBOTS,
        ROOT,
        ROOT + "services/",
        ROOT + "offline",
        ROOT + "about",
        ROOT + "pricing",
    ]


@pytest.mark.parametrize(
    "robots", [review.SiteFetchError("404"), "<html>Not robots</html>"]
)
def test_crawl_allows_missing_or_html_robots_and_caps_pages(monkeypatch, robots):
    urls = [ROOT + str(i) for i in range(15)]
    fetch = _stub_fetch(
        monkeypatch,
        {
            ROBOTS: robots,
            ROOT: "".join(f'<a href="{url}">Page</a>' for url in urls),
            **dict.fromkeys(urls, "<h1>Page</h1>"),
        },
    )
    pages = asyncio.run(review.crawl_site(SITE))
    assert len(pages) == review.MAX_PAGES == 12
    assert [p["url"] for p in pages] == [ROOT, *urls[:11]]
    assert fetch.await_count == 13


@pytest.mark.parametrize(
    ("robots", "root", "message"),
    [
        ("User-agent: *\nDisallow: /", None, "root disallowed by robots.txt"),
        ("", review.SiteFetchError("503"), "503"),
        ("", " \n", "empty page"),
    ],
)
def test_crawl_requires_root(monkeypatch, robots, root, message):
    fetch = _stub_fetch(
        monkeypatch, {ROBOTS: robots} if root is None else {ROBOTS: robots, ROOT: root}
    )
    with pytest.raises(review.SiteFetchError, match=message):
        asyncio.run(review.crawl_site(SITE))
    assert fetch.await_count == (1 if root is None else 2)


def test_crawl_rejects_unknown_site_before_fetching(monkeypatch):
    fetch = _stub_fetch(monkeypatch, {})
    with pytest.raises(review.UnsupportedSiteError):
        asyncio.run(review.crawl_site("example.com"))
    fetch.assert_not_awaited()


def test_fetch_url_follows_same_host_redirect_and_wraps_failures(monkeypatch):
    def respond(request):
        assert request.headers["User-Agent"] == review.USER_AGENT
        assert request.url.host == SITE
        match request.url.path:
            case "/":
                return httpx.Response(302, headers={"Location": "/landing"})
            case "/landing":
                return httpx.Response(200, text="Welcome")
            case "/external":
                return httpx.Response(302, headers={"Location": "https://example.com/"})
            case "/offline":
                raise httpx.ConnectError("offline")
            case _:
                return httpx.Response(404)

    monkeypatch.setattr(
        review.httpx,
        "AsyncClient",
        partial(httpx.AsyncClient, transport=httpx.MockTransport(respond)),
    )
    assert asyncio.run(review.fetch_url(ROOT)) == ("Welcome", ROOT + "landing")
    for path, message in (
        ("missing", "404"),
        ("offline", "offline"),
        ("external", "off-site redirect"),
    ):
        with pytest.raises(review.SiteFetchError, match=message):
            asyncio.run(review.fetch_url(ROOT + path))


def test_crawl_does_not_request_robots_disallowed_redirect_targets(monkeypatch):
    def respond(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private")
        assert request.url.path == "/"
        return httpx.Response(302, headers={"Location": "/private"})

    monkeypatch.setattr(
        review.httpx,
        "AsyncClient",
        partial(httpx.AsyncClient, transport=httpx.MockTransport(respond)),
    )
    with pytest.raises(review.SiteFetchError, match="disallowed by robots.txt"):
        asyncio.run(review.crawl_site(SITE))
