from models import (
    existing_wrapper_for,
    find_main_story_wrapper,
    lookup_existing_wrapper,
)


def test_lookup_returns_existing_wrapper_for_app_and_id():
    wrapper = {
        "app": "story",
        "id": "main-story-wrapper",
        "main_story": True,
        "title": "Main story wrapper",
    }
    items = [
        {"app": "story", "id": "child-1", "parent": "main-story-wrapper"},
        wrapper,
    ]
    assert find_main_story_wrapper(items, "story", "main-story-wrapper") is wrapper
    assert lookup_existing_wrapper(items, "story", "main-story-wrapper") is wrapper
    assert existing_wrapper_for(items, "story", "main-story-wrapper") is wrapper


def test_lookup_returns_none_when_wrapper_absent_or_other_key():
    items = [
        {"app": "other", "id": "main-story-wrapper", "main_story": True},
        {"app": "story", "id": "different", "main_story": True},
        {"app": "story", "id": "main-story-wrapper", "main_story": False},
    ]
    assert find_main_story_wrapper(items, "story", "main-story-wrapper") is None
    assert find_main_story_wrapper([], "story", "main-story-wrapper") is None
