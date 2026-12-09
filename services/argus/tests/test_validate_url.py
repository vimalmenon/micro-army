from screenshot import validate_url


def test_accepts_public_http_url():
    assert validate_url("https://example.com/page") == "https://example.com/page"


def test_accepts_http():
    assert validate_url("http://example.com") == "http://example.com"


def test_rejects_non_http_scheme():
    for bad in ("ftp://example.com", "file:///etc/passwd", "javascript:alert(1)"):
        try:
            validate_url(bad)
            assert False, f"expected {bad!r} to be rejected"
        except ValueError:
            pass


def test_rejects_loopback_and_private_hosts():
    for bad in (
        "http://localhost:8080",
        "http://127.0.0.1",
        "http://10.0.0.5",
        "http://192.168.1.1",
        "http://172.16.0.1",
        "http://[::1]",
    ):
        try:
            validate_url(bad)
            assert False, f"expected {bad!r} to be rejected"
        except ValueError:
            pass


def test_rejects_empty():
    try:
        validate_url("")
        assert False, "expected empty url to be rejected"
    except ValueError:
        pass
