"""Schedule and command assertions for the Hermes disk hygiene CronJob."""

import re
from pathlib import Path

import yaml


def _load_cronjob() -> tuple[str, dict]:
    root = Path(__file__).resolve().parents[3]
    path = root / "k8s/microservices/hermes-disk-hygiene-cronjob.yaml"
    text = path.read_text(encoding="utf-8")
    return text, yaml.safe_load(text)


def test_disk_hygiene_cronjob_schedule_matches_arachne_cadence():
    _, manifest = _load_cronjob()

    assert manifest["apiVersion"] == "batch/v1"
    assert manifest["kind"] == "CronJob"
    spec = manifest["spec"]
    assert spec["schedule"] == "*/15 * * * *"
    assert manifest["metadata"]["namespace"] == "microservices"


def test_disk_hygiene_cronjob_invokes_cleanup_and_root_disk_check():
    _, manifest = _load_cronjob()

    containers = (
        manifest["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"]
    )
    assert containers
    command = containers[0]["command"]
    assert command[:2] == ["/bin/sh", "-c"]
    script = command[2]

    urls = re.findall(r"https?://[^\s\"']+", script)
    assert any("disk-hygiene" in url for url in urls), script
    assert any(
        "root-disk" in url or "disk-check" in url or "disk_check" in url
        for url in urls
    ), script
    assert len(re.findall(r"\bcurl\b", script)) >= 2
    assert "POST" in script


def test_disk_hygiene_cronjob_runs_both_in_same_job():
    _, manifest = _load_cronjob()

    pod_spec = manifest["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    containers = pod_spec["containers"]
    assert containers[0]["name"] == "dispatch"
    assert pod_spec["restartPolicy"] == "Never"
    assert manifest["spec"]["concurrencyPolicy"] == "Forbid"
