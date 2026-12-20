from pathlib import Path

import yaml


def test_disk_hygiene_cronjob_manifest():
    root = Path(__file__).resolve().parents[3]
    path = root / "k8s/microservices/hermes-disk-hygiene-cronjob.yaml"
    raw_manifest = path.read_text(encoding="utf-8")
    manifest = yaml.safe_load(raw_manifest)

    assert "apt 7.0GB" in raw_manifest
    assert "npm 2.9GB" in raw_manifest
    assert "uv 1.8GB" in raw_manifest
    assert "backup zips 2.1GB" in raw_manifest
    assert "old tools 1.6GB" in raw_manifest
    assert "93% -> 66%" in raw_manifest

    assert manifest["apiVersion"] == "batch/v1"
    assert manifest["kind"] == "CronJob"
    metadata = manifest["metadata"]
    assert metadata["name"] == "hermes-disk-hygiene"
    assert metadata["namespace"] == "microservices"
    assert metadata["labels"]["app"] == "hermes-disk-hygiene"

    spec = manifest["spec"]
    assert spec["schedule"] == "*/15 * * * *"  # Arachne's cadence
    template = spec["jobTemplate"]["spec"]["template"]
    assert template["metadata"]["labels"]["app"] == "hermes-disk-hygiene"
    pod = template["spec"]
    assert pod["restartPolicy"] == "Never"
    containers = pod["containers"]
    assert isinstance(containers, list) and containers
    dispatch = containers[0]
    assert isinstance(dispatch, dict)
    assert dispatch["name"] == "dispatch"
    assert dispatch["image"] == "curlimages/curl:8.9.1"
    shell, flag, script = dispatch["command"]
    assert (shell, flag) == ("/bin/sh", "-c")
    assert "curl " in script
    assert script.count("-X POST") == 2
    assert (
        "-X POST http://hermes.microservices.svc.cluster.local:8000/disk-hygiene"
        in script
    )
    assert (
        "-X POST http://hermes.microservices.svc.cluster.local:8000/root-disk" in script
    )
    assert "/internal/disk-hygiene" not in script
