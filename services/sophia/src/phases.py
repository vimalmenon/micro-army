"""Phased content pipeline — ordered phases + transition guards."""

PHASES = ["idea", "research", "outline", "draft", "revise", "ready", "done"]

_PHASE_INDEX = {p: i for i, p in enumerate(PHASES)}


def next_phase(phase: str) -> str | None:
    """Return the phase after ``phase``, or None at the end of the pipeline."""
    idx = _PHASE_INDEX.get(phase)
    if idx is None or idx >= len(PHASES) - 1:
        return None
    return PHASES[idx + 1]


def can_advance(phase: str) -> bool:
    return next_phase(phase) is not None


def can_go_back(phase: str) -> bool:
    idx = _PHASE_INDEX.get(phase)
    return idx is not None and idx > 0


def is_valid_phase(phase: str) -> bool:
    return phase in _PHASE_INDEX
