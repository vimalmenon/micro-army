"""Profile mapping and per-profile design standards for the design stack."""

from urllib.parse import urlsplit

from shared.profiles import STORY_PROFILES, profile_label

PROFILE_STANDARDS_ARTICLES: dict[str, str] = {
    "admin": "design-standards",
    "completeautomate": "design-standards-completeautomate",
    "vimalmenon": "design-standards-vimalmenon",
}
DEFAULT_STANDARDS_ARTICLE = "design-standards"

PROFILE_COMPONENT_LIBRARIES: dict[str, str] = {
    "admin": """- Badge — small rounded status pill; tone: neutral | primary | info | success | warning | danger
- Button — action button; variant: primary | outline | ghost; size: sm | md
- Card — bordered surface container; as: div | li | section | article
- PageHeader — page title with optional description and actions slot
- ErrorNote — inline error/alert message; renders role="alert"
- EmptyNote — dashed no-data / empty placeholder
- Skeleton — loading placeholder rows; rows prop
- ClearableInput — text input with built-in clear button
- Select — styled native dropdown; options are strings or {value,label}
- StoryRow — story display row with identifier, title, state, priority, labels, and optional right action
- SuggestionTextarea — textarea with type-ahead suggestions, selection fill, click-away close, and clear button
- PONav — segmented tab navigation for Product Owner pages
- StorySpecs — story spec / acceptance-criteria editor
- Tabs / TabLinks — generic in-page or link-style tab bar
- DataTable — semantic table with client-side paging""",
    "completeautomate": """- Marketing Header — site navigation and primary CTA
- Hero — headline, supporting copy and conversion CTA
- ServiceCard — consultancy service summary card
- CTABand — conversion call-to-action band
- TestimonialCard — client proof/quote card
- ContactForm — lead-capture form with validation states
- Footer — marketing footer navigation and legal links""",
    "vimalmenon": """- Site Header — portfolio navigation and theme toggle
- HeroIntro — personal positioning and primary links
- ProjectCard — portfolio project preview card
- PostCard — writing/blog preview card
- VideoCard — YouTube/video content preview card
- ThemeToggle — light/dark theme switch
- Site Footer — portfolio footer links""",
}

_WEBSITE_PROFILES: dict[str, str] = {
    "admin": "admin",
    "admin.completeautomate.com": "admin",
    "completeautomate": "completeautomate",
    "complete-automate": "completeautomate",
    "completeautomate.com": "completeautomate",
    "home.completeautomate.com": "completeautomate",
    "vimalmenon": "vimalmenon",
    "vimal-menon": "vimalmenon",
    "vimalmenon.com": "vimalmenon",
}


def validate_design_profile(profile: str | None) -> str:
    """Return a normalized allowlisted profile, or empty string for unset."""
    if profile is None:
        return ""
    if not isinstance(profile, str):
        raise ValueError(f"unknown profile '{profile}'")
    name = profile.strip().casefold()
    if not name:
        return ""
    if name not in STORY_PROFILES:
        raise ValueError(
            f"unknown profile '{profile}' (allowed: {', '.join(STORY_PROFILES)})"
        )
    return name


def profile_for_website(website: str | None = None, url: str | None = None) -> str:
    """Map a screenshot website/app or URL to a product profile (or '')."""
    for value in (website, url):
        if not isinstance(value, str) or not value.strip():
            continue
        text = value.strip().casefold()
        if "://" in text:
            host = (urlsplit(text).hostname or "").casefold().removeprefix("www.")
            if host in _WEBSITE_PROFILES:
                return _WEBSITE_PROFILES[host]
            continue
        host = text.split("/", 1)[0].lstrip("www.")
        if host in _WEBSITE_PROFILES:
            return _WEBSITE_PROFILES[host]
        if text in _WEBSITE_PROFILES:
            return _WEBSITE_PROFILES[text]
    return ""


def profile_for_screenshot(screenshot: dict | None) -> str:
    """Resolve the product profile carried by a screenshot record."""
    if not isinstance(screenshot, dict):
        return ""
    explicit = screenshot.get("profile")
    if isinstance(explicit, str) and explicit.strip():
        try:
            return validate_design_profile(explicit)
        except ValueError:
            return ""
    labels = screenshot.get("labels")
    if isinstance(labels, (list, tuple)):
        found = [
            str(label)[len("profile:") :]
            for label in labels
            if isinstance(label, str) and label.startswith("profile:")
        ]
        if len(found) == 1 and found[0] in STORY_PROFILES:
            return found[0]
    return profile_for_website(screenshot.get("website"), screenshot.get("url"))


def standards_article_for_profile(profile: str | None) -> str:
    name = validate_design_profile(profile)
    return PROFILE_STANDARDS_ARTICLES.get(name, DEFAULT_STANDARDS_ARTICLE)


def component_library_for_profile(profile: str | None) -> str:
    name = validate_design_profile(profile)
    return PROFILE_COMPONENT_LIBRARIES.get(name, PROFILE_COMPONENT_LIBRARIES["admin"])


def require_profile(profile: str | None) -> str:
    """Validate a non-empty profile request (raises on unknown)."""
    name = validate_design_profile(profile)
    if not name:
        raise ValueError("profile name is required")
    profile_label(name)
    return name
