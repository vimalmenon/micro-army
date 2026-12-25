"""Pure validation of Hestia story structure."""

from collections.abc import Mapping, Sequence
from typing import Annotated, Any, Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    TypeAdapter,
    field_validator,
)
from story_states import STORY_STATES, TERMINAL_STATES, normalize_state

PLACEHOLDER_ACCEPTANCE_CRITERIA_MARKER = "[STORY-STRUCTURE-PLACEHOLDER]"
PLACEHOLDER_ACCEPTANCE_CRITERIA = (
    PLACEHOLDER_ACCEPTANCE_CRITERIA_MARKER
    + " Acceptance criteria to be defined — replace this placeholder with real "
    "acceptance criteria before In Progress or Done."
)


def _normalize_children(value: Any) -> Any:
    if value is None:
        return []
    if isinstance(value, (str, Mapping, StoryStructure)):
        value = [value]
    if isinstance(value, Sequence):
        return [
            {"identifier": child} if isinstance(child, str) else child
            for child in value
        ]
    return value


_Children = Annotated[list["StoryStructure"], BeforeValidator(_normalize_children)]


class StoryStructure(BaseModel):
    model_config = ConfigDict(extra="allow")

    identifier: str = ""
    title: str = ""
    state: str = Field(
        default="Backlog", validation_alias=AliasChoices("state", "status")
    )
    parent: str | None = Field(
        default=None, validation_alias=AliasChoices("parent", "parent_id")
    )
    acceptance_criteria: str | list[str] | None = None
    sub_stories: _Children = Field(
        default_factory=list,
        validation_alias=AliasChoices("sub_stories", "children", "sub_story_ids"),
    )
    specs: dict[str, Any] | None = None

    @field_validator("identifier", "title", "state", mode="before")
    @classmethod
    def _normalize_null_text(cls, value: Any) -> Any:
        return "" if value is None else value

    @field_validator("parent")
    @classmethod
    def _normalize_parent(cls, value: str | None) -> str | None:
        return (value or "").strip() or None


_children_adapter = TypeAdapter(_Children)


def structure_children(story: StoryStructure, children=None) -> list[StoryStructure]:
    if children is None:
        return story.sub_stories
    return _children_adapter.validate_python(children)


class StoryStructureViolation(BaseModel):
    code: str
    message: str
    field: str | None = None
    blocking: bool = True


class StoryStructureResult(BaseModel):
    identifier: str
    role: Literal["main", "sub-story"]
    state: str
    state_valid: bool
    terminal: bool
    compliant: bool
    violations: list[StoryStructureViolation]

    @property
    def blocking_violations(self) -> list[StoryStructureViolation]:
        return [violation for violation in self.violations if violation.blocking]


def is_placeholder_acceptance_criteria(value: object) -> bool:
    if isinstance(value, str):
        return PLACEHOLDER_ACCEPTANCE_CRITERIA_MARKER in value
    if isinstance(value, (list, tuple)):
        nonempty = [item for item in value if isinstance(item, str) and item.strip()]
        return bool(nonempty) and all(
            is_placeholder_acceptance_criteria(item) for item in nonempty
        )
    return False


def has_real_acceptance_criteria(value: object) -> bool:
    if isinstance(value, str):
        return bool(value.strip()) and not is_placeholder_acceptance_criteria(value)
    return isinstance(value, (list, tuple)) and any(
        isinstance(item, str) and has_real_acceptance_criteria(item) for item in value
    )


def _has_acceptance_criteria(value: object) -> bool:
    return has_real_acceptance_criteria(value)


def _is_epic(story: StoryStructure | Mapping[str, Any]) -> bool:
    """Check if a story is an epic (has 'epic' or 'split-epic' label)."""
    if isinstance(story, StoryStructure):
        # StoryStructure doesn't have labels field, check extra fields
        labels = getattr(story, "__pydantic_extra__", {}).get("labels", [])
    else:
        labels = story.get("labels", [])
    if not isinstance(labels, list):
        return False
    return any(
        isinstance(label, str) and label.lower() in {"epic", "split-epic"}
        for label in labels
    )


