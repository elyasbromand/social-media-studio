import os
import re
import unicodedata
from collections.abc import Iterator

from dotenv import dotenv_values

from studio.db import PROJECT_ROOT

LIMITS = {"x": (280, 2), "linkedin": (1200, 3), "telegram": (1000, 2)}
HASHTAG = re.compile(r"#\w+")


def all_caps_spans(text: str) -> Iterator[tuple[int, int]]:
    """Keep combining marks with their letters without changing source offsets."""
    start = letters = 0
    for end, char in enumerate(text + " "):
        if char.isalpha():
            letters += 1
        elif letters and unicodedata.category(char).startswith("M"):
            continue
        else:
            if letters >= 5 and text[start:end].isupper():
                yield start, end
            start = end + 1
            letters = 0


class ProfileViolation(ValueError):
    def __init__(self, platform: str, rule: str, limit: object, actual: object):
        super().__init__(f"{platform}: {rule}")
        self.detail = dict(platform=platform, rule=rule, limit=limit, actual=actual)


def configured_profiles() -> tuple[str, ...]:
    value = os.environ.get("STUDIO_PROFILES")
    if value is None:
        value = dotenv_values(PROJECT_ROOT / ".env").get("STUDIO_PROFILES")
    if value is None:
        value = "x,linkedin"
    platforms = tuple(dict.fromkeys(part.strip() for part in value.split(",")))
    if any(platform not in LIMITS for platform in platforms):
        raise ValueError("STUDIO_PROFILES must list x, linkedin or telegram")
    return platforms


def validate_candidate(platform: str, text: str) -> str:
    if platform not in LIMITS:
        raise ProfileViolation(platform, "platform", list(LIMITS), platform)
    text = text.strip()
    length_limit, hashtag_limit = LIMITS[platform]
    if not text:
        raise ProfileViolation(platform, "nonblank", 1, 0)
    if len(text) > length_limit:
        raise ProfileViolation(platform, "length", length_limit, len(text))
    hashtag_count = len(HASHTAG.findall(text))
    if hashtag_count > hashtag_limit:
        raise ProfileViolation(platform, "hashtag_count", hashtag_limit, hashtag_count)
    if platform == "x":
        lines = len(text.splitlines())
        if lines > 1:
            raise ProfileViolation(platform, "line_count", 1, lines)
        repeated = re.search(r"!{2,}", text)
        if repeated:
            raise ProfileViolation(platform, "repeated_exclamation", 1, len(repeated[0]))
    if platform == "linkedin":
        _require_prefix(platform, text, "Takeaway")
        if "!" in text:
            raise ProfileViolation(platform, "exclamation_count", 0, text.count("!"))
    if platform == "telegram":
        _require_prefix(platform, text, "From the blog")
        for start, end in all_caps_spans(text):
            raise ProfileViolation(platform, "all_caps_word", 4, text[start:end])
    return text


def _require_prefix(platform: str, text: str, prefix: str) -> None:
    if not re.match(rf"{prefix}\b", text):
        raise ProfileViolation(platform, "prefix", prefix, text[:len(prefix) + 1])
