import inspect

import pytest
import service
from fastapi import HTTPException

from shared import profiles


def test_helper_contract():
    helper = service.validate_profile_labels
    assert inspect.signature(helper).return_annotation is not inspect.Signature.empty
    assert inspect.getdoc(helper)
    assert service.STORY_PROFILES is profiles.STORY_PROFILES


@pytest.mark.parametrize("name", profiles.STORY_PROFILES)
def test_allowlisted_profile_label_is_returned(name):
    label = f"{profiles.PROFILE_LABEL_PREFIX}{name}"
    assert service.validate_profile_labels(["Backend", label, "Story"]) == label


@pytest.mark.parametrize("labels", [None, [], ["Backend"]])
def test_missing_profile_label_lists_allowed_labels(labels):
    with pytest.raises(HTTPException) as exc:
        service.validate_profile_labels(labels)

    allowed = ", ".join(
        f"{profiles.PROFILE_LABEL_PREFIX}{name}" for name in profiles.STORY_PROFILES
    )
    assert exc.value.status_code == 422
    assert exc.value.detail == f"story needs exactly one profile label ({allowed})"


def test_multiple_profile_labels_are_rejected():
    with pytest.raises(HTTPException) as exc:
        service.validate_profile_labels(["profile:vimalmenon", "profile:admin"])

    assert exc.value.status_code == 422
    assert exc.value.detail == "story has multiple profile labels: profile:admin, profile:vimalmenon"


def test_unknown_profile_label_lists_allowed_names():
    with pytest.raises(HTTPException) as exc:
        service.validate_profile_labels(["profile:mobile"])

    allowed = ", ".join(profiles.STORY_PROFILES)
    assert exc.value.status_code == 422
    assert exc.value.detail == f"unknown profile 'mobile' (allowed: {allowed})"


def test_helper_uses_imported_allowlist(monkeypatch):
    monkeypatch.setattr(service, "STORY_PROFILES", ("admin", "ops"))
    assert service.validate_profile_labels(("profile:ops",)) == "profile:ops"
