"""Map the group and rank columns of a Qualtrics Pick, Group, & Rank item."""

from dataclasses import dataclass, field

from ...questions.write_in_options import primary_write_in, split_write_in


@dataclass
class GroupRankColumns:
    """Group codes follow source order from zero. Positions start at one per group."""

    choices: dict[str, str]
    groups: list[str]
    recode_values: dict[str, str | int] = field(default_factory=dict)
    variable_names: dict[str, str] = field(default_factory=dict)
    alternate_prompt: str | None = None
    write_in_options: dict[str, str] = field(default_factory=dict)
    validation_message: dict = field(default_factory=dict)

    def __post_init__(self):
        if not self.choices or len(set(self.choices.values())) != len(self.choices):
            raise ValueError("A choice needs a unique label for group/rank export.")
        if self.write_in_options:
            primary_write_in(list(self.choices.values()), self.write_in_options, None, False)
        if self.recode_values and (
            not isinstance(self.recode_values, dict)
            or self.recode_values.keys() != self.choices.keys()
            or any(str(code) != cid for cid, code in self.recode_values.items())
        ):
            raise ValueError("Group/rank choice recodes require review")
        if self.variable_names and (
            not isinstance(self.variable_names, dict)
            or self.variable_names.keys() != self.choices.keys()
            or not all(isinstance(v, str) and v.strip() for v in self.variable_names.values())
            or len(set(self.variable_names.values())) != len(self.variable_names)
        ):
            raise ValueError("Group/rank export names require a unique name per choice")
        if not self.groups or len(set(self.groups)) != len(self.groups):
            raise ValueError("A group needs a unique label for group/rank export.")

    @staticmethod
    def _check_base(group_base):
        if type(group_base) is not int or group_base not in (0, 1):
            raise ValueError("Choose a numeric group_base of 0 or 1 for this question.")

    def decode(self, group_cells, rank_cells, *, text_cells=None, blank="", group_base=0):
        """Decode numeric cells with an explicit group base and one-based ranks."""
        self._check_base(group_base)
        if (
            group_cells.keys() != self.choices.keys()
            or rank_cells.keys() != self.choices.keys()
        ):
            raise ValueError("Group and rank columns must match the source choice IDs.")
        text_ids = {cid for cid, label in self.choices.items() if label in self.write_in_options}
        if text_cells is None:
            text_cells = dict.fromkeys(text_ids, blank)
        if not isinstance(text_cells, dict) or text_cells.keys() != text_ids:
            raise ValueError("Text columns must match the write-in choice IDs.")
        positions = {group: {} for group in self.groups}
        for cid, label in self.choices.items():
            group_cell, rank_cell = group_cells[cid], rank_cells[cid]
            detail = text_cells.get(cid, blank)
            if detail != blank:
                if group_cell == blank or not isinstance(detail, str) or not detail.strip():
                    raise ValueError("Only assigned cards can contain write-in text.")
                label += ": " + detail
            elif group_cell != blank and self.write_in_options.get(label) == "required":
                raise ValueError("Missing required card text.")
            if group_cell == rank_cell == blank:
                continue
            for cell in (group_cell, rank_cell):
                if (
                    not isinstance(cell, str)
                    or not cell.isascii()
                    or not cell.isdecimal()
                ):
                    raise ValueError(
                        f"Expected both a group and a rank for choice {cid}."
                    )
            group, rank = int(group_cell), int(rank_cell)
            if str(group) != group_cell or str(rank) != rank_cell:
                raise ValueError("Expected canonical integer group and rank codes.")
            group -= group_base
            if group < 0 or group >= len(self.groups) or rank < 1:
                raise ValueError(
                    f"Group or rank outside the source domain for choice {cid}."
                )
            members = positions[self.groups[group]]
            if rank in members:
                raise ValueError("Duplicate rank within a group.")
            members[rank] = label
        if not any(positions.values()):
            return None
        result = {}
        for group, members in positions.items():
            if set(members) != set(range(1, len(members) + 1)):
                raise ValueError("Ranks within a group must be consecutive.")
            result[group] = [members[i] for i in range(1, len(members) + 1)]
        return result

    def encode(self, answer, *, blank="", group_base=0):
        """Return (group cells, rank cells), each keyed by the authored choice ID."""
        groups, ranks, text = self.encode_with_text(answer, blank=blank, group_base=group_base)
        if any(value != blank for value in text.values()):
            raise ValueError("Use encode_with_text to preserve write-in details.")
        return groups, ranks

    def encode_with_text(self, answer, *, blank="", group_base=0):
        """Return group, rank and write-in columns keyed by original choice IDs."""
        self._check_base(group_base)
        text = {cid: blank for cid, label in self.choices.items() if label in self.write_in_options}
        groups, ranks = dict.fromkeys(self.choices, blank), dict.fromkeys(
            self.choices, blank
        )
        if answer is None:
            return groups, ranks, text
        if not isinstance(answer, dict) or answer.keys() != set(self.groups):
            raise ValueError("Answer must contain each source group.")
        ids = {label: cid for cid, label in self.choices.items()}
        assigned = set()
        for index, group in enumerate(self.groups, start=group_base):
            if not isinstance(answer[group], list):
                raise ValueError("Each group needs an ordered list of choices.")
            for rank, label in enumerate(answer[group], start=1):
                if self.write_in_options:
                    label, detail = split_write_in(label, ids, self.write_in_options)
                    if detail is not None:
                        if detail == blank:
                            raise ValueError("Write-in text conflicts with the blank marker.")
                        text[ids[label]] = detail
                if not isinstance(label, str) or label not in ids or label in assigned:
                    raise ValueError("Unknown or repeated group/rank choice.")
                assigned.add(label)
                groups[ids[label]] = str(index)
                ranks[ids[label]] = str(rank)
        return groups, ranks, text


