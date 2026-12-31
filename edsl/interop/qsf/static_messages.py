"""Translate passive choice-free QSF passages to native SurveyMessage Markdown."""

from dataclasses import dataclass
from html.parser import HTMLParser
import re


_HIDDEN = re.compile(r"\s*display\s*:\s*none\s*;?\s*", re.I)


class _MessageVisibility(HTMLParser):
    """Locate text-only hidden elements without reserializing visible HTML."""

    def __init__(self, text):
        super().__init__(convert_charrefs=False)
        self.text = text
        self.lines = [0] + [m.end() for m in re.finditer("\n", text)]
        self.hidden = None
        self.ranges = []
        self.visible_ids = set()
        self.hidden_ids = set()

    def _position(self):
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        style = attributes.get("style") or ""
        if (
            self.hidden or len(attrs) != len(attributes)
            or tag in ("script", "textarea", "title", "template", "noscript")
        ):
            raise ValueError
        if tag == "style":
            self.hidden = (tag, self._position())
        elif re.search(r"display\s*:\s*none\b", style, re.I):
            if (
                tag not in ("p", "div", "span")
                or set(attributes) - {"style", "id", "class"} or not _HIDDEN.fullmatch(style)
            ):
                raise ValueError
            self.hidden = (tag, self._position())
        elif attributes.get("id"):
            self.visible_ids.add(attributes["id"])

    def handle_endtag(self, tag):
        if self.hidden:
            opening, start = self.hidden
            if opening != tag or not self.text.startswith("</", self._position()):
                raise ValueError
            end = self.text.index(">", self._position()) + 1
            if opening == "style":
                # A stylesheet can override inline visibility. Only discard
                # empty sheets or rules that themselves hide elements by ID.
                body = self.text[self.text.index(">", start) + 1:self._position()]
                if not re.fullmatch(r"\s*(?:#[\w-]+\s*\{\s*display\s*:\s*none\s*;?\s*\}\s*)*", body, re.I):
                    raise ValueError
                self.hidden_ids.update(re.findall(r"#([\w-]+)", body))
            self.ranges.append((start, end))
            self.hidden = None


def visible_message_html(text):
    """Remove hidden text before binding answers. Leave ambiguous passages for review."""
    if not re.search(r"(?i)<(?:p|div|span)\b[^>]*\bstyle\s*=[^>]*display\s*:\s*none\b", text):
        return text
    parser = _MessageVisibility(text)
    try:
        parser.feed(text)
        parser.close()
    except ValueError:
        return None
    if parser.hidden or parser.hidden_ids & parser.visible_ids:
        return None
    parts = []
    previous = 0
    for start, end in parser.ranges:
        parts.append(text[previous:start])
        previous = end
    text = "".join([*parts, text[previous:]])
    if any(mark in text for mark in ("{{", "{%", "{#")):
        return None
    return text


class _EmptyFormatting(HTMLParser):
    """Recognize empty text layout, including wrappers left by writing tools."""

    def __init__(self):
        super().__init__()
        self.stack = []

    def handle_starttag(self, tag, attrs):
        if tag == "br" and not attrs:
            return
        if tag not in ("div", "p", "span") or len(dict(attrs)) != len(attrs):
            raise ValueError
        editor = dict(attrs).get("data-grammarly-part") in ("highlights", "button")
        if self.stack and self.stack[-1][1]:
            editor = True
        for key, value in attrs:
            if key == "style" and value is not None:
                for declaration in value.split(";"):
                    if declaration.strip() and not re.fullmatch(
                        r"(?:(?:left|top|width|height|font-size|border-radius|padding|margin)\s*:\s*-?[0-9.]+px"
                        r"|border\s*:\s*0(?:px)?|position\s*:\s*(?:absolute|relative)"
                        r"|box-sizing\s*:\s*content-box|pointer-events\s*:\s*(?:none|all)"
                        r"|overflow\s*:\s*hidden|display\s*:\s*flex|flex-direction\s*:\s*row"
                        r"|font-family\s*:\s*sans-serif|text-align\s*:\s*(?:left|center|right)"
                        r"|transform\s*:\s*(?:scaleX\([0-9.]+\)|translate\([-0-9.% ,]+\)))",
                        declaration.strip(), re.I,
                    ):
                        raise ValueError
            elif not editor or key not in ("data-grammarly-part", "class", "title"):
                raise ValueError
            elif key == "title" and value != "Protected by Grammarly":
                raise ValueError
        self.stack.append((tag, editor))

    def handle_startendtag(self, tag, attrs):
        if tag != "br" or attrs:
            raise ValueError

    def handle_endtag(self, tag):
        if not self.stack or self.stack.pop()[0] != tag:
            raise ValueError

    def handle_data(self, data):
        if data.strip():
            raise ValueError


