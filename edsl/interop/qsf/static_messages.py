"""Translate passive choice-free QSF passages to native SurveyMessage Markdown."""

from html.parser import HTMLParser
import re


def supported_markup(text):
    if not isinstance(text, str) or any(t in text for t in ("${", "{{", "{%", "{#")):
        return False
    # Plain paragraph and break markup has always been imported as text.
    remainder = re.sub(r"</?(?:p|div|br)\s*/?>", "", text, flags=re.I)
    return (
        not re.search(r"<[a-zA-Z!/?]", remainder) or markdown_passage(text) is not None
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
