import os
import tempfile

from registry import load_upstreams


def _write(text: str) -> str:
    fd, path = tempfile.mkstemp(suffix=".yaml")
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    return path


def test_load_upstreams_parses():
    path = _write("upstreams:\n  - name: clio\n    base_url: http://clio:8000\n    timeout: 10\n")
    reg = load_upstreams(path)
    assert "clio" in reg
    assert reg["clio"].base_url == "http://clio:8000"
    assert reg["clio"].timeout == 10.0


def test_load_upstreams_rejects_missing_name():
    path = _write("upstreams:\n  - base_url: http://x\n")
    try:
        load_upstreams(path)
        assert False, "expected ValueError"
    except ValueError:
        pass


def test_load_upstreams_rejects_missing_base_url():
    path = _write("upstreams:\n  - name: clio\n")
    try:
        load_upstreams(path)
        assert False, "expected ValueError"
    except ValueError:
        pass