def empty_formatting(text):
    """Accept only balanced, textless layout. Never copy its markup to Humanize."""
    if not isinstance(text, str) or any(t in text for t in ("<!", "<?", "${", "{{", "{%", "{#")):
        return False
    parser = _EmptyFormatting()
    try:
        parser.feed(text)
        parser.close()
    except ValueError:
        return False
    return not parser.stack


def supported_markup(text):
    if not isinstance(text, str) or any(t in text for t in ("${", "{{", "{%", "{#")):
        return False
    # Plain paragraph and break markup has always been imported as text.
    remainder = re.sub(r"</?(?:p|div|br)\s*/?>", "", text, flags=re.I)
    return (
        not re.search(r"<[a-zA-Z!/?]", remainder)
        or markdown_passage(text) is not None
        or styled_passage(text) is not None
    )


class _MarkdownPassage(HTMLParser):
    """Translate literal text, line breaks and inline emphasis into Humanize Markdown."""

    delimiters = {"b": "**", "strong": "**", "i": "*", "em": "*", "s": "~~"}

    def __init__(self):
        super().__init__()
        self.parts = []
        self.emphasis = None
        self.inside = []

    def handle_starttag(self, tag, attrs):
        if attrs or self.emphasis:
            raise ValueError("nested or styled passage")
        if tag == "br":
            self.parts.append("  \n")
        elif tag == "hr":
            self.parts.append("\n\n---\n\n")
        elif tag in self.delimiters:
            self.emphasis = tag
        else:
            raise ValueError("element requires formatted content")

    def handle_data(self, data):
        # Preserve the literal study text, including punctuation that Markdown
        # would otherwise interpret as emphasis, a heading, a link or a table.
        data = re.sub(r"[\t\r\n\f ]+", " ", data)
        data = re.sub(r"([\\`*_{}\[\]()<>#+.!|~$&=:\-])", r"\\\1", data)
        (self.inside if self.emphasis else self.parts).append(data)

    def handle_endtag(self, tag):
        if tag == "br" or tag == "hr":
            return
        if tag != self.emphasis:
            raise ValueError("unmatched emphasis")
        text = "".join(self.inside)
        leading = text[: len(text) - len(text.lstrip())]
        trailing = text[len(text.rstrip()) :]
        body = text.strip()
        if body:
            mark = self.delimiters[tag]
            self.parts.append(leading + mark + body + mark + trailing)
        else:
            self.parts.append(text)
        self.inside.clear()
        self.emphasis = None


def markdown_passage(text):
    """Return native Markdown for uncomplicated HTML, or None for rich formatting."""
    if not text:
        return None
    parser = _MarkdownPassage()
    try:
        parser.feed(text)
        parser.close()
    except ValueError:
        return None
    if parser.emphasis:
        return None
    result = "".join(parser.parts)
    # A blank line ends a Markdown paragraph. Preserve successive authored
    # line breaks by placing a nonbreaking space on the intervening line.
    return result.replace("  \n  \n", "  \n\u00a0  \n").strip(" \t\r\n") or "\u00a0"


@dataclass
class _Line:
    text: str
    style: dict
    list_id: int = 0
    underline: str = ""
    element: str = "p"


