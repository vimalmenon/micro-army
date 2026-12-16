import re
from pathlib import Path


def test_no_linear_client_import_in_hot_paths():
    src = Path(__file__).resolve().parents[1] / "src"
    allowed = {"linear_client.py", "linear_importer.py", "issue_client.py"}
    direct_import = re.compile(
        r"(^|\n)\s*(from\s+linear_client\s+import|import\s+linear_client)"
    )

    for path in sorted(src.rglob("*.py")):
        if path.relative_to(src).as_posix() in allowed:
            continue
        source = path.read_text(encoding="utf-8")
        match = direct_import.search(source)
        if match:
            line = source.count("\n", 0, match.start(2)) + 1
            raise AssertionError(
                f"{path}:{line}: import issue_client instead of linear_client"
            )
