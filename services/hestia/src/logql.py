"""LogQL builder — turn a natural-language question into a Loki query."""

SERVICE_NAMES = [
    "angelos",
    "arachne",
    "athena",
    "atlas",
    "clio",
    "helios",
    "hermes",
    "hestia",
    "iris",
    "orpheus",
    "pythia",
    "knowledge-manager",
]

_ERROR_TOKENS = (
    "error",
    "errors",
    "failed",
    "fail",
    "crash",
    "panic",
    "exception",
    "500",
    "502",
    "503",
)

# Line filter matching any error-ish message (regex).
_ERROR_FILTER = r'|~ "(?i)error|failed|crash|panic|exception|traceback"'

# k8s app labels that differ from the service's common name.
_APP_LABELS = {"pythia": "pythia-api"}

# k8s namespaces that differ from the default "microservices".
_NAMESPACES = {"athena": "athena"}


def build_logql(question: str) -> str:
    """Build a valid LogQL instant query from a question (v1 heuristic).

    Picks a `{namespace="microservices"}` stream selector, narrows it to a known
    service's `app` label when the question names one, and appends an error
    line filter when the question implies errors.
    """
    lowered = question.lower()

    app: str | None = None
    for name in SERVICE_NAMES:
        if name in lowered:
            app = name
            break

    if app:
        label = _APP_LABELS.get(app, app)
        namespace = _NAMESPACES.get(app, "microservices")
        selector = f'{{namespace="{namespace}", app="{label}"}}'
    else:
        selector = '{namespace="microservices"}'

    if any(token in lowered for token in _ERROR_TOKENS):
        return f"{selector} {_ERROR_FILTER}"

    return selector