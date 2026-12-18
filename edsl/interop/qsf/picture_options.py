"""Multiple-choice pictures and numerical captions. Labels never double as answer values."""

import re
from html.parser import HTMLParser

from ...scenarios import FileStore
from .choices import choice_definitions, flagged
from .display_graphics import bind_graphic
from .group_rank import _picture_attributes
from .loops import graphic_from_url
from .piping import NumericalEntry


_NUMERIC = re.compile(r"\$\{q://(QID[0-9]+)/ChoiceTextEntryValue\}")


def _layout_tag(tag, attrs):
    """Read passive table layout only. Never copy HTML or arbitrary styles."""
    if tag == "table":
        if attrs.keys() - {"style", "border", "cellpadding", "cellspacing"}:
            return False
        if any(attrs.get(k, "0") != "0" for k in ("border", "cellpadding", "cellspacing")):
            return False
        return all(
            re.fullmatch(r"(?:width|height):[1-9][0-9]{0,3}px", rule)
            for rule in re.sub(r"\s+", "", attrs.get("style") or "").split(";") if rule
        )
    if tag == "td":
        return (
            not attrs.keys() - {"valign", "colspan", "style", "width"}
            and attrs.get("valign", "middle") == "middle"
            and re.fullmatch(r"[1-9][0-9]?", attrs.get("colspan", "1") or "")
            and re.fullmatch(r"[1-9][0-9]{0,3}px", attrs.get("width", "1px") or "")
            and re.fullmatch(r"text-align:\s*(?:left|center|right);?",
                             attrs.get("style", "text-align:left") or "")
        )
    return tag in ("tbody", "tr") and not attrs


class _Label(HTMLParser):
    def __init__(self, bind, graphics, answers=None):
        super().__init__()
        self.parts = []
        self.styles = set()
        self.bind = bind
        self.graphics = graphics
        self.answers = answers
        self.layout = []
        self.rows = 0
        self.cells = 0

    def handle_data(self, data):
        if self.layout and self.layout[-1] != "td" and data.strip():
            raise ValueError("Expected picture table captions inside cells")
        start = 0
        for match in _NUMERIC.finditer(data):
            self.literal(data[start:match.start()])
            source = (self.answers or {}).get((match[1], "ChoiceTextEntryValue", None))
            if not isinstance(source, NumericalEntry):
                raise ValueError("A picture caption needs an earlier numerical entry")
            self.parts.append({"numeric_answer": source.name})
            start = match.end()
        self.literal(data[start:])

    def literal(self, data):
        if any(mark in data for mark in ("${", "$e{", "{{", "{%", "{#", "\x00")):
            raise ValueError("Expected a literal picture caption")
        text = re.sub(r"[ \r\n\t]+", " ", data.replace("\u200b", ""))
        if text.strip():
            self.parts.append(text)

    def handle_starttag(self, tag, attrs):
        if tag in ("table", "tbody", "tr", "td"):
            parent = self.layout[-1] if self.layout else None
            valid = {"table": (None,), "tbody": ("table",), "tr": ("table", "tbody"), "td": ("tr",)}
            if (self.answers is None or parent not in valid[tag] or len(dict(attrs)) != len(attrs)
                    or not _layout_tag(tag, dict(attrs))):
                raise ValueError("Unsupported picture table structure")
            if tag == "tr":
                if self.rows:
                    self.parts.append("\n")
                self.rows += 1
                self.cells = 0
            if tag == "td":
                if self.cells:
                    self.parts.append(" ")
                self.cells += 1
            self.layout.append(tag)
            return
        if self.layout and self.layout[-1] != "td":
            raise ValueError("Expected picture content inside cells")
        if self.layout and tag in ("u", "strong", "i", "div") and not attrs:
            if tag == "div" and self.parts and self.parts[-1] not in (" ", "\n"):
                self.parts.append("\n")
            return
        if self.layout and tag == "font" and attrs == [("color", "#000000")]:
            self.styles.add("color:#000000")
            return
        if tag == "br" and not attrs:
            self.parts.append("\n")
            return
        if tag in ("span", "div") and len(attrs) == 1 and attrs[0][0] == "style":
            style = re.sub(r"\s+", "", attrs[0][1] or "").lower().rstrip(";")
            rules = style.replace("color:rgb(0,0,0)", "color:#000000").split(";")
            if len({r.partition(":")[0] for r in rules}) == len(rules) and all(
                r in ("text-align:center", "color:#000000", "font-family:arial,helvetica,sans-serif")
                or (self.layout and r == "text-align:left")
                or re.fullmatch(r"font-size:[1-9][0-9]?px", r)
                for r in rules
            ):
                self.styles.update(r for r in rules if r != "text-align:left")
                return
        if tag == "font" and dict(attrs) == {"color": "#000000", "face": "Arial, Helvetica, sans-serif"}:
            self.styles.update(("color:#000000", "font-family:arial,helvetica,sans-serif"))
            return
        if tag != "img" or len(dict(attrs)) != len(attrs):
            raise ValueError("Unsupported picture option markup")
        attrs = dict(attrs)
        spec = _picture_attributes(attrs)
        key, file = graphic_from_url(self.graphics, attrs["src"])
        self.parts.append({"field": self.bind(key, file), **spec})

    def handle_endtag(self, tag):
        if tag in ("table", "tbody", "tr", "td"):
            if not self.layout or self.layout.pop() != tag:
                raise ValueError("Mismatched picture table tags")
            return
        if self.layout and tag in ("u", "strong", "i"):
            return
        if tag not in ("img", "br", "div", "span", "font"):
            raise ValueError("Unsupported picture option markup")


