import os
import tempfile

from registry import load_upstreams

_SEEDED_PATH = os.path.join(os.path.dirname(__file__), "..", "src", "upstreams.yaml")


def _write(text: str) -> str:
    fd, path = tempfile.mkstemp(suffix=".yaml")
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    return path


def test_load_upstreams_parses():
    path = _write(
        "upstreams:\n  - name: clio\n    base_url: http://clio:8000\n    timeout: 10\n"
    )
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


def test_load_upstreams_loads_exactly_three_seeded_upstreams():
    reg = load_upstreams(_SEEDED_PATH)
    assert len(reg) == 3
    assert set(reg) == {"clio", "grafana", "github"}


def test_load_seeded_upstreams_yaml():
    reg = load_upstreams(os.path.abspath(_SEEDED_PATH))
    assert len(reg) == 3
    assert set(reg) == {"clio", "grafana", "github"}
    for upstream in reg.values():
        assert isinstance(upstream.base_url, str) and upstream.base_url
        assert upstream.auth == "none"
        assert upstream.timeout > 0


def test_load_upstreams_accepts_a_fourth_upstream():
    with open(_SEEDED_PATH, encoding="utf-8") as fh:
        seeded = fh.read()
    fourth = (
        "  - name: hestia\n"
        "    base_url: http://hestia.microservices.svc.cluster.local:8000\n"
        "    timeout: 10\n"
    )
    path = _write(seeded.replace("\nrate_limits:", fourth + "\nrate_limits:", 1))
    try:
        reg = load_upstreams(path)
    finally:
        os.unlink(path)

    assert len(reg) == 4
    assert set(reg) == {"clio", "grafana", "github", "hestia"}
    upstream = reg["hestia"]
    assert upstream.name == "hestia"
    assert upstream.base_url == "http://hestia.microservices.svc.cluster.local:8000"
    assert upstream.auth == "none"
    assert upstream.timeout == 10.0
