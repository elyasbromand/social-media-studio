import re

from studio.profiles import LIMITS, all_caps_spans


def _paragraphs(markdown: str) -> list[str]:
    # Keep headings separate but join soft line breaks within a paragraph.
    content = re.sub(r"!?\[([^\[\]\n]*)\]\([^\n()]*\)", r"\1", markdown)
    # Omit bare links before hashtag cleanup, case changes or truncation can break them.
    content = re.sub(r"(?i)\bhttps?://[^\s<>]+", "", content)
    content = re.sub(r"(?m)^[ \t]{0,3}#{1,6}[ \t]+(.*)$", r"\n\n\1\n\n", content)
    content = re.sub(r"(?m)^[ \t]{0,3}(?:>|[-+*])[ \t]+", "", content)
    content = re.sub(r"(?<!#)#+(?=\w)", "", content)
    blocks = re.split(r"\n[ \t\r]*\n", content)
    return [" ".join(block.split()) for block in blocks if block.strip()]


def draft_text(platform: str, markdown: str) -> str:
    """Build an excerpt from the saved source using the platform's template."""
    paragraphs = _paragraphs(markdown)
    if not paragraphs:
        return ""
    if platform == "x":
        prefix = "Quick read — "
        first = paragraphs[0]
        heading = re.match(r"#{1,6}[ \t]+", markdown.lstrip())
        if len(paragraphs) > 1 and (heading or (len(first) <= 100 and first[-1] not in ".!?")):
            first = paragraphs[1]
        first_sentence = re.split(r"(?<=[.!?])\s+", first, maxsplit=1)[0]
        content = re.sub(r"!{2,}", "!", first_sentence)
    elif platform == "linkedin":
        prefix = "Takeaway — "
        content = re.sub(r"!+", ".", "\n\n".join(paragraphs))
    else:
        prefix = "From the blog — "
        content = "\n\n".join(paragraphs[:2])
    available = LIMITS[platform][0] - len(prefix)
    if len(content) > available:
        excerpt = content[:available - 1]
        before_last_word, separator, _ = excerpt.rpartition(" ")
        if separator and len(before_last_word) >= available // 2:
            excerpt = before_last_word
        content = excerpt.rstrip() + "…"
    if platform == "telegram":
        for start, end in reversed(list(all_caps_spans(content))):
            content = content[:start] + content[start:end].capitalize() + content[end:]
        if len(content) > available:  # Unicode case conversion can expand a letter.
            content = content[:available - 1] + "…"
    return prefix + content
