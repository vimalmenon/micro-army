"""Build a masked, read-only browser view of Infisical secrets."""

import re

import infisical_client

MASK = "••••••••"
_TEMPLATE_KEY_RE = re.compile(r'(index \. "([^"]+)")')


def mask_value(value: str) -> str:
    """Return a fixed-length mask without exposing the original value."""
    return MASK


def parse_template_keys(crd: dict) -> list[str]:
    """Extract Infisical keys referenced by an InfisicalSecret template."""
    template = (
        crd.get("spec", {})
        .get("managedSecretReference", {})
        .get("template", {})
    )
    data = template.get("data", {}) if isinstance(template, dict) else {}
    keys = []
    for value in data.values():
        if isinstance(value, str):
            match = _TEMPLATE_KEY_RE.search(value)
            if match:
                keys.append(match.group(2))
    return keys


def build_usage_map(crds: list[dict]) -> dict[str, list[dict]]:
    """Map Infisical keys or paths to consuming Kubernetes Secrets."""
    usage_map: dict[str, list[dict]] = {}

    for crd in crds:
        spec = crd.get("spec", {})
        managed = spec.get("managedSecretReference", {})
        authentication = spec.get("authentication", {})
        kubernetes_auth = authentication.get("kubernetesAuth", {})
        secrets_scope = kubernetes_auth.get("secretsScope", {})

        consumer = {
            "namespace": managed.get("secretNamespace", ""),
            "secret": managed.get("secretName", ""),
        }
        keys = parse_template_keys(crd)
        if not keys:
            path = secrets_scope.get("secretsPath", "/")
            usage_map.setdefault(path, []).append(consumer)
        else:
            for key in keys:
                usage_map.setdefault(key, []).append(consumer)

    return usage_map


def list_secrets_browser() -> dict:
    """Return masked secrets with usage metadata and path totals."""
    secrets = infisical_client.list_all_secrets()
    usage_map = build_usage_map(infisical_client.list_secret_crds())
    items = []

    for secret in secrets:
        key = secret.get("secretKey", "")
        path = secret.get("secretPath", "")
        value = secret.get("secretValue", "")
        try:
            version = int(secret.get("version", 0))
        except (TypeError, ValueError):
            version = 0

        used_by = []
        seen = set()
        for consumer in usage_map.get(key, []) + usage_map.get(path, []):
            identity = (consumer.get("namespace", ""), consumer.get("secret", ""))
            if identity not in seen:
                seen.add(identity)
                used_by.append(
                    {
                        "namespace": identity[0],
                        "secret": identity[1],
                    }
                )

        items.append(
            {
                "key": key,
                "path": path,
                "type": secret.get("type", ""),
                "version": version,
                "updated_at": secret.get("updatedAt", ""),
                "comment": secret.get("secretComment") or "",
                "masked_value": mask_value(value),
                "value_length": len(value) if isinstance(value, str) else 0,
                "used_by": used_by,
            }
        )

    items.sort(key=lambda item: (item["path"], item["key"]))
    by_path: dict[str, int] = {}
    for item in items:
        by_path[item["path"]] = by_path.get(item["path"], 0) + 1

    return {
        "secrets": items,
        "count": len(items),
        "by_path": dict(sorted(by_path.items())),
    }
