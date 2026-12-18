"""Literal destinations for structured links in Humanize prompts."""

import re

_HOST = r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}"
_WEB = re.compile(r"https?://" + _HOST + r"(?:[/?#][A-Za-z0-9._~:/?#@!$&'()*+,;=%-]*)?")
_MAIL = re.compile(r"mailto:[A-Za-z0-9_+.-]+@" + _HOST + r"(?:\?subject=[A-Za-z0-9_+.%~-]+)?")


def validate_prompt_link(href):
    """Allow an absolute web URL or a single mailbox with an optional subject."""
    if (
        not isinstance(href, str) or len(href) > 2048
        or not (_WEB.fullmatch(href) or _MAIL.fullmatch(href))
        or re.search(r"%(?:0[ad]|00|25|(?![0-9a-f]{2}))", href, re.I)
    ):
        raise ValueError("Expected a literal web link or a single mailto address.")


def check_link_element(node):
    if node.tag != "a":
        if node.href is not None:
            raise ValueError("Only a link can have an href.")
        return
    validate_prompt_link(node.href)
    pending = list(node.children)
    label = False
    while pending:
        child = pending.pop()
        if isinstance(child, str):
            label = label or bool(child.strip())
        else:
            if child.tag in ("a", "p", "div", "ul", "li", "img"):
                raise ValueError("A link can contain only inline text and formatting.")
            pending.extend(child.children)
    if not label:
        raise ValueError("A link needs a visible label.")
