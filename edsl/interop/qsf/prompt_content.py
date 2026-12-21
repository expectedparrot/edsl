"""Translate passive Qualtrics prompt elements into Humanize content and scoped CSS."""

from html.parser import HTMLParser
import re


class _PromptParser(HTMLParser):
    tags = {"p", "div", "span", "br", "strong", "b", "em", "i", "u", "s", "o:p"}
    aliases = {"o:p": "span"}
    properties = {
        "font-family",
        "font-size",
        "font-style",
        "font-weight",
        "line-height",
        "color",
        "text-align",
        "text-decoration",
        "text-decoration-line",
        "text-indent",
        "text-transform",
        "letter-spacing",
        "word-spacing",
        "white-space",
        "font-variant-caps",
        "font-variant-numeric",
        "font-variant-east-asian",
        "font-stretch",
        "background-color",
        "caret-color",
    }
    # These Word editing hints have no CSS effect in respondent browsers.
    office_hints = {
        "mso-ansi-language",
        "mso-ascii-font-family",
        "mso-hansi-font-family",
        "mso-fareast-font-family",
        "mso-fareast-language",
        "mso-fareast-theme-font",
        "mso-bidi-language",
    }

    def __init__(self):
        super().__init__()
        self.content = []
        self.parents = []
        self.styles = {}

    def append(self, child):
        target = self.parents[-1][1]["children"] if self.parents else self.content
        target.append(child)

    def handle_data(self, text):
        self.append(text)

    def handle_starttag(self, tag, attrs):
        if tag not in self.tags:
            raise ValueError("Unsupported prompt element")
        node = {"tag": self.aliases.get(tag, tag)}
        declarations = []
        for key, value in attrs:
            if key == "lang" and re.fullmatch(
                r"[A-Za-z]{1,8}(?:-[A-Za-z0-9]{1,8})*", value or ""
            ):
                node["lang"] = value
            elif key == "style" and value:
                for declaration in filter(str.strip, value.split(";")):
                    prop, _, val = declaration.partition(":")
                    prop = prop.strip().lower()
                    val = " ".join(val.split())
                    if prop in self.office_hints:
                        continue
                    if prop in {"color", "background-color", "caret-color"}:
                        rgb = re.fullmatch(
                            r"rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)",
                            val,
                            re.I,
                        )
                        if rgb and all(int(channel) <= 255 for channel in rgb.groups()):
                            val = "#" + "".join(
                                f"{int(channel):02x}" for channel in rgb.groups()
                            )
                    if prop not in self.properties or not re.fullmatch(
                        r"""[\w .,%#'"-]+""", val
                    ):
                        raise ValueError("Unsupported prompt declaration")
                    declarations.append(f"{prop}: {val};")
            else:
                raise ValueError("Unsupported prompt attribute")
        if declarations:
            rule = " ".join(declarations)
            node["style_id"] = self.styles.setdefault(rule, len(self.styles) + 1)
        if tag in {"div", "p"} and any(t == "p" for t, _ in self.parents):
            raise ValueError("Implicit paragraph boundary")
        self.append(node)
        if tag != "br":
            node["children"] = []
            self.parents.append((tag, node))

    def handle_endtag(self, tag):
        if tag == "br":
            return
        if not self.parents or self.parents[-1][0] != tag:
            raise ValueError("Unmatched prompt element")
        self.parents.pop()

    def handle_decl(self, decl):
        raise ValueError("Unsupported prompt declaration")

    handle_pi = unknown_decl = handle_decl


class _TranslatedCaptionParser(_PromptParser):
    """Static translated captions. A closing block also ends its inline styles."""

    def handle_starttag(self, tag, attrs):
        if tag == "h2" and not attrs and not self.parents:
            super().handle_starttag("div", [("style", "font-size: 1.5em; font-weight: bold")])
            self.parents[-1] = ("h2", self.parents[-1][1])
        else:
            super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in ("div", "h2"):
            while self.parents and self.parents[-1][0] in ("span", "strong", "em", "b", "i"):
                self.parents.pop()
        super().handle_endtag(tag)


class _PassageSpans(_PromptParser):
    """Accept only inline spans and known passive clipboard defaults."""

    tags = {"span"}

    def handle_starttag(self, tag, attrs):
        if not attrs:
            return super().handle_starttag(tag, attrs)
        if len(attrs) != 1 or attrs[0][0] != "style" or not attrs[0][1]:
            raise ValueError("Unsupported inline passage attribute")
        styles = []
        for declaration in attrs[0][1].split(";"):
            key, _, value = declaration.partition(":")
            if (key.strip().lower(), value.strip().lower()) in {
                ("display", "inline !important"), ("float", "none"),
                ("-moz-text-size-adjust", "auto"), ("-webkit-text-stroke-width", "0px"),
            }:
                continue
            styles.append(declaration)
        super().handle_starttag(tag, [("style", ";".join(styles))] if any(styles) else [])


