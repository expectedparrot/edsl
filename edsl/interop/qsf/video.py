"""Translate standalone YouTube players to a message and inert Humanize settings."""

import re
from html import unescape

from .piping import pipe_text

_BASE = "https://www.youtube-nocookie.com/embed/"
_ID = r"[a-zA-Z0-9_-]{11}"
_PIPE = r"\$\{q://(QID[0-9]+)/ChoiceTextEntryValue\}"
# The old Qualtrics Flash template contains two differently punctuated
# URLs. Require agreement and consume both without retaining either tag.
_FLASH = re.compile(
    r'<object height="[1-9]\d*" width="[1-9]\d*">'
    r'<param name="movie" value="//www\.youtube-nocookie\.com/v/'
    rf'({_ID})&autoplay=1\?hl=en_US&version=3&rel=0" />'
    r'<param name="allowFullScreen" value="true" />'
    r'<param name="allowscriptaccess" value="always" />'
    r'<embed allowfullscreen="true" allowscriptaccess="always" height="[1-9]\d*" '
    r'src="//www\.youtube-nocookie\.com/v/\1\?hl=en_US&&autoplay=1;version=3&rel=0" '
    r'type="application/x-shockwave-flash" width="[1-9]\d*"></embed></object>'
)
_ATTRIBUTE = re.compile(r'\s+([a-z]+)="([^"<>]*)"')


def youtube_message(text, answers):
    """Require one player, no other content, and a known submitted text source."""
    if not isinstance(text, str):
        return None
    text = text.strip()
    if text.startswith("<div>") and text.endswith("</div>"):
        text = text[5:-6].strip()
    if text.startswith("<object"):
        movie = _FLASH.fullmatch(unescape(text))
        if movie:
            return _BASE + movie[1], dict(autoplay=True, rel=False)
        return None
    frame = re.fullmatch(r"<iframe([^<>]+)>\s*</iframe>", text)
    if not frame:
        return None
    attrs = {}
    tail = frame[1].rstrip()
    while tail:
        attr = _ATTRIBUTE.match(tail)
        if not attr or attr[1] in attrs:
            return None
        attrs[attr[1]] = attr[2]
        tail = tail[attr.end():]
    url = unescape(attrs.pop("src", ""))
    if (
        attrs.pop("title", "") not in ("", "YouTube video player")
        or attrs.pop("frameborder", "0") != "0"
        or attrs.pop("allowfullscreen", "") not in ("", "true")
        or any(k not in ("width", "height") or not re.fullmatch(r"[1-9]\d*", v)
               for k, v in attrs.items())
    ):
        return None
    link = re.fullmatch(
        rf"https://www\.youtube(?:-nocookie)?\.com/embed/({_ID}|{_PIPE})(?:\?(.+))?", url
    )
    if not link:
        return None
    settings = {}
    if link[3]:
        for pair in link[3].split("&"):
            flag = re.fullmatch(r"(autoplay|rel|controls)=([01])", pair)
            if not flag or flag[1] in settings:
                return None
            settings[flag[1]] = flag[2] == "1"
    video = link[1]
    if link[2]:
        if not isinstance(answers.get((link[2], "ChoiceTextEntryValue", None)), str):
            return None
        video = pipe_text(video, answers, prompt=True)
    return _BASE + video, settings