def _picture_attributes(attrs):
    """Read an authored raster size without copying CSS or arbitrary HTML."""
    import re

    if attrs.keys() - {"src", "width", "height", "alt", "style"} or not attrs.get("src"):
        raise ValueError("Unsupported card image attributes")
    out = {}
    if "alt" in attrs:
        if not isinstance(attrs["alt"], str) or any(
            mark in attrs["alt"] for mark in ("\x00", "\n", "\r", "{{", "{%", "{#", "${")
        ):
            raise ValueError("Invalid picture alternative text")
        out["alt"] = attrs["alt"]
    for key in ("width", "height"):
        if key in attrs:
            if not re.fullmatch(r"[1-9]\d{0,5}", attrs[key] or ""):
                raise ValueError("Invalid card image dimension")
            out[key] = int(attrs[key])
    for declaration in (attrs.get("style") or "").split(";"):
        if not declaration.strip():
            continue
        prop, _, value = declaration.partition(":")
        prop, value = prop.strip().lower(), value.strip().lower()
        if (prop, value) in (("box-sizing", "border-box"), ("border", "0px"), ("vertical-align", "middle")):
            continue
        if prop not in ("width", "height") or not re.fullmatch(r"[1-9]\d{0,5}px", value):
            raise ValueError("Unsupported image presentation")
        size = int(value[:-2])
        if out.setdefault(prop, size) != size:
            raise ValueError("Conflicting card image sizes")
    return out


def _starting_groups(defaults, mapping):
    if not defaults:
        return None
    if not isinstance(defaults, dict) or defaults.keys() - mapping.choices.keys() - {"Groups"}:
        raise ValueError("Unrecognized initial card placement")
    if "Groups" in defaults and defaults["Groups"] != {"Number": len(mapping.groups)}:
        raise ValueError("Wrong number of initial groups")
    groups, ranks = dict.fromkeys(mapping.choices, ""), dict.fromkeys(mapping.choices, "")
    for cid, position in defaults.items():
        if cid == "Groups":
            continue
        if not isinstance(position, dict) or position.keys() != {"Group", "Rank"}:
            raise ValueError("Expected a group and rank for a preassigned card")
        groups[cid], ranks[cid] = position["Group"], position["Rank"]
    return mapping.decode(groups, ranks)