def styled_field_passage(text, name):
    """Use scoped Markdown styles so scenario slots stay in the rendered message."""
    from html import escape
    from .static_messages import markdown_passage

    if any(mark in text for mark in ("${", "{{", "{%", "{#")) or "<span" not in text:
        return None
    parser = _PassageSpans()
    try:
        parser.feed(text)
        parser.close()
    except ValueError:
        return None
    if parser.parents:
        return None
    styles = {number: rule for rule, number in parser.styles.items()}
    runs = []

    def collect(parts, inherited):
        for node in parts:
            if isinstance(node, str):
                if runs and runs[-1][0] == inherited:
                    runs[-1][1] += node
                else:
                    runs.append([inherited, node])
            else:
                css = styles.get(node.get("style_id"))
                collect(node["children"], inherited + ((css,) if css and inherited[-1:] != (css,) else ()))

    collect(parser.content, ())
    if not runs:
        return None
    common = list(runs[0][0])
    while common and not all(style[:len(common)] == tuple(common) for style, _ in runs):
        common.pop()
    root = f'.edsl-survey-item[data-question-name="{name}"] .edsl-question-text'
    rules = [root + " { white-space: normal; " + " ".join(common) + " }"]
    parts = []
    for style, literal in runs:
        extra = style[len(common):]
        if extra:
            # One static emphasis run. Leave slots outside its delimiters.
            if len(rules) > 1 or "QsfPassageSlot" in literal or not literal.strip():
                return None
            rules.append(root + " strong { font-weight: inherit; " + " ".join(extra) + " }")
            parts.append("<strong>" + escape(literal) + "</strong>")
        else:
            parts.append(escape(literal))
    body = markdown_passage("".join(parts))
    return (body, "\n".join(rules)) if body else None


class _CaptionParser(_PromptParser):
    """Translate isolated editor fragments without admitting arbitrary attributes."""

    tags = _PromptParser.tags | {"font"}
    aliases = {**_PromptParser.aliases, "font": "span"}
    sizes = ("x-small", "small", "medium", "large", "x-large", "xx-large", "xxx-large")

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, self.presentation(tag, attrs))

    @classmethod
    def presentation(cls, tag, attrs):
        hints, remaining = [], []
        for key, value in attrs:
            if key == "id" and re.fullmatch(
                r"docs-internal-guid-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}",
                value or "", re.I,
            ):
                continue  # Paste metadata. Never copy identifiers into the page.
            if tag in ("p", "div") and key == "align" and (value or "").lower() in (
                "left", "right", "center", "justify",
            ):
                hints.append(("style", f"text-align: {value.lower()}"))
            elif tag == "font" and key == "size" and re.fullmatch("[1-7]", value or ""):
                hints.append(("style", f"font-size: {cls.sizes[int(value) - 1]}"))
            elif tag == "font" and key == "color" and re.fullmatch(
                r"#[0-9a-fA-F]{6}", value or ""
            ):
                hints.append(("style", f"color: {value}"))
            else:
                remaining.append((key, value))
        # HTML presentation hints have lower priority than inline CSS.
        return hints + remaining

    def handle_endtag(self, tag):
        # A stray closer in a scale label cannot close a previous label. Never
        # skip a mismatched closer when its opening tag is still on the stack.
        if tag in ("div", "font") and not any(t == tag for t, _ in self.parents):
            return
        super().handle_endtag(tag)


class _CardPromptParser(_PromptParser):
    """Static card instructions and picture-only labels."""

    tags = _PromptParser.tags | {"font", "ul", "li"}
    properties = _PromptParser.properties | {"box-sizing", "margin", "padding"}
    aliases = {**_PromptParser.aliases, "font": "span"}

    def __init__(self, image):
        super().__init__()
        self.image = image

    def handle_starttag(self, tag, attrs):
        if tag == "img":
            if len(attrs) != len(dict(attrs)):
                raise ValueError("Duplicate image attributes")
            if self.image is None:
                raise ValueError("Missing picture bindings")
            self.append({"tag": "img", **self.image(dict(attrs), self.get_starttag_text())})
            return
        if tag == "li" and (not self.parents or self.parents[-1][0] != "ul"):
            raise ValueError("List item outside its list")
        clean = []
        for key, value in attrs:
            if tag == "font" and key == "face" and re.fullmatch(r"[\w ,.-]+", value or ""):
                key, value = "style", "font-family: " + value
            if key == "style" and value:
                # Keep the editor's zero spacing and border-box defaults.
                defaults = r"\s*(?:box-sizing:\s*border-box|(?:padding|margin):\s*0(?:px)?)\s*"
                for declaration in value.split(";"):
                    prop = declaration.partition(":")[0].strip().lower()
                    if prop in ("box-sizing", "padding", "margin") and not re.fullmatch(defaults, declaration):
                        raise ValueError("Unsupported editor spacing")
            clean.append((key, value))
        super().handle_starttag(tag, clean)

    def handle_startendtag(self, tag, attrs):
        if tag == "img":
            self.handle_starttag(tag, attrs)
        else:
            super().handle_startendtag(tag, attrs)


