"""Translate static HTML media and YouTube players to typed Humanize settings."""

import re
from hashlib import sha256
from urllib.parse import parse_qsl, urlsplit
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


def _frame_attributes(text, responsive):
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
    return url, settings


def replacement_video(frame, qid):
    """Describe an eligible third-party frame without retaining its URL or markup."""
    from ...coop.completion_redirects import static_https_url

    parsed = _frame_attributes(frame, True)
    if not parsed or not re.fullmatch(r"QID[0-9]+", qid):
        return None
    url, settings = parsed
    # A native video has no cross-origin fullscreen permission to withhold.
    if "allow_fullscreen" in settings:
        return None
    try:
        parts = urlsplit(static_https_url(url))
        pairs = parse_qsl(parts.query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        return None
    flags = dict(pairs)
    if (parts.fragment or len(flags) != len(pairs)
            or parts.hostname in ("www.youtube.com", "www.youtube-nocookie.com")
            or set(flags) - {"autoplay", "controls", "type", "width", "height", "enablejsapi",
                             "site", "key", "sig", "timestamp", "ua", "qualitySwitcher"}):
        return None
    for key in ("autoplay", "controls"):
        if flags.get(key) not in ("true", "false", "1", "0"):
            return None
        settings[key] = flags[key] in ("true", "1")
    if not settings["autoplay"] and (not settings["controls"] or settings.get("disable_pointer")):
        return None
    digest = sha256(frame.encode()).hexdigest()
    return dict(key=f"video:{qid}:{digest}", settings=settings)


def media_mapping(original, replacement):
    """Accept existing native URLs or a frame key and a public direct video URL."""
    from ...coop.completion_redirects import static_https_url

    if original.startswith("video:"):
        if not re.fullmatch(r"video:QID[0-9]+:[a-f0-9]{64}", original):
            raise ValueError("Expected the exact key from video_bindings")
        try:
            path = urlsplit(static_https_url(replacement)).path
            if ("?" in replacement or "#" in replacement
                    or not path.lower().endswith((".mp4", ".webm", ".ogv"))):
                raise ValueError
        except ValueError:
            raise ValueError("Supply a public HTTPS .mp4, .webm or .ogv URL without query or fragment") from None
        return original, replacement
    return static_https_url(original), static_https_url(replacement)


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
    # A muted video tag without a source inside an iframe is inert fallback text.
    if not responsive and text.endswith("><video muted></iframe>"):
        return youtube_message(text.replace("><video muted></iframe>", "></iframe>"), {}, responsive=True)
    parsed = _frame_attributes(text, responsive)
    if not parsed:
        return None
    url, settings = parsed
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


def legacy_youtube(text):
    """Read the video ID from the single-player Flash template."""
    if not isinstance(text, str):
        return None
    match = re.fullmatch(
        r'<embed class="qmedia" height="[1-9][0-9]*" pluginspage="https?://adobe\.com/flashplayer/" '
        rf'quality="best" src="https://www\.youtube\.com/v/({_ID})" '
        r'width="[1-9][0-9]*" wmode="transparent"\s*(?:/>|></embed>)'
        r'(?:\s*<div><br\s*/>\s*&nbsp;</div>)?',
        text.strip(),
    )
    return _BASE + match[1] if match else None


def archived_flash_object(raw):
    """Recover a static library locator without importing the plugin HTML."""
    if (raw.get("QuestionType") != "DB" or raw.get("Selector") != "TB"
            or any(raw.get(k) for k in ("QuestionJS", "Choices", "Answers", "Language",
                                        "DisplayLogic", "InPageDisplayLogic", "SkipLogic", "Graphics"))):
        return None
    text = raw.get("QuestionText")
    if not isinstance(text, str) or any(raw.get(k, text) != text
                                         for k in ("QuestionText_Safe", "QuestionText_Unsafe")):
        return None
    match = re.fullmatch(
        r'<object classid="clsid:D27CDB6E-AE6D-11cf-96B8-444553540000" '
        r'codebase="https?://download\.macromedia\.com/pub/shockwave/cabs/flash/swflash\.cab#version=[0-9,]+" '
        r'height="(?P<height>[1-9][0-9]{0,4})" width="(?P<width>[1-9][0-9]{0,4})">\s*'
        r'<param name="movie" value="(?P<url>https://(?:[a-zA-Z0-9-]+\.)+qualtrics\.com/'
        r'(?:CP|ControlPanel)/File\.php\?F=F_[a-zA-Z0-9]+)"\s*/>\s*'
        r'<param name="quality" value="(?P<quality>high|medium|low)"\s*/>\s*'
        r'<embed height="(?P=height)" pluginspage="https?://www\.macromedia\.com/go/getflashplayer" '
        r'quality="(?P=quality)" src="(?P=url)" type="application/x-shockwave-flash" '
        r'width="(?P=width)"></embed>\s*</object>', text.strip(),
    )
    if match:
        return dict(url=match["url"], width=int(match["width"]), height=int(match["height"]),
                    quality=match["quality"], requires_replacement=True)


def archived_embed(text, replacements):
    """Keep a legacy qmedia reference as an inert link only."""
    if not isinstance(text, str):
        return None
    quicktime = re.fullmatch(
        r'<embed align="middle" autoplay="(?:false|true)" bgcolor="white" class="qmedia" '
        r'controller="(?:false|true)" height="[1-9][0-9]*" '
        r'pluginspage="https?://www\.apple\.com/quicktime/download/" '
        r'src="(https://(?:[a-zA-Z0-9-]+\.)+qualtrics\.com/(?:CP|ControlPanel)/File\.php\?F=F_[a-zA-Z0-9]+)" '
        r'type="video/quicktime" width="[1-9][0-9]*"\s*/>',
        text.strip(),
    )
    if quicktime:
        return replacements.get(quicktime[1], quicktime[1])
    return legacy_youtube(text)


def native_player(text, prompt, replacements):
    """Read one static HTML5 player. Drop obsolete plugin fallbacks entirely."""
    from html.parser import HTMLParser
    from ...coop.completion_redirects import static_https_url

    class Player(HTMLParser):
        kind = source = attrs = None
        closed = False

        def handle_starttag(self, tag, attrs):
            if tag in ("iframe", "object", "script", "track"):
                raise ValueError
            if tag in ("audio", "video", "source"):
                fields = dict(attrs)
                if len(fields) != len(attrs):
                    raise ValueError
                if tag == "source":
                    if (not self.kind or self.closed or self.source or not fields.get("src")
                            or set(fields) - {"src", "type"}
                            or not fields.get("type", self.kind + "/").startswith(self.kind + "/")):
                        raise ValueError
                    self.source = fields["src"]
                else:
                    if self.kind:
                        raise ValueError
                    self.kind, self.attrs = tag, fields
                    self.source = fields.pop("src", None)
            elif tag == "embed" and (not self.kind or self.closed):
                raise ValueError

        def handle_endtag(self, tag):
            if tag in ("audio", "video"):
                if self.kind != tag or self.closed:
                    raise ValueError
                self.closed = True

    parser = Player()
    try:
        parser.feed(text)
        parser.close()
        if not parser.closed or not parser.source:
            return None
        src = static_https_url(parser.source.strip())
    except ValueError:
        return None
    attrs = parser.attrs
    kind = parser.kind
    # Some audio exports use this editor spelling instead of class.
    if kind == "audio" and attrs.get("audioclass") == "qmedia" and "class" not in attrs:
        attrs.pop("audioclass")
    if (attrs.pop("class", "qmedia") != "qmedia"
            or attrs.pop("style", "") not in ("", "font-weight: bold;")
            or set(attrs) - {"autoplay", "controls", "width", "height", "preload"}):
        return None
    settings = dict(kind=kind, src=replacements.get(src, src))
    for flag in ("controls", "autoplay"):
        if flag in attrs and attrs[flag] not in (None, "", flag, "true"):
            return None
        settings[flag] = flag in attrs
    if not (settings["autoplay"] or settings["controls"]):
        return None
    for dim in ("width", "height"):
        if dim in attrs:
            value = attrs[dim] or ""
            if not re.fullmatch("[1-9][0-9]{0,3}", value) or int(value) > 8192:
                return None
            settings[dim] = int(value)
    if "preload" in attrs:
        if attrs["preload"] not in ("none", "metadata", "auto"):
            return None
        settings["preload"] = attrs["preload"]
    # Require the fallback generated by the importer to refer to this exact source.
    marker = re.compile(r"\[" + kind + r"\]\s+\[\s*" + re.escape(src) + r"\s*\]")
    if len(marker.findall(prompt)) != 1:
        return None
    updated = marker.sub(lambda m: f"[{kind}] [{settings['src']}]", prompt)
    return settings, updated
