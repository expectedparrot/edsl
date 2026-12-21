"""Render choice-free budget recaps with Coopr's native Markdown tables."""

import json
import re
from xml.etree import ElementTree as ET

from .piping import BudgetEntry, pipe_text


_PIPE = re.compile(r"\$\{q://(QID\w+)/(ChoiceNumericEntryValue)/([0-9]+)\}")
_RULE = re.compile(r"\.([\w-]+)(?:\s+(\.[\w-]+|td|th))?\s*\{([^{}]*)\}")
_VISUAL = {
    "background-color": r"#[a-fA-F0-9]{6}",
    "font-size": r"[1-4][0-9]px",
    "font-family": r"Arial,\s*sans-serif|Helvetica",
    "font-weight": "normal|bold",
    "font-style": "normal|italic",
    "text-decoration": "underline",
    "vertical-align": "top|middle|bottom",
    "padding": r"\d{1,2}px(?: \d{1,2}px)?",
}
# Coopr supplies borders and a keyboard-scrollable wrapper for narrow screens.
_GRID = {
    "border-collapse": "collapse", "border-spacing": "0", "border-width": "1px",
    "border-style": "solid", "overflow": "hidden", "word-break": "normal",
}
_ATTRS = {
    "root": set(), "span": {"style"}, "div": set(), "br": set(), "style": {"type"},
    "table": {"class", "width"}, "colgroup": set(), "col": {"style"},
    "tbody": set(), "tr": set(), "th": {"class"}, "td": {"class"},
}


def _check(ok):
    if not ok:
        raise ValueError("Unsupported recap table")


def _style(source):
    result = {}
    for declaration in source.split(";"):
        if declaration.strip():
            key, _, value = declaration.partition(":")
            key, value = key.strip(), value.strip()
            if key in _GRID:
                _check(value == _GRID[key])
            else:
                _check(key in _VISUAL and re.fullmatch(_VISUAL[key], value))
                result[key] = value
    return result


def _label(node):
    styles = _style(node.get("style", ""))
    while len(node):
        _check(len(node) == 1 and node[0].tag == "span" and not (node.text or "").strip())
        node = node[0]
        styles.update(_style(node.get("style", "")))
    return (node.text or "").strip(), styles


def _plain(text):
    _check(text and not re.search(r"[{}<>|\\*_\[\]~\x60\r\n]|https?://|www\.|@", text))
    return text


def _table(source):
    _check(len(source) <= 100000 and not re.search(r"<!|<\?|\{\{|\{%|\{#|\$e\{", source))
    xml = re.sub(r"<(br|col)(\s[^<>]*?)?(?<!/)>", r"<\1\2/>", source.replace("&nbsp;", "&#160;"))
    root = ET.fromstring("<root>" + xml + "</root>")
    for node in root.iter():
        _check(node.tag in _ATTRS and not set(node.attrib) - _ATTRS[node.tag])
        _check(not (node.tail or "").strip())
        if node.tag not in ("td", "th", "span", "style"):
            _check(not (node.text or "").strip())
    _check(1 <= len(root) <= 50)
    intro, style = [], {}
    for node in list(root)[:-1]:
        if node.tag in ("div", "br") and not len(node):
            continue
        _check(node.tag == "span" and not intro)
        text, style = _label(node)
        _check(not re.match(r"(?:[#>+!-]|[0-9]+[.)]\s)", text))
        intro.append(_plain(text))
    children = list(root[-1]) if root[-1].tag == "div" else [root[-1]]
    if children and children[-1].tag == "br" and not len(children[-1]):
        children.pop()
    _check([n.tag for n in children] in (["style", "table"], ["table"]))
    table = children[-1]
    _check(re.fullmatch(r"\d{1,4}(?:px)?", table.get("width", "0")))
    rules = {}
    if len(children) == 2:
        sheet = children[0]
        _check(not len(sheet) and sheet.get("type", "text/css") == "text/css")
        text = sheet.text or ""
        _check(not _RULE.sub("", text).strip())
        for parent, selector, declarations in _RULE.findall(text):
            _check(parent == table.get("class"))
            rules.setdefault(selector, {}).update(_style(declarations))
    if len(table) and table[0].tag == "colgroup":
        for col in table[0]:
            _check(col.tag == "col" and not len(col) and re.fullmatch(r"width:\s*\d{1,4}px;?", col.get("style", "")))
        table.remove(table[0])
    if len(table) == 1 and table[0].tag == "tbody":
        table = table[0]
    _check(2 <= len(table) <= 101 and 2 <= len(table[0]) <= 20)
    return intro, style, table, rules


def _parse(source, name, bindings, archived):
    intro, style, table, rules = _table(source)
    css = []
    lines = []
    cells = []

    def scoped(target, spec):
        if spec:
            declarations = "; ".join(f"{key}: {value}" for key, value in spec.items())
            css.append(f'.edsl-survey-item[data-question-name="{name}"] .edsl-question-text {target} {{ {declarations}; }}')

    scoped("p", style)
    for i, row in enumerate(table):
        _check(row.tag == "tr" and len(row) == len(table[0]))
        values = []
        for j, cell in enumerate(row):
            _check(cell.tag == ("td" if i else "th"))
            text, inline = _label(cell)
            selector = "thead" if not i else f"tbody tr:nth-child({i})"
            scoped(f".edsl-table {selector} {cell.tag}:nth-child({j + 1})", {
                **rules.get("", {}), **rules.get(cell.tag, {}),
                **rules.get("." + cell.get("class", ""), {}), **inline,
            })
            match = _PIPE.fullmatch(text)
            if not match:
                values.append(_plain(text))
                continue
            entry = bindings.get(match.groups())
            _check(i and isinstance(entry, BudgetEntry) and "|" not in entry.option)
            qid, _, cid = match.groups()
            cells.append(dict(row=i, column=j + 1, source=qid, choice=cid, option=entry.option,
                              index=entry.index, question=entry.name))
            if archived:
                # Supply a budget per source when reusing a message without its live history.
                args = json.dumps([entry.option, entry.index], ensure_ascii=False)[1:-1]
                expr = f'scenario["{qid}"] | budget_amount({args})'
            else:
                expr = entry.expression()
            values.append("{{ " + expr + " }}")
        lines.append("| " + " | ".join(values) + " |")
        if not i:
            lines.append("| " + " | ".join(["---"] * len(values)) + " |")
    _check(cells and source.count("${") == len(cells))
    return "\n\n".join([*intro, "\n".join(lines)]), "\n".join(css), cells


def budget_recap(raw, bound, name, bindings, *, archived):
    from .questions import is_static_choice_message

    source = raw.get("QuestionText")
    if (not isinstance(source, str) or "<table" not in source or "ChoiceNumericEntryValue/" not in source
            or raw.get("Choices") not in ([], {}) or raw.get("DisplayLogic")
            or not is_static_choice_message(dict(raw, QuestionText="recap",
                                                 QuestionText_Unsafe="", QuestionText_Safe=""))
            or (not archived and pipe_text(source, bindings, prompt=True) != bound)):
        return None
    for key in ("QuestionText_Unsafe", "QuestionText_Safe"):
        draft = raw.get(key, "")
        if not isinstance(draft, str) or re.search(r"<(?:script|iframe|object|embed)\b|\bon\w+\s*=", draft, re.I):
            return None
    try:
        return _parse(source, name, bindings, archived)
    except (ValueError, ET.ParseError):
        return None