def _required_matches(raw, settings, choices, groups):
    """Translate a conjunction of placements using source IDs and zero-based groups."""
    import re

    from .logic import boolean_expression

    custom = settings.get("CustomValidation")
    qid = raw.get("QuestionID")
    if (
        not isinstance(custom, dict) or custom.keys() - {"Logic", "Message"}
        or not isinstance(custom.get("Message", {}), dict)
        or not isinstance(qid, str) or not qid
        or settings.get("ForceResponse") != "ON"
        or any(str(settings.get(k)) != "1" for k in ("MinChoices", "MaxChoices"))
        or raw.get("DefaultChoices") or len(choices) != len(groups)
    ):
        raise ValueError("Expected a required one-to-one group/rank check")
    matches = {}

    def placement(test):
        locator = test.get("LeftOperand")
        if (
            test.keys() - {"Type", "LogicType", "Operator", "LeftOperand", "ChoiceLocator",
                           "QuestionID", "QuestionIDFromLocator", "QuestionIsInLoop",
                           "Description", "Conjunction", "Conjuction"}
            or test.get("Type") != "Expression" or test.get("LogicType") != "Question"
            or test.get("Operator") != "Selected" or test.get("QuestionID") != qid
            or test.get("QuestionIDFromLocator", qid) != qid
            or test.get("QuestionIsInLoop", "no") != "no"
            or not isinstance(locator, str) or test.get("ChoiceLocator", locator) != locator
        ):
            return None
        found = re.fullmatch(
            rf"q://{re.escape(qid)}/SelectableChoice/Group/([0-9]+)/(0|[1-9][0-9]*)", locator
        )
        if not found:
            return None
        cid, index = found.groups()
        if cid not in choices or int(index) >= len(groups) or groups[int(index)] in matches:
            return None
        matches[groups[int(index)]] = choices[cid]
        return True

    valid = boolean_expression(
        custom.get("Logic"), placement, lambda op, parts: op == "and" and all(parts)
    )
    if not valid or len(matches) != len(groups) or set(matches.values()) != set(choices.values()):
        raise ValueError("Expected exactly one required placement per card and group")
    return matches


