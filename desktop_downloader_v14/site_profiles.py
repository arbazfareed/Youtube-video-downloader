"""Validated, reusable settings for scraping a particular website."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from urllib.parse import urlsplit

MAX_PROFILES = 100
MAX_TEMPLATES = 100
MAX_PROFILE_NAME = 60
MAX_PROFILE_PAGES = 10_000
MAX_TRACK_FIELDS = 30
MAX_SELECTOR_LENGTH = 300
MAX_CLICK_ACTIONS = 5
SETTING_KEY = "site_profiles"
TEMPLATE_SETTING_KEY = "site_extraction_templates"


class ProfileError(ValueError):
    """A profile or one of its settings is invalid."""


@dataclass
class SiteProfile:
    name: str
    host: str
    follow: str = "none"
    max_pages: int = 5
    rules_text: str = ""
    rules_only: bool = False
    render_js: bool = False
    scroll_for_more: bool = False
    wait_selector: str = ""
    click_selector: str = ""
    click_limit: int = 1
    track_fields: list[str] = field(default_factory=list)
    clean: bool = True
    use_feeds: bool = True


@dataclass
class ExtractionTemplate:
    name: str
    follow: str = "none"
    max_pages: int = 5
    rules_text: str = ""
    rules_only: bool = False
    render_js: bool = False
    scroll_for_more: bool = False
    wait_selector: str = ""
    click_selector: str = ""
    click_limit: int = 1
    track_fields: list[str] = field(default_factory=list)
    clean: bool = True
    use_feeds: bool = True


def host_for_url(url: str) -> str:
    try:
        parts = urlsplit(url.strip())
        host = (parts.hostname or "").casefold().removeprefix("www.")
    except ValueError:
        parts = None
        host = ""
    if not host or parts is None or parts.scheme.casefold() not in {"http", "https"}:
        raise ProfileError("Enter a valid web address before saving a profile.")
    return host


def parse_track_fields(value: str | list[str] | tuple[str, ...]) -> list[str]:
    parts = value.split(",") if isinstance(value, str) else value
    fields = []
    seen = set()
    for item in parts:
        name = str(item).strip()
        key = name.casefold()
        if not name or key in seen:
            continue
        if len(name) > 100:
            raise ProfileError("A monitored field name cannot be longer than 100 characters.")
        seen.add(key)
        fields.append(name)
    if len(fields) > MAX_TRACK_FIELDS:
        raise ProfileError(f"Choose no more than {MAX_TRACK_FIELDS} monitored fields.")
    return fields


def validate_selector(selector: str, label: str) -> str:
    value = str(selector or "").strip()
    if not value:
        return ""
    if len(value) > MAX_SELECTOR_LENGTH:
        raise ProfileError(f"The {label} selector is longer than {MAX_SELECTOR_LENGTH} characters.")
    from bs4 import BeautifulSoup
    try:
        BeautifulSoup("<button></button>", "html.parser").select(value)
    except Exception as error:
        raise ProfileError(f"The {label} selector is not valid CSS: {str(error).splitlines()[0][:100]}") from error
    return value


def validate(profile: SiteProfile) -> SiteProfile:
    profile.name = str(profile.name).strip()
    if not profile.name or len(profile.name) > MAX_PROFILE_NAME:
        raise ProfileError(f"Profile names must contain 1 to {MAX_PROFILE_NAME} characters.")
    profile.host = host_for_url("https://" + str(profile.host).strip().removeprefix("www."))
    if profile.follow not in {"none", "next", "site"}:
        raise ProfileError("Choose a valid page-following mode.")
    if (not isinstance(profile.max_pages, int) or isinstance(profile.max_pages, bool)
            or not 1 <= profile.max_pages <= MAX_PROFILE_PAGES):
        raise ProfileError(f"The page limit must be between 1 and {MAX_PROFILE_PAGES}.")
    profile.rules_text = str(profile.rules_text or "")
    profile.wait_selector = validate_selector(profile.wait_selector, "wait-for")
    profile.click_selector = validate_selector(profile.click_selector, "load-more button")
    if (profile.wait_selector or profile.click_selector) and not profile.render_js:
        raise ProfileError("Enable JavaScript mode to use page selectors.")
    if profile.scroll_for_more and not profile.render_js:
        raise ProfileError("Enable JavaScript mode before turning on scroll-for-more.")
    profile.track_fields = parse_track_fields(profile.track_fields)
    if len(profile.rules_text) > 20_000:
        raise ProfileError("Custom extraction rules are too long.")
    if profile.rules_text.strip():
        import site_custom
        try:
            site_custom.parse_rules(profile.rules_text)
        except site_custom.RuleError as error:
            raise ProfileError(str(error)) from error
    for name in ("rules_only", "render_js", "scroll_for_more", "clean", "use_feeds"):
        if not isinstance(getattr(profile, name), bool):
            raise ProfileError(f"The saved profile setting '{name}' must be true or false.")
    if (not isinstance(profile.click_limit, int) or isinstance(profile.click_limit, bool)
            or not 1 <= profile.click_limit <= MAX_CLICK_ACTIONS):
        raise ProfileError(f"The load-more click count must be between 1 and {MAX_CLICK_ACTIONS}.")
    return profile


def from_settings(name: str, url: str, settings: dict) -> SiteProfile:
    profile = SiteProfile(
        name=str(name),
        host=host_for_url(url),
        follow=str(settings.get("follow", "none")),
        max_pages=int(settings.get("max_pages", 5)),
        rules_text=str(settings.get("rules_text", "")),
        rules_only=bool(settings.get("rules_only", False)),
        render_js=bool(settings.get("render_js", False)),
        scroll_for_more=bool(settings.get("scroll_for_more", False)),
        wait_selector=str(settings.get("wait_selector", "")),
        click_selector=str(settings.get("click_selector", "")),
        click_limit=int(settings.get("click_limit", 1)),
        track_fields=parse_track_fields(settings.get("track_fields", [])),
        clean=bool(settings.get("clean", True)),
        use_feeds=bool(settings.get("use_feeds", True)),
    )
    return validate(profile)


def dump(profiles: list[SiteProfile]) -> str:
    if len(profiles) > MAX_PROFILES:
        raise ProfileError(f"You can save at most {MAX_PROFILES} website profiles.")
    return json.dumps([asdict(validate(profile)) for profile in profiles], ensure_ascii=False)


def load(raw: str) -> list[SiteProfile]:
    try:
        items = json.loads(raw or "[]")
    except (TypeError, ValueError) as error:
        raise ProfileError("Saved website profiles could not be read. Remove or repair the saved profiles first.") from error
    if not isinstance(items, list) or len(items) > MAX_PROFILES:
        raise ProfileError(f"Saved profiles must be a list of no more than {MAX_PROFILES} items.")
    profiles = []
    for item in items:
        if not isinstance(item, dict):
            raise ProfileError("A saved website profile has an invalid format.")
        try:
            profiles.append(validate(SiteProfile(**item)))
        except (TypeError, ValueError) as error:
            raise ProfileError(f"A saved website profile is invalid: {error}") from error
    return profiles


def upsert(profiles: list[SiteProfile], profile: SiteProfile) -> list[SiteProfile]:
    profile = validate(profile)
    result = [
        existing for existing in profiles
        if not (existing.host == profile.host and existing.name.casefold() == profile.name.casefold())
    ]
    result.append(profile)
    if len(result) > MAX_PROFILES:
        raise ProfileError(f"You can save at most {MAX_PROFILES} website profiles.")
    return result


def for_url(profiles: list[SiteProfile], url: str) -> SiteProfile | None:
    host = host_for_url(url)
    return next((profile for profile in profiles if profile.host == host), None)


def template_from_settings(name: str, settings: dict) -> ExtractionTemplate:
    profile = from_settings(name, "https://template.invalid/", settings)
    values = asdict(profile)
    values.pop("host")
    return ExtractionTemplate(**values)


def validate_template(template: ExtractionTemplate) -> ExtractionTemplate:
    values = asdict(template)
    values["host"] = "template.invalid"
    profile = validate(SiteProfile(**values))
    for name in asdict(template):
        setattr(template, name, getattr(profile, name))
    return template


def dump_templates(templates: list[ExtractionTemplate]) -> str:
    if len(templates) > MAX_TEMPLATES:
        raise ProfileError(f"You can save at most {MAX_TEMPLATES} extraction templates.")
    return json.dumps(
        [asdict(validate_template(template)) for template in templates],
        ensure_ascii=False,
    )


def load_templates(raw: str) -> list[ExtractionTemplate]:
    try:
        items = json.loads(raw or "[]")
    except (TypeError, ValueError) as error:
        raise ProfileError("Saved extraction templates could not be read. Remove or repair them first.") from error
    if not isinstance(items, list) or len(items) > MAX_TEMPLATES:
        raise ProfileError(f"Saved templates must be a list of no more than {MAX_TEMPLATES} items.")
    templates = []
    for item in items:
        if not isinstance(item, dict):
            raise ProfileError("A saved extraction template has an invalid format.")
        try:
            templates.append(validate_template(ExtractionTemplate(**item)))
        except (TypeError, ValueError) as error:
            raise ProfileError(f"A saved extraction template is invalid: {error}") from error
    return templates


def upsert_template(
    templates: list[ExtractionTemplate], template: ExtractionTemplate,
) -> list[ExtractionTemplate]:
    template = validate_template(template)
    result = [
        existing for existing in templates
        if existing.name.casefold() != template.name.casefold()
    ]
    result.append(template)
    if len(result) > MAX_TEMPLATES:
        raise ProfileError(f"You can save at most {MAX_TEMPLATES} extraction templates.")
    return result
