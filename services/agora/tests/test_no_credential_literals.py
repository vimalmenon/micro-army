import os
from pathlib import Path

import pytest


@pytest.mark.parametrize("literal", ["client_secret", "api_key"])
def test_no_credential_literals(literal):
    src = Path(os.path.join(os.path.dirname(__file__), "..", "src"))
    hits = []

    for path in sorted(src.rglob("*")):
        relative_path = path.relative_to(src)
        if path.suffix == ".pyc" or "__pycache__" in relative_path.parts:
            continue
        if not path.is_file():
            continue

        with path.open(encoding="utf-8", errors="ignore") as source:
            for line_no, line in enumerate(source, start=1):
                if literal in line:
                    hits.append((relative_path.as_posix(), line_no))

    assert not hits, f"credential literal '{literal}' found in Agora src: {hits}"
