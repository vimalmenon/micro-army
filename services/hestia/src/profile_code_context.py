"""Repository and coding context for Apollo's active scope profile."""

import os
from collections.abc import Iterable

from title_prefix import parse_profile_tag

PROFILE_CODE_CONTEXTS = {
    "admin": {
        "label": "Admin",
        "repos": ("web", "micro-army"),
        "app_paths": ("web/apps/admin/src", "micro-army/services"),
        "primary_repo": "web",
        "conventions": (
            "Admin profile: React/TypeScript admin console in web/apps/admin/src using shared UI "
            "primitives, mobile-first 375px layout with no horizontal scroll, >=44px touch targets, "
            "WCAG AA semantics/keyboard/ARIA and shared-component reuse.",
            "Admin profile: FastAPI services in micro-army/services/*/src with pytest tests, "
            ">=70% coverage on changed code, typed boundaries and reversible changes.",
        ),
    },
    "vimalmenon": {
        "label": "Vimal Menon",
        "repos": ("web",),
        "app_paths": ("web/apps/vimalmenon/src",),
        "primary_repo": "web",
        "conventions": (
            "Vimal Menon profile: Next.js App Router site in web/apps/vimalmenon/src "
            "(pages, components, contexts, styling/theme tokens) with TypeScript strictness, "
            "responsive static-export layout, accessibility and theme/SEO conventions.",
        ),
    },
    "completeautomate": {
        "label": "Complete Automate",
        "repos": ("web",),
        "app_paths": ("web/apps/completeautomate/src",),
        "primary_repo": "web",
        "conventions": (
            "Complete Automate profile: marketing Next.js site in web/apps/completeautomate/src "
            "(pages, components, shared theme, Jest tests) with responsive layout, marketing "
            "content quality, accessibility/contrast and snapshot/metadata conventions.",
        ),
    },
}

_FALLBACK_CONTEXT = {
    "repos": ("micro-army", "web"),
    "app_paths": ("web/apps", "micro-army/services"),
    "primary_repo": None,
    "conventions": (
        "Profile context unavailable: use the shared repository standards and UI/mobile/accessibility rules.",
    ),
}


def profile_code_context(
    profile: str | None,
    *,
    label: str | None = None,
    scope_text: str = "",
    in_scope: list[str] | None = None,
    out_of_scope: list[str] | None = None,
) -> dict:
    profile = (profile or "").strip().lower() or None
    context = PROFILE_CODE_CONTEXTS.get(profile or "", _FALLBACK_CONTEXT)
    return {
        **context,
        "profile": profile,
        "label": label or context.get("label") or profile or "All profiles",
        "scope_text": scope_text,
        "in_scope": list(in_scope or []),
        "out_of_scope": list(out_of_scope or []),
    }


def story_profile(title: str, labels: Iterable[str] | None = None) -> str | None:
    tag = parse_profile_tag(title)
    if tag:
        return tag
    for label in labels or ():
        if isinstance(label, str):
            prefix, _, value = label.strip().lower().partition(":")
            if prefix == "profile" and value.strip():
                return value.strip()
    return None


def _path_repo(path: str) -> str | None:
    head, _, tail = path.partition("/")
    if head in _FALLBACK_CONTEXT["repos"]:
        return head
    if head == "services":
        return "micro-army"
    if head == "apps" and tail.partition("/")[0] in PROFILE_CODE_CONTEXTS:
        return "web"
    return None


def resolve_affected_files(
    files: Iterable[str], context: dict, *, repo_root: str | None = None
) -> dict:
    affected_files: list[str] = []
    violations: list[str] = []
    repos = context["repos"]
    root = os.path.abspath(repo_root) if repo_root else None
    for raw in files:
        value = str(raw).strip()
        if not value:
            continue
        path = os.path.normpath(value)
        if os.path.isabs(path):
            if root and os.path.commonpath((root, path)) == root:
                path = os.path.relpath(path, root)
            else:
                path = path.lstrip("/")
                if root and not _path_repo(path):
                    violations.append(str(raw))
                    continue
        if path == ".":
            continue
        repo = _path_repo(path) or context["primary_repo"]
        if path == ".." or path.startswith("../") or (repo and repo not in repos):
            violations.append(str(raw))
            continue
        normalized = path if not repo or path.partition("/")[0] == repo else f"{repo}/{path}"
        app_paths = tuple(context.get("app_paths") or ())
        known_app = next(
            (
                prefix
                for prefix in (
                    "web/apps/admin/src",
                    "web/apps/vimalmenon/src",
                    "web/apps/completeautomate/src",
                )
                if normalized == prefix or normalized.startswith(prefix + "/")
            ),
            None,
        )
        if known_app and app_paths and not any(
            known_app == allowed or known_app.startswith(allowed + "/")
            for allowed in app_paths
        ):
            violations.append(str(raw))
            continue
        affected_files.append(normalized)

    return {
        "affected_files": list(dict.fromkeys(affected_files)),
        "violations": list(dict.fromkeys(violations)),
        "repo_roots": {
            repo: os.path.join(repo_root, repo) if repo_root else None for repo in repos
        },
    }


def format_profile_context_prompt(context: dict) -> str:
    lines = [
        f"Active profile: {context['label']} ({context['profile'] or 'none'})",
        f"Repositories: {', '.join(context['repos'])}",
        f"App paths: {', '.join(context['app_paths'])}",
        "Profile conventions/standards:",
        *(f"- {rule}" for rule in context["conventions"]),
    ]
    for key, label in (
        ("scope_text", "Profile scope"),
        ("in_scope", "In scope"),
        ("out_of_scope", "Out of scope"),
        ("focus", "Current focus"),
        ("focus_feature", "Focus feature"),
    ):
        value = context.get(key)
        if value:
            text = ", ".join(value) if isinstance(value, list) else value
            lines.append(f"{label}: {text}")
    return "\n".join(lines)
