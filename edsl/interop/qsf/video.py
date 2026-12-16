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


def youtube_message(text, answers, *, responsive=False):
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
    if responsive:
        tail = re.sub(r'\s+allowfullscreen(?=\s|$)', ' allowfullscreen=""', tail)
    while tail:
        attr = _ATTRIBUTE.match(tail)
        if not attr or attr[1] in attrs:
            return None
        attrs[attr[1]] = attr[2]
        tail = tail[attr.end():]
    url = unescape(attrs.pop("src", ""))
    settings = {}
    if responsive:
        if attrs.pop("allow", "") not in (
            "", "accelerometer; autoplay; encrypted-media; gyroscope; picture-in-picture"
        ):
            return None
        style = attrs.pop("style", "")
        if style:
            if not re.fullmatch(r"\s*pointer-events\s*:\s*none\s*;?\s*", style):
                return None
            settings["disable_pointer"] = True
        if "allowfullscreen" not in attrs:
            settings["allow_fullscreen"] = False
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
    if responsive and link[2]:
        return None
    if link[3]:
        for pair in link[3].split("&"):
            extra = {
                "disablekb=1": "disable_keyboard",
                "iv_load_policy=3": "hide_annotations",
                "modestbranding=1": "modest_branding",
            }.get(pair)
            if responsive and extra and extra not in settings:
                settings[extra] = True
                continue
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


# A responsive player can carry page-wide styles. Never copy these rules
# into the host survey. Accept only layout around a single visible frame.
_CONTAINER = re.compile(
    r'(?:<style>\s*(?P<css>[^<>]+)</style>\s*)?'
    r'<div\s+class\s*=\s*"video-container">\s*(?:<br\s*/?>\s*)?'
    r'(?P<frame><iframe\s+[^<>]+>\s*</iframe>)\s*(?:<br\s*/?>\s*)?</div>?'
)
_LAYOUT = re.compile(r"(\.video-container(?:\s+iframe)?|html,\s*body)\s*\{([^{}]*)\}\s*")
_STYLES = {
    ".video-container": {
        "position:relative", "padding-bottom:56.25%", "padding-top:35px",
        "height:0", "overflow:hidden",
    },
    ".video-container iframe": {
        "position:absolute", "top:0", "left:0", "width:100%", "height:100%",
    },
    "html,body": {
        "background:transparent!important", "color:transparent!important",
        "background-color:transparent!important", "position:absolute",
        "top:0", "left:0", "right:0", "-webkit-backface-visibility:visible",
    },
}


def responsive_frame(text):
    """Extract one responsive video without retaining a wrapper or stylesheet."""
    if not isinstance(text, str) or "video-container" not in text:
        return None
    match = _CONTAINER.fullmatch(text.strip())
    if not match:
        return None
    css = match["css"] or ""
    pos = 0
    while pos < len(css):
        rule = _LAYOUT.match(css, pos)
        if not rule:
            return None
        selector = " ".join(rule[1].split()).replace(", ", ",")
        declarations = {re.sub(r"\s+", "", decl) for decl in rule[2].split(";") if decl.strip()}
        if not declarations.issubset(_STYLES[selector]):
            return None
        pos = rule.end()
    return match["frame"]


def choice_video(raw):
    """Translate a single legacy YouTube player in a zero-choice passage."""
    from .questions import is_static_choice_message

    text = raw.get("QuestionText")
    if (not isinstance(text, str) or raw.get("QuestionType") != "MC"
            or raw.get("Choices") not in ([], {}) or raw.get("ChoiceOrder") != []
            or any(raw.get(k, text) != text for k in ("QuestionText_Unsafe", "QuestionText_Safe"))):
        return None
    match = re.fullmatch(
        r'<embed class="qmedia" height="[1-9][0-9]*" pluginspage="https?://adobe\.com/flashplayer/" '
        rf'quality="best" src="https://www\.youtube\.com/v/({_ID})[?&]autoplay=([01])&rel=([01])" '
        r'width="[1-9][0-9]*" wmode="transparent"></embed>',
        unescape(text.strip()),
    )
    if not match or not is_static_choice_message(dict(
        raw, QuestionText="video", QuestionText_Unsafe="video", QuestionText_Safe="video"
    )):
        return None
    return _BASE + match[1], dict(autoplay=match[2] == "1", rel=match[3] == "1", allow_fullscreen=False)


def archived_embed(text):
    """Keep a legacy qmedia reference as an inert link only."""
    if not isinstance(text, str):
        return None
    match = re.fullmatch(
        r'<embed class="qmedia" height="[1-9][0-9]*" pluginspage="https?://adobe\.com/flashplayer/" '
        rf'quality="best" src="https://www\.youtube\.com/v/({_ID})" '
        r'width="[1-9][0-9]*" wmode="transparent"\s*/>',
        text.strip(),
    )
    return _BASE + match[1] if match else None
