import json
from pathlib import Path


def test_dockerfile():
    text = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text(
        encoding="utf-8"
    )
    assert ":latest" not in text

    lines = text.splitlines()
    stages = [line.split() for line in lines if line.startswith("FROM ")]
    assert len(stages) == 2
    for stage in stages:
        assert stage[1:3] == ["--platform=linux/arm64", "python:3.13.1-slim"]

    assert "ENV SERVICE_PORT=8000" in lines
    assert "EXPOSE 8000" in lines
    assert "COPY shared/ ./shared/" in lines
    assert "COPY services/agora/src/ ./src/" in lines

    (cmd,) = [line.removeprefix("CMD ") for line in lines if line.startswith("CMD ")]
    shell, flag, command = json.loads(cmd)
    assert (shell, flag) == ("sh", "-c")
    assert "uvicorn src.main:app" in command
    assert "0.0.0.0" in command
    assert '--port "$SERVICE_PORT"' in command