def group_rank_question(raw, name, css, *, compiler=None):
    """Compile an ordered choice pool with total or per-group count validation."""
    import re
    from html import unescape

    from ...questions import QuestionGroupRank
    from ...scenarios import FileStore
    from .display_graphics import bind_graphic
    from .loops import graphic_from_url
    from .choices import choice_definitions, simple_order
    from .prompt_content import styled_prompt
    from .questions import display

    selector = raw.get("SubSelector")
    config = raw.get("Configuration") or {}
    visibility = raw.get("DataVisibility") or {}
    if (
        raw.get("Selector") != "DragAndDrop"
        or selector not in ("NoColumns", "Columns")
        or not isinstance(config, dict)
        or config.keys()
        - {"QuestionDescriptionOption", "Stack", "StackItemsInGroups", "NumColumns"}
        or config.get("Stack")
        or config.get("StackItemsInGroups")
        or (selector == "Columns" and str(config.get("NumColumns", 2)) != "2")
        or any(
            raw.get(k)
            for k in (
                "QuestionJS",
                "Language",
                "GradingData",
                "DynamicChoices",
                "DynamicChoicesData",
                "ChoiceDisplayLogic",
            )
        )
        or raw.get("AnswerRandomization") not in (None, {}, {"TotalRandSubset": ""})
        or not isinstance(visibility, dict)
        or any(visibility.values())
    ):
        raise ValueError("Group/rank presentation or dynamic choices require review")
    order_policy = raw.get("Randomization")
    if order_policy and not any(simple_order(order_policy, k) for k in ("All", "None")):
        raise ValueError("Group/rank choice order requires review")

    # Key presentation by the unformatted label. The pool can be shuffled
    # and an item moves between groups without changing its answer value.
    formatted = {"choice_content": {}, "group_content": {}}
    styles = {}
    label_css = ""

    def label(value, target):
        nonlocal label_css
        if not isinstance(value, str) or any(
            token in unescape(value) for token in ("${", "{{", "{%", "{#")
        ):
            raise ValueError("Group/rank label needs static content")
        if not re.search(r"<[!?/a-zA-Z]", value):
            return unescape(value).strip()
        text = display(value)
        nodes, label_css = styled_prompt(
            value, name, container=".edsl-group-rank-label", styles=styles
        )
        formatted[target][text] = nodes
        return text

    definitions = choice_definitions(raw)
    order = raw.get("ChoiceOrder")
    if (
        not isinstance(definitions, dict)
        or not isinstance(order, list)
        or len(order) != len(definitions)
        or set(map(str, order)) != definitions.keys()
    ):
        raise ValueError("Group/rank source choice IDs and order do not agree")
    choices = {}
    cards = {}
    # Only publish fields once the whole question and its presentation validate.
    fields = compiler.graphic_fields.copy() if compiler else {}
    used = compiler.scenario_field_names | compiler.names if compiler else set()

    def bind(key, file):
        if not isinstance(file, FileStore) or not file.base64_string or file.mime_type not in (
            "image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp"
        ):
            raise ValueError(f"Supply a raster FileStore for card {key[0]!r}")
        return bind_graphic(key, file, fields, used)

    def picture(attrs):
        spec = _picture_attributes(attrs)
        if compiler is None:
            raise ValueError("Missing card image bindings")
        key, file = graphic_from_url(compiler.graphics, attrs["src"])
        return {"field": bind(key, file), **spec}

    card_urls = set()

    def picture_label(value):
        found = []

        def record(attrs, _tag):
            spec = picture(attrs)
            card_urls.add(attrs["src"])
            found.append(spec)
            return spec

        content, _ = styled_prompt(value, name, image=record)

        def visible(nodes):
            return any(
                node.replace("\u200b", "").strip() if isinstance(node, str)
                else visible(node.get("children", [])) for node in nodes
            )

        if len(found) != 1 or visible(content):
            raise ValueError("Expected a single picture with no additional card wording")
        return found[0]

    entries = {}
    for cid in map(str, order):
        item = definitions[cid]
        if isinstance(item, dict) and item.get("TextEntry") in (True, "true", "1"):
            item = item.copy()
            item.pop("TextEntry")
            required = item.pop("TextEntryForceResponse", False)
            if required not in (True, False, "true", "false", "1", "0", "ON", "OFF"):
                raise ValueError("Unknown card write-in requirement")
            if item.get("TextEntryValidation") in (None, "", "None"):
                item.pop("TextEntryValidation", None)
            entries[cid] = "required" if required in (True, "true", "1", "ON") else "optional"
        if not isinstance(item, dict) or any(
            value for key, value in item.items() if key not in ("Display", "Image")
        ):
            raise ValueError("Group/rank choice has additional behavior")
        if not item.get("Image"):
            value = item.get("Display")
            if isinstance(value, str) and re.search(r"<img\b", value, re.I) and cid.isdecimal():
                choices[cid] = f"card_{cid}"
                cards[choices[cid]] = {**picture_label(value), "show_label": False}
                continue
            choices[cid] = label(item.get("Display"), "choice_content")
            continue
        image = item["Image"]
        if (
            compiler is None or not isinstance(image, dict)
            or image.keys() - {"Display", "ImageLocation", "GraphicVersion"}
            or not isinstance(image.get("ImageLocation"), str)
            or not re.fullmatch(r"IM_[a-zA-Z0-9]+", image["ImageLocation"])
            or not re.fullmatch(r"[0-9]*", str(image.get("GraphicVersion", "")))
            or not cid.isdecimal()
        ):
            raise ValueError("Unsupported group/rank image reference")
        key = (image["ImageLocation"], str(image.get("GraphicVersion", "")))
        file = compiler.graphics.get(key, compiler.graphics.get(key[0]))
        # The library name can disclose the intended group. Only the
        # choice's own Display is respondent-facing.
        caption = label(item.get("Display", ""), "choice_content")
        choices[cid] = caption or f"card_{cid}"
        cards[choices[cid]] = {"field": bind(key, file), "show_label": bool(caption)}
    raw_groups = raw.get("Groups")
    if not isinstance(raw_groups, list) or str(len(raw_groups)) != str(
        raw.get("NumberOfGroups")
    ):
        raise ValueError("Group/rank groups do not match the declared count")
    groups = [label(g, "group_content") for g in raw_groups]
    validation = raw.get("Validation") or {}
    if not isinstance(validation, dict) or validation.keys() - {"Settings"}:
        raise ValueError("Group/rank validation requires review")
    settings = validation.get("Settings", {})
    if not isinstance(settings, dict):
        raise ValueError("Invalid group/rank validation settings")
    force = settings.get("ForceResponse", "OFF")
    kind = settings.get("Type", "None")
    if (
        force not in ("ON", "OFF")
        or settings.keys() - {"Type", "ForceResponse", "MinChoices", "MaxChoices"}
        - ({"CustomValidation"} if kind == "CustomValidation" else set())
        or kind not in ("None", "ChoiceRange", "GroupChoiceRange", "CustomValidation")
    ):
        raise ValueError("Group/rank validation requires review")
    limits = {}
    message = {}
    if kind == "CustomValidation":
        limits["required_matches"] = _required_matches(raw, settings, choices, groups)
        message = settings["CustomValidation"].get("Message", {}).copy()
    elif kind == "None":
        if force == "ON" or any(settings.get(k) for k in ("MinChoices", "MaxChoices")):
            raise ValueError("Group/rank required placement needs an explicit range")
    else:
        total = kind == "ChoiceRange"
        for key, target in (
            ("MinChoices", "min_items" if total else "min_per_group"),
            ("MaxChoices", "max_items" if total else "max_per_group"),
        ):
            value = settings.get(key)
            if value in (None, ""):
                continue
            if not str(value).isascii() or not str(value).isdecimal():
                raise ValueError("Invalid group/rank bound")
            limits[target] = int(value)
    if force == "ON":
        limits["min_items"] = max(1, limits.get("min_items", 0))
    text = raw.get("QuestionText") or ""
    if not isinstance(text, str):
        raise ValueError("Invalid group/rank prompt")
    prompt = display(text)
    if not prompt and text.strip() == "&nbsp;" and raw.get("DefaultChoices"):
        # Instructions can be on an earlier page. Keep the authored spacer.
        prompt = "\u00a0"
    if not prompt or any(token in text for token in ("${", "{{", "{%", "{#")):
        raise ValueError("Group/rank prompt needs a static stimulus")
    if raw.get("QuestionText_Safe") and display(raw["QuestionText_Safe"]) != prompt:
        raise ValueError("Group/rank alternate prompt differs from the current text")
    alternate = raw.get("QuestionText_Unsafe")
    current_text = prompt
    prompt_urls = set()
    content = None
    if re.search(r"<[a-zA-Z]", text):
        references = []

        def prompt_image(attrs, tag):
            spec = picture(attrs)
            prompt_urls.add(attrs["src"])
            # Keep the model stimulus and the Humanize nodes in the same order.
            references.append((tag, spec))
            return spec

        content, rules = styled_prompt(text, name, image=prompt_image)
        model_text = text
        for tag, spec in references:
            alt = re.sub(r"([\\\[\]])", r"\\\1", spec.get("alt", ""))
            model_text = model_text.replace(tag, "![" + alt + "]({{ scenario." + spec["field"] + " }})", 1)
        prompt = display(model_text)
    if alternate and not isinstance(alternate, str):
        raise ValueError("Invalid group/rank alternate prompt")
    if alternate and display(alternate) != current_text:
        description = raw.get("QuestionDescription") or ""
        if not isinstance(description, str):
            raise ValueError("Invalid group/rank question description")
        if display(description) == current_text:
            styled_prompt(alternate, name)
        else:
            # A generated description can end at 100 characters. Only accept
            # that prefix when the current illustrations match every card
            # and the older version depicts a different set of pictures.
            prefix = " ".join(display(description[:-3]).split())
            if not (
                config.get("QuestionDescriptionOption") == "UseText"
                and len(description) == 100 and description.endswith("...") and prefix
                and " ".join(current_text.split()).startswith(prefix)
                and not " ".join(display(alternate).split()).startswith(prefix)
                and card_urls and prompt_urls == card_urls and len(cards) == len(choices)
            ):
                raise ValueError("Group/rank alternate prompt differs from the current text")
            draft_urls = set()

            def draft_image(attrs, _tag):
                spec = _picture_attributes(attrs)
                graphic_from_url({}, attrs["src"])  # Validate without binding a file.
                draft_urls.add(attrs["src"])
                return spec

            styled_prompt(alternate, name, image=draft_image)
            if not draft_urls or draft_urls & card_urls:
                raise ValueError("Ambiguous group/rank draft images")
    else:
        alternate = None
    modes = {choices[cid]: mode for cid, mode in entries.items()}
    mapping = GroupRankColumns(
        choices, groups, raw.get("RecodeValues") or {}, raw.get("VariableNaming") or {},
        alternate_prompt=alternate, write_in_options=modes, validation_message=message,
    )
    question = QuestionGroupRank(
        name, prompt, list(choices.values()), groups, choice_images=cards or None,
        write_in_options=modes or None, initial_groups=_starting_groups(raw.get("DefaultChoices"), mapping),
        **limits
    )
    presentation = {
        **{key: content for key, content in formatted.items() if content},
        "optional": force == "OFF",
        "columns": 2 if selector == "Columns" else 1,
    }
    if content is not None:
        presentation["prompt_content"] = content
        css[name] = rules
    if label_css:
        css[name] = "\n".join(filter(None, [css.get(name), label_css]))
    if compiler and len(fields) != len(compiler.graphic_fields):
        compiler.graphic_fields.update(fields)
        compiler.scenario_field_names.update(used)
        compiler.names.update(field for field, _ in fields.values())
    return question, mapping, presentation
