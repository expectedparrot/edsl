"""Translate passive Qualtrics prompt elements into Humanize content and scoped CSS."""

from html.parser import HTMLParser
import re


class _PromptParser(HTMLParser):
    tags = {"p", "div", "span", "br", "strong", "b", "em", "i", "u", "s", "o:p"}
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
        node = {"tag": "span" if tag == "o:p" else tag}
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
                    if prop in {"color", "background-color"}:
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


def styled_prompt(text, name, *, container=".edsl-question-text"):
    if any(mark in text for mark in ("${", "{{", "{%", "{#")):
        raise ValueError("Dynamic prompt content requires review")
    parser = _PromptParser()
    parser.feed(text)
    parser.close()
    root = f'.edsl-survey-item[data-question-name="{name}"] {container}'
    rules = [root + " { white-space: normal; }"]
    rules.extend(
        f"{root} .edsl-prompt-style-{number} {{ {style} }}"
        for style, number in parser.styles.items()
    )
    return parser.content, "\n".join(rules)