def validate_story_structure(
    story: StoryStructure | Mapping[str, Any],
    *,
    sub_stories: (
        Sequence[StoryStructure | Mapping[str, Any] | str]
        | StoryStructure
        | Mapping[str, Any]
        | str
        | None
    ) = None,
    acceptance_criteria: str | list[str] | tuple[str, ...] | None = None,
) -> StoryStructureResult:
    """Validate one story and its immediate child links without resolving IDs."""
    story = StoryStructure.model_validate(story)
    identifier = story.identifier.strip()
    role: Literal["main", "sub-story"] = "sub-story" if story.parent else "main"
    violations: list[StoryStructureViolation] = []
    criteria = acceptance_criteria
    if criteria is None:
        criteria = story.acceptance_criteria
        if criteria is None and story.specs is not None:
            criteria = story.specs.get("acceptance_criteria")
    placeholder = is_placeholder_acceptance_criteria(criteria)

    if role == "sub-story":
        if story.parent == identifier:
            violations.append(
                StoryStructureViolation(
                    code="invalid_parent",
                    field="parent",
                    message=f"Story {story.identifier!r} cannot be its own parent.",
                )
            )
    else:
        children = structure_children(story, sub_stories)
        if not children:
            violations.append(
                StoryStructureViolation(
                    code="unparented_story",
                    field="sub_stories",
                    message="Story has no parent and no sub-stories.",
                )
            )

        if placeholder:
            violations.append(
                StoryStructureViolation(
                    code="placeholder_acceptance_criteria",
                    field="acceptance_criteria",
                    message=(
                        "Acceptance criteria contains only a placeholder marker; "
                        "real acceptance criteria are required."
                    ),
                )
            )
        if not _has_acceptance_criteria(criteria):
            violations.append(
                StoryStructureViolation(
                    code="missing_acceptance_criteria",
                    field="acceptance_criteria",
                    message="A main story requires non-empty acceptance criteria.",
                )
            )

        # Check if this story is an epic
        is_parent_epic = _is_epic(story)

        seen_child_ids: set[str] = set()
        for child in children:
            child_id = child.identifier.strip()
            if child_id in seen_child_ids:
                violations.append(
                    StoryStructureViolation(
                        code="invalid_child_linkage",
                        field="sub_stories",
                        message=(
                            f"Duplicate child identifier {child.identifier!r} "
                            f"in {story.identifier!r}."
                        ),
                    )
                )
            else:
                seen_child_ids.add(child_id)

            if (
                not child_id
                or child_id == identifier
                or (child.parent is not None and child.parent != identifier)
            ):
                violations.append(
                    StoryStructureViolation(
                        code="invalid_child_linkage",
                        field="sub_stories",
                        message=(
                            f"Invalid linkage for child {child.identifier!r}; "
                            f"expected a distinct child of {story.identifier!r}."
                        ),
                    )
                )

            # Epic cannot have another epic as child
            if is_parent_epic and _is_epic(child):
                violations.append(
                    StoryStructureViolation(
                        code="epic_cannot_have_epic_child",
                        field="sub_stories",
                        message=(
                            f"Epic {story.identifier!r} cannot have epic child "
                            f"{child.identifier!r}. Epics can only contain stories."
                        ),
                    )
                )

    state = normalize_state(story.state)
    if state == "Blocked" and placeholder:
        violations.append(
            StoryStructureViolation(
                code="blocked_placeholder_acceptance_criteria",
                field="acceptance_criteria",
                message=(
                    "Blocked story has placeholder-only acceptance criteria; "
                    "PO must resolve the blocker first."
                ),
            )
        )
    state_valid = state in STORY_STATES
    if not state_valid:
        violations.append(
            StoryStructureViolation(
                code="invalid_state",
                field="state",
                message=f"Invalid story state: {state!r}.",
            )
        )

    return StoryStructureResult(
        identifier=story.identifier,
        role=role,
        state=state,
        state_valid=state_valid,
        terminal=state in TERMINAL_STATES,
        compliant=not any(violation.blocking for violation in violations),
        violations=violations,
    )


validate_story = validate_story_structure
validate_structure = validate_story_structure
