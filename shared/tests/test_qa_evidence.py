import pytest

from qa_evidence import is_http_url


@pytest.mark.parametrize(
    "value",
    [
        "http://ci.example.com/42",
        "https://ci.example.com/runs/42?x=1",
        "http://localhost:8080/evidence",
        "https://example.com",
    ],
)
def test_accepts_http_and_https_evidence_urls(value: str) -> None:
    assert is_http_url(value) is True


@pytest.mark.parametrize(
    "value",
    [
        "",
        "ftp://ci.example.com/42",
        "/runs/42",
        "https://ci.example.com/42 ",
        "https://ci.example.com/42\n",
        "https://ci.example.com:",
        "http://example.com:0/evidence",
        "http://example.com:notaport/evidence",
    ],
)
def test_rejects_invalid_evidence_urls(value: str) -> None:
    assert is_http_url(value) is False