def bind_picture(key, file, fields, used):
    if not (isinstance(file, FileStore) and file.base64_string and file.mime_type in (
        "image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp"
    )):
        raise ValueError(f"Supply a raster FileStore for choice picture {key[0]!r}")
    return bind_graphic(key, file, fields, used)


def picture_options(compiler, raw, choices, answers=None):
    """Stage the whole pool before committing any new scenario file fields."""
    fields = compiler.graphic_fields.copy()
    used = compiler.scenario_field_names | compiler.names
    definitions = choice_definitions(raw)

    def bind(key, file):
        return bind_picture(key, file, fields, used)

    content = {}
    styles = []
    for choice in choices:
        item = definitions.get(choice.id)
        if (not isinstance(item, dict) or not re.fullmatch(r"[0-9]+", choice.id)
                or any(v for k, v in item.items() if k not in (
                    "ExpandedGraphicSize",
                    "Display", "Image", "GraphicSize", "TextEntry", "TextEntryForceResponse"
                ))
                or item.get("ExpandedGraphicSize") not in (None, [None, None])
                or any(item.get(k) not in (None, True, False, "true", "false") for k in (
                    "TextEntry", "TextEntryForceResponse"
                ))
                or (flagged(item.get("TextEntryForceResponse")) and not flagged(item.get("TextEntry")))
                or not isinstance(item.get("Display", ""), str)):
            raise ValueError("Unsupported picture option behavior")
        label = _Label(bind, compiler.graphics, answers or {})
        image = item.get("Image")
        if image:
            if (not isinstance(image, dict)
                    or image.keys() - {"Display", "ImageLocation", "GraphicVersion"}
                    or not isinstance(image.get("ImageLocation"), str)
                    or not re.fullmatch(r"IM_[A-Za-z0-9]+", image["ImageLocation"])
                    or not re.fullmatch(r"[0-9]*", str(image.get("GraphicVersion", "")))):
                raise ValueError("Unsupported choice library reference")
            key = image["ImageLocation"], str(image.get("GraphicVersion", ""))
            file = compiler.graphics.get(key, compiler.graphics.get(key[0]) if not key[1] else None)
            # Image.Display is a library filename, sometimes the correct answer.
            spec = {"field": bind(key, file)}
            size = item.get("GraphicSize")
            if size is not None:
                if not isinstance(size, list) or len(size) != 2:
                    raise ValueError("Unsupported library picture size")
                for attr, value in zip(("width", "height"), size):
                    if value is not None:
                        if type(value) is not int or value <= 0:
                            raise ValueError("Invalid library picture dimension")
                        spec[attr] = value
            label.parts.append(spec)
        label.feed(item.get("Display", ""))
        label.close()
        if label.layout:
            raise ValueError("Incomplete picture option table")
        styles.append(label.styles)
        if not any(("field" in p if isinstance(p, dict) else p.strip()) for p in label.parts):
            raise ValueError("Empty picture option")
        content["choice_" + choice.id] = label.parts

    if len(content) != len(choices) or not any(
        isinstance(p, dict) and "field" in p for parts in content.values() for p in parts
    ):
        raise ValueError("Expected distinct picture choices")
    compiler.graphic_fields.update(fields)
    compiler.scenario_field_names.update(used)
    compiler.names.update(field for field, _ in fields.values())
    # Apply only presentation rules shared across the choice pool.
    common = set.intersection(*styles)
    css = []
    if "text-align:center" in common:
        common.remove("text-align:center")
        css.append(".edsl-option-content { display: inline-block; text-align: center; }")
    if common:
        css.append(".edsl-option-text { " + "; ".join(sorted(common)) + "; }")
    return content, css