class _GraphicPromptParser(_CardPromptParser):
    """Graphic captions can combine editor formatting, lists and pictures."""

    def handle_endtag(self, tag):
        # Pasted Office captions can close a span whose opener was stripped.
        if tag == "span" and not any(t == tag for t, _ in self.parents):
            return
        super().handle_endtag(tag)

    properties = _CardPromptParser.properties | {"vertical-align", "margin-left"}
    office_hints = _PromptParser.office_hints | {
        "mso-bidi-font-size", "mso-bidi-font-family", "mso-bidi-theme-font", "mso-font-kerning", "language",
    }

    def handle_starttag(self, tag, attrs):
        if tag != "img":
            attrs = _CaptionParser.presentation(tag, attrs)
            attrs = [(k, v) for k, v in attrs if (k, v) != ("style", "")]
            for key, value in attrs:
                if key != "style" or not value:
                    continue
                for declaration in value.split(";"):
                    prop, _, val = declaration.partition(":")
                    if prop.strip().lower() == "margin-left" and not re.fullmatch(r"\d{1,3}px", val.strip()):
                        raise ValueError("Unsupported caption indent")
                    if prop.strip().lower() == "vertical-align" and val.strip() != "baseline":
                        raise ValueError("Unsupported caption alignment")
        super().handle_starttag(tag, attrs)


class _PassageParser(_CardPromptParser):
    """Choice-free reading passages can include static, labeled references."""

    tags = _CardPromptParser.tags | {"a"}

    def handle_starttag(self, tag, attrs):
        if len(attrs) != len(dict(attrs)):
            raise ValueError("Duplicate passage attributes")
        if tag == "img":
            # Associate the float with this picture only. The raster parser
            # still validates every other declaration, dimension and binding.
            image = dict(attrs)
            declarations = (image.get("style") or "").split(";")
            floats = [d for d in declarations if d.partition(":")[0].strip().lower() == "float"]
            if floats:
                side = floats[0].partition(":")[2].strip().lower()
                if len(floats) != 1 or side not in ("left", "right"):
                    raise ValueError("Unsupported picture float")
                image["style"] = ";".join(d for d in declarations if d != floats[0])
                super().handle_starttag(tag, list(image.items()))
                parts = self.parents[-1][1]["children"] if self.parents else self.content
                parts[-1]["style_id"] = self.styles.setdefault(f"float: {side};", len(self.styles) + 1)
                return
        if tag == "font":
            attrs = _CaptionParser.presentation(tag, attrs)
        if tag in ("span", "em", "b", "strong"):
            # Inline classes left by Gmail and the editor carry no behavior.
            attrs = [(k, v) for k, v in attrs if (k, v) not in {
                ("class", "il"), ("class", "cursor-hover")
            }]
        if tag != "a":
            return super().handle_starttag(tag, attrs)
        from ...coop.prompt_links import validate_prompt_link

        options = dict(attrs)
        href = options.pop("href", None)
        validate_prompt_link(href)
        if options.pop("target", "_blank") != "_blank":
            raise ValueError("Unsupported link target")
        super().handle_starttag(tag, list(options.items()))
        self.parents[-1][1]["href"] = href

    def handle_endtag(self, tag):
        if tag == "a" and self.parents and self.parents[-1][0] == "a":
            from ...coop.coop_humanize_schema import PromptElement

            PromptElement.model_validate(self.parents[-1][1])
        super().handle_endtag(tag)


def styled_prompt(text, name, *, container=".edsl-question-text", caption_index=None, styles=None, image=None, graphic=False, passage=False, translated_caption=False):
    if any(mark in text for mark in ("${", "{{", "{%", "{#")):
        raise ValueError("Dynamic prompt content requires review")
    if translated_caption:
        parser = _TranslatedCaptionParser()
    elif passage:
        parser = _PassageParser(image)
    elif graphic:
        parser = _GraphicPromptParser(image)
    elif image is not None:
        parser = _CardPromptParser(image)
    elif caption_index is None:
        parser = _PromptParser()
    else:
        parser = _CaptionParser()
        container = f".edsl-slider-caption-{caption_index}"
    if styles is not None:
        # Related fragments share one stylesheet but have independent markup.
        parser.styles = styles
    parser.feed(text)
    parser.close()
    if (image is not None or graphic or passage or translated_caption) and parser.parents:
        raise ValueError("Unclosed card content")
    root = f'.edsl-survey-item[data-question-name="{name}"] {container}'
    rules = [root + " { white-space: normal; }"]
    rules.extend(
        f"{root} .edsl-prompt-style-{number} {{ {style} }}"
        for style, number in parser.styles.items()
    )
    return parser.content, "\n".join(rules)