class _StyledLines(HTMLParser):
    """Map authored lines to Markdown paragraphs with individually scoped typography."""

    inline = {"span", "o:p", "strong", "b", "em", "i", "s", "u"}
    headings = {"h1", "h2", "h3", "h4", "h5", "h6"}
    blocks = {"p", "div"} | headings
    properties = {"font-family", "font-size", "font-weight", "color", "text-align"}
    markers = {"u": "__", "strong": "**", "b": "**", "em": "*", "i": "*", "s": "~~"}

    def __init__(self, has_italics):
        super().__init__()
        self.underline_tag = "strong" if has_italics else "em"
        self.markers = dict(self.markers, u="__" if has_italics else "_")
        self.stack = []
        self.lines = []
        self.parts = []
        self.line_style = None
        self.emphasis = set()
        self.list_count = 0

    def finish_line(self, *, blank=False):
        content = "".join(self.parts).strip(" ")
        if content or blank:
            style = self.line_style or (self.stack[-1][1] if self.stack else {})
            in_item = any(tag == "li" for tag, _ in self.stack)
            self.lines.append(
                _Line(
                    content or "\u00a0",
                    style,
                    self.list_count if in_item else 0,
                    self.underline_tag if "u" in self.emphasis else "",
                    next((tag for tag, _ in self.stack if tag in self.headings), "p"),
                )
            )
        self.parts.clear()
        self.emphasis.clear()
        self.line_style = None

    def handle_starttag(self, tag, attrs):
        parents = [parent for parent, _ in self.stack]
        if tag == "li" and parents[-1:] != ["ul"]:
            raise ValueError("list item outside an unordered list")
        if "ul" in parents and tag not in self.inline | {"li"}:
            raise ValueError("complex list item")
        if tag in {"hr", "br"} and not attrs:
            self.finish_line(blank=tag == "br")
            if tag == "hr":
                self.lines.append(_Line("---", {}))
            return
        if tag not in self.blocks | self.inline | {"ul", "li"}:
            raise ValueError("unsupported layout")
        if tag in self.blocks | {"ul", "li"}:
            self.finish_line()
        if tag == "ul":
            self.list_count += 1
        style = dict(self.stack[-1][1]) if self.stack else {}
        for key, value in attrs:
            if key != "style" or value is None:
                raise ValueError("unsupported attribute")
            for entry in filter(str.strip, value.split(";")):
                prop, _, val = entry.partition(":")
                prop, val = prop.strip().lower(), val.strip()
                if prop not in self.properties or not re.fullmatch(
                    r"""[\w .,%#'"-]+""", val
                ):
                    raise ValueError("unsupported style")
                # Alignment on an inline span does not align the containing line.
                if prop != "text-align" or tag in self.blocks:
                    style[prop] = val
        self.stack.append((tag, style))

    def handle_endtag(self, tag):
        if tag in {"br", "hr"}:
            return
        if not self.stack or self.stack[-1][0] != tag:
            raise ValueError("unmatched passage tag")
        if tag in self.blocks | {"ul", "li"}:
            self.finish_line(blank=tag == "li")
        self.stack.pop()

    def handle_data(self, data):
        text = re.sub(r"[\t\r\n\f ]+", " ", data)
        if not text.strip(" "):
            if self.parts:
                self.parts.append(" ")
            return
        style = self.stack[-1][1] if self.stack else {}
        if self.line_style is not None and self.line_style != style:
            raise ValueError("different typography within one Markdown paragraph")
        self.line_style = style
        text = re.sub(r"([\\`*_{}\[\]()<>#+.!|~$&=:\-])", r"\\\1", text)
        text = (
            text.replace(r"\&", "&#38;").replace(r"\>", "&#62;").replace(r"\<", "&#60;")
        )
        self.emphasis.update(tag for tag, _ in self.stack if tag in self.markers)
        if (
            self.underline_tag == "strong"
            and "u" in self.emphasis
            and self.emphasis.intersection({"strong", "b"})
        ):
            raise ValueError("underline and bold need separate inline targets")
        markers = [self.markers[tag] for tag, _ in self.stack if tag in self.markers]
        if markers and text.strip():
            middle = text.strip()
            text = (
                text[: len(text) - len(text.lstrip())]
                + "".join(markers)
                + middle
                + "".join(reversed(markers))
                + text[len(text.rstrip()) :]
            )
        self.parts.append(text)

    def handle_decl(self, decl):
        raise ValueError("unsupported declaration")

    handle_pi = handle_decl
    unknown_decl = handle_decl


def styled_passage(text, *, allow_indent=False):
    if not text or "<" not in text or any(t in text for t in ("${", "{{", "{%", "{#")):
        return None
    parser = _StyledLines(has_italics=bool(re.search(r"<(?:em|i)\b", text, re.I)))
    if allow_indent:
        parser.properties = parser.properties | {"margin-left"}
    try:
        parser.feed(text)
        parser.close()
        if parser.stack:
            return None
        parser.finish_line()
    except ValueError:
        return None
    return parser.lines


def render_styled_passage(name, lines, *, container=".edsl-question-text"):
    """Emit only native Markdown and rules scoped to its rendered elements."""
    root = f'.edsl-survey-item[data-question-name="{name}"] {container}'
    if not lines:
        return "&#160;", root + " > p { display: none; }"
    rules = [root + " { white-space: normal; }", root + " > p { margin: 0; }"]
    paragraphs = []
    previous_list = 0
    for line in lines:
        text = line.text.replace("\u00a0", "&#160;")
        if line.list_id:
            if line.list_id != previous_list:
                paragraphs.append([])
            paragraphs[-1].append("- " + text)
            selector = f"{root} > ul:nth-child({len(paragraphs)}) > li:nth-child({len(paragraphs[-1])})"
        else:
            if line.element != "p":
                text = "#" * int(line.element[1]) + " " + text
            paragraphs.append([text])
            selector = f"{root} > {line.element}:nth-child({len(paragraphs)})"
        previous_list = line.list_id
        if line.style:
            props = " ".join(
                f"{key}: {value};" for key, value in sorted(line.style.items())
            )
            rules.append(f"{selector} {{ {props} }}")
        if line.underline:
            # Markdown supplies an inline emphasis element for this source run.
            # Its original font weight comes from the surrounding passage.
            reset = "font-style" if line.underline == "em" else "font-weight"
            rules.append(
                f"{selector} {line.underline} {{ {reset}: inherit; text-decoration: underline; }}"
            )
    return "\n\n".join("\n".join(p) for p in paragraphs), "\n".join(rules)
