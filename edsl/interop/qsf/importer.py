"""Compile a Qualtrics flow into an EDSL survey and retain source-level findings."""

from __future__ import annotations

import base64
import copy
import json
import re
import warnings
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import unquote
from urllib.request import Request, urlopen

from .country import (
    LOCATION_TEXT, country_alias_test, country_aliases, country_condition,
    country_exit_inputs, country_operand, country_name_fragment, location_aliases, location_map_codes,
)
from .response_quality import (
    quality_expression, quality_inputs, quality_key, quality_predicate, quality_sources,
)
from ...coop.completion_redirects import static_https_url
from ...questions import (
    QuestionCheckBox, QuestionCompute, QuestionMultipleChoice, QuestionRandom, QuestionRank, SurveyMessage,
)
from ...questions.exceptions import QuestionErrors
from ...scenarios import FileStore, Scenario, ScenarioList
from ...surveys.in_page_conditions import (
    ChoiceCondition, ChoiceGroup, ChoiceNotSelected, ChoiceSelected, TextNotEmpty, WriteInChoice,
    choice_skip_expression, choice_sources, validate_in_page_conditions,
)
from ...surveys.rules import group_rank_condition, matrix_column_condition
from ...surveys.qsf_parser import BlockElement, FlowNode, QSFParser, StandardSurvey, response_reminder
from ...surveys.exceptions import SurveyError
from .distinct_rounds import (
    compile_distinct_rounds, compile_display_rounds, compile_unseen_rounds,
    compile_literal_rounds, compile_repeated_literals,
)
from .drill_down import deleted_drill_down_template, drill_down_question, drill_down_test
from .shuffled_treatments import grouped_integer_services, shuffled_treatments
from .page_writes import PageWrites, emit_page_writes, page_writes
from .first_display import first_display, prior_selection, shuffled_sources
from .group_conditions import _has_jump, bind_positions, branch_draw_condition, group_condition, preceding_slider_test, valid_sources
from .budget_math import BudgetMath, calculated_content
from .group_rank import GroupRankColumns, group_rank_question
from .picture_options import picture_options
from .numeric_rows import (
    budget_cells, constant_sum_matrix, fixed_matrix_order, independent_numbers,
    independent_scales, numeric_rows, shuffled_matrix_budget,
)
from .matrix_entries import (
    matrix_complement_source, matrix_complement, matrix_entry_form,
    bind_entries, budget_entry_choices, carried_matrix_rows, entered_form_rows, selected_checkbox_rows, form_choice_options, form_option_params, form_option_keys, grid_source, matrix_rank_source, entry_choices, entry_visibility, matrix_default, submitted_cell_test,
)
from .display_graphics import archived_graphic_link, attach_picture_form, bound_passage, fixed_graphic_text, editor_passage, graphic_message, graphic_prompt, picture_form, reading_passage, slider_feedback
from .treatment_prompts import formatted_message, panel_fragments, label_only, treatment_prompts, bind_treatment_prompts, fixed_sheet, stratified_prompts
from .best_worst import best_worst
from .branch_followups import branch_followup
from .duration_screen import CLOCK, inferred_clock
from .repeated_followups import repeated_followups
from .country_screens import entry_country_screens
from .cell_followups import cell_followup, entry_table
from .displayed_choices import field_sample, option_lookup
from .heat_maps import heat_map, region_index, surplus_region_tests, uniform_click_slots
from .highlights import highlight
from .hot_spots import exact_region_count, hot_spot, prior_region_count, region_selected, trailing_region_labels
from .loop_feedback import numbered_feedback, save_visit_prompts
from .loop_retries import install_retry_exits
from .loops import LOOP_PROMPTS, compile_loop, has_graphic, prompt_graphic, row_condition, loop_reference
from .logic import (
    absent_selection, boolean_expression, constant_display_condition, contradictory_selection,
    device_category, empty_branch_inputs, inactive_question_test, legacy_page_selection, question_exposure,
)
from .archived_timing import archived_choice_history, external_choice_pipes, timer_context
from .browser_metadata import bind_browser_metadata, deleted_metadata_template, user_agent_comparison
from .matrix_carry_templates import deleted_matrix_carry
from .total_confirmations import deleted_total_confirmations
from .interaction_templates import deleted_interaction_template
from .input_templates import deleted_input_template
from .matrix_sliders import deleted_matrix_sliders, matrix_slider_locator
from .matrix_followups import deleted_matrix_followup
from .completion_codes import completion_code
from .rank_thresholds import deleted_rank_threshold, threshold_binding, threshold_locator
from .choice_copy_templates import deleted_choice_copy
from .scale_templates import deleted_scale_template, shuffled_scale_inputs
from .timing import (
    bind_timers, deleted_timer_template, page_submit_comparison, standalone_timer_pages, submitted_timer_metric,
)
from .static_messages import visible_message_html
from .matrix_displays import display_matrix, video_matrix
from .ordinal_groups import compile_ordinal_groups
from .counter_pages import compile_counter_pages
from .prompt_content import styled_prompt
from .text_prefills import text_prefills
from .moderated_text import bind_moderated_text
from .video import (
    archived_embed, archived_flash_object, choice_video, legacy_youtube, media_mapping,
    native_player, replacement_video, responsive_frame, youtube_message,
)
from .questions import (
    archived_player, bound_choice_passage, budget_slider_positions, choice_spacer, convert_item, display, profile_checkboxes,
    checkbox_column_limits, has_numeric_validation, labels, make_name, navigation_messages, source_number, transcription_prompt,
)
from .capabilities import QSFDiagnostic
from .sliders import (
    archived_slider_label, carried_slider_rows, deleted_graphic_source, graphic_rating, slider_pictures,
    slider_row_pool, slider_settings, star_slider,
)
from .piping import (
    SliderValues, RoutedSlider, RoutedText, NumericalEntry, budget_entries, ChoiceRecode, SelectedLabel, SelectedPictures, RankedChoices, choice_field_values,
    static_choice, write_in_sources, checkbox_sources, matrix_sources, rank_sources,
    table_entry_sources, recover_form_reference,
    copied_entry_pipe, transcript_entry_pipe,
    unsubmitted_entry_text, redundant_choice_pipe, excluded_entry_pipe, deleted_entry_labels,
    pipe_answer_math, pipe_choices, pipe_field_labels, pipe_text, stable_choice_labels,
    text_answer_expression, expand_prompt, prompt_sources, static_prompt, prompt_field_key, PROMPT_FIELD,
)
from .choices import (
    collapse_adjacent_choice_ids,
    row_subset,
    CheckboxChoices,
    appended_choice_ids,
    choice_definitions,
    copied_choices,
    choice_slot_order,
    conditional_checkbox_slots,
    choice_subset,
    carousel_matrix_settings,
    drag_drop_matrix_settings,
    effective_choice_order,
    inactive_essay_orders,
    inactive_choice_order,
    matrix_column_order,
    matrix_reversal, choice_reversal, checkbox_group_reversal,
    matrix_row_layout,
    shuffles_budget,
    simple_choice_draw,
    selected_choice_source,
    selected_rank_source,
    entered_rank_source,
    form_choice_source,
    selected_options, selection_identity,
    simple_order,
)
from .quotas import QuotaPlan
from .choice_layouts import restore_choice_layouts
from .screening import screening_test
from .inactive_quotas import inactive_quotas
from .direct_quotas import DirectQuotaPlan, QuestionQuotaPlan, direct_quota_plan
from .entry_quotas import EntryQuotaPlan, entry_quota_plan
from .exit_draws import ExitDrawPlan
from .rank_followups import preference_ranking, extreme_source, extreme_choices
from .rankings import RankColumns, open_rank_entries, shuffle_rank_entries, shuffles_all_choices
from .randomization import (
    position_list,
    block_arm_steps,
    distinct_draw_visits,
    empty_flow_draw,
    without_empty_draw_steps,
    full_block_shuffle,
    edited_question_layout,
    question_layout,
    selected_single_child,
    ordered_flow_blocks,
    preceding_flow_blocks,
    uses_source_order,
)
from .admission_displays import admission_display, verify_admission_displays
from .arm_calculations import calculated_arms, emit_batch, verify_formula_repairs
from .slider_sources import inactive_slider_test
from .field_math import calculation, default_recodes, isolated_scores
from .image_calculations import ImageCalculations
from .conditional_math import (
    compile_calculations, formula, grouped_row_count, integer_totals, score_percentages,
)
from .scoring import arithmetic_field, integer_score_condition, score_expression, score_prompt, scored_visits, shuffled_quizzes, visit_scores
from .scoring import rotation_expression, rotation_prompt, rotation_scores, series_score, retry_feedback
from .side_by_side import archived_row_translations, side_by_side_question, table_visibility, table_write_ins
from .skips import (
    after_jump_guards,
    display_sections,
    matrix_cell,
    entry_comparison,
    ordered_text_comparison,
    entry_presence,
    write_in_comparison,
    skip_predicate,
    install_block_skips,
    predicate,
    skip_statements,
    automatic_page_size,
    source_page_elements,
    source_pages,
)
from .treatment import (
    _SYSTEM_FIELDS,
    EDITOR_FIELDS,
    unused_zero_draw_fields,
    unused_editor_fields,
    without_editor_fields,
    random_integer_fields,
    exit_integer_fields,
    independent_integer_fields,
    recipient_integer_fields,
    integer_expression,
    prompt_integers,
    random_integer_service,
    service_prompt_inputs,
    service_routing_inputs,
    numeric_field_predicate,
    numeric_code_domain,
    ordered_operands,
    category_defaults,
    numeric_field_values,
    slider_field_expressions,
    slider_row_score,
    field_values_for_logic,
    matching_field_values,
    text_contains,
    exclude_when,
    field_predicate,
    field_template,
    field_values_expression,
    BRANCH_COPY_PIPE,
    BRANCH_PIPE,
    initial_literals,
    known_field_writers,
    contact_fields,
    confirmed_quota_labels,
    distinct_routing_inputs,
    similar_contact_names,
    panel_steps,
    panel_section,
    recipient_label,
    last_write_template,
    PipedWrite,
    source_row,
    write_domain,
    shuffled_field_writes,
    write_order_template,
    eligible_sample_template,
    draw_steps,
    treatment_rows,
    literal_field_row,
    writer_counts,
    recipient_inputs,
    recipient_calculations,
    numeric_recipient_inputs,
    supported_field_metadata,
)
from ...surveys.survey import Survey


class QSFImportWarning(UserWarning):
    """A draft survey was produced with source features that need review."""


# The editor stores these handlers even when the author leaves their bodies empty.
_JS_COMMENTS = re.compile(r"/\*.*?\*/|//[^\r\n\u2028\u2029]*", re.DOTALL)
_EMPTY_HOOKS = re.compile(
    r"\s*(?:Qualtrics\.SurveyEngine\.add(?:Onload|OnReady|OnUnload)"
    r"\s*\(\s*function\s*\(\s*\)\s*\{\s*\}\s*\)\s*;\s*)*",
    re.ASCII,
)


# This handler changes navigation timing but cannot write an embedded field.
_NEXT_BUTTON_DELAY = re.compile(
    r"\s*Qualtrics\.SurveyEngine\.addOnload\s*\(\s*function\s*\(\s*\)\s*\{"
    r"\s*this\.hideNextButton\(\)\s*;\s*this\.showNextButton\.delay\(\s*[0-9]+\s*\)\s*;"
    r"\s*\}\s*\)\s*;\s*",
    re.ASCII,
)


def _compiler_payload(raw):
    # Keep the parsed source intact. Conversion checks the effective settings.
    for key in ("Randomization", "AnswerRandomization"):
        policy = effective_choice_order(raw, key)
        if policy is not raw.get(key):
            raw = {**raw, key: policy}
        if simple_order(policy, "None"):
            raw = {k: v for k, v in raw.items() if k != key}
        elif isinstance(policy, dict) and (
            policy.get("EvenPresentation") is False
            or policy.get("EvenPresentation") == "false"
            or (
                key == "Randomization"
                and raw.get("QuestionType") in ("MC", "Matrix")
                and policy.get("Type") in ("All", "None")
                and policy.get("Advanced") is None
                and policy.get("TotalRandSubset") in (None, "")
                and (policy.get("EvenPresentation") is True or policy.get("EvenPresentation") == "true")
            )
        ):
            # Distinguish an explicit uniform row sample from an export
            # missing the presentation flag.
            if key == "Randomization" and (
                (raw.get("QuestionType") == "Slider" and policy.get("Type") == "SubSet")
                or (raw.get("QuestionType") in ("Slider", "Matrix")
                    and isinstance(policy.get("Advanced"), dict) and policy["Advanced"].get("RandomSubSet"))
            ):
                continue
            raw = {
                **raw,
                key: {k: v for k, v in policy.items() if k != "EvenPresentation"},
            }
    if inactive_choice_order(raw):
        raw = {k: v for k, v in raw.items() if k != "Randomization"}
    script = raw.get("QuestionJS")
    if (
        isinstance(script, str)
        and script
        and _EMPTY_HOOKS.fullmatch(_JS_COMMENTS.sub(" ", script))
    ):
        return {key: value for key, value in raw.items() if key != "QuestionJS"}
    return raw


def _closed_question_inventory(source):
    """Every block that can supply answers must be present in this export."""
    blocks = {b.id: b for b in source.blocks if b.type != "trash"}
    if not source.flow.raw or not blocks or len(blocks) != sum(b.type != "trash" for b in source.blocks):
        return False
    pending = [source.flow.raw]
    while pending:
        node = pending.pop()
        kind = node.get("Type")
        if kind in ("Block", "Standard"):
            block = blocks.get(node.get("ID"))
            if block is None or block.raw.get("ReferencedBlockID"):
                return False
            if any(e.kind not in ("question", "page_break") for e in block.elements):
                return False
        elif kind == "WebService":
            # Only top-level random number requests translated to local
            # embedded fields can be known to supply no question answers.
            if not any(
                child.raw is node and random_integer_service(child) is not None
                for child in source.flow.children
            ):
                return False
        elif kind not in ("Root", "Group", "BlockRandomizer", "Branch", "EmbeddedData", "EndSurvey"):
            return False
        pending.extend(node.get("Flow") or [])
    return True


def _question_order_bounds(source, blocks):
    """Earliest possible question positions and comparable branch positions.

    Use source order, including untranslated branches and every alternative.
    Collapse each entire randomizer to one position so sibling order never
    proves absence. An opaque step invalidates comparisons from there on.
    """
    first, branches = {}, {}
    root = source.flow.raw
    if not root or len(blocks) != sum(b.type != "trash" for b in source.blocks):
        return first, branches
    position = 0
    unknown = None
    seen = set()
    pending = [(root, False)]
    while pending:
        step, in_draw = pending.pop()
        if not in_draw:
            position += 1
        kind = step.get("Type")
        key = step.get("FlowID")
        if kind in ("Block", "Standard"):
            block = blocks.get(step.get("ID"))
            if not block or block.raw.get("ReferencedBlockID"):
                unknown = unknown or position
            else:
                for element in block.elements:
                    if element.kind == "question":
                        first.setdefault(element.question_id, position)
                    elif element.kind != "page_break":
                        unknown = unknown or position
        elif kind == "Branch":
            if key and key not in seen and unknown is None:
                branches[key] = position
        elif kind not in ("Root", "Group", "BlockRandomizer", "EmbeddedData", "EndSurvey"):
            unknown = unknown or position
        if key in seen:
            branches.pop(key, None)
        seen.add(key)
        pending.extend(
            (child, in_draw or kind == "BlockRandomizer")
            for child in reversed(step.get("Flow") or [])
        )
    # An opaque sibling in the same draw might have run first.
    return first, {k: p for k, p in branches.items() if p != unknown}


def _block_placements(source):
    # Keep branches and randomizer arms, even if their logic needs review.
    # Standalone archive imports have a synthetic root with no raw flow.
    if not source.flow.raw:
        return Counter(block.id for block in source.blocks)
    ids = Counter()
    pending = [source.flow.raw]
    while pending:
        node = pending.pop()
        if node.get("Type") in {"Standard", "Block"}:
            ids[node.get("ID")] += 1
        pending.extend(node.get("Flow") or [])
    return ids


def validate_completion_library(library):
    if library is None:
        return {}
    if not isinstance(library, dict):
        raise ValueError("Expected a completion library keyed by library ID then message ID.")
    for lib_id, entries in library.items():
        if not isinstance(lib_id, str) or not lib_id.strip() or not isinstance(entries, dict):
            raise ValueError("Each completion library ID must map to a dictionary of messages.")
        for msg_id, text in entries.items():
            if not isinstance(msg_id, str) or not msg_id.strip() or not isinstance(text, str) or not text.strip():
                raise ValueError("Completion message IDs and texts must be nonempty strings.")
            if re.search(r"</?[A-Za-z][^>]*>|\$\{|\{\{|\{%|\{#", text):
                raise ValueError(f"Expected literal text for completion message {lib_id}/{msg_id}.")
    return library


def _uses_quota(value):
    if isinstance(value, dict):
        return value.get("LogicType") == "Quota" or any(map(_uses_quota, value.values()))
    if isinstance(value, list):
        return any(map(_uses_quota, value))
    return isinstance(value, str) and "qo://" in value


def _ending_options(source, options, *, quotas=False):
    """Separate recorded exit flags from inactive Qualtrics editor settings."""
    options = options.copy()
    # Qualtrics retains the generated screen-out label when the checkbox
    # is cleared. An explicit empty switch is distinct from a missing one.
    if (
        options.get("ResponseSummary") == ""
        and options.get("ConfirmResponseSummary") in (None, "", "No", "Yes")
        and options.get("Advanced") == "true"
        and options.get("SurveyTermination") == "DisplayMessage"
    ):
        # Confirming answers is a child setting of Show Response Summary.
        # The editor can retain the confirmation text after it is unchecked.
        for key in ("ConfirmResponseSummary", "ConfirmMessageLibrary", "ConfirmMessage"):
            options.pop(key, None)
    if options.get("Screenout") == "":
        options.pop("ScreenOutName", None)
    for key in ("AnonymizeResponse", "IgnoreResponse", "EmailThankYou",
                "ResponseSummary", "Screenout", "ResponseFlag"):
        if options.get(key) == "":
            del options[key]
    # A no-record exit implies no quota increment and no identifying
    # response. Keep conflicting settings and standalone anonymization in review.
    if (
        options.get("IgnoreResponse") == "Yes" and options.get("CountQuotas") == "No"
        and options.get("AnonymizeResponse") in (None, "Yes")
        and options.get("ResponseFlag") in ("Screened", "QuotaMet")
        and (
            options.get("SurveyTermination") in ("Redirect", "DefaultMessage", "DisplayMessage")
            or (options.get("Advanced") == "true" and "SurveyTermination" not in options
                and source.options.raw.get("SurveyTermination") in (None, "", "DefaultMessage"))
        )
    ):
        del options["IgnoreResponse"]
        options.pop("AnonymizeResponse", None)
    if (
        options.get("AnonymizeResponse") == "Yes"
        and source.options.raw.get("AnonymizeResponse") == "Yes"
        and options.get("IgnoreResponse") in (None, "No")
    ):
        # This stop repeats the collection policy applied before the first
        # page. A path-only request still needs a different runtime policy.
        del options["AnonymizeResponse"]
    if options.get("IgnoreResponse") == "No":
        del options["IgnoreResponse"]
    # Qualtrics disables respondent thank-you email under survey-wide
    # anonymization. A public URL or an exit-only flag is insufficient.
    if (source.options.raw.get("AnonymizeResponse") == "Yes"
            and options.get("EmailThankYou") in ("true", "Yes")):
        del options["EmailThankYou"]
    if (
        quotas
        and options.get("ResponseFlag") in ("QuotaMet", "Screened")
        and "Screenout" not in options
    ):
        options.pop("ScreenOutName", None)
    if options.get("CountQuotas") == "":
        del options["CountQuotas"]
    elif options.get("CountQuotas") in ("Yes", "No") and (
        quotas or (
            not any(
                e.get("Element") in ("QO", "QT", "Quota", "Quotas")
                or (e.get("Element") == "QG" and not (
                    isinstance(e.get("Payload"), dict)
                    and e["Payload"].get("Public") is False
                    and e["Payload"].get("Quotas") == []
                ))
                for e in source.metadata["qsf_misc_elements"]
            ) and not _uses_quota(source.flow.raw)
        )
    ):
        # The quota plan handled this exit, or there are no counters.
        del options["CountQuotas"]
    flag = None
    if options.get("ResponseFlag") in ("Screened", "QuotaMet"):
        flag = options.pop("ResponseFlag")
    return options, flag


def completion_text(options, library):
    if options.get("SurveyTermination") != "DisplayMessage":
        return None
    lib_id, msg_id = options.get("EOSMessageLibrary"), options.get("EOSMessage")
    if isinstance(lib_id, str) and isinstance(msg_id, str):
        return library.get(lib_id, {}).get(msg_id)
    return None


def unkeyed_message_scope(source, node, options):
    """A library-free message can only be restored at one identified exit."""
    if (
        "EOSMessageLibrary" in options or "EOSMessage" in options
        or not isinstance(source.id, str) or not re.fullmatch(r"SV_[a-zA-Z0-9_]+", source.id)
        or not isinstance(node.id, str) or not re.fullmatch(r"FL_[a-zA-Z0-9_]+", node.id)
        or node.raw.get("FlowID") != node.id
    ):
        return None
    pending = [source.flow]
    matches = 0
    while pending:
        current = pending.pop()
        matches += current.id == node.id
        pending.extend(current.children)
    if matches == 1:
        return "@flow:" + source.id
    return None


def exit_summary_mode(node):
    """An explicit redirect can ask for review before submit or a receipt after."""
    options = node.raw.get("Options")
    if (
        node.raw.get("EndingType") != "Advanced" or not isinstance(options, dict)
        or options.get("SurveyTermination") != "Redirect"
        or options.get("ResponseSummary") != "Yes"
        or options.get("IgnoreResponse") == "Yes" or options.get("ResponseFlag")
    ):
        return None
    confirm = options.get("ConfirmResponseSummary")
    if confirm == "Yes":
        keys = ("ConfirmMessageLibrary", "ConfirmMessage")
        if not any(k in options for k in keys) or all(
            isinstance(options.get(k), str) and options[k].strip() for k in keys
        ):
            return "review"
    # An automatic external redirect would bypass the internal receipt.
    elif confirm in (None, "", "No") and not completion_url(options):
        return "receipt"
    return None


def post_submission_summary(source):
    """Only ordinary inherited exits share the survey-wide summary policy."""
    defaults = source.options.raw
    if (
        defaults.get("SurveyTermination") != "ResponseSummary"
        or defaults.get("ResponseSummary") != "Yes"
        or defaults.get("ConfirmResponseSummary") not in (None, "", "No")
    ):
        return False
    pending = [source.flow]
    while pending:
        node = pending.pop()
        if node.type == "end_survey" and (
            node.raw.get("Options") or node.raw.get("EndingType") not in (None, "Default")
        ):
            return False
        pending.extend(node.children)
    return True


def completion_url(options):
    if not isinstance(options, dict) or options.get("SurveyTermination") != "Redirect":
        return None
    value = options.get("EOSRedirectURL")
    if isinstance(value, str):
        try:
            return static_https_url(value)
        except ValueError:
            return None
    return None


def _question_schema(
    questions, protected, optional_budgets, rankings, uploads, message_css, preselected_choices, prompts, graphic_captions, choice_settings, response_reminders
):
    if any(row["qid"] in protected and not row["edsl_names"] for row in questions):
        return None
    entries = {name: {"optional": True} for name in optional_budgets}
    entries.update({name: {"prompt_content": content} for name, content in prompts.items()})
    for name in graphic_captions:
        entries[name]["show_prompt_image"] = True
    entries.update(choice_settings)
    entries.update(uploads)
    for name, defaults in preselected_choices.items():
        entries.setdefault(name, {}).update(defaults)
    entries.update(
        {
            name: {"initial_ranking": "empty", "optional": rank.optional_on_interaction}
            for name, rank in rankings.items()
            if rank.optional_on_interaction is not None
        }
    )
    entries.update(
        {
            name: {"human_verification": "turnstile"}
            for row in questions
            if row["qid"] in protected
            for name in row["edsl_names"]
        }
    )
    for name, enabled in response_reminders.items():
        settings = {**entries.get(name, {}), "optional": True}
        if enabled:
            settings["request_response"] = True
        entries[name] = settings
    for row in questions:
        if required := row.get("required_radio"):
            name, = row["edsl_names"]
            entries[name] = {
                **entries.get(name, {}),
                "custom_validation": {"select_exact_answer": required["answer"]},
            }
    schema = {"questions": entries}
    if any(
        len(row.get("budget_cells", {})) > 1 or row.get("independent_scales")
        or row.get("form_images") or row.get("matrix_display") or "counter_value" in row
        for row in questions
    ) or any(
        isinstance(entry.get("format"), dict) and entry["format"].get("type") == "numeric_row"
        for entry in choice_settings.values()
    ):
        schema["survey"] = {"presentation": "group"}
    if message_css:
        schema.setdefault("survey", {})["custom_css"] = "\n".join(message_css.values())
    return schema


class _GraphicCaptions:
    def with_graphic_caption_language(self, language):
        """Switch translated graphic captions in a copy. Other survey wording stays unchanged."""
        from .display_graphics import translated_caption

        rows = [r for r in self.questions if r.get("graphic_caption_languages")]
        if not rows or not all(language in r["graphic_caption_languages"]["texts"] for r in rows):
            raise ValueError("Expected a language available on every translated graphic caption")
        survey = type(self.survey).from_dict(self.survey.to_dict())
        prompts, css = self.message_prompts.copy(), self.message_css.copy()
        questions = []
        for row in self.questions:
            info = row.get("graphic_caption_languages")
            if info:
                name, = row["edsl_names"]
                item = survey[name]
                caption, prompts[name], css[name] = translated_caption(info["texts"][language], name)
                reference = item.question_text.rsplit("\n\n", 1)[-1]
                if not reference.endswith("({{ scenario." + info["field"] + " }})"):
                    raise ValueError("Translated caption lost its library image")
                item.question_text = caption + "\n\n" + reference
                row = dict(row, graphic_caption_languages=dict(info, selected=language))
            questions.append(row)
        return replace(self, survey=survey, questions=questions, message_prompts=prompts, message_css=css)


@dataclass
class QSFArchivedQuestions(_GraphicCaptions):
    """Native definitions outside the live flow, with their source locations."""

    survey: Survey
    questions: list[dict]
    diagnostics: list[QSFDiagnostic]
    rankings: dict[str, RankColumns]
    checkboxes: dict[str, CheckboxChoices]

    timed_blocks: dict[str, QSFImportResult] = field(default_factory=dict)
    carry_forward_blocks: dict[str, QSFImportResult] = field(default_factory=dict)

    map_prompts: dict[str, list] = field(default_factory=dict)
    message_prompts: dict[str, list] = field(default_factory=dict)
    graphic_captions: set[str] = field(default_factory=set)
    preselected_choices: dict[str, dict] = field(default_factory=dict)
    slider_settings: dict[str, dict] = field(default_factory=dict)
    drawing_settings: dict[str, dict] = field(default_factory=dict)
    video_settings: dict[str, dict] = field(default_factory=dict)
    numeric_row_settings: dict[str, dict] = field(default_factory=dict)
    matrix_settings: dict[str, dict] = field(default_factory=dict)
    response_reminders: dict[str, bool] = field(default_factory=dict)
    optional_budgets: list[str] = field(default_factory=list)
    file_uploads: dict[str, dict] = field(default_factory=dict)
    message_css: dict[str, str] = field(default_factory=dict)

    timer_templates: dict[str, dict] = field(default_factory=dict)
    unplaced_timer_templates: dict[str, dict] = field(default_factory=dict)
    metadata_templates: dict[str, dict] = field(default_factory=dict)
    scale_templates: dict[str, dict] = field(default_factory=dict)
    matrix_slider_templates: dict[str, dict] = field(default_factory=dict)
    matrix_followup_templates: dict[str, dict] = field(default_factory=dict)
    rank_threshold_templates: dict[str, dict] = field(default_factory=dict)
    choice_copy_templates: dict[str, dict] = field(default_factory=dict)
    matrix_carry_templates: dict[str, dict] = field(default_factory=dict)
    total_confirmation_templates: dict[str, dict] = field(default_factory=dict)
    interaction_templates: dict[str, dict] = field(default_factory=dict)
    input_templates: dict[str, dict] = field(default_factory=dict)
    drill_down_templates: dict[str, dict] = field(default_factory=dict)
    metadata_blocks: dict[str, QSFImportResult] = field(default_factory=dict)

    side_by_side: dict[str, dict] = field(default_factory=dict)

    group_ranks: dict[str, GroupRankColumns] = field(default_factory=dict)
    group_rank_settings: dict[str, dict] = field(default_factory=dict)
    drill_down_settings: dict[str, dict] = field(default_factory=dict)
    hot_spot_settings: dict[str, dict] = field(default_factory=dict)

    scenario_list: ScenarioList | None = None
    scenario_list_method: str | None = None

    @property
    def humanize_schema(self):
        """Verification settings confined to the archive when fielded on its own."""
        protected = {
            row["qid"] for row in self.questions if row["source_type"] == "Captcha"
        }
        schema = _question_schema(
            self.questions,
            protected,
            self.optional_budgets,
            self.rankings,
            self.file_uploads,
            self.message_css,
            self.preselected_choices,
            self.map_prompts | self.message_prompts,
            self.graphic_captions,
            self.group_rank_settings | self.drill_down_settings | self.slider_settings
            | self.matrix_settings | self.hot_spot_settings | self.numeric_row_settings
            | self.drawing_settings | self.video_settings,
            self.response_reminders,
        )
        if schema is not None and self.survey.question_groups:
            schema.setdefault("survey", {})["presentation"] = "group"
        return schema


@dataclass
class QSFImportResult(_GraphicCaptions):
    """The draft survey, normalized source, source-to-question map, and known losses."""

    source: StandardSurvey
    survey: Survey
    questions: list[dict]
    diagnostics: list[QSFDiagnostic]
    rankings: dict[str, RankColumns] = field(default_factory=dict)
    assignments: list[dict] = field(default_factory=list)
    skips: list[dict] = field(default_factory=list)

    checkboxes: dict[str, CheckboxChoices] = field(default_factory=dict)

    page_timers: list[dict] = field(default_factory=list)

    scenario_list: ScenarioList | None = None
    scenario_list_method: str | None = None
    archived_questions: QSFArchivedQuestions | None = None
    completion_code_providers: dict[str, str] = field(default_factory=dict)
    after_end_flow_ids: list[str] = field(default_factory=list)
    map_prompts: dict[str, list] = field(default_factory=dict)
    message_prompts: dict[str, list] = field(default_factory=dict)
    graphic_captions: set[str] = field(default_factory=set)
    preselected_choices: dict[str, dict] = field(default_factory=dict)
    slider_settings: dict[str, dict] = field(default_factory=dict)
    drawing_settings: dict[str, dict] = field(default_factory=dict)
    video_settings: dict[str, dict] = field(default_factory=dict)
    numeric_row_settings: dict[str, dict] = field(default_factory=dict)
    matrix_settings: dict[str, dict] = field(default_factory=dict)
    in_page_conditions: dict[str, ChoiceCondition] = field(default_factory=dict)
    response_reminders: dict[str, bool] = field(default_factory=dict)
    optional_budgets: list[str] = field(default_factory=list)
    file_uploads: dict[str, dict] = field(default_factory=dict)
    message_css: dict[str, str] = field(default_factory=dict)

    device_types_field: str | None = None
    country_code_field: str | None = None
    location_maps: list[dict] = field(default_factory=list)
    country_name_checks: list[dict] = field(default_factory=list)
    country_branch_fields: dict[str, str] = field(default_factory=dict)
    entry_selection_fields: list[str] = field(default_factory=list)
    response_quality_fields: list[str] = field(default_factory=list)
    elapsed_seconds_field: str | None = None
    start_date: dict | None = None
    browser_metadata: list[dict] = field(default_factory=list)

    side_by_side: dict[str, dict] = field(default_factory=dict)

    flow_endings: list[dict] = field(default_factory=list)
    inactive_field_draws: list[dict] = field(default_factory=list)
    inactive_display_sources: list[dict] = field(default_factory=list)
    excluded_question_placements: list[dict] = field(default_factory=list)
    inactive_branch_sources: list[dict] = field(default_factory=list)
    inactive_choices: list[dict] = field(default_factory=list)
    inactive_regions: list[dict] = field(default_factory=list)
    quotas: list[dict] = field(default_factory=list)
    inactive_quotas: list[dict] = field(default_factory=list)
    quota_references: dict[str, dict] = field(default_factory=dict)
    inferred_quota_references: dict[str, dict] = field(default_factory=dict)
    admission_displays: dict[str, dict] = field(default_factory=dict)
    arm_formula_repairs: dict[str, dict] = field(default_factory=dict)
    restored_screens: dict[str, dict] = field(default_factory=dict)
    quota_membership: dict[str, dict] = field(default_factory=dict)
    inferred_quota_membership: dict[str, dict] = field(default_factory=dict)
    quota_exit_conflicts: list[dict] = field(default_factory=list)
    default_completion_text: str | None = None

    group_ranks: dict[str, GroupRankColumns] = field(default_factory=dict)
    group_rank_settings: dict[str, dict] = field(default_factory=dict)
    drill_down_settings: dict[str, dict] = field(default_factory=dict)
    hot_spot_settings: dict[str, dict] = field(default_factory=dict)
    library_blocks: dict[str, dict] = field(default_factory=dict)
    choice_layouts: dict[str, dict] = field(default_factory=dict)
    order_evidence: dict[str, dict] = field(default_factory=dict)
    proposed_choice_layouts: dict[str, dict] = field(default_factory=dict)
    applied_order_evidence: dict[str, dict] = field(default_factory=dict)
    choice_scoring: dict[str, dict] = field(default_factory=dict)
    inferred_option_orders: dict[str, dict] = field(default_factory=dict)
    inferred_scale_shuffles: dict[str, dict] = field(default_factory=dict)
    inferred_matrix_orders: dict[str, dict] = field(default_factory=dict)
    inferred_slider_shuffles: dict[str, dict] = field(default_factory=dict)
    inferred_card_shuffles: dict[str, dict] = field(default_factory=dict)
    scale_totals: dict[str, dict] = field(default_factory=dict)
    scale_total_evidence: dict[str, dict] = field(default_factory=dict)
    applied_scale_total_evidence: dict[str, dict] = field(default_factory=dict)
    video_bindings: dict[str, dict] = field(default_factory=dict)
    slider_sources: dict[str, dict] = field(default_factory=dict)
    country_code_replacements: dict[str, dict] = field(default_factory=dict)
    empty_branch_conditions: dict[str, dict] = field(default_factory=dict)
    inferred_country_screens: list[dict] = field(default_factory=list)
    repeated_choice_ids: dict[str, dict] = field(default_factory=dict)

    @property
    def slider_alternatives(self):
        """Map imported slider names to explicit opt-outs and their export values."""
        return {
            item.question_name: {"label": item.not_applicable_label, "answer": "NA", "export": ""}
            for item in self.survey.questions
            if item.question_name in self.slider_settings and item.not_applicable_label
        }

    def encode_scored_choices(self, answers):
        """Look up authored codes and grade entries by saved answer, independent of display position."""
        cells = {}
        for name, options in self.choice_scoring.items():
            if name not in answers:
                continue
            value = answers[name]
            if value is None:
                cells[name] = None
            elif not isinstance(value, str) or value not in options:
                raise ValueError(f"Unknown answer for {name}")
            else:
                cell = options[value]
                cells[name] = dict(cell, grades=cell["grades"].copy())
        return cells

    def encode_slider_answers(self, answers):
        """Return the supplied slider cells in Qualtrics form, keyed by EDSL name."""
        alternatives = self.slider_alternatives
        cells = {}
        for name in self.slider_settings:
            if name not in answers:
                continue
            value = answers[name]
            alternate = alternatives.get(name)
            if value is None or (alternate and value == alternate["answer"]):
                value = ""
            cells[name] = value
        return cells

    @property
    def captcha_ids(self):
        """Source questions requiring human verification in a referenced block."""
        return list(
            dict.fromkeys(
                d.source_id
                for d in self.diagnostics
                if d.category == "human_verification"
            )
        )

    @property
    def humanize_schema(self):
        """Humanize settings for imported verification steps and page timers."""
        schema = _question_schema(
            self.questions,
            set(self.captcha_ids),
            self.optional_budgets,
            self.rankings,
            self.file_uploads,
            self.message_css,
            self.preselected_choices,
            self.map_prompts | self.message_prompts,
            self.graphic_captions,
            self.group_rank_settings | self.drill_down_settings | self.slider_settings
            | self.matrix_settings | self.hot_spot_settings | self.numeric_row_settings
            | self.drawing_settings | self.video_settings,
            self.response_reminders,
        )
        if schema is None or any("reason" in record for record in self.page_timers):
            return None

        if any(r.get("unbound_routing_field") for r in self.browser_metadata):
            return None

        for name, provider in self.completion_code_providers.items():
            schema["questions"].setdefault(name, {})["completion_code_provider"] = provider
        if post_submission_summary(self.source):
            schema.setdefault("survey", {})["show_response_summary"] = True
        reviews = {step["review_question"]: step["review_edits"]
                   for step in self.flow_endings if "review_question" in step}
        receipts = [step["question"] for step in self.flow_endings if step.get("response_summary")]
        if reviews:
            schema.setdefault("survey", {})["response_reviews"] = reviews
        if receipts:
            schema.setdefault("survey", {})["response_summary_on_exit"] = receipts
        if self.source.options.raw.get("AnonymizeResponse") == "Yes":
            schema.setdefault("survey", {})["anonymous_link_only"] = True
        for quota in self.quotas:
            if quota.get("action") == "DontDisplaySurvey" and (quota.get("question") or quota.get("all_of")):
                schema.setdefault("survey", {})["entry_quota"] = {
                    "question": quota["checks"][0]["question"],
                    "closed_text": quota.get("closed_text"),
                    **({"all_of": quota["all_of"]} if quota.get("all_of") else {}),
                }
        messages = {
            step["question"]: step["completion_text"] for step in self.flow_endings if "completion_text" in step
        }
        if self.default_completion_text is not None or messages:
            schema.setdefault("survey", {})["completion_messages"] = {
                "default_text": self.default_completion_text, "by_question": messages
            }
        discard = [step["question"] for step in self.flow_endings if step.get("discard_response")]
        if discard:
            schema.setdefault("survey", {})["discard_on_exit"] = discard
        default_url = completion_url(self.source.options.raw)
        by_question = {
            step["question"]: step["redirect_url"] for step in self.flow_endings if "redirect_url" in step
        }
        if default_url or by_question:
            redirects = {"by_question": by_question}
            if default_url:
                redirects["default_url"] = default_url
            schema.setdefault("survey", {})["completion_redirects"] = redirects
        if self.start_date:
            schema.setdefault("survey", {})["start_date"] = dict(self.start_date)
        if self.elapsed_seconds_field:
            schema.setdefault("survey", {})["elapsed_seconds_field"] = self.elapsed_seconds_field
        if self.device_types_field:
            schema.setdefault("survey", {})["device_types_field"] = self.device_types_field
        if self.entry_selection_fields:
            schema.setdefault("survey", {})["entry_selection_fields"] = self.entry_selection_fields
        if self.response_quality_fields:
            schema.setdefault("survey", {})["response_quality_fields"] = self.response_quality_fields
        if self.country_code_field:
            schema.setdefault("survey", {})["country_code_field"] = self.country_code_field
        if self.country_name_checks:
            schema.setdefault("survey", {})["country_name_checks"] = copy.deepcopy(self.country_name_checks)
        if self.location_maps:
            schema.setdefault("survey", {})["location_maps"] = copy.deepcopy(self.location_maps)
        if any(self.response_reminders.values()) or any(
            "row_text_questions" in v for v in self.matrix_settings.values()
        ):
            # A reminder or an inline row input needs the complete source page.
            covered = {i for start, end in self.survey.question_groups.values() for i in range(start, end + 1)}
            if covered == set(range(len(self.survey.questions))):
                schema.setdefault("survey", {})["presentation"] = "group"
        if self.page_timers:
            schema.setdefault("survey", {}).update(
                {
                    "presentation": "group",
                    "page_timers": [r["timer"] for r in self.page_timers],
                }
            )
        if self.in_page_conditions:
            schema.setdefault("survey", {}).update(
                presentation="group",
                in_page_conditions={name: test.model_dump() for name, test in self.in_page_conditions.items()},
            )
        captures = [r["capture"] for r in self.browser_metadata if "capture" in r]
        if captures:
            schema.setdefault("survey", {})["presentation"] = "group"
            schema["survey"]["browser_metadata"] = captures
        return schema

    def as_survey(self, strict=False):
        if self.scenario_list is not None:
            raise ValueError(
                "This QSF requires an attached ScenarioList. Use import_qsf(source), "
                "then report.survey.by(report.scenario_list). For Humanize, use "
                "scenario_list_method=report.scenario_list_method."
            )
        if self.captcha_ids:
            raise ValueError(
                f"CAPTCHA requires human verification at {', '.join(self.captcha_ids)}. "
                "Use import_qsf to inspect the source and partial mapping."
            )
        if self.diagnostics:
            findings = "; ".join(
                f"{d.source_id} {d.feature}: {d.message}" for d in self.diagnostics[:4]
            )
            message = (
                f"QSF import has {len(self.diagnostics)} review finding(s). {findings}. "
                "Use edsl.interop.qsf.import_qsf for all findings and source IDs."
            )
            if strict or not self.survey.questions:
                raise ValueError(message)
            warnings.warn(message, QSFImportWarning, stacklevel=3)
        return self.survey


def _load(source, encoding):
    if isinstance(source, FileStore):
        if source.base64_string == "offloaded":
            content = Path(source.path).read_bytes()
        else:
            content = base64.b64decode(source.base64_string, validate=True)
    elif isinstance(source, dict):
        return source
    elif isinstance(source, str) and source.startswith(("http://", "https://")):
        request = Request(source, headers={"User-Agent": "EDSL QSF importer"})
        with urlopen(request, timeout=30) as response:
            content = response.read()
    else:
        content = Path(source).read_bytes()
    return json.loads(content.decode(encoding).removeprefix("\ufeff"))


def _end_settings(source, node, *, quotas=False):
    """Recognize the same terminal actions for reachability and execution."""
    options = node.raw.get("Options") or {}
    flag = None
    if node.raw.get("EndingType") == "Advanced" and isinstance(options, dict):
        options, flag = _ending_options(source, options, quotas=quotas)
        summary = exit_summary_mode(node)
        if summary:
            options.pop("ResponseSummary")
            options.pop("ConfirmResponseSummary", None)
            if summary == "review":
                options.pop("ConfirmMessageLibrary", None)
                options.pop("ConfirmMessage", None)
    elif (
        node.raw.get("EndingType") == "Default" and isinstance(options, dict)
        and options.get("Advanced") == "" and options.get("ResponseSummary") == ""
    ):
        # The override and the local response summary are explicitly off.
        options = {k: v for k, v in options.items() if k != "ResponseSummary"}
    plain = not options and node.raw.get("EndingType") in (None, "Default")
    # The editor retains text and URL fields when the selected mode changes.
    # An unchecked override inherits the survey setting, including on early exits.
    presentation_keys = {
        "Advanced", "SurveyTermination", "EOSMessage", "EOSMessageLibrary", "EOSRedirectURL"
    }
    if isinstance(options, dict) and options.keys() <= presentation_keys:
        mode = options.get("SurveyTermination")
        ending_type = node.raw.get("EndingType")
        defaults = source.options.raw
        if (ending_type == "Advanced" and options == {"Advanced": "true"}
                and (defaults.get("SurveyTermination") in (None, "", "DefaultMessage", "Redirect")
                     or (defaults.get("SurveyTermination") == "DisplayMessage"
                         and all(isinstance(defaults.get(k), str) and defaults[k].strip()
                                 for k in ("EOSMessageLibrary", "EOSMessage"))))):
            # The stop is certain. If a survey redirect exists, end_survey
            # must suppress it on this path until the destination is reviewed.
            plain = True
        elif ending_type == "Default" and options.get("Advanced") in (None, "", False, "false"):
            plain = mode in (None, "", "DefaultMessage", "DisplayMessage", "Redirect")
        elif mode == "DefaultMessage":
            if ending_type == "Advanced":
                plain = options.get("Advanced") in (None, True, "true")
            elif ending_type is None:
                plain = options.get("Advanced") in (None, "", False, "false")
    advanced = node.raw.get("EndingType") == "Advanced" and isinstance(options, dict)
    # A configured destination and a supported destination are separate
    # questions. The former is sufficient to identify a plain exit.
    redirect_mode = (
        advanced
        and options.keys() <= presentation_keys
        and options.get("Advanced") in (None, "true", True)
        and options.get("SurveyTermination") == "Redirect"
        and isinstance(options.get("EOSRedirectURL"), str)
        and bool(options["EOSRedirectURL"].strip())
    )
    redirect = completion_url(options) if redirect_mode else None
    message = (
        advanced
        and options.get("SurveyTermination") == "DisplayMessage"
        and options.keys() <= presentation_keys
    )
    if (
        node.children
        or not (plain or message or redirect_mode)
        or node.raw.keys()
        - {"Type", "FlowID", "Description", "Options", "EndingType"}
    ):
        return None
    return options, flag, advanced, redirect_mode, redirect, message


def hidden_prompt_css(name):
    return (
        f'.edsl-survey-item[data-question-name="{name}"] .edsl-question-text '
        '{ position: absolute; width: 1px; height: 1px; padding: 0; '
        'margin: -1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }'
    )


def _reachable_root(source):
    """Only a direct unconditional stop cuts off the rest of the root flow."""
    root = source.flow
    if root.type != "root" or root.raw.get("BranchLogic"):
        return source, []
    for index, node in enumerate(root.children[:-1]):
        if node.type != "end_survey":
            continue
        if not _end_settings(source, node) or _uses_quota(root.raw):
            break
        ids = [step.raw.get("FlowID") for step in root.children]
        if (not all(isinstance(key, str) and key.strip() for key in ids)
                or len(ids) != len(set(ids))):
            break
        children = root.children[:index + 1]
        raw = dict(root.raw, Flow=[step.raw for step in children])
        return replace(source, flow=replace(root, children=children, raw=raw)), ids[index + 1:]
    return source, []


def import_qsf(
    source,
    encoding="utf-8",
    *,
    survey_class=Survey,
    allocation_scope=None,
    include_archived_questions=False,
    attach_random_rows=True,
    graphics=None,
    media_urls=None,
    completion_messages=None,
    library_blocks=None,
    choice_layouts=None,
    order_evidence=None,
    apply_order_evidence=False,
    scale_totals=None,
    scale_total_evidence=None,
    apply_scale_total_evidence=False,
    slider_sources=None,
    country_code_replacements=None,
    empty_branch_conditions=None,
    quota_exit_priority=None,
    quota_references=None,
    admission_displays=None,
    arm_formula_repairs=None,
    restored_screens=None,
    quota_membership=None,
    completion_model=None,
    time_zone="UTC",
) -> QSFImportResult:
    """Read a path, URL, FileStore or QSF dict and return a reviewable translation.

    ``allocation_scope`` opts into shared-state balanced one-of-N blocks using
    stable ``agent.respondent_id`` traits. Counts start at zero and advance on
    allocation. The same scope enables branching and automatic exit quotas, which count
    qualifying completions independently of allocation. Reuse the saved
    survey identity and backend when resuming. Set ``include_archived_questions``
    to collect native definitions outside the source flow in a separate bank.
    For an empty library reference, pass library_blocks={local_block_id:
    (source_qsf, source_block_id)}. Only the selected questions and layout
    are imported. Original IDs must agree with the parent survey's references.
    Map original HTTPS clips or reviewed video_bindings keys to verified playback URLs with ``media_urls``.
    Set ``completion_model`` only after approving a replacement OpenAI model
    for moderated Humanize text. The retired source model cannot run.
    Set ``time_zone`` to the source account's IANA zone for start-date routing.
    A uniform entry draw over literal fields becomes a randomly sampled
    ScenarioList. Set attach_random_rows=False to keep an in-survey draw.
    Supply library images as a mapping from image ID to raster FileStore. A
    (graphic_id, str(version)) key takes precedence for a versioned image.
    Supply standalone DOCX and PDF library files under their F_ IDs in graphics.
    Heat Maps embed their image in the question. Graphic displays reference
    files in the returned live or archived ScenarioList. Supply original literal
    completion text as {library_id: {message_id: text}}. The Humanize companion
    shows the selected message after submission. For a DisplayMessage exit
    missing both library IDs, use {"@flow:SV_example": {"FL_3": text}} with
    the source survey ID and unique flow ID from the import report.
    For an absent advanced choice or row layout, fill the randomization
    policy in the returned choice_layouts entry and pass the confirmed
    mapping as choice_layouts. The original source stays unchanged.
    Review proposed_choice_layouts for fixed scales in shuffled groups and
    full shuffles in parallel grids or graded quizzes. Pass order_evidence
    to review a local Qualtrics CSV with ranks, display orders or matrix
    responses, or a legacy SPSS .sav with numbered display order parts.
    Check inferred_scale_shuffles for a proposed row shuffle inside an item battery.
    Check inferred_matrix_orders for fixed, shuffled or pinned rows in matching grids.
    Inspect inferred_option_orders for draft order in paired checks, graded quizzes and
    numbered scales. Use encode_scored_choices to map saved answers locally.
    To draft every missing layout supported by a local export, set
    apply_order_evidence=True. This requires evidence for every missing
    order. Inspect applied_order_evidence before confirming the layout.
    Check inferred_card_shuffles
    and inferred_slider_shuffles for draft shuffles in balanced arms. Supply
    choice_layouts to confirm or override it before fielding.
    Review conflicting bar or slider totals with scale_total_evidence, a local
    three-header CSV. To draft independent inputs from recorded sums outside
    both ends of the listed totals, use apply_scale_total_evidence=True.
    Use scale_totals for author-confirmed decisions.
    Use slider_sources to bind a confirmed replacement for a missing slider
    referenced by both a branch and a prompt. Preserve the draft record.
    For an unreachable country exit, supply a confirmed replacement_code
    in the corresponding country_code_replacements record.
    For an empty branch predicate, pass the corresponding empty_branch_conditions
    entry with take_branch set to the confirmed Boolean. Keep flow_sha256 and
    any country_screen cases. Parent guards still apply.
    For a missing simple quota in a branch, copy quota_references from
    the draft and set replacement_id to a confirmed branch counter.
    Inspect inferred_quota_references for any draft overall gate using
    an inferred completion counter. Confirm its limit before deployment.
    Use admission_displays for confirmed external display records on a balanced draw.
    To correct a malformed numeric write in a balanced arm, supply the draft
    arm_formula_repairs with a confirmed replacement formula.
    To restore a deleted screen, confirm its placement and set operator in
    the draft restored_screens record to Selected or NotSelected.
    Check inferred_quota_membership for an unlisted duplicate excluded from
    the draft panel group. To confirm or override the draft, copy quota_membership and
    set include to a confirmed boolean for each ID.
    When simultaneous automatic exits disagree, pass quota_exit_priority
    as a confirmed list of quota IDs, highest priority first. Check
    quota_exit_conflicts on the draft for the IDs at each unresolved page.
    When only counting differs, counting_pairs lists potential conflicts.
    Use the count_first or suppress_first order only after confirmation.
    """
    if allocation_scope is not None and (
        not isinstance(allocation_scope, str) or not allocation_scope.strip()
    ):
        raise ValueError("allocation_scope must be a nonempty study identifier")
    from .library_blocks import attach_library_blocks

    data, supplied_blocks = attach_library_blocks(
        _load(source, encoding), library_blocks, lambda donor: _load(donor, encoding)
    )
    if arm_formula_repairs is not None and (
        not allocation_scope or not isinstance(arm_formula_repairs, dict) or not arm_formula_repairs
    ):
        raise ValueError("arm_formula_repairs requires allocation_scope and a nonempty mapping")
    if admission_displays is not None and (
        not allocation_scope or not isinstance(admission_displays, dict) or not admission_displays
    ):
        raise ValueError("admission_displays requires allocation_scope and a nonempty mapping")
    review_source = data
    original = QSFParser(data).parse()
    from .restored_screens import bind_restored_screens
    from .quota_membership import bind_quota_membership, infer_unlisted_duplicate
    from .quota_references import bind_quota_references, infer_overall_quota
    from .slider_sources import bind_slider_sources
    from .scale_totals import bind_scale_totals

    data, screens = bind_restored_screens(data, original, restored_screens)
    data, totals, total_evidence, applied_totals = bind_scale_totals(
        data, scale_totals, scale_total_evidence, apply_scale_total_evidence
    )
    data, bindings = bind_slider_sources(data, slider_sources)

    if quota_membership is not None and not allocation_scope:
        raise ValueError("quota_membership requires allocation_scope")
    data, membership = bind_quota_membership(data, quota_membership)
    inferred_membership = {}
    if (allocation_scope and membership and quota_membership is None
            and quota_exit_priority is None and quota_references is None):
        inferred_membership = infer_unlisted_duplicate(data, membership)
        if inferred_membership:
            data, _ = bind_quota_membership(data, {
                key: dict(membership[key], include=False) for key in inferred_membership
            })
    if quota_references is not None and not allocation_scope:
        raise ValueError("quota_references requires allocation_scope")
    data, references = bind_quota_references(data, quota_references)
    inferred = {}
    if allocation_scope and quota_references is None and references:
        inferred = infer_overall_quota(data, references)
        if inferred:
            data, _ = bind_quota_references(data, {
                key: dict(references[key], replacement_id=info["counter_id"])
                for key, info in inferred.items()
            })
    if quota_exit_priority is not None:
        if not allocation_scope:
            raise ValueError("quota_exit_priority requires allocation_scope")
        eligible = {
            e.get("PrimaryAttribute") for e in data["SurveyElements"]
            if e.get("Element") == "QO" and isinstance(e.get("Payload"), dict)
            and e["Payload"].get("QuotaAction") == "EndCurrentSurvey"
            and e.get("PrimaryAttribute") == e["Payload"].get("ID")
        }
        if (
            not isinstance(quota_exit_priority, (list, tuple)) or not quota_exit_priority
            or not all(isinstance(k, str) and k and k in eligible for k in quota_exit_priority)
            or len(set(quota_exit_priority)) != len(quota_exit_priority)
        ):
            raise ValueError("quota_exit_priority needs distinct EndCurrentSurvey quota IDs")
    if not isinstance(apply_order_evidence, bool):
        raise ValueError("apply_order_evidence must be a boolean")
    if apply_order_evidence and (order_evidence is None or choice_layouts is not None):
        raise ValueError("apply_order_evidence requires order_evidence without choice_layouts")
    data, layouts = restore_choice_layouts(data, choice_layouts)
    recorded_layouts = {}
    evidence, proposed, inferred_layouts = {}, {}, {}
    scale_shuffles = {}
    card_shuffles, slider_shuffles, matrix_orders, option_orders = {}, {}, {}, {}
    if order_evidence is not None:
        from .order_evidence import review_choice_orders

        evidence, proposed = review_choice_orders(data, layouts, order_evidence)
        if apply_order_evidence:
            if not proposed or proposed.keys() != layouts.keys():
                raise ValueError("Recorded orders must support every missing layout. Review order_evidence alone first.")
            recorded_layouts, proposed = proposed, {}
            inferred_layouts = recorded_layouts
    elif layouts and not choice_layouts:
        from .matrix_orders import infer_matrix_orders
        from .option_orders import infer_option_orders
        from .peer_orders import propose_peer_orders

        reachable, _ = _reachable_root(original)
        placements = _block_placements(reachable)
        evidence, proposed = propose_peer_orders(
            data, placements, layouts, questions={q.id: q for q in original.questions}
        )
        matrix_orders = infer_matrix_orders(reachable, data, placements, layouts, evidence)
        option_orders = infer_option_orders(reachable, data, placements, layouts, evidence)
        if not evidence:
            from .scale_shuffles import infer_scale_shuffle

            scale_shuffles = infer_scale_shuffle(reachable, data, placements, layouts)
            if not scale_shuffles:
                from .legacy_matrix_orders import infer_legacy_grid_orders

                matrix_orders = infer_legacy_grid_orders(reachable, data, placements, layouts)
            if not scale_shuffles and not matrix_orders:
                from .comprehension import infer_check_orders

                option_orders = infer_check_orders(reachable, data, placements, layouts)
        if matrix_orders or option_orders or scale_shuffles:
            proposed = {}
        if allocation_scope:
            from .card_shuffles import infer_card_shuffles
            from .slider_shuffles import infer_slider_shuffles

            card_shuffles = infer_card_shuffles(reachable, data, placements, layouts)
            slider_shuffles = infer_slider_shuffles(reachable, data, placements, layouts)
        inferred_layouts = {**card_shuffles, **slider_shuffles, **matrix_orders, **option_orders, **scale_shuffles}
    if inferred_layouts:
        data, _ = restore_choice_layouts(data, {
            key: dict(choice_ids=row["choice_ids"], randomization=row["randomization"])
            for key, row in inferred_layouts.items()
        })
    data, repeats = collapse_adjacent_choice_ids(data)
    revised = (
        choice_layouts or inferred_layouts or repeats or slider_sources or scale_totals or applied_totals
        or inferred or inferred_membership
        or restored_screens is not None or quota_membership is not None or quota_references is not None
    )
    parsed, after_end = _reachable_root(QSFParser(data).parse() if revised else original)
    exits = country_exit_inputs(original, parsed.flow, country_code_replacements)
    conditions = empty_branch_inputs(
        original, parsed.flow, empty_branch_conditions, end_settings=_end_settings
    )
    raw_questions = {}
    duplicate_qids = set()
    for element in data["SurveyElements"]:
        if element["Element"] == "SQ":
            payload = element["Payload"]
            qid = payload.get("QuestionID", element["PrimaryAttribute"])
            if qid in raw_questions:
                duplicate_qids.add(qid)
            raw_questions[qid] = _compiler_payload(payload)
    if media_urls is not None and not isinstance(media_urls, dict):
        raise ValueError("media_urls must map original media URLs to replacement URLs")
    if any(not isinstance(k, str) or not isinstance(v, str) for k, v in (media_urls or {}).items()):
        raise ValueError("media_urls must contain HTTPS URL strings")
    media_urls = dict(media_mapping(k, v) for k, v in (media_urls or {}).items())
    if completion_model is not None and (
        not isinstance(completion_model, str)
        or not re.fullmatch(r"gpt-[A-Za-z0-9._-]+", completion_model)
    ):
        raise ValueError("completion_model must be an OpenAI GPT chat model name")
    settings = dict(
        completion_model=completion_model,
        media_urls=media_urls,
        duplicate_qids=duplicate_qids,
        allocation_scope=allocation_scope,
        attach_random_rows=attach_random_rows,
        graphics=graphics,
        completion_messages=completion_messages,
        quota_exit_priority=quota_exit_priority,
        time_zone=time_zone,
        source_data=data,
        ignore_editor_fields=(
            any(f.name in EDITOR_FIELDS for f in parsed.embedded_data)
            and unused_editor_fields(data)
        ),
    )
    # A late native validation error can reject a shuffle after its
    # visibility rules were prepared. Recompile affected draws without
    # references to an order that will be absent at run time.
    rejected = set()
    while True:
        compiler = _Compiler(parsed, raw_questions, **settings)
        compiler.review_source = review_source
        compiler.display_decisions = admission_displays or {}
        compiler.formula_decisions = arm_formula_repairs or {}
        compiler.unbound_sliders = {
            key: entry for key, entry in bindings.items() if entry["replacement_qid"] is None
        }
        compiler.repeated_followups = repeated_followups(compiler, conditions)
        compiler.entry_country_screens = entry_country_screens(compiler, conditions, _end_settings)
        if not compiler.scripted:
            compiler.country_exits = exits.copy()
        compiler.branch_decisions = {
            key: entry["take_branch"] for key, entry in conditions.items()
            if entry["take_branch"] is not None
        }
        compiler.keep_terminal_marker = bool(after_end)
        compiler.rejected_display_orders = rejected
        result = compiler.build(survey_class)
        if not compiler.first_display_rules:
            break
        orders = {p["name"]: p["blocks"] for p in result.assignments if p.get("kind") == "block_order"}
        failed = {
            p["flow_id"] for p in result.assignments
            if p.get("kind") == "first_eligible_display"
            and set(p["positions"]) != set(orders.get(p["order"], {}))
        }
        if not failed:
            break
        rejected.update(failed)
    result.source = original
    if compiler.branch_decisions:
        raise ValueError(f"Could not apply empty branch conditions for {sorted(compiler.branch_decisions)}")
    result.quota_references = references
    for key, info in inferred.items():
        if any(plan["quota_id"] == info["counter_id"] and any(
            check.get("flow_id") == info["flow_id"] for check in plan.get("checks", [])
        ) for plan in result.quotas):
            result.inferred_quota_references[key] = info
            result.diagnostics.append(QSFDiagnostic(
                info["flow_id"], "InferredOverallQuota",
                f"Missing overall quota {key}. The draft uses {info['counter_id']} "
                f"for gc=1 completions. Confirm the counter and limit of {info['limit']} "
                "before launch. The full exit sets gc=3 and excludes quota increments.",
            ))
    verify_formula_repairs(compiler, result)
    verify_admission_displays(compiler, result)
    result.restored_screens = screens
    if restored_screens is not None:
        for key, entry in screens.items():
            visits = [r for r in result.questions if r["qid"] == entry["question_id"]]
            if (len(visits) != 1 or len(visits[0]["edsl_names"]) != 1
                    or not any(e["flow_id"] == entry["exit_id"] for e in result.flow_endings)
                    or any(d.feature == "BranchLogic" and d.source_id == key for d in result.diagnostics)):
                raise ValueError(f"Could not apply restored_screens at {key}")
    result.quota_membership = membership
    result.inferred_quota_membership = inferred_membership
    for key, info in inferred_membership.items():
        result.diagnostics.append(QSFDiagnostic(
            key, "InferredQuotaMembership",
            f"The draft uses the listed quota {info['listed_id']} (limit {info['listed_limit']}). "
            f"Unlisted {key} tests the same condition with limit {info['limit']} and a different "
            "exit policy. Confirm exclusion or include it and review exit priority before launch.",
        ))
    applied = exits.keys() - compiler.country_exits.keys() if not compiler.scripted else set()
    unused = (country_code_replacements or {}).keys() - applied
    if unused:
        raise ValueError(f"Could not apply country_code_replacements for {sorted(unused)}")
    result.country_code_replacements = {k: v for k, v in exits.items() if k in applied}
    result.empty_branch_conditions = conditions
    result.inferred_country_screens = compiler.inferred_country_screens
    result.scale_totals = totals
    result.scale_total_evidence = total_evidence
    result.applied_scale_total_evidence = applied_totals
    for qid, entry in totals.items():
        if entry["independent"] or qid in applied_totals:
            visits = [r for r in result.questions if r["qid"] == qid]
            if compiler.scripted or not visits or any(
                list(r.get("independent_scales", {})) != entry["row_ids"] for r in visits
            ):
                raise ValueError(f"{qid} could not preserve all independent scales")
            if qid in applied_totals:
                result.diagnostics.append(QSFDiagnostic(
                    qid, "AppliedScaleTotalEvidence",
                    "Recorded sums fall below and above the listed totals. Drafted independent inputs. "
                    "Confirm the survey version and validation before launch.",
                ))
        elif entry["independent"] is False:
            visits = [r for r in result.questions if r["qid"] == qid]
            if compiler.scripted or not visits or any(
                len(r["edsl_names"]) != 1 or list(r.get("budget_sliders", {})) != entry["row_ids"]
                or result.survey[r["edsl_names"][0]].budget_sum != entry["total"]
                for r in visits
            ):
                raise ValueError(f"{qid} could not preserve all confirmed budget sliders")
            result.diagnostics.append(QSFDiagnostic(
                qid, "ConfirmedScaleTotal",
                f"Using budget sliders from zero to {entry['total']}. "
                "Check the appearance and any original scale captions before launch.",
            ))
        elif any(r["qid"] == qid for r in result.questions):
            result.diagnostics.append(QSFDiagnostic(
                qid, "AmbiguousScaleTotal",
                f"Multiple totals in {entry['source_total']!r}. Check scale_totals with the author. "
                "Confirm independent controls or one listed whole total.",
            ))
    result.video_bindings = compiler.video_bindings
    applied_video_keys = {v["key"] for v in result.video_bindings.values() if v["applied"]}
    if any(k.startswith("video:") and k not in applied_video_keys for k in media_urls):
        raise ValueError("A video key is stale or could not be applied. Check video_bindings.")
    result.slider_sources = bindings
    for entry in bindings.values():
        if target := entry["replacement_qid"]:
            ids = {target, *(p["qid"] for p in entry["prompts"])}
            visits = [r for r in result.questions if r["qid"] in ids]
            if {r["qid"] for r in visits} != ids or any(
                not r["edsl_names"] or (r["qid"] == target and (
                    len(r["edsl_names"]) != 1 or result.survey[r["edsl_names"][0]].question_type != "numerical"
                )) for r in visits
            ) or any(
                d.feature == "BranchLogic" and d.source_id in entry["branch_ids"]
                or d.feature == "PipedText" and d.source_id in ids for d in result.diagnostics
            ):
                raise ValueError("The replacement slider did not bind every branch and prompt")
    result.library_blocks = supplied_blocks
    result.choice_layouts = layouts
    from .option_orders import choice_scoring

    result.choice_scoring = choice_scoring(result, raw_questions, duplicate_qids)
    for key, info in option_orders.items():
        result.inferred_option_orders[key] = info
        if info.get("kind") in ("joint_page", "separate_pages"):
            order = "keeps the first list fixed" if info["kind"] == "joint_page" else "shuffles both lists"
            result.diagnostics.append(QSFDiagnostic(
                key, "InferredOptionOrder",
                f"Missing comprehension check layout in {info['flow_id']}. The draft {order}. "
                "Confirm the answer order and the required choice before launch.",
            ))
            continue
        order = "shuffles text answers" if info["randomization"]["Type"] == "All" else "keeps numbered options fixed"
        result.diagnostics.append(QSFDiagnostic(
            key, "InferredOptionOrder",
            f"Missing option layout in {info['block_id']}. The draft {order}. "
            "Confirm the answer order separately from the question shuffle before launch.",
        ))
    for key, info in scale_shuffles.items():
        result.inferred_scale_shuffles[key] = info
        result.diagnostics.append(QSFDiagnostic(
            key, "InferredScaleShuffle",
            f"Missing matrix layout in {info['flow_id']}. Only sibling question shuffles survive. "
            "The draft shuffles all rows. Confirm whether rows were pinned, sampled or reversed.",
        ))
    for key, info in matrix_orders.items():
        result.inferred_matrix_orders[key] = info
        if info.get("kind") == "legacy_listed_order":
            result.diagnostics.append(QSFDiagnostic(
                key, "InferredMatrixOrder",
                f"Empty legacy Advanced setting in {info['flow_id']}. The draft keeps the listed rows "
                f"and preserves the explicit shuffle on {info['controls'][0]}. "
                "Confirm the missing layout against the fielded survey before launch.",
            ))
            continue
        if info.get("kind") == "pinned_write_in":
            result.diagnostics.append(QSFDiagnostic(
                key, "InferredMatrixOrder",
                f"Missing advanced layout in {info['flow_id']}. Matching grids in consecutive blocks "
                "shuffle regular rows and pin the final write-in. Confirm the pool and pinned row before launch.",
            ))
            continue
        order = "shuffles rows independently" if info["randomization"]["Type"] == "All" else "keeps rows fixed"
        result.diagnostics.append(QSFDiagnostic(
            key, "InferredMatrixOrder",
            f"Missing matrix row layout in {info['flow_id']}. The draft {order} like the matching grids. "
            "Confirm the row order separately from the surrounding draw before launch.",
        ))
    for key, info in card_shuffles.items():
        result.inferred_card_shuffles[key] = info
        result.diagnostics.append(QSFDiagnostic(
            key, "InferredCardShuffle",
            f"Missing picture card layout in {info['flow_id']}. The draft shuffles all cards "
            "like the other arms. Confirm that every position could move before launch.",
        ))
    for key, info in slider_shuffles.items():
        result.inferred_slider_shuffles[key] = info
        result.diagnostics.append(QSFDiagnostic(
            key, "InferredSliderShuffle",
            f"Missing slider layout in {info['flow_id']}. The draft shuffles both rows "
            "like the other arms. Confirm the order and independence of the follow-up before launch.",
        ))
    result.applied_order_evidence = recorded_layouts
    for key, layout in recorded_layouts.items():
        order = "fixed order" if layout["randomization"]["Type"] == "None" else "a two-item shuffle"
        result.diagnostics.append(QSFDiagnostic(
            key, "AppliedOrderEvidence",
            f"The draft uses {order} based on recorded display orders. "
            "Confirm the fielded version and layout before launch.",
        ))
    result.order_evidence = evidence
    result.proposed_choice_layouts = proposed
    result.repeated_choice_ids = repeats
    for qid in repeats:
        result.diagnostics.append(QSFDiagnostic(
            qid, "ChoiceOrder",
            "Adjacent copies of the same choice ID share one response code. "
            "Check the recovered order and codes in repeated_choice_ids.",
        ))
    result.after_end_flow_ids = after_end
    if include_archived_questions:
        result.archived_questions = _Compiler(
            parsed, raw_questions, graphics=graphics, duplicate_qids=duplicate_qids, media_urls=media_urls
        ).archived_bank(
            survey_class, compiler.excluded_placements, live=compiler
        )
    return result


class _Compiler:
    def __init__(
        self, parsed, raw_questions, allocation_scope=None, *, attach_random_rows=True, graphics=None, completion_messages=None,
        ignore_editor_fields=False, duplicate_qids=frozenset(), time_zone="UTC", source_data=None,
        quota_exit_priority=None, media_urls=None, completion_model=None,
    ):
        self.completion_model = completion_model
        self.media_urls = media_urls or {}
        self.duplicate_qids = duplicate_qids
        self.completion_messages = validate_completion_library(completion_messages)
        self.pending_in_page_conditions = []
        self.default_completion_text = None
        self.keep_terminal_marker = False
        self.graphics = {} if graphics is None else graphics
        self.graphic_fields = {}
        self.picture_options = {}
        self.stimulus_fields = {}
        self.device_types_field = None
        self.country_code_field = None
        self.location_maps = []
        self.country_name_checks = []
        self.country_aliases = {}
        self.location_columns = {}
        self.country_branch_fields = {}
        self.entry_selection_tests = {}
        self.entry_selection_fields = []
        self.quality_bindings = {}
        self.elapsed_seconds_field = None
        self.start_date = None
        self.start_date_key = None
        self.time_zone = time_zone
        self.scenario_field_names = {f.name for f in parsed.embedded_data}
        self.scenario_field_names.update(q.export_tag for q in parsed.questions)
        self.source = parsed
        self.source_data = source_data
        self.raw = dict(raw_questions)
        # Consult the original bank, including static definitions from an
        # earlier or later shuffled block. An answer is never read here.
        referenced_prompts = set()
        for question in parsed.questions:
            referenced_prompts.update(prompt_sources(question.raw_text))
        self.static_prompts = {}
        if referenced_prompts:
            counts = Counter(question.id for question in parsed.questions)
            for key in referenced_prompts:
                qid = key[0] if isinstance(key, tuple) else key
                if counts[qid] != 1 or qid in self.duplicate_qids:
                    continue
                raw = self.raw.get(qid, {})
                text = static_choice(raw, key[1]) if isinstance(key, tuple) else static_prompt(raw)
                if text and (not re.search(r"<img\b", text, re.I) or has_graphic(self.graphics, text)):
                    self.static_prompts[key] = text
        # Dynamic labels cannot serve as static routing keys. When a choice
        # feeds a rule, retain its ID separately from its displayed text.
        self.choice_logic_targets = set()
        if any(
            re.search(r"\$\{[qe]://", str(raw.get("Choices", "")))
            or (raw.get("QuestionType") == "Matrix" and re.search(
                r"\$\{[qe]://", str(raw.get("Answers", ""))
            ))
            for raw in raw_questions.values()
        ):
            for value in (parsed.flow.raw, *(b.raw for b in parsed.blocks), *raw_questions.values()):
                self.choice_logic_targets.update(
                    re.findall(r'(?<!\$\{)q://([^/}"\s]+)/', json.dumps(value))
                )
        self.block_placements = _block_placements(parsed)
        self.question_placements = Counter()
        trash_ids, retained_ids = set(), set()
        for block in parsed.blocks:
            in_trash = block.type == "trash" and not self.block_placements.get(block.id)
            for element in block.elements:
                if element.kind == "question":
                    self.question_placements[
                        element.question_id
                    ] += self.block_placements.get(block.id, 0)
                    (trash_ids if in_trash else retained_ids).add(element.question_id)
        # A reference to an unused definition or another block is ambiguous.
        self.reserved_question_ids = (set(self.raw) - trash_ids) | retained_ids
        self.deleted_question_ids = trash_ids - retained_ids
        self.loop_aliases = {}
        self.loop_positions = {}
        self.loop_text_ranges = {}
        self.loop_draws = {}
        self.visit_entries = {}
        self.visit_prompts = {}
        self.loop_answers = {}
        self.loop_specific_sources = set()
        self.loop_references = defaultdict(set)
        if any((b.raw.get("Options") or {}).get("LoopingOptions") for b in parsed.blocks):
            # Preserve the existing review gate for unqualified references.
            # A row-qualified test is checked separately at its destination.
            def index_references(value, display_owner=None, logic=False):
                if isinstance(value, list):
                    for child in value:
                        index_references(child, display_owner, logic)
                elif isinstance(value, dict):
                    if logic and (key := loop_reference(value)):
                        self.loop_specific_sources.add(key[2])
                        return
                    for k, child in value.items():
                        index_references(child, display_owner, logic or k == "BranchLogic")
                elif isinstance(value, str):
                    for target in re.findall(r'q://([^/}"\s]+)', value):
                        self.loop_references[target].add(display_owner)

            index_references(parsed.flow.raw)
            # Deleted or unplaced follow-ups cannot read a live row.
            # Their references stay in the separate archive report.
            for block in parsed.blocks:
                if self.block_placements[block.id]:
                    # Keep self-references in a block exit distinct from
                    # unqualified reads elsewhere, even for the same QID.
                    for key, value in block.raw.items():
                        owner = ("block", block.id) if key == "BlockElements" else None
                        index_references(value, owner)
            for qid, raw in raw_questions.items():
                if not self.question_placements[qid]:
                    continue
                if selected_choice_source(raw):
                    index_references(raw["DynamicChoices"], qid)
                    raw = {k: v for k, v in raw.items() if k != "DynamicChoices"}
                displays = ("DisplayLogic", "InPageDisplayLogic")
                # A prompt can read a submitted field from its own visit.
                # Keep the owner so a reference from another block still
                # prevents unqualified expansion.
                for key, value in raw.items():
                    if key not in displays:
                        owner = qid if key in LOOP_PROMPTS else None
                        if key == "Validation":
                            owner = ("validation", qid)
                        index_references(value, owner)
                for key in displays:
                    index_references(raw.get(key), qid, logic=True)

        scripts = [
            script
            for block in parsed.blocks
            if block.id in self.block_placements
            for element in block.elements
            if element.kind == "question"
            and (script := raw_questions.get(element.question_id, {}).get("QuestionJS"))
        ]
        self.scripted = bool(scripts)
        self.navigation_messages = {} if self.scripted else navigation_messages(
            source_data, self.raw, self.question_placements, duplicate_qids
        )
        # Preserve the parsed document in the report, including the original URL.
        self.service_text = {}
        self.blocks = {b.id: b for b in parsed.blocks if b.type != "trash"}
        self.allocation_scope = allocation_scope
        self.service_groups = {}
        grouped_services = grouped_integer_services(self, parsed.flow)
        self.inactive_field_draws = []
        children = []
        for child in parsed.flow.children:
            if (
                source_data and not self.scripted and not duplicate_qids
                and child.type == "randomizer" and child.randomizer.present == 0
                and sum(other.id == child.id for other in parsed.flow.children) == 1
                and child.randomizer.evenly is not None and self.plain_draw(child)
            ):
                unused = unused_zero_draw_fields(child, source_data, trash_ids - retained_ids)
                if unused:
                    self.inactive_field_draws.append(dict(flow_id=child.id, fields=sorted(unused)))
                    continue
            fields = random_integer_service(child) if not self.scripted else None
            if fields is not None:
                self.service_text[child.id] = child.raw.get("StringifyValues", True)
                child = replace(child, type="embedded_data", raw=fields)
            children.append(grouped_services.get(id(child), child))
        self.execution_flow = without_empty_draw_steps(
            replace(parsed.flow, children=children)
            if self.service_text or self.inactive_field_draws else parsed.flow
        )
        if ignore_editor_fields:
            self.execution_flow = without_editor_fields(self.execution_flow)
        self.known_entry_fields = known_field_writers(self.execution_flow) and all(
            isinstance(script, str) and _NEXT_BUTTON_DELAY.fullmatch(script)
            for script in scripts
        )
        self.questions = {q.id: q for q in parsed.questions}
        self.copied_banks = {}
        self.recovered_entry_pipes = {}
        self.excluded_entry_pipes = {}
        self.deleted_entry_pipes = {}
        self.filtered_matrix_rules = {}
        # Resolve from the original definitions only. A chain of dynamic
        # copies cannot turn into a static source by processing order.
        for question in parsed.questions:
            qid = question.id
            raw = self.raw.get(qid, {})
            if qid in self.duplicate_qids or not raw.get("DynamicChoices"):
                continue
            copied = copied_choices(question, raw, self.questions, raw_questions)
            if copied and copied[0] not in self.duplicate_qids:
                source, self.questions[qid], self.raw[qid] = copied
                self.copied_banks[qid] = source
        self.carried_sliders = {}
        self.passage_fields = {}
        self.budget_recaps = {}
        self.recap_sources = {}
        self.archived_video_urls = {}
        self.archived_flash_objects = {}
        self.layout_repairs = {}
        self.items = []
        self.attach_random_rows = attach_random_rows
        self.state_prefixes = {}
        self.page_allocators = {}
        self.allocation_gates = []
        self.flow_endings = []
        self.deferred_jumps = {}
        self.inactive_display_sources = []
        self.inactive_quotas = []
        self.quota_exit_conflicts = []
        self.quota_exit_priority = {key: i for i, key in enumerate(quota_exit_priority or (), 1)}
        self.pick_one_sources = {}
        self.inactive_branch_sources = []
        self.unbound_sliders = {}
        self.inactive_slider_pipes = {}
        self.inactive_choices = []
        self.inactive_regions = []
        self.closed_inventory = not self.scripted and _closed_question_inventory(parsed)
        self.closed_choice_inventory = self.closed_inventory
        self.first_positions, self.branch_positions = (
            _question_order_bounds(parsed, self.blocks) if not self.scripted else ({}, {})
        )
        self.surplus_regions = (
            surplus_region_tests(parsed.flow, self.raw)
            if self.closed_inventory and any(q.get("QuestionType") == "HeatMap" for q in self.raw.values())
            else {}
        )
        self.scenario_list = None
        self.scenario_list_method = None
        self.field_windows = []
        self.counter_jumps = []
        self.positioned_fields = {}
        self.budget_math = None
        self.numeric_fields = {}
        self.image_calculations = ImageCalculations()
        self.optional_numeric_fields = set()
        self.integer_scores = set()
        # Numeric answers are not text codes. Keep their possible arithmetic
        # values separate from the text domains used to compile display rules.
        self.score_domains = {}
        self.score_write_complements = {}
        self.conditional_fields = set()
        self.shuffled_field_checks = {}
        self.shuffled_exit_checks = {}
        self.branch_recipients = {}
        self.recipient_prompt_copies = {}
        self.ordered_literals = set()
        self.routing_inputs = set()
        self.rankings = {}
        self.checkboxes = {}
        self.side_by_side = {}
        self.group_ranks = {}
        self.group_rank_settings = {}
        self.drill_down_settings = {}
        self.hot_spot_settings = {}
        self.map_prompts = {}
        self.message_prompts = {}
        self.graphic_captions = set()
        self.preselected_choices = {}
        self.slider_settings = {}
        self.drawing_settings = {}
        self.completion_code_providers = {}
        self.video_settings = {}
        self.video_bindings = {}
        self.numeric_row_settings = {}
        self.matrix_settings = {}
        self.matrix_displays = {}
        self.matrix_inputs = {}
        self.response_reminders = {}
        self.optional_budgets = []
        self.file_uploads = {}
        self.message_css = {}
        self.pinned_options = {}
        self.conditional_options = {}
        self.shuffled_questions = []
        self.reversed_scales = []
        self.shared_reversals = sum(
            1 for definition in self.raw.values() for key in ("Randomization", "AnswerRandomization")
            if isinstance((policy := definition.get(key)), dict)
            and (key == "AnswerRandomization" or definition.get("QuestionType") == "MC")
            and (policy.get("Type") == "ScaleReversal" or (
                isinstance(policy.get("Advanced"), dict) and policy["Advanced"].get("ScaleReversal")
            ))
            and policy.get("ConsistentScaleReversal") in (True, "true")
        )
        self.names = set()
        self.rules = []
        self.occurrences = []
        self.pages = []
        self.layout_blocks = set()
        self.first_display_rules = {}
        self.shuffled_sources = {}
        self.prior_answers = {}
        self.rejected_display_orders = set()
        self.excluded_placements = set()
        # A display test can refer to another arm before it is visited.
        # Prove exclusion over every placement, including repeated blocks.
        excluded_counts = Counter()
        for block in self.blocks.values():
            opts = block.raw.get("Options") or {}
            if not self.block_placements[block.id] or opts.get("RandomizeQuestions") != "Advanced":
                continue
            config = opts.get("Randomization")
            layout = config.get("Advanced") if isinstance(config, dict) else None
            if not isinstance(layout, dict) or not layout.get("Undisplayed") or opts.get("LoopingOptions"):
                continue
            try:
                resolved, _ = self.block_layout(block)
            except ValueError:
                continue  # the ordinary visit reports the rejected layout
            live = {e.question_id for e in resolved.elements}
            for e in block.elements:
                if e.kind == "question" and e.question_id not in live:
                    self.excluded_placements.add((block.id, e.question_id))
                    excluded_counts[e.question_id] += self.block_placements[block.id]
        self.always_hidden = {
            q for q, n in excluded_counts.items() if self.closed_inventory and n == self.question_placements[q]
        }
        self.display_page_breaks = set()
        self.submitted_followups = set()
        self.standalone_timer_pages = {}
        self.crosswalk = []
        self.diagnostics = []
        self.item_notes = {}
        self.assignments = []
        if self.closed_inventory:
            for qid in inactive_essay_orders(parsed, self.raw, self.question_placements):
                if qid not in self.duplicate_qids:
                    raw = self.raw[qid]
                    self.assignments.append(dict(
                        kind="inactive_essay_order", source_id=qid, choice_ids=raw["ChoiceOrder"]
                    ))
                    self.raw[qid] = {k: v for k, v in raw.items() if k != "Randomization"}
        self.order_plans = []
        self.order_occurrences = {}
        self.question_plans = []
        self.fields = {}
        self.response_id_name = None
        self.response_copies = {}
        self.exit_integers = {}
        self.recipient_fields = set()
        self.piped_text_fields = set()
        self.numeric_pipe_names = set()
        self.numeric_pipe_sources = {}
        self.pending_numeric_searches = None
        self.submitted_numbers = {}
        self.guaranteed_field_domains = {}
        self.guarded_draw_answers = {}
        self.guarded_choice_domains = {}
        self.incoming_draw_answers = {}
        self.subset_memberships = []
        self.assigned_rows = []
        self.branch_domains = {}
        self.arm_calculations = {}
        self.formula_reviews = {}
        self.formula_decisions = {}
        self.review_source = source_data
        self.display_reviews = {}
        self.display_decisions = {}
        self.display_checks = {}
        self.display_conditions = {}
        self.bound_displays = set()
        self.writers = writer_counts(self.execution_flow)
        self.writer_spellings = Counter()
        for key, count in self.writers.items():
            self.writer_spellings[key.casefold()] += count
        # Only direct root lookups have an unconditional point at which the
        # provider outcome can be checked before binding the returned fields.
        self.panel_inputs = {}
        self.panel_sections = {}
        self.conditional_panel = None
        self.panel_recipient_columns = {}
        self.panel_prompts = {}
        self.panel_inputs_for_prompts = []
        execution = self.execution_flow
        if execution.type == "root" and not self.scripted:
            execution, self.panel_inputs = panel_steps(execution, self.writer_spellings)
            if not self.panel_inputs and (section := panel_section(execution, self.writer_spellings)):
                execution, gate, prior, terminal, late = section
                self.panel_sections[id(gate)] = prior, terminal, late
            if not self.panel_inputs and not self.panel_sections:
                from .conditional_panel import conditional_panel

                if candidate := conditional_panel(self, execution):
                    self.conditional_panel = candidate
                    self.panel_sections[id(candidate.gate)] = candidate.prior, False, None
        self.literal_writes = not self.scripted and known_field_writers(
            execution, protected=set(self.writer_spellings), panels=self.panel_inputs | self.panel_sections
        )
        if not self.literal_writes:
            self.conditional_panel = None
        if self.literal_writes:
            self.execution_flow = self.coalesce_field_arms(execution)
        self.stratified_fields = (
            self.stratified_draw_fields(self.execution_flow) if self.literal_writes else set()
        )
        self.earlier_answers = {}
        self.submitted_answers = {}
        self.submitted_blocks = {}
        self.page_submit_fields = {}
        self.timer_presence = defaultdict(set)
        self.user_agent_fields = {}
        self.optional_score_answers = {}
        self.score_predecessors = scored_visits(self.execution_flow)
        self.retry_bindings = {}
        self.quiz_attempts = {}
        self.quiz_scores = {}
        self.rotation_bindings = {}
        # A supported whole-survey panel has a fixed body after its gate.
        # Keep the original nesting for unresolved providers.
        order_root = execution if self.literal_writes and (self.panel_inputs or self.panel_sections) else parsed.flow
        self.ordered_blocks = ordered_flow_blocks(order_root)
        self.fixed_visits = ordered_flow_blocks(order_root, include_repeated=True)
        self.message_visits = defaultdict(list)
        self.submitted_messages = defaultdict(list)
        self.choice_path = {}
        self.choice_visits = defaultdict(list)
        self.entry_routes = defaultdict(list)
        self.uniform_arms = {}
        self.partition_visits = defaultdict(list)
        self.slider_visits = defaultdict(list)
        self.guarded_choices = {}
        self.retry_choices = defaultdict(dict)
        self.retry_chains = {}
        self.branch_samples = {}
        self.has_repeats = any(n > 1 for n in self.question_placements.values())
        self.rotation_scores = rotation_scores(self, self.execution_flow) if self.has_repeats else {}
        self.retry_feedback = retry_feedback(self.execution_flow) if self.has_repeats else {}
        self.prior_choice_pages = {}
        self.country_exits = {}
        self.branch_decisions = {}
        self.repeated_followups = {}
        self.entry_country_screens = {}
        self.inferred_country_screens = []
        self.active_answer_branch = None
        self.branch_choice_pipes = {}
        self.branch_answers = {}
        self.followup_messages = {}
        self.preceding_blocks = preceding_flow_blocks(order_root)
        self.preceding_visits = (
            preceding_flow_blocks(order_root, by_visit=True) if self.has_repeats else {}
        )
        self.block_answer_pipes = {}
        self.text_entry_guards = {}
        self.block_choice_answers = {}
        self.flow_exposures = {}
        self.exposure_blocks = {}
        self.round_exposures = {}
        self.referenced = Counter()

    def branch_entry_pipes(self, node):
        """Read a repeated entry only from its earlier visit in this branch."""
        branch = self.active_answer_branch
        if (
            not self.has_repeats or not self.branch_answers
            or branch is None or branch.type != "branch"
            or not any(node is child for child in branch.children)
        ):
            return {}
        # branch_answers records submitted, unconditionally shown items in
        # direct children. Restrict the binding to a unique source block
        # visit here, even if several branches share that block definition.
        earlier = self.preceding_visits.get((node.block_id, node.id), ())
        visits = Counter(
            child.block_id for child in branch.children
            if (child.block_id, child.id) in earlier
        )
        pipes = {}
        for block_id, count in visits.items():
            if (
                count != 1 or block_id == node.block_id
                or self.block_placements[block_id] < 2 or block_id not in self.blocks
            ):
                continue
            for element in self.blocks[block_id].elements:
                qid = element.question_id
                local = self.branch_answers.get(qid)
                if (
                    not local or local[0] != self.referenced[qid]
                    or self.question_placements[qid] != self.block_placements[block_id]
                    or self.raw[qid].get("QuestionType") != "TE"
                    or self.raw[qid].get("Selector") not in ("SL", "ML", "ESTB")
                ):
                    continue
                _, items = local[1]
                item, = items
                if item.question_type == "free_text":
                    pipes[qid, "ChoiceTextEntryValue", None] = item.question_name
                elif item.question_type == "numerical" and self.raw[qid]["Selector"] == "SL":
                    pipes[qid, "ChoiceTextEntryValue", None] = NumericalEntry(item.question_name)
        return pipes

    def prior_answer_pipes(self, node):
        return {
            key: name
            for earlier in self.preceding_blocks.get((node.block_id, node.id), ())
            for key, name in self.block_answer_pipes.get(earlier, {}).items()
        }

    def report(self, location, feature, message, *, category="import_review"):
        if location in self.loop_aliases:
            location, row, _ = self.loop_aliases[location]
            message = f"Loop row {row}: {message}"
        self.diagnostics.append(
            QSFDiagnostic(
                str(location or self.source.id or "Survey"), feature, message, category
            )
        )

    def attach_graphics(self):
        if not self.graphic_fields:
            return
        files = dict(self.graphic_fields.values())
        if self.scenario_list is None:
            self.scenario_list = ScenarioList([Scenario(files)])
            self.scenario_list_method = "single_scenario"
        else:
            self.scenario_list = ScenarioList(
                [Scenario({**row, **files}) for row in self.scenario_list]
            )

    def response_id_copies(self, root, token):
        """Find unambiguous root writes with visible reads after the assignment."""
        copies = []
        if not self.literal_writes:
            return copies
        for pos, node in enumerate(root.children):
            if node.type != "embedded_data" or not isinstance(node.raw.get("EmbeddedData"), list):
                continue
            values = numeric_field_values(node, self.writers)
            if not values or len(values) != 1 or not self.supports_positioned_literal(node):
                continue
            key, value = next(iter(values.items()))
            if (value != token or self.writer_spellings[key.casefold()] != 1
                    or not known_field_writers(root, protected={key.casefold()})):
                continue
            pipe = "${e://Field/" + key + "}"
            uses = []
            for step in root.children[pos + 1:]:
                if step.type not in ("standard", "block") or step.block_id not in self.blocks:
                    continue
                for element in self.blocks[step.block_id].elements:
                    qid = element.question_id
                    if (element.kind != "question" or self.question_placements[qid] != 1
                            or qid in self.duplicate_qids):
                        continue
                    text = self.raw.get(qid, {}).get("QuestionText")
                    if isinstance(text, str) and pipe in text and pipe in display(text):
                        uses.append(qid)
            if uses:
                self.response_copies[id(node)] = key
                copies.append(dict(flow_id=node.id, field=key, source_ids=uses))
        return copies

    def bind_response_id(self, root):
        """Provide one public draw for live prompts using the built-in field."""
        token = "${e://Field/ResponseID}"
        if self.scripted or "responseid" in self.writer_spellings:
            return
        live = [
            qid for qid, count in self.question_placements.items()
            if count and qid not in self.duplicate_qids
            and isinstance(text := self.raw.get(qid, {}).get("QuestionText"), str)
            and token in text and token in display(text)
        ]
        if not known_field_writers(root, protected={"responseid"}):
            return
        copies = self.response_id_copies(root, token)
        if not live and not copies:
            return
        name = make_name("qsf_response_id", root.id, self.names)
        self.response_id_name = name
        position = len(self.items)
        self.items.append(QuestionRandom(question_name=name, result_type="response_id"))
        self.field_windows.append((position, position))
        external = []
        uses = [(qid, token) for qid in live]
        uses.extend((qid, "${e://Field/" + copy["field"] + "}") for copy in copies for qid in copy["source_ids"])
        for qid, pipe in uses:
            text = self.raw[qid]["QuestionText"]
            if qid not in external and (any(
                m[1] is None and pipe in m[0] for m in PROMPT_FIELD.finditer(text)
            ) or re.search(r"https?://[^\s<>]*" + re.escape(pipe), text, re.I)):
                external.append(qid)
                self.report(
                    qid, "ResponseIdLink",
                    "Review where this public code goes. External links and frames require separate setup.",
                    category="question_content",
                )
        self.assignments.append(dict(
            kind="response_id", question=name, field="ResponseID",
            source_ids=live, external_source_ids=external,
            **({"copies": copies} if copies else {}),
        ))

    def build(self, survey_class):
        root = self.execution_flow
        if root.type != "root":
            self.report(root.id, "Flow", "source flow has no Root wrapper")
        flow_quotas = _uses_quota(root.raw)
        independent = not flow_quotas and any(
            e.get("Element") == "QO" for e in self.source.metadata["qsf_misc_elements"]
        ) and not any(
            _uses_quota(self.raw.get(qid)) for qid, count in self.question_placements.items() if count
        )
        if independent:
            self.inactive_quotas = inactive_quotas(self)
        self.quotas = direct_quota_plan(self, flow_quotas=flow_quotas, independent=independent)
        if self.quotas is None and not self.inactive_quotas:
            if flow_quotas:
                self.quotas = ExitDrawPlan.prepare(self) or QuotaPlan.prepare(self)
            else:
                self.quotas = entry_quota_plan(self)
        # A passive counter cannot end the interview itself. An explicit
        # no-count exit is still a stop even if its counter needs review.
        definitions = [
            e.get("Payload") for e in self.source.metadata["qsf_misc_elements"]
            if e.get("Element") in ("QO", "QT", "Quota", "Quotas")
        ]
        # Even with an unresolved automatic quota, an independently reached
        # screen-out can explicitly discard the response without counting it.
        # Do not infer that an automatic quota itself is reachable or full.
        self.pending_discard_quotas = (
            not (self.quotas or self.inactive_quotas) and bool(definitions)
            and all(isinstance(q, dict) and q.get("QuotaAction") in ("ForBranching", "EndCurrentSurvey")
                    for q in definitions)
        )
        self.pending_branch_quotas = (
            not (self.quotas or self.inactive_quotas) and bool(definitions)
            and all(isinstance(q, dict) and q.get("QuotaAction") == "ForBranching"
                    for q in definitions)
        )
        self.root_exit_writes = {}
        for element in self.source.metadata["qsf_misc_elements"]:
            if (self.quotas or self.inactive_quotas) and element.get("Element") in ("QO", "QG"):
                continue
            kind = element.get("Element")
            # These records contain catalog or count metadata, not executable steps.
            if (
                kind not in {"STAT", "PROJ", "QC", "RS", "NT"}
                and element.get("Payload") is not None
            ):
                self.report(
                    element.get("PrimaryAttribute"),
                    str(kind),
                    "survey element requires review",
                )
        if self.source.options.raw:
            self.report(
                self.source.id,
                "SurveyOptions",
                "review source presentation, navigation, and collection settings",
            )
        defaults = self.source.options.raw
        action = defaults.get("SurveyTermination")
        if (action not in (None, "", "DefaultMessage") and not completion_url(defaults)
                and not post_submission_summary(self.source)):
            if self.inherits_survey_ending(root):
                self.default_completion_text = completion_text(defaults, self.completion_messages)
                if self.default_completion_text is None:
                    self.report(self.source.id, "SurveyCompletion", f"survey-wide {action} requires review")
        if root.type == "root":
            if isinstance(self.quotas, EntryQuotaPlan):
                self.quotas.begin(self)
            from .entry_selections import bind_selections

            self.bind_response_id(root)
            self.entry_selection_tests, self.entry_selection_fields = bind_selections(self, root)
            self.visit_root(root)
            if self.quotas and self.quotas.final is None:
                self.quotas.finish(self)
        else:
            self.visit(root)
        if isinstance(self.quotas, EntryQuotaPlan):
            self.quotas.install_question_exit(self)
        if self.quotas and not self.quotas.finished:
            self.report(root.id, "Quota", "unresolved final counting exit")
        if not self.items:
            self.report(root.id, "Flow", "flow yielded no EDSL questions")
        sequence = []
        for item in self.items:
            sequence.extend(self.state_prefixes.get(item.question_name, []))
            # Carry-forward and choice tests need the complete ID-to-label
            # mapping until all follow-ups have been compiled.
            if item.question_name in self.conditional_options:
                item.question_options = self.conditional_options[item.question_name]
            sequence.append(item)
        survey = survey_class(
            sequence,
            name=self.source.name,
            questions_to_randomize=self.shuffled_questions,
            options_to_pin=self.pinned_options,
        )
        if self.reversed_scales:
            survey.randomize_scale_direction(*self.reversed_scales, consistent=bool(self.shared_reversals))
        for name, condition, result in self.counter_jumps:
            survey.add_rule(name, condition, result)
        for name, guard in self.rules:
            survey.add_skip_rule(name, guard, prior_answers=self.prior_answers.get((name, guard), ()))
        for name, invalid in self.allocation_gates:
            survey.add_stop_rule(name, invalid)
        for ending in self.flow_endings:
            name = ending["question"]
            value = ending.get("response_flag", "end")
            survey.add_stop_rule(name, "{{ " + name + ".answer }} == " + repr(value))
        repeated = {qid for qid, count in self.referenced.items() if count > 1}
        skips = []
        shuffled = {
            flow_id
            for locations in self.order_occurrences.values()
            for _, flow_id, *_ in locations
        }
        # ENDOFBLOCK can also precede a shuffle. A jump to the first
        # authored child would bypass any siblings drawn ahead of it.
        moving_starts = {
            members[0]
            for plan in self.order_plans
            for members in plan["blocks"].values()
            if members
        }
        names = survey.question_names
        for plan in self.assignments:
            if (plan.get("kind") == "loop_rows" and plan.get("retry")
                    and not install_retry_exits(survey, plan, moving_starts)):
                self.report(plan["block_id"], "Looping", "Unresolved retry loop exit")
        for block, flow_id, end, rows, eligibility, _ in self.occurrences:
            skip_audit = []
            # Each visit to an ordered block owns distinct native questions.
            # A forward jump inside that visit can resolve both ends locally.
            ambiguous = repeated
            revisited = self.block_placements[block.id] > 1 and uses_source_order(block)
            if revisited:
                ambiguous = {
                    qid for qid in repeated
                    if self.question_placements[qid] != self.block_placements[block.id]
                }
            install_block_skips(
                survey, block, rows, end, ambiguous, eligibility, skip_audit, self.raw,
                variable_successor=(
                    flow_id in shuffled or revisited
                    or (end < len(names) and names[end] in moving_starts)
                ),
                terminal=self.quotas.terminal if self.quotas else None,
                deferred=self.deferred_jumps,
                slider_context=self,
                page_size=automatic_page_size(self.source.options.raw),
            )
            skips.extend(dict(flow_id=flow_id, **skip) for skip in skip_audit)

        # Block and explicit page-break windows are disjoint. Check rendering
        # dependencies once for all windows before registering native groups.
        from ...surveys.dag import ConstructDAG

        dag = ConstructDAG(survey).page_dependencies() if self.pages else {}
        for block, page_start, page_end in self.pages:
            boundaries = [page_start]
            boundaries.extend(
                i
                for i in range(page_start + 1, page_end)
                if i in self.display_page_breaks
            )
            boundaries.append(page_end)
            windows = list(zip(boundaries, boundaries[1:]))
            if any(
                start <= parent < end
                for start, end in windows
                for i in range(start, end)
                for parent in dag.get(i, ())
            ):
                self.report(
                    block.id,
                    "Page",
                    "within-page dependencies require sequential presentation",
                )
                continue
            for start, end in windows:
                group = make_name(block.name, block.id, self.names)
                survey.question_groups[group] = (start, end - 1)
        # An allocation runs before its arms. A background-only group executes
        # even when neither adjacent source page is eligible to be displayed.
        draws = [a["draw"] for a in self.assignments if "draw" in a]
        draws.extend(name for name, _ in self.allocation_gates)
        draws.extend(e["question"] for e in self.flow_endings)
        draws.extend(self.deferred_jumps.values())
        for name in draws:
            index = survey.question_names.index(name)
            group = make_name(f"{name}_page", name, self.names)
            survey.question_groups[group] = (index, index)
        for window in self.field_windows:
            group = make_name("qsf_scenario_fields", "fields", self.names)
            survey.question_groups[group] = window
        if self.matrix_inputs:
            # A page with internal dependencies normally falls back to
            # sequential presentation. Keep each grid and its text inputs
            # together even when another item needs its own page.
            covered = {i for a, b in survey.question_groups.values() for i in range(a, b + 1)}
            for i, name in enumerate(survey.question_names):
                if i in covered:
                    continue
                end = i + len(self.matrix_inputs.get(name, {}))
                group = make_name(f"{name}_page", name, self.names)
                survey.question_groups[group] = (i, end)
                covered.update(range(i, end + 1))
        survey = self.install_randomization(survey)
        in_page_conditions = {}
        for qid, names, test in self.pending_in_page_conditions:
            targets = dict.fromkeys(names, test)
            try:
                validate_in_page_conditions(survey, targets, "group")
            except ValueError:
                self.report(qid, "DisplayLogic", "choice and follow-up require one ordered page")
                continue
            for name in names:
                survey.add_skip_rule(name, choice_skip_expression(test, survey))
            in_page_conditions.update(targets)
        installed = {p["name"] for p in survey.question_order.get("block_order", [])}
        for plan in list(self.assignments):
            if plan.get("kind") == "loop_rows" and plan.get("order") and plan["order"] not in installed:
                self.assignments.remove(plan)
                self.report(plan["block_id"], "Looping", "could not shuffle complete rows")
        metadata = bind_browser_metadata(
            survey,
            self.occurrences,
            self.raw,
            self.source.options.raw,
            terminal_flow=self.execution_flow if self.closed_inventory and not self.scripted else None,
            endings={end["flow_id"] for end in self.flow_endings},
            layout_blocks=self.layout_blocks,
            user_agent_fields=self.user_agent_fields,
            sampled_pages={
                (a["flow_id"], a["source_id"]): tuple(a["page_questions"])
                for a in self.assignments
                if a.get("kind") == "balanced_page_sample" and a.get("page_questions")
            },
            in_page_conditions=in_page_conditions,
            submitted_followups=self.submitted_followups,
        )
        for record in metadata:
            if record.get("fields_outside_order"):
                self.report(
                    record["qid"], "BrowserFieldOrder",
                    "Check all declared browser fields before launch. The display order omits "
                    + ", ".join(record["fields_outside_order"]),
                    category="question_content",
                )
            if record["qid"] in self.user_agent_fields and "capture" not in record:
                record["unbound_routing_field"] = self.user_agent_fields[record["qid"]]
                self.report(record["qid"], "BranchLogic", "Browser branch requires a submitted capture")
            self.report(
                record["qid"],
                "Meta",
                "Inactive browser metadata on a page without a displayed question"
                if "inactive_template" in record
                else record.get("reason", "Requires Humanize browser metadata capture"),
            )
        # Exclude only successfully compiled one-of-N draws with a single
        # passive timer. That source is a draw outcome, never a page visit.
        untimed = {
            (a["flow_id"], a["source_id"]) for a in self.assignments
            if a.get("kind") == "uniform_page_sample" and a.get("inactive_timer")
        }
        timers = bind_timers(
            survey,
            [v for v in self.occurrences if (v[1], v[0].id) not in untimed],
            self.raw,
            self.source.options.raw,
            {
                tuple(p["page_questions"])
                for p in self.assignments
                if p.get("page_questions")
            }
            | {
                tuple(page)
                for p in self.assignments
                for page in p.get("slot_pages", [])
            },
            {r["qid"] for r in metadata if "capture" in r},
            in_page_conditions=in_page_conditions,
            layout_blocks=self.layout_blocks,
            submitted_followups=self.submitted_followups,
            standalone_pages=self.standalone_timer_pages,
            sample_pages={
                (a["flow_id"], a["source_id"]): a["slot_pages"]
                for a in self.assignments if a.get("kind") == "balanced_slot_sample"
            },
        )
        cutoffs = {
            (r["flow_id"], r["qid"])
            for r in timers
            if "end_if_submit_before_seconds" in r.get("timer", {})
        }
        for skip in skips:
            if (skip["flow_id"], skip["qid"]) in cutoffs:
                skip.update(
                    status="humanize",
                    reason="Measured on page submission",
                    destination="ENDOFSURVEY",
                )
            elif stale := skip.get("slider_difference", {}).get("inferred_from"):
                self.report(
                    skip["qid"], "InferredSliderComparison",
                    f"Deleted choice total {stale}. Inferred the earlier slider "
                    f"{skip['slider_difference']['prior_qid']} from the feedback score difference. "
                    "Confirm the comparison before launch.",
                )
            elif skip["status"] == "review":
                self.report(skip["qid"] or skip["flow_id"], "SkipLogic", skip["reason"])
        for record in timers:
            if "timer" in record and record["qid"] in self.page_submit_fields:
                record["timer"]["page_submit_field"] = self.page_submit_fields[record["qid"]]
                if metrics := self.timer_presence.get(record["qid"]):
                    record["presence_metrics"] = sorted(metrics)
            self.report(
                record["qid"],
                "Timing",
                record.get("reason", "Requires the companion Humanize page timer")
                + (" (ShowTimer omitted, assumed hidden)" if record.get("visibility_default") else ""),
            )
        for record in [*self.crosswalk, *timers]:
            if record["qid"] in self.loop_aliases:
                qid, row_id, tag = self.loop_aliases[record["qid"]]
                record.update(qid=qid, loop_row=row_id, export_tag=tag)
                for name in record.get("edsl_names", []):
                    table = self.side_by_side.get(name)
                    if table:
                        for column in table.get("columns", {"single": table}).values():
                            column.update(qid=f"{qid}#{column['column_id']}", loop_row=row_id)
                if "timer" in record:
                    source = record["timer"]["source"]
                    source.update(qid=qid, export_tag=tag, loop_row=row_id)
                    if self.block_placements[record["block_id"]] > 1:
                        source["placement"] = record["flow_id"]
        # Probing a compound branch may reserve an input before another
        # predicate fails. Only require location data for saved rules.
        if self.location_maps or self.country_name_checks:
            used = survey.routing_scenario_fields
            self.country_name_checks = [check for check in self.country_name_checks if check["field"] in used]
            self.location_maps = [area for area in self.location_maps if area["field"] in used]
        self.attach_graphics()
        return QSFImportResult(
            self.source,
            survey,
            self.crosswalk,
            self.diagnostics,
            rankings=self.rankings,
            in_page_conditions=in_page_conditions,
            checkboxes=self.checkboxes,
            side_by_side=self.side_by_side,
            assignments=self.assignments,
            skips=skips,
            page_timers=timers,
            flow_endings=self.flow_endings,
            inactive_field_draws=self.inactive_field_draws,
            inactive_display_sources=self.inactive_display_sources,
            excluded_question_placements=[
                dict(block_id=bid, qid=qid, always_hidden=qid in self.always_hidden)
                for bid, qid in sorted(self.excluded_placements)
            ],
            inactive_branch_sources=self.inactive_branch_sources,
            inactive_choices=self.inactive_choices,
            inactive_regions=self.inactive_regions,
            quotas=list(self.quotas.audit.values()) if self.quotas else [],
            inactive_quotas=self.inactive_quotas,
            quota_exit_conflicts=self.quota_exit_conflicts,
            default_completion_text=self.default_completion_text,
            browser_metadata=metadata,
            device_types_field=self.device_types_field,
            country_code_field=self.country_code_field,
            location_maps=self.location_maps,
            country_name_checks=self.country_name_checks,
            country_branch_fields=self.country_branch_fields,
            entry_selection_fields=self.entry_selection_fields,
            response_quality_fields=list(self.quality_bindings),
            elapsed_seconds_field=self.elapsed_seconds_field,
            completion_code_providers=self.completion_code_providers,
            start_date=self.start_date,
            optional_budgets=self.optional_budgets,
            group_ranks=self.group_ranks,
            group_rank_settings=self.group_rank_settings,
            drill_down_settings=self.drill_down_settings,
            hot_spot_settings=self.hot_spot_settings,
            map_prompts=self.map_prompts,
            message_prompts=self.message_prompts,
            graphic_captions=self.graphic_captions,
            preselected_choices=self.preselected_choices,
            slider_settings=self.slider_settings,
            drawing_settings=self.drawing_settings,
            video_settings=self.video_settings,
            numeric_row_settings=self.numeric_row_settings,
            matrix_settings=self.matrix_settings,
            response_reminders=self.response_reminders,
            file_uploads=self.file_uploads,
            message_css=self.message_css,
            scenario_list=self.scenario_list,
            scenario_list_method=self.scenario_list_method,
        )

    def archived_carry_forward(self, survey_class, source_id, deleted):
        """Restore an archived follow-up in isolation with its original source row."""
        # A source and its follow-up may both have been discarded. Restore
        # only a unique source. A standard block retains its order, while
        # the trash can have either order. Two unused blocks have no live
        # order, but a matrix rank locator explicitly identifies its input.
        active = self.question_placements[source_id]
        if active > 1 or source_id == deleted.question_id:
            return None
        candidates = [
            (b, e) for b in self.source.blocks
            if not active or self.block_placements[b.id]
            for e in b.elements if e.kind == "question" and e.question_id == source_id
        ]
        if len(candidates) != 1:
            return None
        block, source = candidates[0]
        if not active:
            if block.type not in ("trash", "standard"):
                return None
            if deleted not in block.elements:
                if (
                    block.type != "standard" or block.raw.get("Options")
                    or matrix_rank_source(self.raw[deleted.question_id]) != source_id
                    or not any(
                        b.type == "standard" and not b.raw.get("Options") and deleted in b.elements
                        for b in self.source.blocks if not self.block_placements[b.id]
                    )
                ):
                    return None
            elif block.type == "standard" and block.elements.index(source) >= block.elements.index(deleted):
                return None
        if source_id not in self.questions or set(source.raw) - {"Type", "QuestionID"}:
            return None
        if set(deleted.raw) - {"Type", "QuestionID"}:
            return None
        boundary = BlockElement("page_break", None, {"Type": "Page Break"})
        elements = [source, boundary, deleted]
        form_id = None
        extreme = extreme_source(self.raw[deleted.question_id])
        if extreme or entered_rank_source(self.raw[deleted.question_id], filtered=True):
            form_id = (selected_rank_source(self.raw[source_id]) if extreme
                       else grid_source(self.raw[source_id]))
            if (not form_id or form_id not in self.questions or form_id in self.duplicate_qids
                    or form_id in (source_id, deleted.question_id) or self.question_placements[form_id]
                    or active or block.type != "trash"):
                return None
            forms = [e for b in self.source.blocks for e in b.elements
                     if e.kind == "question" and e.question_id == form_id]
            if (len(forms) != 1 or forms[0] not in block.elements
                    or set(forms[0].raw) - {"Type", "QuestionID"}):
                return None
            elements = [forms[0], boundary, *elements]
        display = self.raw[source_id].get("DisplayLogic")
        if active and isinstance(display, dict) and not self.raw[deleted.question_id].get("DisplayLogic"):
            # A conditional source needs its controller in the restoration.
            # Keep the source logic intact and compile it again in isolation.
            group = display.get("0")
            test = group.get("0") if isinstance(group, dict) else None
            if isinstance(test, dict) and test.get("LogicType") == "Question":
                controller = test.get("QuestionID")
                if (
                    {key for key in display if key.isdigit()} != {"0"}
                    or {key for key in group if key.isdigit()} != {"0"}
                    or not isinstance(controller, str) or controller == source_id
                    or self.question_placements[controller] != 1
                    or controller not in self.questions
                    or self.raw[controller].get("QuestionType") != "MC"
                    or self.questions[controller].type != "single_choice"
                    or self.raw[controller].get("DisplayLogic")
                    or self.raw[controller].get("InPageDisplayLogic")
                    or self.raw[controller].get("DynamicChoices")
                    or test.get("Operator") != "Selected"
                    or not isinstance(block.raw.get("Options") or {}, dict)
                    or (block.raw.get("Options") or {}).get("Looping")
                ):
                    return None
                controls = [
                    e for b in self.source.blocks if self.block_placements[b.id]
                    for e in b.elements if e.kind == "question" and e.question_id == controller
                ]
                if len(controls) != 1 or set(controls[0].raw) - {"Type", "QuestionID"}:
                    return None
                elements = [controls[0], boundary, *elements]
        pair = replace(block, type="standard" if not active else block.type, elements=elements, raw={
            **block.raw, **({"Type": "Standard"} if not active else {}),
            "BlockElements": [e.raw for e in elements]
        })
        qids = tuple(e.question_id for e in elements if e.kind == "question")
        standalone = replace(
            self.source, name=block.name, blocks=[pair],
            questions=[self.questions[q] for q in qids],
            flow=FlowNode(id=None, type="root", children=[
                FlowNode(id=None, type="block", block_id=block.id)
            ]),
        )
        compiler = _Compiler(standalone, {q: self.raw[q] for q in qids}, graphics=self.graphics)
        result = compiler.build(survey_class)
        if (
            result.humanize_schema is None
            or (extreme and not (result.questions and result.questions[-1].get("rank_extreme")))
            or (matrix_complement_source(self.raw[deleted.question_id]) and not (
                result.questions and result.questions[-1].get("unselected_matrix_rows")
            ))
            or (form_choice_source(self.raw[deleted.question_id]) and not any(
                r["qid"] == deleted.question_id and r.get("form_choices") for r in result.questions
            ))
            or (matrix_slider_locator(self.raw[deleted.question_id]) and not (
                result.questions and result.questions[-1].get("carried_matrix_rows")
                and all(n in result.slider_settings for n in result.questions[-1]["edsl_names"])
            ))
            or (grid_source(self.raw[deleted.question_id]) and not any(
                r["qid"] == deleted.question_id and any(
                    r.get(kind) for kind in ("entered_form_rows", "carried_matrix_rows", "selected_checkbox_rows")
                )
                for r in result.questions
            ))
            or {r["qid"] for r in result.questions} != set(qids)
            or any(
                not r["edsl_names"] or (
                    len(r["edsl_names"]) != 1 and not (
                        (form_id and r["qid"] == form_id
                         and result.questions[-1].get("form_choices", {}).get("source_id") == form_id)
                        or (r["qid"] == source_id and any(
                            result.questions[-1].get(kind, {}).get("source_id") == source_id
                            for kind in ("entered_form_rows", "form_choices")
                        ))
                        or (extreme and r["qid"] == source_id and r.get("selected_rank_entries"))
                        or (r["qid"] == deleted.question_id and r.get("selected_rank_entries"))
                        or (r["qid"] == deleted.question_id and r.get("carried_matrix_rows")
                            and matrix_slider_locator(self.raw[deleted.question_id]))
                    )
                )
                for r in result.questions
            )
            or any(d.feature in {
                "Looping", "LoopingOptions", "PipedText", "Media", "DynamicChoices",
                "RandomizeQuestions", "DisplayLogic", "InPageDisplayLogic",
            } for d in result.diagnostics)
        ):
            return None
        return result

    def archived_bank(self, survey_class, excluded_placements=(), *, live=None):
        archived_grids = {}
        if live:
            self.recap_sources = live.recap_sources.copy()
        active_questions = set()
        locations = defaultdict(list)
        unused = {}
        discarded = {}
        for block in self.source.blocks:
            for element in block.elements:
                if element.kind != "question":
                    continue
                if (block.id, element.question_id) in excluded_placements:
                    locations[element.question_id].append(
                        {"block_id": block.id, "scope": "undisplayed"}
                    )
                elif block.id in self.block_placements:
                    active_questions.add(element.question_id)
                else:
                    if block.type == "trash":
                        discarded[element.question_id] = element
                    elif block.type == "standard":
                        unused[element.question_id] = element
                    locations[element.question_id].append(
                        {
                            "block_id": block.id,
                            "scope": (
                                "trash" if block.type == "trash" else "unused block"
                            ),
                        }
                    )

        # Only an unused, uniquely placed display may become an inert
        # catalogue entry. Never turn live interactive content into text.
        if not self.scripted:
            for qid in unused.keys() - active_questions - self.duplicate_qids:
                if len(locations[qid]) == 1 and (asset := archived_flash_object(self.raw.get(qid, {}))):
                    self.archived_flash_objects[qid] = asset

        timed_blocks = {}
        metadata_blocks = {}
        timer_notes = {}
        for block in self.blocks.values():
            if block.id in self.block_placements:
                continue
            qids = [e.question_id for e in block.elements if e.kind == "question"]
            timers = [
                qid
                for qid in qids
                if self.raw.get(qid, {}).get("QuestionType") == "Timing"
            ]
            metadata = [
                q for q in qids if self.raw.get(q, {}).get("QuestionType") == "Meta"
            ]
            controls = set(timers + metadata)
            if not controls or any(
                qid in active_questions or len(locations[qid]) != 1 for qid in controls
            ):
                continue
            if any(qid not in self.questions for qid in qids) or any(
                e.kind not in ("question", "page_break") for e in block.elements
            ):
                continue
            # An unused block has no flow placement. Compile its actual block
            # elements under an independent root, leaving the live flow intact.
            standalone = replace(
                self.source,
                name=block.name,
                blocks=[block],
                questions=[self.questions[qid] for qid in dict.fromkeys(qids)],
                flow=FlowNode(
                    id=None,
                    type="root",
                    children=[FlowNode(id=None, type="block", block_id=block.id)],
                ),
            )
            try:
                local = _Compiler(standalone, {q: self.raw[q] for q in qids}, graphics=self.graphics)
                local.archived_flash_objects = {
                    q: self.archived_flash_objects[q] for q in qids if q in self.archived_flash_objects
                }
                # A standalone block has no exported root. Its own static
                # menus are complete, but earlier inputs may still need to
                # be reconstructed from another block by timer_context.
                local.closed_choice_inventory = (
                    not local.scripted and not block.raw.get("ReferencedBlockID")
                    and len(set(qids)) == len(qids)
                    and not self.duplicate_qids.intersection(qids)
                )
                history = None
                if timers and not metadata:
                    history = archived_choice_history(self, local, locations, active_questions)
                result = local.build(survey_class)
                piped = external_choice_pipes(standalone) if timers and not metadata else set()
                if history:
                    if (result.scenario_list_method != "single_scenario"
                            or not any(p["kind"] == "question_order" for p in result.assignments)
                            or any(d.feature in {"DisplayLogic", "InPageDisplayLogic", "RandomizeQuestions",
                                                 "PipedText", "SkipLogic", "DynamicChoices"}
                                   for d in result.diagnostics)):
                        raise ValueError("Unresolved shuffled page or prior choice checks")
                    for row in result.page_timers:
                        row["choice_history"] = history
                elif timers and not metadata and (piped or any(
                    row.get("reason") == "Untranslated question display predicate"
                    for row in result.page_timers
                )):
                    context = timer_context(self, standalone, locations, active_questions, piped=piped)
                    if context:
                        prior, receipt = context
                        candidate = _Compiler(
                            prior, {q.id: self.raw[q.id] for q in prior.questions}, graphics=self.graphics
                        ).build(survey_class)
                        if (
                            candidate.humanize_schema is not None
                            and all("timer" in row for row in candidate.page_timers)
                            and not any(d.feature in {
                                "Randomizer", "DisplayLogic", "InPageDisplayLogic", "PipedText",
                                "DynamicChoices", "SkipLogic", "RandomizeQuestions",
                            } or (d.feature == "Randomization" and d.source_id in receipt["question_ids"])
                                for d in candidate.diagnostics)
                            and ("draw_flow_id" not in receipt or any(
                                a.get("kind") == "scenario_list" and a.get("flow_id") == receipt["draw_flow_id"]
                                for a in candidate.assignments
                            ))
                        ):
                            result = candidate
                            for row in result.page_timers:
                                row["prior_answers"] = receipt
                    if piped and any("prior_answers" not in row for row in result.page_timers):
                        raise ValueError("Could not restore each prior choice used by the timed page")
            except (ValueError, TypeError, QuestionErrors, SurveyError) as exc:
                for qid in controls:
                    timer_notes[qid] = (
                        f"Archived block {block.id} requires review: {exc}"
                    )
                continue
            if (
                result.humanize_schema is None
                or any(
                    not row["edsl_names"] and row["qid"] not in controls
                    for row in result.questions
                )
                or {r["qid"] for r in result.browser_metadata if "capture" in r}
                != set(metadata)
                or {r["qid"] for r in result.page_timers} != set(timers)
            ):
                for row in result.page_timers:
                    timer_notes[row["qid"]] = row.get(
                        "reason", "Archived block has unresolved items"
                    )
                continue
            if timers:
                timed_blocks[block.id] = result
            if metadata:
                metadata_blocks[block.id] = result
            for qid in controls:
                timer_notes[qid] = (
                    f"Bound to its source page in archived block {block.id}"
                )

        templates = {}
        unplaced_templates = {}
        carry_forward_blocks = {}
        metadata_templates = {}
        scale_templates = {}
        matrix_slider_templates = {}
        matrix_followup_templates = {}
        rank_threshold_templates = {}
        choice_copy_templates = {}
        matrix_carry_templates = {}
        total_templates = deleted_total_confirmations(self, discarded, locations, active_questions)
        paired = {t["confirmation"]["QuestionID"] for t in total_templates.values()}
        interaction_templates = {}
        input_templates = {}
        drill_down_templates = {}
        for qid, question in self.questions.items():
            if qid in active_questions:
                continue
            raw = self.raw[qid]
            kind = raw.get("QuestionType")
            grid = None
            rating_source = None
            companions = {}
            translations = None
            source = (selected_choice_source(raw) or selected_rank_source(raw) or extreme_source(raw) or matrix_rank_source(raw)
                      or matrix_complement_source(raw) or grid_source(raw) or form_choice_source(raw) or entered_rank_source(raw, filtered=True))
            if (qid in discarded and qid not in self.duplicate_qids
                    and (locator := matrix_slider_locator(raw)) and locator[1] not in self.duplicate_qids):
                source = locator[1]
            count_rule = exact_region_count(raw)
            if count_rule and count_rule["source_id"] != qid and qid in discarded:
                source = count_rule["source_id"]
            inactive = discarded.get(qid) or unused.get(qid)
            draft = (
                editor_passage(raw) if qid in discarded and len(locations[qid]) == 1
                and qid not in self.duplicate_qids and not discarded[qid].raw.keys() - {"Type", "QuestionID"}
                else None
            )
            if (
                source and inactive and len(locations[qid]) == 1
                and (qid in discarded or not self.question_placements[source])
            ):
                try:
                    restored = self.archived_carry_forward(survey_class, source, inactive)
                except (ValueError, TypeError, QuestionErrors, SurveyError):
                    restored = None
                if restored is not None:
                    carry_forward_blocks[qid] = restored
            if draft:
                try:
                    items = [bound_passage(self, draft, make_name(question.export_tag, qid, self.names))]
                except (ValueError, QuestionErrors) as exc:
                    self.report(qid, "EditorPassage", f"Deleted draft needs review: {exc}")
                    items = []
                else:
                    self.report(qid, "EditorPassage", "The deleted prompt is blank. Review the alternate editor text before reuse.")
            elif (kind == "Matrix" and qid in discarded and len(locations[qid]) == 1
                  and qid not in self.duplicate_qids and live
                  and (template := deleted_matrix_carry(live, raw, discarded[qid]))):
                matrix_carry_templates[qid] = template
                self.report(qid, "Matrix", "Deleted follow-up needs an explicit source or axis. "
                            "Use restore_matrix_carry in a separate survey.")
                items = []
            elif qid in total_templates or qid in paired:
                self.report(qid, "Validation", "Deleted allocation needs a corrected numeric reference and "
                            "two reviewed prompts. Use restore_total_confirmation.")
                items = []
            elif qid in carry_forward_blocks:
                self.report(qid, kind, f"Archived follow-up retained with source {source} in a separate survey")
                items = []
            elif (kind == "RO" and qid in discarded and live
                  and (template := deleted_rank_threshold(live, raw, discarded[qid], discarded, locations))):
                rank_threshold_templates[qid] = template
                self.report(qid, "DynamicChoices", "Deleted follow-up has a blank rank cutoff. "
                            "Supply the original value with restore_rank_threshold.")
                items = []
            elif (
                kind == "MC" and source and qid not in self.duplicate_qids
                and qid in discarded and len(locations[qid]) == 1 and live
                and (template := deleted_matrix_followup(live, raw, discarded[qid]))
            ):
                matrix_followup_templates[qid] = template
                self.report(qid, "DynamicChoices", "Deleted checkbox layout contains retired matrix rows. "
                            "Supply an explicit row map with restore_matrix_followup.")
                items = []
            elif (
                kind == "Slider" and qid not in self.duplicate_qids
                and qid in discarded and len(locations[qid]) == 1
                and live and (template := deleted_matrix_sliders(live, raw, discarded[qid]))
            ):
                matrix_slider_templates[qid] = template
                self.report(qid, "DynamicChoices", "Deleted slider references a missing matrix answer ID. "
                            "Choose a replacement explicitly with restore_matrix_sliders.")
                items = []
            elif (
                kind == "DD" and qid not in self.duplicate_qids
                and qid in discarded and len(locations[qid]) == 1
                and (template := deleted_drill_down_template(raw, discarded[qid]))
            ):
                drill_down_templates[qid] = template
                self.report(qid, kind, "Deleted drill-down has no tree. Supply answer IDs and paths with restore_drill_down.")
                items = []
            elif (
                kind in ("HotSpot", "PGR") and qid not in self.duplicate_qids
                and qid in discarded and len(locations[qid]) == 1
                and (template := deleted_interaction_template(raw, discarded[qid]))
            ):
                interaction_templates[qid] = template
                helper = "restore_hot_spot" if kind == "HotSpot" else "restore_group_rank"
                self.report(qid, kind, f"Deleted question has no targets. Supply the original inputs to {helper}.")
                items = []
            elif (
                kind == "MC" and qid in discarded and live and raw.get("DynamicChoices")
                and (template := deleted_choice_copy(live, raw, discarded, locations))
            ):
                choice_copy_templates[qid] = template
                self.report(qid, "DynamicChoices", "Deleted copy references a display or timer. "
                            "Supply the original choice definitions with restore_choice_copy.")
                items = []
            elif (
                kind in ("MC", "TE") and qid not in self.duplicate_qids
                and qid in discarded and len(locations[qid]) == 1
                and (template := deleted_input_template(raw, discarded[qid]))
            ):
                input_templates[qid] = template
                self.report(qid, kind, "Deleted input has no choices or fields. Use restore_input_rows with IDs and labels.")
                items = []
            elif (
                kind in ("Slider", "Matrix") and qid not in self.duplicate_qids
                and qid in discarded and len(locations[qid]) == 1
                and (template := deleted_scale_template(
                    # Keep the exported flags in a shuffle template even if
                    # the compiler normalized an inactive switch.
                    dict(raw, Randomization=question.randomization) if shuffled_scale_inputs(raw) else raw,
                    discarded[qid],
                ))
            ):
                scale_templates[qid] = template
                if inputs := shuffled_scale_inputs(template):
                    note = "Deleted grid retains a row shuffle. Supply row IDs and labels with restore_scale_rows."
                    if inputs["column_order_required"]:
                        note += " The column layout is missing. Confirm column_order before reuse."
                    self.report(qid, kind, note)
                elif template.get("Selector") == "Profile":
                    self.report(qid, kind, "Deleted profile column IDs conflict. Bind cell keys with restore_profile_columns.")
                else:
                    axis = "columns" if template.get("Choices") else "rows"
                    self.report(qid, kind, f"Deleted scale has no {axis}. Supply IDs and labels with restore_scale_{axis}.")
                items = []
            elif kind == "Meta":
                note = timer_notes.get(
                    qid, "Archived metadata requires a page placement"
                )
                if qid in discarded and len(locations[qid]) == 1:
                    try:
                        metadata_templates[qid] = deleted_metadata_template(
                            raw, discarded[qid]
                        )
                        note = "Deleted browser metadata retained for restoration to a chosen page"
                    except (TypeError, ValueError) as exc:
                        note = str(exc)
                self.report(qid, kind, note)
                items = []
            elif kind == "Timing":
                unplaced = self.closed_inventory and not locations.get(qid)
                if unplaced or (qid in discarded and len(locations[qid]) == 1):
                    element = BlockElement(
                        "question", qid, {"Type": "Question", "QuestionID": qid}
                    ) if unplaced else discarded[qid]
                    try:
                        template = deleted_timer_template(
                            raw, element, questions=self.questions, raw_questions=self.raw
                        )
                    except (ValueError, TypeError) as exc:
                        timer_notes[qid] = str(exc)
                    else:
                        if unplaced:
                            unplaced_templates[qid] = template
                            timer_notes[qid] = "Unplaced timer retained without a source page"
                        else:
                            templates[qid] = template
                            timer_notes[qid] = "Deleted timer retained for restoration to a chosen page"
                        if "clock_input" in template:
                            timer_notes[qid] += ". Supply clock_direction when restoring"
                        if "visibility_default" in template:
                            timer_notes[qid] += ". ShowTimer omitted, assumed hidden"
                self.report(
                    qid,
                    kind,
                    timer_notes.get(
                        qid, "Archived human control requires a page placement"
                    ),
                )
                items = []
            else:
                if live and qid not in self.duplicate_qids and len(locations.get(qid, ())) == 1:
                    grid = cell_followup(live, question, raw, None, archived=archived_grids)
                question, pins = choice_slot_order(question, raw)
                entries = budget_entry_choices(question, raw) if kind == "CS" else {}
                if kind == "SBS":
                    raw, entries = table_write_ins(question, raw)
                    translations = archived_row_translations(raw, self.source.language)
                    if translations:
                        raw = dict(raw, Language=None)
                        self.report(qid, "Language", "Alternate row captions retained in archived_row_translations. "
                                    "Review the primary language before reuse.", category="question_content")
                if kind == "Matrix" and raw.get("Selector") == "CS":
                    entries = entry_choices(question, raw)
                if kind == "SS" and qid in discarded and qid not in self.duplicate_qids and len(locations[qid]) == 1:
                    rating_source = deleted_graphic_source(
                        question, raw, self.questions, self.raw, discarded, self.duplicate_qids
                    )
                items = self.question(
                    question, dict(raw, DynamicChoices=None) if rating_source else raw,
                    row_conditions=grid.conditions if grid else None,
                    archived=True, pinned_choices=pins, budget_inputs=bool(entries),
                    deleted_rating=rating_source,
                )
                if entries and items:
                    companions = bind_entries(self, question, raw, entries, items, {}, drawn=False)
            if (items and len(items) == 1 and items[0].question_type in ("matrix", "checkbox_matrix")
                    and len(locations.get(qid, ())) == 1 and qid not in self.duplicate_qids):
                archived_grids[qid] = question, items
            self.items.extend(items)
            self.items.extend(companions.values())
            self.crosswalk.append(
                {
                    "qid": qid,
                    "export_tag": question.export_tag,
                    "source_type": kind,
                    **({"archived_row_translations": translations} if translations and items else {}),
                    "locations": locations.get(
                        qid, [{"scope": "unplaced", "block_id": None}]
                    ),
                    "edsl_names": [item.question_name for item in [*items, *companions.values()]],
                    **({"row_text_questions": {cid: entry.question_name for cid, entry in companions.items()}}
                       if companions else {}),
                    **({"cell_followup": grid.binding()} if grid and items else {}),
                    **self.item_mapping(question, items, archived=True),
                }
            )
            if items and rating_source:
                self.crosswalk[-1]["deleted_rating"] = rating_source
                self.report(qid, "GraphicRating",
                            "Deleted control uses the exported ticks. Review deleted_rating before reuse.")
            if items and draft:
                self.crosswalk[-1]["editor_passage"] = {
                    "source": "QuestionText_Unsafe", "original_prompt": raw["QuestionText"]
                }
            if items and kind == "DB" and raw.get("Selector") == "GRB":
                # Keep editor-only file references and display flags separate
                # from the reusable message. They have no live page here.
                self.crosswalk[-1]["graphic_source"] = {
                    key: raw[key] for key in (
                        "SubSelector", "Configuration", "Graphics", "GraphicVersion",
                        "GraphicsDescription", "Files", "FilesDescription", "QuestionText",
                        "Language", "QuestionText_Safe", "QuestionText_Unsafe",
                    ) if key in raw
                }
                if broken := archived_graphic_link(raw):
                    self.crosswalk[-1]["inactive_caption_link"] = broken
                    self.report(qid, "InactiveCaptionLink",
                                "A malformed archived URL is stored in inactive_caption_link. "
                                "The caption displays the label without a link.")
                if not raw.get("Graphics") and items[0].question_name in self.message_prompts and (
                    raw.get("SubSelector") == "WOTXB"
                    or any(raw.get(k) and raw[k] != raw.get("QuestionText")
                           for k in ("QuestionText_Safe", "QuestionText_Unsafe"))
                ):
                    self.report(
                        qid, "GraphicSource",
                        "Archived editor content only. Review graphic_source and visibility before reuse.",
                    )
        bank = survey_class(self.items, questions_to_randomize=self.shuffled_questions, options_to_pin=self.pinned_options)
        if self.reversed_scales:
            bank.randomize_scale_direction(*self.reversed_scales, consistent=bool(self.shared_reversals))
        slider_pages = {p["source_id"] for p in self.question_plans if p["kind"] == "slider_row_order"}
        slider_pages.update(self.carried_sliders)
        slider_pages.update(row["qid"] for row in self.crosswalk if row.get("independent_scales") or row.get("form_images"))
        if slider_pages or self.numeric_row_settings or self.matrix_inputs or any(
            len(r.get("budget_cells", {})) > 1 for r in self.crosswalk
        ):
            # An archive normally serves one item at a time. Keep the
            # individual fields of a single numeric prompt on one page.
            # The archive is already in crosswalk order. Construct the
            # disjoint page ranges once, avoiding repeated index lookups
            # and overlap checks on hundreds of single-question pages.
            groups = {}
            offset = 0
            for i, row in enumerate(self.crosswalk):
                names = row["edsl_names"]
                if not names:
                    continue
                grouped = (
                    row["qid"] in slider_pages or row.get("budget_cells") or row.get("row_text_questions")
                    or names[0] in self.numeric_row_settings
                )
                pages = [names] if grouped else [[n] for n in names]
                for j, page in enumerate(pages):
                    group = make_name(f"archive_{i}_{j}", row["qid"], self.names)
                    groups[group] = (offset, offset + len(page) - 1)
                    offset += len(page)
            bank.question_groups = groups
            bank = self.install_randomization(bank)
        self.attach_graphics()
        return QSFArchivedQuestions(
            bank,
            self.crosswalk,
            self.diagnostics,
            self.rankings,
            self.checkboxes,
            timed_blocks,
            carry_forward_blocks=carry_forward_blocks,
            scenario_list=self.scenario_list,
            scenario_list_method=self.scenario_list_method,
            side_by_side=self.side_by_side,
            timer_templates=templates,
            unplaced_timer_templates=unplaced_templates,
            metadata_templates=metadata_templates,
            scale_templates=scale_templates,
            matrix_slider_templates=matrix_slider_templates,
            matrix_followup_templates=matrix_followup_templates,
            rank_threshold_templates=rank_threshold_templates,
            choice_copy_templates=choice_copy_templates,
            matrix_carry_templates=matrix_carry_templates,
            total_confirmation_templates=total_templates,
            interaction_templates=interaction_templates,
            input_templates=input_templates,
            drill_down_templates=drill_down_templates,
            metadata_blocks=metadata_blocks,
            optional_budgets=self.optional_budgets,
            group_ranks=self.group_ranks,
            group_rank_settings=self.group_rank_settings,
            drill_down_settings=self.drill_down_settings,
            hot_spot_settings=self.hot_spot_settings,
            map_prompts=self.map_prompts,
            message_prompts=self.message_prompts,
            graphic_captions=self.graphic_captions,
            preselected_choices=self.preselected_choices,
            slider_settings=self.slider_settings,
            drawing_settings=self.drawing_settings,
            video_settings=self.video_settings,
            numeric_row_settings=self.numeric_row_settings,
            matrix_settings=self.matrix_settings,
            response_reminders=self.response_reminders,
            file_uploads=self.file_uploads,
            message_css=self.message_css,
        )

    @staticmethod
    def order_findings(diagnostics):
        """Keep content diagnostics without treating them as membership changes."""
        content_findings = {
            "GradingData", "Language", "Media", "RequestResponse",
            "StimulusContext", "Validation",
        }
        return (
            d for d in diagnostics
            if d.feature not in content_findings and d.category != "question_content"
        )

    def order_unresolved_since(self, start):
        return any(_Compiler.order_findings(self.diagnostics[start:]))

    def block_question_reviews(self, start, locations):
        """Retain an outer draw when only settings within mapped questions failed.

        None means the order itself is uncertain. Never use these exceptions
        for a within-block draw, which can split a source question across pages.
        """
        findings = list(self.order_findings(self.diagnostics[start:]))
        if not findings:
            return []
        mapped = {
            qid for _, _, _, rows, _, _ in locations
            for qid, (_, items) in rows.items() if items
        }
        challenges = {
            qid for _, _, _, rows, _, _ in locations
            for qid, (_, items) in rows.items()
            if len(items) == 1 and items[0].question_type == "survey_message"
            and self.raw[qid].get("QuestionType") == "Captcha"
        }
        reviews = {}
        for finding in findings:
            qid, feature = finding.source_id, finding.feature
            if (feature == "EndSurvey" and finding.category == "deployment_redirect"
                    and any(exit["flow_id"] == qid for exit in self.flow_endings)):
                # The stop and its recording policy move with the block. The
                # unresolved destination stays in the deployment report.
                continue
            if (feature == "Quota" and finding.category == "pending_discard_quota"
                    and any(e["flow_id"] == qid and e.get("discard_response") for e in self.flow_endings)):
                # An earlier quota may prevent entry. Once reached, the stop
                # and its no-record policy are independent of that counter.
                continue
            if qid not in mapped:
                return None
            if feature == "Captcha" and qid in challenges and finding.category == "human_verification":
                # The mapped Turnstile message travels with its page. Keep
                # the human verification notice in the import report.
                continue
            if feature in ("Randomization", "AnswerRandomization"):
                # Only a local choice/row ordering. Unexpected policies on
                # other types can signal missing definitions.
                policy = self.raw[qid].get(feature)
                if (
                    self.raw[qid].get("QuestionType") not in ("MC", "Matrix", "Slider", "CS")
                    or not isinstance(policy, dict)
                    or policy.get("Type") not in ("All", "None", "Advanced", "ScaleReversal")
                    or policy.keys() - {
                        "Type", "Advanced", "TotalRandSubset", "EvenPresentation", "ConsistentScaleReversal",
                    }
                    # Keep a missing row layout under review. A lone
                    # reversal flag cannot link this grid to another
                    # placement or change the surrounding block order.
                    or (policy.get("ConsistentScaleReversal") not in (None, False, "false")
                        and not self.isolated_row_reversal(qid, feature, policy))
                ):
                    return None
            elif feature not in ("PipedText", "DefaultChoices"):
                return None
            reviews[qid, feature] = {"qid": qid, "feature": feature}
        return list(reviews.values())

    def isolated_row_reversal(self, qid, feature, policy):
        if not (
            feature == "Randomization" and self.raw[qid].get("QuestionType") == "Matrix"
            and policy.get("Type") == "Advanced" and policy.get("Advanced") is None
            and policy.get("ConsistentScaleReversal") in (True, "true")
            and policy.get("TotalRandSubset") in (None, "")
            and self.question_placements[qid] == 1 and qid not in self.duplicate_qids
        ):
            return False
        return not any(
            isinstance(raw.get(key), dict)
            and raw[key].get("ConsistentScaleReversal") not in (None, False, "false")
            for other, raw in self.raw.items()
            for key in ("Randomization", "AnswerRandomization")
            if (other, key) != (qid, feature)
        )

    def unresolved_order(self, locations):
        for _, _, _, rows, eligibility, _ in locations:
            for qid in rows:
                if self.raw.get(qid, {}).get("QuestionType") != "Timing":
                    continue
                eligibility.setdefault(
                    qid, "Timed page belongs to an unresolved block order"
                )

    def install_page_shuffles(self, survey):
        """Batch complete shuffles that preserve existing authored pages."""
        from ...surveys.exceptions import SurveyError

        if len(self.question_plans) < 2 or survey.question_order["blocks"]:
            return False
        names = survey.question_names
        pages = {
            tuple(names[a : b + 1]) for a, b in survey.question_groups.values()
        }
        orders = []
        for plan in self.question_plans:
            if (
                plan["kind"] != "question_order"
                or plan["sample_size"] != len(plan["questions"])
            ):
                return False
            slots = plan.get("slot_pages")
            if slots:
                if any(tuple(page) not in pages for page in slots):
                    return False
            elif not plan.get("page_questions") or tuple(plan["page_questions"]) not in pages:
                return False
            orders.append((plan["name"], plan["questions"], bool(slots)))
            if other := plan.get("other_pool"):
                orders.append((other["name"], other["questions"], True))
        try:
            survey._add_question_orders(orders)
        except (SurveyError, ValueError):
            # Retry individually to keep independent valid draws and diagnostics.
            return False
        self.assignments.extend(self.question_plans)
        return True

    def install_randomization(self, survey):
        from ...surveys.exceptions import SurveyError

        # A loop can create hundreds of independent block draws. A fresh
        # policy has no existing shuffled blocks to reuse. Validate the whole
        # policy once, retaining per-draw diagnostics on the fallback path.
        if (
            len(self.order_plans) > 1 and not self.question_plans
            and all(plan["kind"] == "block_order" for plan in self.order_plans)
            and not survey.question_order["blocks"]
        ):
            try:
                survey._add_block_orders(
                    (plan["name"], plan["blocks"], plan.get("sample_size"))
                    for plan in self.order_plans
                )
            except (SurveyError, ValueError):
                pass
            else:
                self.assignments.extend(self.order_plans)
                return survey

        sampling = [
            p for p in self.question_plans if p["sample_size"] < len(p["questions"])
        ]
        # Preserve an existing standalone sampler. Additional independent pools
        # use the native block sampler with one question per alternative.
        standalone = [p for p in sampling if not p.get("page_questions")]
        supported_pool = standalone[0] if len(standalone) == 1 else None
        # Avoid copying the entire survey and recomputing prompt dependencies
        # for every page. Enclosing block draws still see the inner orders.
        question_plans = [] if self.install_page_shuffles(survey) else self.question_plans
        for plan in [*question_plans, *self.order_plans]:
            # A failed mapping must leave both the saved policy and pages intact.
            candidate = copy.deepcopy(survey)
            question_names = candidate.question_names
            try:
                if plan["kind"] in ("slider_row_order", "numeric_row_order", "display_row_order"):
                    rows = set(plan["rows"])
                    if not any(
                        rows <= set(question_names[a : b + 1])
                        for a, b in candidate.question_groups.values()
                    ):
                        raise ValueError("Shuffled rows require a shared source page")
                    candidate.randomize_question_order(
                        plan["name"], plan["questions"], fixed_page_slots=True,
                        follow_order_of=plan.get("follow_order_of"),
                    )
                elif plan["kind"] == "question_order":
                    names = plan["questions"]
                    if plan.get("page_questions"):
                        page_names = plan["page_questions"]
                        if not any(
                            question_names[a : b + 1] == page_names
                            for a, b in candidate.question_groups.values()
                        ):
                            raise ValueError(
                                "The shuffled prompts require their original page group"
                            )
                    elif plan.get("slot_pages"):
                        groups = {
                            tuple(question_names[a : b + 1])
                            for a, b in candidate.question_groups.values()
                        }
                        if any(
                            tuple(page) not in groups for page in plan["slot_pages"]
                        ):
                            raise ValueError(
                                "The shuffle requires its authored page boundaries"
                            )
                    else:
                        positions = candidate.question_name_to_index
                        indices = {positions[name] for name in names}
                        candidate.question_groups = {
                            name: window
                            for name, window in candidate.question_groups.items()
                            if window[0] == window[1]
                            or not indices.intersection(range(window[0], window[1] + 1))
                        }
                        covered = set(candidate.question_groups.values())
                        used_names = self.names | set(candidate.question_groups)
                        for name in names:
                            page = (positions[name], positions[name])
                            if page not in covered:
                                group = make_name(f"{name}_page", name, used_names)
                                candidate.question_groups[group] = page
                    sample = plan["sample_size"] < len(names)
                    if sample and len(sampling) > 1 and plan is not supported_pool:
                        blocks = {
                            make_name(f"{plan['name']}_{i}", name, self.names): [name]
                            for i, name in enumerate(names)
                        }
                        candidate.randomize_block_order(
                            plan["name"], blocks, sample_size=plan["sample_size"]
                        )
                        plan = dict(plan, sample_blocks=blocks)
                    else:
                        candidate.randomize_question_order(
                            plan["name"],
                            names,
                            fixed_page_slots=bool(plan.get("slot_pages")),
                        )
                        # Both shuffles share the candidate so a rejected
                        # second pool cannot leave a partially active page.
                        if other := plan.get("other_pool"):
                            candidate.randomize_question_order(
                                other["name"], other["questions"], fixed_page_slots=True
                            )
                        if sample:
                            candidate.sample_questions(names, plan["sample_size"])
                else:
                    blocks = {}
                    order = candidate.question_order
                    owned = {
                        b
                        for o in order.get("block_order", [])
                        for b in o["blocks"]
                    }
                    for name, members in plan["blocks"].items():
                        existing = next(
                            (
                                b["name"]
                                for b in order["blocks"]
                                if b["questions"] == members
                                and b["method"] == "permute"
                                # An independent row draw reorders the contents
                                # of the fixed unit that travels with its page.
                                and not (
                                    plan["kind"] == "grouped_question_order"
                                    and b.get("fixed_page_slots")
                                )
                                and b["name"] not in owned
                            ),
                            name,
                        )
                        blocks[existing] = members
                    candidate.randomize_block_order(
                        plan["name"], blocks, sample_size=plan.get("sample_size")
                    )
                    plan = dict(plan, blocks=blocks)
            except (SurveyError, ValueError) as exc:
                if plan["kind"] == "block_order":
                    self.unresolved_order(self.order_occurrences[plan["name"]])
                self.report(
                    plan["source_id"],
                    {
                        "block_order": "Randomizer",
                        "question_order": "RandomizeQuestions",
                        "grouped_question_order": "RandomizeQuestions",
                        "slider_row_order": "Randomization",
                        "numeric_row_order": "Randomization",
                        "display_row_order": "Randomization",
                    }[plan["kind"]],
                    str(exc),
                )
            else:
                survey = candidate
                self.assignments.append(plan)
        return survey

    def index_pick_one(self, node, name):
        """Index both earlier and later arms of an actual one-of-N allocation."""
        if not self.closed_inventory:
            return
        sources = {}
        for index, child in enumerate(node.children):
            pending = [child]
            while pending:
                step = pending.pop()
                pending.extend(step.children)
                if step.type not in ("block", "standard"):
                    continue
                block = self.blocks.get(step.block_id)
                if block is None:
                    return
                for element in block.elements:
                    qid = element.question_id
                    if element.kind == "question" and self.question_placements[qid] == 1:
                        sources[qid] = index
        self.pick_one_sources[name] = sources

    def excluded_display_source(self, test):
        """A positive test cannot match a question confined to a sibling arm."""
        if not self.closed_inventory or not (qid := inactive_question_test(test)):
            return None
        for draw, (allowed, _) in self.choice_path.items():
            source_arm = self.pick_one_sources.get(draw, {}).get(qid)
            if source_arm is not None and source_arm not in allowed:
                return qid, test["Operator"], draw, source_arm
        return None

    @contextmanager
    def selected_path(self, name, index, skip):
        """Arms of a native pick-one cannot both supply a submitted answer."""
        outer = self.choice_path
        self.choice_path = {**outer, name: (frozenset([index]), f"not ({skip})")}
        try:
            yield
        finally:
            self.choice_path = outer

    def branch_selection(self, logic, *, fixed_write_in_choices=False):
        """Recognize a branch gated solely by choices of one single-answer item."""
        def choice(test):
            qid = test.get("QuestionID")
            if not isinstance(qid, str):
                return None
            source = self.earlier_answers.get(qid)
            if (
                test.get("LogicType") != "Question" or test.get("Type") != "Expression"
                or test.get("Operator") != "Selected" or not source
                or not isinstance(test.get("ChoiceLocator"), str)
                or test.get("LeftOperand", test["ChoiceLocator"]) != test["ChoiceLocator"]
                or test.get("QuestionIsInLoop") not in (None, "no")
                or self.question_placements[qid] != 1 or len(source[1]) != 1
                or (source[1][0].question_type != "multiple_choice" and not (
                    fixed_write_in_choices and source[1][0].question_type == "multiple_choice_with_other"
                ))
                or test.get("QuestionIDFromLocator", qid) != qid
            ):
                return None
            try:
                _, label = predicate(
                    {"Condition": "Selected", "ChoiceLocator": test.get("ChoiceLocator")},
                    *source, raw=self.raw.get(qid),
                )
            except ValueError:
                return None
            item = source[1][0]
            if item.question_type == "multiple_choice_with_other" and (
                label == item.other_option_text or label in (getattr(item, "write_in_options", None) or {})
            ):
                return None
            return item.question_name, frozenset([label])

        def combine(op, terms):
            if any(term is None for term in terms):
                return None
            name, labels = terms[0]
            for other, values in terms[1:]:
                if name != other:
                    return None
                labels = labels | values if op == "or" else labels & values
            return name, labels

        return boolean_expression(logic, choice, combine)

    def field_partition(self, guard):
        """One literal arm of a closed field, with no additional enclosing guard."""
        branch = self.active_answer_branch
        if not branch or not guard or not self.has_repeats:
            return None

        arm = self.literal_partition(branch)
        if arm and guard == f"not ({arm[3]})":
            return arm

    def literal_partition(self, branch):
        def arm(test):
            key, value = test.get("LeftOperand"), test.get("RightOperand")
            if (test.get("LogicType") != "EmbeddedField" or test.get("Operator") != "EqualTo"
                    or not isinstance(key, str) or key not in self.fields or not isinstance(value, str)):
                return None
            name, domain = self.fields[key]
            if not domain or self.guaranteed_field_domains.get(key) != domain or value not in domain:
                return None
            expr = field_predicate(test, self.fields, self.guaranteed_field_domains)
            if expr:
                return name, frozenset(domain), value, expr

        return boolean_expression(branch.branch_logic, arm, combine=lambda *_: None)

    def partition_selection(self, qid, test):
        """A negative selection needs a guaranteed visit as well as mutual exclusion."""
        visits = self.partition_visits.get(qid)
        if not visits or len(visits) != self.question_placements[qid] or len(visits) < 2:
            return None
        (name, domain, _, _), _ = visits[0]
        if len(visits) != len(domain) or {arm[2] for arm, _ in visits} != domain:
            return None
        parts = []
        for (reader, codes, _, expr), answer in visits:
            if reader != name or codes != domain:
                return None
            match = self.answer_test(test, answer, allow_missing=True)
            if not match:
                return None
            parts.append(f"(({expr}) and ({match}))")
        return "(" + " or ".join(parts) + ")"

    def exclusive_sliders(self, qid):
        """Prove at most one visit from the rows of a single joint assignment."""
        visits = self.slider_visits.get(qid)
        if (
            not visits or len(visits) < 2 or qid in self.duplicate_qids
            or len(visits) != self.question_placements[qid] or len(visits) != self.referenced[qid]
        ):
            return None
        readers = {arm[0] for arm, _ in visits}
        if len(readers) == 1:
            if len({arm[2] for arm, _ in visits}) == len(visits):
                return visits
            return None
        for bindings, rows in self.assigned_rows:
            columns = {reader: key for key, reader in bindings.items()}
            if readers <= columns.keys() and all(
                sum(row[columns[arm[0]]] == arm[2] for arm, _ in visits) <= 1 for row in rows
            ):
                return visits
        return None

    def routed_slider_pipes(self, text):
        pipes = {}
        for qid, row in re.findall(r"\$\{q://(QID\w+)/ChoiceNumericEntryValue/([0-9]+)\}", text):
            visits = self.exclusive_sliders(qid)
            if not visits:
                continue
            test = {"QuestionID": qid, "ChoiceLocator": f"q://{qid}/ChoiceNumericEntryValue/{row}"}
            choices = []
            for (reader, _, value, _), answer in visits:
                item = self.numeric_row_item(test, answer)
                if not item:
                    break
                choices.append((reader, value, item.question_name))
            else:
                decimals = int(self.raw[qid]["Configuration"].get("NumDecimals", 0))
                pipes[qid, "ChoiceNumericEntryValue", row] = RoutedSlider(tuple(choices), decimals)
        return pipes

    def entry_route(self, guard):
        """Build a prompt condition only if the known choices explain the entire skip rule."""
        expected = None
        terms = []
        for name, (allowed, condition) in self.choice_path.items():
            if not allowed:
                return
            if all(isinstance(v, str) and "{" not in v and "}" not in v for v in allowed):
                skip = f"not ({condition})"
                match = f"{name}.answer in {sorted(allowed)!r}"
            elif len(allowed) == 1 and (arm := self.uniform_arms.get((name, next(iter(allowed))))):
                skip, lower, upper = arm
                match = (
                    f"{name}.answer is number and {name}.answer is not boolean and "
                    f"{lower!r} <= {name}.answer and {name}.answer < {upper!r}"
                )
            else:
                return
            expected = exclude_when(expected, skip)
            terms.append(f"{name} is defined and {match}")
        if terms and guard == expected:
            return " and ".join(terms)

    def routed_text_pipes(self, text):
        pipes = {}
        for qid in set(re.findall(r"\$\{q://(QID\w+)/ChoiceTextEntryValue\}", text)):
            visits = self.entry_routes.get(qid)
            if (not visits or len(visits) < 2 or qid in self.duplicate_qids
                    or len(visits) != self.question_placements[qid] or len(visits) != self.referenced[qid]):
                continue
            if self.disjoint_paths([path for path, _, _ in visits]):
                pipes[qid, "ChoiceTextEntryValue", None] = RoutedText(
                    tuple((condition, name) for _, condition, name in visits)
                )
        return pipes

    @staticmethod
    def disjoint_paths(paths):
        return all(
            any(path[key][0].isdisjoint(other[key][0]) for key in path.keys() & other.keys())
            for i, path in enumerate(paths) for other in paths[:i]
        )

    def exclusive_selection(self, qid, test):
        """A positive selection can come from at most one reachable visit."""
        visits = self.choice_visits.get(qid)
        if not visits or len(visits) < 2 or len(visits) != self.referenced[qid]:
            return None
        parts = []
        if not self.disjoint_paths([path for path, _ in visits]):
            return None
        for path, answer in visits:
            expression = self.answer_test(test, answer, allow_missing=True)
            if not expression:
                return None
            # Recheck the route so a retained answer from before an edit
            # cannot decide the outcome on a different path.
            active = " and ".join(f"({rule})" for _, rule in path.values())
            parts.append(f"({active} and ({expression}))")
        return "(" + " or ".join(parts) + ")"

    def absent_choice(self, test):
        if not self.closed_choice_inventory:
            return None
        choice = absent_selection(test, self.raw)
        if choice and self.question_placements[choice[0]]:
            return choice
        return None

    def deleted_selection(self, test):
        """A missing question ID and a deleted locator cannot supply a selection."""
        missing = test.get("QuestionID")
        locator = test.get("ChoiceLocator")
        if (
            test.get("Operator") != "Selected"
            or not isinstance(missing, str) or not re.fullmatch(r"QID[0-9]+", missing)
            or test.get("QuestionIDFromLocator") != missing
            or missing in self.raw or missing in self.question_placements
            or not isinstance(locator, str)
            or not (match := re.fullmatch(r"q://(QID[0-9]+)/SelectableChoice/([0-9]+)", locator))
        ):
            return None
        source, choice = match.groups()
        raw = self.raw.get(source, {})
        if (
            source not in self.deleted_question_ids or source in self.duplicate_qids
            or self.question_placements[source] or raw.get("QuestionType") != "MC"
            or not isinstance(raw.get("Choices"), dict) or choice not in raw["Choices"]
            or any(raw.get(k) for k in ("DefaultChoices", "DynamicChoices", "DynamicChoicesData"))
            or not inactive_question_test(dict(test, QuestionID=source, QuestionIDFromLocator=source))
        ):
            return None
        return missing, source, choice

    def before_first_placement(self, branch_id, test, qid):
        position = self.branch_positions.get(branch_id)
        if (
            not qid or qid in self.duplicate_qids or qid not in self.raw
            or position is None or self.first_positions.get(qid, 0) <= position
        ):
            return False
        raw = self.raw[qid]
        if test["Operator"] == "Displayed":
            return test["ChoiceLocator"] == f"q://{qid}/DisplayableQuestion/1"
        choices = raw.get("Choices")
        return (
            raw.get("QuestionType") == "MC" and isinstance(choices, dict)
            and test["ChoiceLocator"].rsplit("/", 1)[1] in choices
            and not any(raw.get(k) for k in ("DynamicChoices", "DynamicChoicesData", "DefaultChoices"))
        )

    def matrix_display_source(self, test):
        """A positive choice display test also needs a placed matrix row."""
        # Some matrix tests pair ChoiceDisplayed with a recode locator.
        # Only use this as evidence of absence, never as a submitted answer.
        locator = test.get("ChoiceLocator")
        match = isinstance(locator, str) and re.fullmatch(
            r"q://(QID[0-9]+)/SelectedAnswerRecode/([0-9]+)", locator
        )
        if not match or test.get("Operator") != "Displayed":
            return None
        qid, row = match.groups()
        raw = self.raw.get(qid, {})
        if (qid in self.duplicate_qids or self.question_placements[qid]
                or raw.get("QuestionType") != "Matrix"
                or not isinstance(raw.get("Choices"), dict) or row not in raw["Choices"]):
            return None
        return inactive_question_test(dict(test, ChoiceLocator=f"q://{qid}/SelectableChoice/{row}"))

    def branch_condition(self, logic, *, preceding=(), branch_id=None, admission_id=None):
        inactive = set()
        absent = set()
        regions = set()
        later = set()
        screens = set()
        deleted = set()

        def compile_test(test):
            if branch_id and self.closed_inventory:
                resolved = screening_test(self, test, preceding)
                if resolved:
                    match, evidence = resolved
                    screens.add((*evidence, test["Operator"]))
                    return match
            # Never infer absence from a missing native answer in a draft.
            qid = inactive_question_test(test) if branch_id or admission_id else None
            if qid and (branch_id or admission_id, qid) in self.display_conditions:
                self.bound_displays.add((branch_id or admission_id, qid))
                return self.display_conditions[branch_id or admission_id, qid]
            if branch_id and self.before_first_placement(branch_id, test, qid):
                later.add((qid, test["Operator"]))
                return "False"
            # A draw can reorder siblings. Only the survey-wide absence proof
            # applies to admission, never the ordinary branch position test.
            if self.closed_inventory and (branch_id or admission_id):
                source = qid or self.matrix_display_source(test)
                if source and source not in self.duplicate_qids and not self.question_placements[source]:
                    inactive.add((source, test["Operator"]))
                    return "False"
            if branch_id and self.closed_inventory:
                if not qid and test.get("Operator") == "Selected":
                    from .paired_operands import paired_operand

                    paired = paired_operand(self, branch_id, test)
                    if paired:
                        local, record = paired
                        expression = self.condition_test(local, flow_branch=True, preceding=preceding)
                        if expression:
                            self.assignments.append(record)
                            self.report(
                                branch_id, "PairedBranchOperand",
                                f"Both choice paths reference {record['qid']}. The question IDs refer to "
                                f"{record['copied_qid']} in the opposite route at {record['witness_flow_id']}. "
                                "Using the local choice. Verify the copied branch before fielding.",
                            )
                            return expression
                if not qid and (pair := self.deleted_selection(test)):
                    deleted.add(pair)
                    return "False"
                if id(test) in self.surplus_regions:
                    source, index = self.surplus_regions[id(test)]
                    earlier = self.earlier_answers.get(source)
                    if (
                        earlier and source not in self.duplicate_qids
                        and self.question_placements[source] == self.referenced[source] == 1
                        and len(earlier[1]) == 1 and earlier[1][0].question_type == "image_click"
                        and len(earlier[1][0].data.get("regions", ())) == len(self.raw[source]["Regions"])
                    ):
                        regions.add((source, index))
                        return "False"
                choice = self.absent_choice(test)
                if choice:
                    absent.add(choice)
                    return "False"
            return self.condition_test(test, flow_branch=True, preceding=preceding)

        # A movable sibling may not have run yet. A conjunction requiring
        # two distinct choices from a single radio group is false either way.
        if self.closed_inventory and contradictory_selection(logic, self.raw, self.question_placements):
            return "False"
        expr = constant_display_condition(logic, self.raw) or boolean_expression(logic, compile_test)
        if expr:
            for source, reason, old, new, operator in sorted(screens):
                if new:
                    self.assignments.append(dict(
                        kind=reason, flow_id=branch_id, qid=source, choice_id=old, resolved_choice_id=new,
                    ))
                    self.report(
                        branch_id, "RecoveredSelection",
                        f"{source} option {old} is absent. Its position and editor label agree on "
                        f"option {new}. Verify this screening rule before deployment.",
                    )
                else:
                    self.inactive_branch_sources.append(dict(
                        flow_id=branch_id, qid=source, reason=reason,
                        definition_present=bool(old), operator=operator,
                        **({"choice_id": old} if old else {}),
                    ))
                    self.report(
                        branch_id, "InactiveSelection",
                        f"{source} has no submitted answer. This screening test is false. "
                        "Review the exclusion rule before deployment.",
                    )
            for qid, index in sorted(regions):
                self.inactive_regions.append(dict(flow_id=branch_id, qid=qid, region_index=index))
            for qid, cid in sorted(absent):
                self.inactive_choices.append(dict(flow_id=branch_id, qid=qid, choice_id=cid))
            for missing, source, choice in sorted(deleted):
                self.inactive_branch_sources.append(dict(
                    flow_id=branch_id, qid=missing, operator="Selected", definition_present=False,
                    reason="deleted_choice_locator", locator_qid=source, choice_id=choice,
                ))
                self.report(
                    branch_id, "InactiveSelection",
                    f"{missing} is absent and {source} is deleted. This selection cannot be made. "
                    "Check the original branch and any consent requirements before deployment.",
                )
            for qid, operator in sorted(later):
                self.inactive_branch_sources.append(dict(
                    flow_id=branch_id, qid=qid, operator=operator,
                    definition_present=True, reason="before_first_placement",
                ))
            for qid, operator in sorted(inactive):
                proof = dict(
                    flow_id=branch_id or admission_id, qid=qid, operator=operator,
                    definition_present=qid in self.raw,
                )
                if proof not in self.inactive_branch_sources:
                    self.inactive_branch_sources.append(proof)
                    if admission_id:
                        self.report(
                            admission_id, "InactiveAdmission",
                            f"{qid} has no placement in the survey flow. Its positive {operator} "
                            "test cannot admit this alternative. Check any missing consent or "
                            "screening question before distributing the survey.",
                        )
        return expr

    def numeric_field_source(self, key):
        if not isinstance(key, str) or key not in self.fields:
            return None
        name, domain = self.fields[key]
        if (
            self.numeric_fields.get(key) == name or name in self.numeric_pipe_names
            or (domain == self.guaranteed_field_domains.get(key) and numeric_code_domain(domain))
        ):
            return name
        return None

    def condition_test(
        self, test, *, flow_branch=False, prior_entry=False, preceding=(), preceding_visits=()
    ):
        if not isinstance(test, dict) or test.get("Type") != "Expression":
            return None
        if test.get("LogicType") == "BooleanValue":
            if test.keys() - {"Type", "LogicType", "Value", "Description", "Conjunction", "Conjuction"}:
                return None
            value = test.get("Value")
            if isinstance(value, bool) or value in ("True", "False"):
                return str(value)
            return None
        alias = None
        if flow_branch and test.get("LogicType") == "EmbeddedField":
            alias = country_alias_test(test, self.country_aliases)
        if alias or test.get("LogicType") == "GeoIP":
            fragment = country_name_fragment(alias or test)
            if fragment:
                for check in self.country_name_checks:
                    if check["contains"] == fragment:
                        field = check["field"]
                        break
                else:
                    field = make_name("qsf_country_name_match", "country", self.scenario_field_names)
                    self.names.add(field)
                    self.country_name_checks.append(dict(field=field, contains=fragment))
                if alias:
                    self.country_branch_fields[test["LeftOperand"]] = alias["LeftOperand"]
                expected = "true" if test["Operator"] == "Contains" else "false"
                match = f"scenario is defined and scenario.{field} is {expected}"
                return f"'{{{{ {match} }}}}' == 'True'"
            if flow_branch and (area := location_map_codes(test)):
                for existing in self.location_maps:
                    if all(existing[k] == v for k, v in area.items()):
                        field = existing["field"]
                        break
                else:
                    field = make_name("qsf_location_match", "location", self.scenario_field_names)
                    self.names.add(field)
                    self.location_maps.append(dict(field=field, **area))
                # Unknown membership cannot establish either side of the test.
                expected = "true" if test["Operator"] == "Is" else "false"
                match = f"scenario is defined and scenario.{field} is {expected}"
                return f"'{{{{ {match} }}}}' == 'True'"
            code = country_operand(alias or test)
            if code is None:
                return None
            if alias:
                self.country_branch_fields[test["LeftOperand"]] = alias["LeftOperand"]
            if self.country_code_field is None:
                self.country_code_field = make_name("qsf_country_code", "country", self.scenario_field_names)
            return country_condition(self.country_code_field, test["Operator"], code)
        if test.get("LogicType") == "DeviceType":
            device = device_category(test)
            if device is None:
                return None
            if self.device_types_field is None:
                self.device_types_field = make_name("qsf_device_types", "device", self.scenario_field_names)
            field = "scenario." + self.device_types_field
            op = "in" if test["Operator"] == "Is" else "not in"
            # Render a fixed Boolean before the rule evaluator compares it.
            # The caller's scenario values never become part of the expression.
            known = (
                f"scenario is defined and {field} is defined and {field} is sequence "
                f"and {field} is not string and {field} is not mapping"
            )
            return f"'{{{{ {known} and \"{device}\" {op} {field} }}}}' == 'True'"
        if test.get("LogicType") == "EmbeddedField":
            field = test.get("LeftOperand")
            if flow_branch and isinstance(field, str) and field in self.image_calculations.writes:
                return self.image_calculations.field_test(self, field, test)
            quality = quality_key(field)
            if quality in self.quality_bindings:
                return quality_predicate(test, self.quality_bindings[quality])
            right = test.get("RightOperand")
            ref = arithmetic_field(right) if isinstance(right, str) else None
            left = self.numeric_field_source(field)
            if (ref or left in self.numeric_pipe_names) and test.get("Operator") in (
                "LessThan", "LessThanOrEqual", "GreaterThan", "GreaterThanOrEqual"
            ):
                if test.keys() - {
                    "Type", "LogicType", "LeftOperand", "RightOperand", "Operator",
                    "Description", "Conjunction", "Conjuction", "_HiddenExpression",
                } or test.get("_HiddenExpression") not in (None, False, ""):
                    return None
                # Keep exact decimal comparisons against known singleton
                # cutoffs. A copied answer can take an open range of values.
                if not ref:
                    return ordered_operands(left, test["Operator"], right, literal=True)
                domain = self.fields.get(ref[1], (None, set()))[1]
                if (
                    flow_branch and self.literal_writes and len(domain) == 1
                    and self.guaranteed_field_domains.get(ref[1]) == domain
                    and left not in self.numeric_pipe_names
                ):
                    test = dict(test, RightOperand=next(iter(domain)))
                elif left and (cutoff := self.numeric_field_source(ref[1])):
                    return ordered_operands(left, test["Operator"], cutoff)
                else:
                    return None
            if isinstance(field, str) and field in self.numeric_fields:
                # Template rendering precedes Boolean short-circuiting. Even
                # a skipped branch can encounter an unassigned integer here.
                return numeric_field_predicate(
                    test, self.numeric_fields[field], optional=field in self.optional_numeric_fields
                )
            if flow_branch and test.get("Operator") in ("Contains", "DoesNotContain"):
                value = test.get("RightOperand")
                if isinstance(value, str) and "${" in value:
                    return self.piped_contains(test)
                if isinstance(field, str) and field in self.fields and (
                    field in self.recipient_fields or field in self.piped_text_fields or field == self.start_date_key
                ):
                    return text_contains(test, self.fields[field][0], calendar=field == self.start_date_key)
            if isinstance(field, str) and field in self.fields and test.get("Operator") in (
                "LessThan", "LessThanOrEqual", "GreaterThan", "GreaterThanOrEqual"
            ):
                name, domain = self.fields[field]
                if field in self.recipient_fields and self.writer_spellings[field.casefold()] == 1:
                    return ordered_text_comparison(name, test["Operator"], test.get("RightOperand"))
                if (
                    "" in domain and domain == self.guaranteed_field_domains.get(field)
                    and self.branch_domains.get(name) and "" not in self.branch_domains[name]
                ):
                    # The empty value is possible only outside this branch.
                    present = domain - {""}
                    return field_predicate(test, {field: (name, present)}, {field: present})
            return field_predicate(
                test,
                self.fields,
                self.guaranteed_field_domains if self.literal_writes else {},
                recipient_fields=self.recipient_fields,
            )
        if test.get("LogicType") != "Question":
            return None
        if test.get("QuestionIsInLoop") == "yes":
            return row_condition(self, test, preceding)
        qid = test.get("QuestionID")
        raw = self.raw.get(qid, {})
        if flow_branch and (pair := self.numeric_entry_pair(test, preceding)):
            return pair
        if flow_branch and raw.get("QuestionType") == "Meta":
            comparison = user_agent_comparison(test, self, preceding)
            if (
                not comparison or self.scripted or qid in self.duplicate_qids
                or self.question_placements[qid] != 1 or self.referenced[qid] != 1
            ):
                return None
            if qid not in self.user_agent_fields:
                self.user_agent_fields[qid] = make_name(
                    "qsf_user_agent_" + qid[:48], "qsf_browser", self.scenario_field_names
                )
            field = "scenario." + self.user_agent_fields[qid]
            op, value = comparison
            # Never splice the header into the rule. Both paths need a submitted value.
            return (
                "'{{ scenario is defined and " + field + " is string and "
                + f'"{value}" {op} {field}' + " }}' == 'True'"
            )
        if raw.get("QuestionType") == "Timing":
            comparison = page_submit_comparison(test, raw)
            presence = submitted_timer_metric(test, raw)
            # Only a unique completed placement can own this measurement.
            # A timer in the same shuffle may still be in the future.
            if (
                not (comparison or presence) or self.scripted
                or self.question_placements[qid] != 1 or self.referenced[qid] != 1
                or not any(
                    block.id in preceding and qid in rows and qid not in eligibility
                    for block, _, _, rows, eligibility, _ in self.occurrences
                )
            ):
                return None
            if qid not in self.page_submit_fields:
                self.page_submit_fields[qid] = make_name(
                    "qsf_page_submit_" + qid[:48], "qsf_timer", self.scenario_field_names
                )
            name = "scenario." + self.page_submit_fields[qid]
            if presence:
                self.timer_presence[qid].add(presence)
                return "'{{ scenario is defined and " + name + " is number }}' == 'True'"
            op, threshold = comparison
            # Missing visits must fail even a less-than comparison against
            # a positive threshold. A real zero-second visit is distinct.
            return (
                "'{{ scenario is defined and " + name + " is number and "
                + name + f" {op} {threshold}" + " }}' == 'True'"
            )
        previous = self.earlier_answers.get(qid)
        # A completed sample can supply an answer even when inclusion was
        # optional. For display logic the entire source block must precede
        # the target, independent of which draw or shuffle the user receives.
        submitted = (
            self.submitted_answers.get(qid)
            if flow_branch or self.submitted_blocks.get(qid) in preceding else None
        )
        operator = test.get("Operator")
        if operator in ("Displayed", "NotDisplayed"):
            if qid in self.always_hidden and question_exposure(test, self.questions):
                return str(operator == "NotDisplayed")
            if qid in self.round_exposures and question_exposure(test, self.questions):
                seen = self.round_exposures[qid]
                return seen if operator == "Displayed" else f"not ({seen})"
            if flow_branch and question_exposure(test, self.questions):
                visit = self.followup_messages.get((id(self.active_answer_branch), qid))
                if visit and visit[0] == self.referenced[qid]:
                    return self.static_choice_display(test, visit[1])
            # A message has a deterministic response on each served visit.
            # A later display rule can read all copies only after every
            # possible source visit. Authored order alone is insufficient
            # when the target can shuffle ahead of another copy.
            visits = self.submitted_messages.get(qid)
            if (
                visits and len(visits) > 1
                and (flow_branch or all(visit in preceding_visits for visit, _ in visits))
                and len(visits) == self.question_placements[qid] == self.referenced[qid]
                and question_exposure(test, self.questions)
            ):
                seen = " or ".join(
                    "{{ " + name + ".answer if " + name + " else 'None' }} == 'continued'"
                    for _, name in visits
                )
                return f"({seen})" if operator == "Displayed" else f"not ({seen})"
            # Every retry requires the first attempt. Static options on an
            # unconditional question were therefore seen iff that attempt ran.
            if (
                preceding_visits and self.retry_chains and not flow_branch
                and self.question_placements[qid] == self.referenced[qid] > 1
                and not raw.get("DisplayLogic") and not raw.get("InPageDisplayLogic")
                and isinstance(test.get("ChoiceLocator"), str)
                and test["ChoiceLocator"].startswith(f"q://{qid}/SelectableChoice/")
            ):
                for chain in self.retry_chains.values():
                    if (
                        len(chain) == self.referenced[qid] and len(set(chain)) == len(chain)
                        and all(v in preceding_visits and qid in self.retry_choices.get(v, {}) for v in chain)
                    ):
                        skip, _, answer = self.retry_choices[chain[0]][qid]
                        return self.static_choice_display(test, (skip, answer))
            source = self.flow_exposures.get(qid)
            if not source and flow_branch and raw.get("QuestionType") == "Matrix":
                local = self.branch_answers.get(qid)
                if local and local[0] == self.referenced[qid]:
                    source = (None, local[1])
            # A later reuse cannot affect a decision made after the first
            # placement. Once two placements have run the locator is ambiguous.
            if (
                source and (
                    flow_branch or source[0] is not None
                    or (self.exposure_blocks.get(qid) in preceding
                        and str(test.get("ChoiceLocator")).startswith(f"q://{qid}/SelectedAnswerRecode/"))
                )
                and self.referenced[qid] == 1
                and (
                    self.question_placements[qid] == 1
                    or (
                        source[0] is not None
                        and test.get("ChoiceLocator") == f"q://{qid}/DisplayableQuestion/1"
                    )
                )
            ):
                choice = self.static_choice_display(test, source)
                if choice is not None:
                    return choice
            # A jump in a shuffled page can bypass a required radio.
            # Only a submitted answer proves its fixed choices were shown.
            if (
                flow_branch and previous and submitted and not source
                and self.question_placements[qid] == self.referenced[qid] == 1
                and raw.get("QuestionType") == "MC"
                and not raw.get("DisplayLogic") and not raw.get("InPageDisplayLogic")
                and len(previous[1]) == 1 and previous[1][0].question_type == "multiple_choice"
                and previous[0].validation and previous[0].validation.force_response is True
                and previous[0].validation.raw.get("ForceResponseType") in (None, "ON")
                and not test.get("_HiddenExpression") and test.get("RightOperand") is None
                and self.static_choice_display(test, (None, previous)) is not None
            ):
                name = previous[1][0].question_name
                op = "not in" if operator == "Displayed" else "in"
                return "{{ " + name + ".answer if " + name + " else None }} " + op + " [None, '']"
        if (
            self.referenced[qid] == 1
            and operator in ("Displayed", "NotDisplayed")
            and test.get("QuestionIsInLoop") in (None, "no")
            and test.get("QuestionIDFromLocator", qid) == qid
            and test.get("ChoiceLocator") == f"q://{qid}/DisplayableQuestion/1"
            and test.get("LeftOperand", test["ChoiceLocator"])
            in (test["ChoiceLocator"], f"q://{qid}/QuestionDisplayed")
        ):
            # An advanced SurveyMessage records continued even without an answer control.
            message = previous or submitted
            if (
                message
                and len(message[1]) == 1
                and message[1][0].question_type == "survey_message"
            ):
                name = message[1][0].question_name
                op = "==" if operator == "Displayed" else "!="
                return (
                    "{{ "
                    + name
                    + ".answer if "
                    + name
                    + " else 'None' }} "
                    + op
                    + " 'continued'"
                )
        if (
            previous is None and raw.get("QuestionType") in ("Matrix", "SBS")
            and (flow_branch or self.exposure_blocks.get(qid) in preceding)
            and qid in self.exposure_blocks and self.question_placements[qid] == 1
        ):
            skip, answer = self.flow_exposures[qid]
            column = self.matrix_column_test(test, answer)
            if column:
                return f"(not ({skip}) and ({column}))" if skip else column
        # Matrix answers are keyed by row. A valid cell requires both a
        # submitted row and a visit, including after an edit to the guard.
        if (
            previous is None and operator in ("Selected", "NotSelected")
            and (flow_branch or self.exposure_blocks.get(qid) in preceding)
            and qid in self.exposure_blocks
        ):
            skip, answer = self.flow_exposures[qid]
            if skip and len(answer[1]) == 1 and answer[1][0].question_type in ("matrix", "checkbox_matrix"):
                cell = self.answer_test(test, answer, allow_missing=True)
                return f"(not ({skip}) and ({cell}))" if cell else None
        # An earlier direct block of this branch ran whenever the nested
        # decision is reached. Use only the answer from its latest placement.
        local = self.branch_answers.get(qid) if flow_branch and previous is None else None
        branch_answer = local[1] if local and local[0] == self.referenced[qid] else None
        if (raw.get("QuestionType") == "PGR" and operator == "EqualTo"
                and self.question_placements[qid] == self.referenced[qid] == 1):
            # A randomized arm can leave a stale ranking on a return visit.
            # Test the arm guard as well as the submitted rank.
            source = previous or branch_answer
            if source:
                return self.answer_test(test, source)
            exposure = self.flow_exposures.get(qid)
            if submitted and exposure:
                skip, answer = exposure
                match = self.answer_test(test, answer)
                return f"(not ({skip}) and ({match}))" if skip and match else match
            return None
        if raw.get("QuestionType") == "HeatMap":
            source = previous or branch_answer
            if (not source or self.scripted or self.question_placements[qid] != 1
                    or not (flow_branch or any(
                        b.id in preceding and qid in rows and qid not in issues
                        for b, _, _, rows, issues, _ in self.occurrences
                    ))
                    or len(source[1]) != 1 or source[1][0].question_type != "image_click"):
                return None
            index = region_index(test, qid, len(raw.get("Regions", [])))
            return source[1][0].region_condition(index) if index is not None else None
        if flow_branch and self.numeric_row_locator(test):
            # A directly preceding block of the current branch can be
            # repeated elsewhere. Only this visit supplies its answer.
            if branch_answer:
                return self.numeric_row_condition(test, branch_answer)
            visits = self.exclusive_sliders(qid)
            if visits and test.get("Operator") in (
                "LessThan", "LessThanOrEqual", "GreaterThan", "GreaterThanOrEqual"
            ):
                parts = []
                for arm, answer in visits:
                    match = self.numeric_row_condition(test, answer)
                    if not match:
                        return None
                    parts.append(f"(({arm[3]}) and ({match}))")
                return "(" + " or ".join(parts) + ")"
            if self.question_placements[qid] == self.referenced[qid] == 1:
                # A previously submitted, unconditional box can also precede
                # a screen-out that prevents tracking the whole source block.
                if previous and raw.get("QuestionType") == "CS" and qid not in self.flow_exposures:
                    return self.numeric_row_condition(test, previous)
                # A completed block in an ordered group can precede every
                # permutation of a later nested draw, even when the outer
                # group itself moves. Exclude guarded or repeated sources.
                submitted_row = self.submitted_numbers.get(qid)
                if (previous and raw.get("QuestionType") == "Slider" and submitted_row
                        and submitted_row[0] in preceding and not submitted_row[1]
                        and qid not in self.flow_exposures and qid not in self.duplicate_qids
                        and test.get("Operator") in (
                            "LessThan", "LessThanOrEqual", "GreaterThan", "GreaterThanOrEqual"
                        )):
                    return self.numeric_row_condition(test, previous)
                # A slider in a fixed slot on a shuffled page is submitted
                # with the whole page before a later flow branch can run.
                if (previous and raw.get("QuestionType") == "Slider"
                        and qid not in self.flow_exposures and not raw.get("DisplayLogic")
                        and len(previous[1]) == 1 and not self.scripted):
                    name = previous[1][0].question_name
                    if any(
                        p["source_id"] in preceding and name not in p["questions"]
                        and any(name in page for page in p.get("slot_pages", []))
                        for p in self.question_plans if p.get("slot_pages")
                    ):
                        return self.numeric_row_condition(test, previous)
                exposure = self.flow_exposures.get(qid)
                if exposure and qid in self.exposure_blocks:
                    skipped, answer = exposure
                    match = self.numeric_row_condition(test, answer)
                    if match:
                        return f"(not ({skipped}) and ({match}))" if skipped else match
            return None
        locator = test.get("ChoiceLocator")
        if flow_branch and raw.get("QuestionType") == "TE":
            source = previous or branch_answer
            skip = None
            if not source and qid in self.exposure_blocks and self.referenced[qid] == 1:
                # A guarded entry can feed a later sibling only after a
                # fixed page. An omitted entry fails even a negative test.
                skip, source = self.flow_exposures[qid]
            match = self.entry_condition(test, source, flow_branch=True)
            return f"(not ({skip}) and ({match}))" if skip and match else match
        if prior_entry and locator == f"q://{qid}/ChoiceTextEntryValue":
            return self.entry_condition(test, previous)
        if (
            (flow_branch or (prior_entry and raw.get("QuestionType") == "Matrix"))
            and isinstance(locator, str)
            and locator.startswith(f"q://{qid}/ChoiceTextEntryValue/")
            and (
                operator in ("EqualTo", "NotEqualTo", "Contains", "DoesNotContain")
                or raw.get("QuestionType") == "Matrix" and operator in ("Empty", "NotEmpty")
            )
        ):
            source = previous or branch_answer
            if (
                not source or len(source[1]) != 1 or self.question_placements[qid] != 1
                or not self.valid_entry_locator(test, qid, locator)
            ):
                return None
            if raw.get("QuestionType") == "Matrix":
                choice = locator[len(f"q://{qid}/ChoiceTextEntryValue/"):]
                entries = self.matrix_inputs.get(source[1][0].question_name, {})
                if choice in entries and not raw["Choices"][choice].get("DisplayLogic"):
                    return entry_comparison(entries[choice], test)
                return None
            return write_in_comparison(test, source[0], source[1][0], self.raw[qid])
        if (
            flow_branch and previous and operator in ("Selected", "NotSelected")
            and qid in self.exposure_blocks and raw.get("QuestionType") in ("MC", "DD")
            and self.question_placements[qid] == 1
        ):
            # A fixed block can jump over a required choice. A later branch
            # must ignore both a missing answer and a stale pre-edit answer.
            skip, _ = self.flow_exposures[qid]
            if skip:
                match = self.answer_test(test, previous, allow_missing=True)
                return f"(not ({skip}) and ({match}))" if match else None
        if (
            flow_branch and previous is None
            and operator in ("Selected", "NotSelected")
            and test.get("QuestionIDFromLocator", qid) == qid
        ):
            if branch_answer:
                return self.answer_test(test, branch_answer, allow_missing=True)
            # A conditional retry belongs to this visit. Recheck its
            # display rule even if an edit left a stale answer behind.
            guarded = self.guarded_choices.get(qid)
            if guarded:
                visit, scope, skip, answer = guarded
                if visit == self.referenced[qid] and (
                    scope is None or scope is self.active_answer_branch
                ):
                    match = self.answer_test(test, answer, allow_missing=True)
                    return f"(not ({skip}) and ({match}))" if match else None
            if self.referenced[qid] > 1:
                match = self.partition_selection(qid, test)
                if match:
                    return match
            # A submitted choice is sufficient even if the source was sampled
            # or guarded. A blank answer alone cannot establish NotSelected.
            page = self.prior_choice_pages.get(qid)
            if operator == "Selected":
                if self.referenced[qid] > 1:
                    return self.exclusive_selection(qid, test) or self.image_calculations.choice_test(self, qid, test)
                return self.answer_test(test, page[3] if page else submitted, allow_missing=True)
            if self.question_placements[qid] == 1:
                exposure = self.flow_exposures.get(qid)
                if exposure and exposure[0] and submitted:
                    negative = self.answer_test(test, submitted, allow_missing=True)
                    if negative:
                        return f"(not ({exposure[0]}) and ({negative}))"
        if (
            not flow_branch and not previous and submitted
            and operator in ("Selected", "NotSelected")
            and test.get("QuestionIDFromLocator", qid) == qid
        ):
            # An earlier fixed page can distinguish a skipped controller
            # from an unanswered one. Reevaluate its guard on edits.
            exposure = self.flow_exposures.get(qid)
            result = self.answer_test(test, submitted, allow_missing=True)
            if exposure and exposure[0] and result:
                if operator == "NotSelected" and any(
                    raw.get(key) for key in (
                        "DynamicChoices", "DynamicChoicesData", "ChoiceDisplayLogic",
                        "CarryForwardChoices",
                    )
                ):
                    return None
                return f"(not ({exposure[0]}) and ({result}))"
            if operator == "Selected":
                return result
        return self.answer_test(test, previous)

    @staticmethod
    def valid_entry_locator(test, qid, locator):
        return not (
            test.get("QuestionIDFromLocator", qid) != qid
            or test.get("QuestionIsInLoop") not in (None, "no")
            or test.get("ChoiceLocator") != locator
            or test.get("LeftOperand", locator) != locator
            or test.get("_HiddenExpression") not in (None, False, "")
            or test.get("IgnoreCase", 0) not in (0, 1)
            or test.keys() - {
                "Type", "LogicType", "QuestionID", "QuestionIDFromLocator",
                "QuestionIsInLoop", "ChoiceLocator", "LeftOperand", "RightOperand",
                "Operator", "Description", "Conjunction", "Conjuction",
                "IgnoreCase", "_HiddenExpression",
            }
        )

    def form_checks(self, q, raw):
        """Require complete, statically ordered fields for local FORM constraints."""
        if (
            raw.get("QuestionType") != "TE" or raw.get("Selector") != "FORM"
            or not q.validation or q.validation.type != "CustomValidation"
            or not isinstance(q.validation.raw, dict)
            or q.validation.raw.keys() - {"Type", "CustomValidation", "ForceResponse", "ForceResponseType"}
            or q.validation.raw.get("ForceResponse") not in (None, "ON", "OFF", "RequestResponse")
            or any(raw.get(k) for k in ("DynamicChoices", "DynamicChoicesData", "CarryForwardChoices"))
        ):
            return {}
        custom = q.validation.raw.get("CustomValidation")
        choices = raw.get("Choices")
        ids = [c.id for c in q.choices]
        if (
            not isinstance(custom, dict) or custom.keys() - {"Logic", "Message"}
            or not isinstance(choices, dict) or len(ids) != len(choices) or set(ids) != set(choices)
            or not isinstance(raw.get("ChoiceOrder"), list) or list(map(str, raw["ChoiceOrder"])) != ids
            or any(not isinstance(c, dict) or c.get("TextEntryValidation") not in (None, "ValidNumber")
                   or any(k.startswith("TextEntryValidation") and k != "TextEntryValidation" for k in c)
                   for c in choices.values())
        ):
            return {}

        return custom, choices

    def numeric_row_requirements(self, q, raw):
        """Resolve per-row requirements or one common minimum across the whole group."""
        if (
            raw.get("QuestionType") != "CS" or raw.get("Selector") not in ("VR", "HR", "VRTL")
            or raw.get("SubSelector") != "TX"
        ):
            return set(), None
        validation = raw.get("Validation")
        settings = validation.get("Settings") if isinstance(validation, dict) else None
        if not isinstance(settings, dict) or settings.get("Type") != "CustomValidation":
            return set(), None
        custom = settings.get("CustomValidation")
        if (
            not isinstance(custom, dict) or custom.keys() - {"Logic", "Message"}
            or settings.keys() - {"Type", "CustomValidation", "EnforceRange", "ForceResponse", "ForceResponseType"}
            or settings.get("ForceResponse", "OFF") != "OFF"
            or settings.get("ForceResponseType", "ON") not in ("OFF", "ON")
        ):
            return set(), None
        message = custom.get("Message") or {}
        if (not isinstance(message, dict) or message.get("messageID") or message.get("libraryID")
                or message.get("subMessageID") not in (None, "VE_FORCE_RESPONSE")
                or message.keys() - {"messageID", "libraryID", "subMessageID", "description"}):
            return set(), None
        ids = {choice.id for choice in q.choices}

        def constraint(test):
            locator = test.get("ChoiceLocator")
            key = locator.rsplit("/", 1)[-1] if isinstance(locator, str) else None
            if (
                key not in ids or test.get("Type") != "Expression" or test.get("LogicType") != "Question"
                or test.get("QuestionID") != q.id
                or not self.valid_entry_locator(test, q.id, f"q://{q.id}/ChoiceNumericEntryValue/{key}")
            ):
                return None
            value = test.get("RightOperand")
            if test.get("Operator") == "NotEmpty" and value in (None, ""):
                return {key}, None
            if test.get("Operator") == "GreaterThanOrEqual":
                try:
                    minimum = source_number(value)
                except ValueError:
                    return None
                if abs(minimum) < 2**53:
                    return {key}, minimum
            return None

        def combine(op, parts):
            if None in parts:
                return None
            limits = {limit for _, limit in parts}
            if len(limits) != 1:
                return None
            minimum, = limits
            if op != ("and" if minimum is None else "or"):
                return None
            return set().union(*(keys for keys, _ in parts)), minimum

        required, minimum = boolean_expression(
            custom.get("Logic"), constraint, combine=combine
        ) or (set(), None)
        if minimum is None:
            return required, None
        if len(ids) < 2 or required != ids:
            return set(), None
        return set(), minimum

    def form_requirements(self, q, raw):
        """Only a complete conjunction can require individual text fields."""
        checks = self.form_checks(q, raw)
        if not checks or q.validation.raw.get("ForceResponse") != "OFF":
            return set()
        custom, choices = checks
        if any(c.get("TextEntryValidation") or c.get("DisplayLogic") for c in choices.values()):
            return set()

        def required(test):
            if test.get("QuestionID") == q.id:
                key = self.entry_presence_key(test)
                if key and key[2] in choices:
                    return {key[2]}
            return None

        def conjunction(op, parts):
            return set().union(*parts) if op == "and" else None

        return boolean_expression(custom.get("Logic"), required, combine=conjunction) or set()

    def form_bounds(self, q, raw):
        """Compile the complete AND of local inclusive FORM bounds, or none of it."""
        checks = self.form_checks(q, raw)
        if not checks:
            return {}
        custom, choices = checks

        def bound(test):
            locator = test.get("ChoiceLocator")
            cid = locator.rsplit("/", 1)[-1] if isinstance(locator, str) else ""
            op = test.get("Operator")
            value = test.get("RightOperand")
            if (
                test.get("Type") != "Expression" or test.get("LogicType") != "Question"
                or test.get("QuestionID") != q.id or not cid or cid not in choices
                or not self.valid_entry_locator(test, q.id, f"q://{q.id}/ChoiceTextEntryValue/{cid}")
                or op not in ("GreaterThanOrEqual", "LessThanOrEqual")
                or not re.fullmatch(r"[+-]?(?:[0-9]+(?:[.][0-9]+)?|[.][0-9]+)", str(value))
            ):
                return None
            try:
                number = source_number(value)
            except ValueError:
                return None
            if abs(number) > 2**53 - 1:
                return None
            return [(cid, "min_value" if op == "GreaterThanOrEqual" else "max_value", number)]

        def conjunction(op, parts):
            if op == "and":
                return [term for part in parts for term in part]
            return None

        terms = boolean_expression(custom.get("Logic"), bound, combine=conjunction)
        bounds = {}
        for cid, key, number in terms or ():
            row = bounds.setdefault(cid, {})
            tighter = max if key == "min_value" else min
            row[key] = tighter(row.get(key, number), number)
            if row.get("min_value", number) > row.get("max_value", number):
                return {}
        if any(c.get("TextEntryValidation") and cid not in bounds for cid, c in choices.items()):
            return {}
        return bounds

    def entry_presence_key(self, test):
        """Resolve a text field by the original FORM choice ID or scalar locator."""
        qid = test.get("QuestionID")
        raw = self.raw.get(qid, {})
        locator = test.get("ChoiceLocator")
        if (
            test.get("Type") != "Expression"
            or test.get("LogicType") != "Question"
            or test.get("Operator") != "NotEmpty"
            or test.get("RightOperand") not in (None, "")
            or raw.get("QuestionType") != "TE"
            or self.question_placements[qid] != 1
            or not isinstance(locator, str)
            or not self.valid_entry_locator(test, qid, locator)
        ):
            return None
        base = f"q://{qid}/ChoiceTextEntryValue"
        if raw.get("Selector") == "FORM" and locator.startswith(base + "/"):
            choice = locator[len(base) + 1:]
        elif raw.get("Selector") in ("SL", "ML", "ESTB") and locator == base:
            choice = None
        else:
            return None
        return qid, "ChoiceTextEntryValue", choice

    def matrix_entry_columns(self, q, raw, submitted):
        """Use a field as a heading only when its own nonempty check shows it."""
        answers = raw.get("Answers")
        if (
            q.type != "matrix_multi" or raw.get("Selector") != "Likert"
            or raw.get("SubSelector") != "MultipleAnswer"
            or not isinstance(answers, dict) or set(answers) != {c.id for c in q.scale}
            or not submitted or q.id in self.choice_logic_targets
            or any(raw.get(k) for k in (
                "DefaultChoices", "AnswerRandomization", "DynamicAnswers", "DynamicChoices",
                "ChoiceDisplayLogic", "SkipLogic", "QuestionJS",
            ))
        ):
            return None
        headings = {}
        entries = []
        fixed = 0
        for choice in q.scale:
            source = answers[choice.id]
            if (
                not isinstance(source, dict) or not re.fullmatch(r"[0-9]+", choice.id)
                or source.get("TextEntry")
            ):
                return None
            key = "column_" + choice.id
            original = display(choice.text)
            if not source.get("DisplayLogic"):
                if not original or any(t in original for t in ("${", "{{", "$e{")):
                    return None
                fixed += 1
                entries.append(repr(key))
                headings[key] = original
                continue
            logic = source["DisplayLogic"]
            if not isinstance(logic, dict) or not isinstance(logic.get("0"), dict):
                return None
            test = logic["0"].get("0")
            if not isinstance(test, dict) or original != "${" + str(test.get("ChoiceLocator")) + "}":
                return None
            name = submitted.get(self.entry_presence_key(test))
            if not isinstance(name, str) or self.text_entry_guards.get(name, True):
                return None
            if boolean_expression(logic, lambda t: "present" if t == test else None) != "present":
                return None
            entries.append(f"{key!r} if {text_answer_expression(name)} else none")
            headings[key] = pipe_text(original, submitted)
        # Always leave a usable grid, even if all optional fields were blank.
        if fixed < 2 or fixed == len(entries):
            return None
        return "{{ [" + ", ".join(entries) + "] | reject('none') | list }}", headings

    def matrix_entry_rows(self, q, raw, submitted, prior_choice, prior_cell=None):
        """Compile submitted text or selection predicates for both row selection and empty-page skips."""
        choices = raw.get("Choices")
        if (
            q.type != "matrix_single" or raw.get("Selector") != "Likert"
            or raw.get("SubSelector") != "SingleAnswer"
            or not isinstance(choices, dict)
            or not all(isinstance(c, dict) for c in choices.values())
            or not any(c.get("DisplayLogic") for c in choices.values())
            or set(choices) != {choice.id for choice in q.choices}
            or any(raw.get(k) for k in (
                "DefaultChoices", "ChoiceDisplayLogic", "DynamicChoices", "DynamicChoicesData",
                "ChoiceRandomization", "GradingData", "DynamicAnswers", "DynamicAnswersData",
                "SkipLogic", "CarryForwardChoices",
            ))
            or raw.get("Randomization") and not any(
                simple_order(raw["Randomization"], kind) for kind in ("All", "None")
            )
        ):
            return None
        if (
            prior_choice and not entry_choices(q, raw)
            and not any("${" in str(c.text) for c in q.choices)
        ):
            rows, rules = entry_visibility(self, q, raw, prior_choice=prior_choice)
            if rows:
                empty = None
                if len(rows) == len(q.choices):
                    empty = "not (" + " or ".join(f"({r})" for r in rules.values()) + ")"
                return rows, empty, rules, None if raw.get("DisplayLogic") else ""
        if not submitted and not prior_cell:
            return None
        bound = pipe_choices(q.choices, submitted, used_as_keys=False)
        if any("${" in str(c.text) for c in bound):
            return None

        def cell_test(test, *, rule):
            if prior_cell:
                return prior_cell(test, rule=rule)
            return None

        def filled(test):
            cell = cell_test(test, rule=False)
            if cell:
                return cell
            key = self.entry_presence_key(test)
            name = submitted.get(key)
            # Do not reuse a stale value after an earlier route changes.
            if not isinstance(name, str) or name not in self.text_entry_guards or self.text_entry_guards[name]:
                return None
            return f"({name} is defined and {name}.answer is defined and {name}.answer)"

        rows = {}
        visible = {}
        for choice in bound:
            definition = choices.get(choice.id)
            if (
                not isinstance(definition, dict) or definition.get("TextEntry")
                or not re.fullmatch(r"[0-9]+", choice.id)
            ):
                return None
            logic = definition.get("DisplayLogic")
            if logic:
                condition = boolean_expression(logic, filled)
                rule = boolean_expression(
                    logic, lambda test: cell_test(test, rule=True) or self.filled_entry(test, submitted, {})
                )
                if not condition or not rule:
                    return None
                rows["row_" + choice.id] = condition
                visible[choice.id] = rule
        empty = None
        if rows and len(rows) == len(q.choices):
            empty = "not (" + " or ".join(f"({rule})" for rule in visible.values()) + ")"
        display = raw.get("DisplayLogic")
        condition = boolean_expression(display, filled) if display else ""
        return rows, empty, visible, condition

    def filled_entry(self, test, submitted, current):
        """Bind ordinary display logic to the same submitted field used by piping."""
        key = self.entry_presence_key(test)
        if not key:
            return None
        name = submitted.get(key) or current.get(key)
        if not isinstance(name, str) or name not in self.text_entry_guards:
            return None
        # An earlier page may have become ineligible after a respondent edit.
        # A retained answer alone must never reveal the follow-up.
        skip = self.text_entry_guards[name]
        filled = entry_presence(name, "NotEmpty")
        return f"not ({skip}) and ({filled})" if skip else filled

    def numeric_row_locator(self, test):
        qid = test.get("QuestionID")
        locator = test.get("ChoiceLocator")
        return (
            self.raw.get(qid, {}).get("QuestionType") in ("Slider", "CS", "RO")
            and isinstance(locator, str)
            and locator.startswith(f"q://{qid}/ChoiceNumericEntryValue/")
        )

    def numeric_row_item(self, test, answer):
        """Resolve a submitted numerical row by source choice ID, never screen position."""
        question, items = answer
        raw = self.raw[question.id]
        locator = test["ChoiceLocator"]
        row = locator.rsplit("/", 1)[-1]
        if (
            question.id != test.get("QuestionID")
            or not self.valid_entry_locator(test, question.id, locator)
            or locator != f"q://{question.id}/ChoiceNumericEntryValue/{row}"
            or not row or len(items) != len(question.choices)
            or not isinstance(raw.get("Choices"), dict) or row not in raw["Choices"]
            or raw.get("DynamicChoices") or raw.get("DynamicChoicesData")
            or raw.get("ChoiceDisplayLogic") or raw.get("CarryForwardChoices")
            or any(not isinstance(c, dict) or c.get("DisplayLogic") for c in raw["Choices"].values())
        ):
            return None
        settings = (
            self.numeric_row_settings
            if open_rank_entries(raw) or (
                raw.get("QuestionType") == "CS" and raw.get("Selector") in ("VR", "HR", "VRTL")
            ) else self.slider_settings
        )
        matches = [item for choice, item in zip(question.choices, items) if choice.id == row]
        if len(matches) != 1:
            return None
        item = matches[0]
        if item.question_type != "numerical" or item.question_name not in settings or item.not_applicable_label:
            return None
        return item

    def numeric_row_condition(self, test, answer):
        question, items = answer
        if self.raw[question.id].get("QuestionType") == "RO" and not open_rank_entries(self.raw[question.id]):
            from ...surveys.in_page_conditions import MatrixCellSelected

            locator = test.get("ChoiceLocator")
            if (
                question.id != test.get("QuestionID") or not isinstance(locator, str)
                or not self.valid_entry_locator(test, question.id, locator)
                or len(items) != 1 or not getattr(items[0], "unique_columns", False)
                or test.get("Operator") not in ("EqualTo", "NotEqualTo")
            ):
                return None
            item = items[0]
            row = locator.rsplit("/", 1)[-1]
            rank = test.get("RightOperand")
            if (
                locator != f"q://{question.id}/ChoiceNumericEntryValue/{row}"
                or "row_" + row not in item.question_items or rank not in item.question_options
            ):
                return None
            return MatrixCellSelected(
                source=item.question_name, row="row_" + row, option=rank
            ).expression(selected=test["Operator"] == "EqualTo")
        item = self.numeric_row_item(test, answer)
        if item is None:
            return None
        right = test.get("RightOperand")
        ref = arithmetic_field(right.strip()) if isinstance(right, str) else None
        if ref and (cutoff := self.numeric_field_source(ref[1])):
            return ordered_operands(item.question_name, test.get("Operator"), cutoff)
        return entry_comparison(item, test)

    @staticmethod
    def numeric_rhs(test):
        right = test.get("RightOperand")
        if isinstance(right, str):
            return re.fullmatch(
                r"\$\{q://(QID[0-9]+)/(ChoiceTextEntryValue|ChoiceNumericEntryValue/[0-9]+)\}", right
            )

    def numeric_entry_pair(self, test, preceding, *, local=None, excluded=()):
        """Compare two submitted numerical answers, checking both paths after edits."""
        other = self.numeric_rhs(test)
        if not other or not isinstance(test.get("Operator"), str):
            return None
        symbol = {
            "EqualTo": "==", "NotEqualTo": "!=", "LessThan": "<", "GreaterThan": ">",
            "LessThanOrEqual": "<=", "GreaterThanOrEqual": ">=",
        }.get(test.get("Operator"))
        left = test.get("QuestionID")
        locator = test.get("ChoiceLocator")
        if (
            not symbol or not isinstance(left, str) or not isinstance(locator, str)
            or self.scripted or test.get("Type") != "Expression" or test.get("LogicType") != "Question"
            or not self.valid_entry_locator(test, left, locator)
        ):
            return None
        required, names = [], []
        for qid, path in ((left, locator), (other[1], other[0][2:-1])):
            if qid in self.duplicate_qids or self.question_placements[qid] != 1:
                return None
            if local and qid in local and qid not in excluded:
                skipped, answer = local[qid]
            elif qid in self.submitted_numbers and self.submitted_numbers[qid][0] in preceding:
                _, skipped, answer = self.submitted_numbers[qid]
            else:
                return None
            raw = self.raw[qid]
            if raw.get("QuestionType") == "TE" and raw.get("Selector") == "SL":
                if path != f"q://{qid}/ChoiceTextEntryValue" or len(answer[1]) != 1:
                    return None
                item = answer[1][0]
            elif raw.get("QuestionType") in ("Slider", "CS"):
                row = {"QuestionID": qid, "ChoiceLocator": path}
                item = self.numeric_row_item(row, answer)
            else:
                return None
            if not item or item.question_type != "numerical" or item.not_applicable_label:
                return None
            if skipped and skipped not in required:
                required.append(skipped)
            names.append(item.question_name)
        a, b = names
        # Missing operands fail even inequality. Keep the comparison inside
        # the template so no respondent-supplied text becomes executable.
        valid = " and ".join(
            f"{n} is defined and {n}.answer is number and {n}.answer is not boolean" for n in names
        )
        compare = "'{{ " + f"{valid} and {a}.answer {symbol} {b}.answer" + " }}' == 'True'"
        return " and ".join([f"not ({skip})" for skip in required] + [compare])

    def entry_condition(self, test, previous, *, flow_branch=False, local_visit=False):
        """Resolve scalar text or a static form field by its authored ID."""
        if not previous:
            return None
        question, items = previous
        raw = self.raw[question.id]
        locator = test.get("ChoiceLocator")
        if (
            raw.get("QuestionType") != "TE"
            or question.id != test.get("QuestionID")
            or (not local_visit and self.question_placements[question.id] != 1)
            or not isinstance(locator, str)
            or not self.valid_entry_locator(test, question.id, locator)
        ):
            return None
        base = f"q://{question.id}/ChoiceTextEntryValue"
        selector = raw.get("Selector")
        if flow_branch and selector == "FORM":
            choices = raw.get("Choices")
            ids = [str(c.id) for c in question.choices]
            row = locator.rsplit("/", 1)[-1]
            if (
                not row or locator != f"{base}/{row}" or row not in ids
                or not isinstance(choices, dict) or set(choices) != set(ids)
                or len(items) != len(ids) or len(ids) != len(choices)
                or any(not isinstance(c, dict) or c.get("DisplayLogic") for c in choices.values())
                or any(raw.get(k) for k in (
                    "DynamicChoices", "DynamicChoicesData", "ChoiceDisplayLogic",
                    "CarryForwardChoices", "Randomization",
                ))
            ):
                return None
            return entry_comparison(items[ids.index(row)], test, numeric_text=True)
        if selector not in ("SL", "ML", "ESTB") or locator != base or len(items) != 1:
            return None
        if (flow_branch and items[0].question_type == "free_text"
                and test.get("Operator") in ("Contains", "DoesNotContain")
                and isinstance(test.get("RightOperand"), str)
                and (match := re.fullmatch(r"\$\{e://[Ff]ield/([^/{}]+)\}", test["RightOperand"]))):
            # Compare the submitted text to the integer already drawn for
            # this attempt. Only a Boolean leaves the template evaluator.
            code = self.numeric_fields.get(match[1])
            if not code or not any(
                a["kind"] == "random_integer" and a["question"] == code and not a.get("skip_if")
                for a in self.assignments
            ):
                return None
            name = items[0].question_name
            op = "in" if test["Operator"] == "Contains" else "not in"
            return ("'{{ " + f"{code} is defined and {code}.answer is number and "
                    f"{name} is defined and ({code}.answer | string) {op} ({name}.answer or '')"
                    + " }}' == 'True'")
        # Submitted single-line answers use the same ordered comparison
        # for a display condition, a flow branch and a forward jump.
        return entry_comparison(items[0], test, numeric_text=selector == "SL")

    def static_choice_display(self, test, source):
        """Test presentation, including when a visible input was left blank."""
        qid = test["QuestionID"]
        locator = test.get("ChoiceLocator")
        if (
            not isinstance(locator, str)
            or test.get("QuestionIsInLoop") not in (None, "no")
            or test.get("QuestionIDFromLocator", qid) != qid
        ):
            return None
        guard, (question, items) = source
        raw = self.raw[qid]
        prefix = f"q://{qid}/SelectableChoice/"
        if locator.startswith(f"q://{qid}/SelectedAnswerRecode/"):
            row = locator.rsplit("/", 1)[-1]
            if (
                locator != f"q://{qid}/SelectedAnswerRecode/{row}"
                or test.get("LeftOperand") != f"q://{qid}/ChoiceDisplayed/{row}"
                or test.get("RightOperand") not in (None, "")
                or len(items) != 1 or items[0].question_type != "matrix"
            ):
                return None
            # Membership is saved even if a displayed row was left blank.
            for plan in self.assignments:
                if (plan.get("kind") not in ("uniform_matrix_subset", "balanced_matrix_subset")
                        or plan["target"] != items[0].question_name or row not in plan["rows"]):
                    continue
                gate = plan["question"]
                answer = "{{ " + gate + ".answer if " + gate + " else None }}"
                if plan["rows"][row] in items[0].items_to_pin:
                    visible = "True"
                elif plan["kind"] == "balanced_matrix_subset" and plan["sample_size"] == 1:
                    visible = f"{answer} == {row!r}"
                else:
                    visible = f"{'|' + row + '|'!r} in ({answer} or '')"
                if guard:
                    visible = f"not ({guard}) and ({visible})"
                return visible if test["Operator"] == "Displayed" else f"not ({visible})"
            return None
        if locator.startswith(f"q://{qid}/ChoiceTextEntryValue/"):
            # FORM expands into separate inputs. All fields in a static form
            # share the question's visibility, even when the answer is blank.
            field = locator.rsplit("/", 1)[-1]
            choices = raw.get("Choices")
            if (
                raw.get("QuestionType") != "TE" or raw.get("Selector") != "FORM"
                or locator != f"q://{qid}/ChoiceTextEntryValue/{field}"
                or test.get("LeftOperand") != f"q://{qid}/ChoiceDisplayed/{field}"
                or not isinstance(choices, dict) or field not in choices
                or len(items) != len(choices)
                or any(item.question_type != "free_text" for item in items)
                or {str(choice.id) for choice in question.choices} != set(choices)
                or any(raw.get(key) for key in (
                    "ChoiceDisplayLogic", "DynamicChoicesData", "Randomization", "CarryForwardChoices"
                ))
                or any(not isinstance(c, dict) or c.get("DisplayLogic") for c in choices.values())
            ):
                return None
        elif len(items) != 1 and locator != f"q://{qid}/DisplayableQuestion/1":
            return None
        elif (
            locator == f"q://{qid}/ChoiceTextEntryValue"
            and raw.get("QuestionType") == "DB"
        ):
            # A text-only display block has no response control. Some
            # exports retain the text-entry locator for its visibility.
            if (
                raw.get("Selector") != "TB" or raw.get("Choices") or raw.get("Answers")
                or items[0].question_type != "survey_message"
                or test.get("LeftOperand") != f"q://{qid}/ChoiceDisplayed"
                or test.get("QuestionIDFromLocator") != qid
                or test.get("_HiddenExpression") or test.get("RightOperand") is not None
            ):
                return None
        elif locator == f"q://{qid}/ChoiceTextEntryValue":
            # A single text box can retain old labels after a type change.
            # Only a reference to the whole input can use its exposure guard.
            old = raw.get("Choices")
            if (
                raw.get("QuestionType") != "TE"
                or raw.get("Selector") not in ("SL", "ML", "ESTB")
                or (old and (
                    not isinstance(old, dict)
                    or any(not isinstance(c, dict) or set(c) != {"Display"} for c in old.values())
                    or any(raw.get(k) for k in (
                        "DynamicChoices", "DynamicChoicesData", "ChoiceDisplayLogic",
                        "Randomization", "CarryForwardChoices",
                    ))
                ))
                or items[0].question_type not in ("free_text", "numerical")
                or test.get("LeftOperand") != f"q://{qid}/ChoiceDisplayed"
            ):
                return None
        elif locator.startswith(f"q://{qid}/ChoiceNumericEntryValue/"):
            row = locator.rsplit("/", 1)[-1]
            choices = raw.get("Choices")
            if (
                raw.get("QuestionType") != "Slider"
                or items[0].question_type != "numerical"
                or not isinstance(choices, dict)
                or list(choices) != [row]
                or not isinstance(choices[row], dict)
                or choices[row].keys() - {"Display"}
                or raw.get("Randomization")
                or raw.get("ChoiceDisplayLogic")
                or raw.get("DynamicChoicesData")
                or test.get("LeftOperand") != f"q://{qid}/ChoiceDisplayed/{row}"
            ):
                return None
        elif locator.startswith(prefix) and raw.get("QuestionType") == "Matrix":
            if (
                test.get("LeftOperand") != locator.replace("/SelectableChoice/", "/ChoiceDisplayed/")
                or not all(isinstance(raw.get(key), dict) for key in ("Choices", "Answers"))
                or not self.matrix_cell(dict(test, Operator="Selected"), question, items[0])
                or raw.get("Randomization")
                or any(
                    not isinstance(choice, dict) or choice.get("DisplayLogic")
                    for key in ("Choices", "Answers") for choice in (raw.get(key) or {}).values()
                )
            ):
                return None
        elif locator.startswith(prefix):
            choice_id = locator[len(prefix) :]
            options = raw.get("Choices") or {}
            if (
                raw.get("QuestionType") != "MC"
                # A write-in on a different choice does not change
                # whether this static option is visible.
                or items[0].question_type not in (
                    "multiple_choice", "checkbox", "linear_scale",
                    "multiple_choice_with_other", "checkbox_with_other",
                )
                or not isinstance(options, dict)
                or choice_id not in options
                or not isinstance(options[choice_id], dict)
                or choice_id not in {str(choice.id) for choice in question.choices}
                or options[choice_id].keys() - {"Display", "Image"}
                # A full permutation changes position, never visibility.
                # Never infer exposure from an option subset or a row filter.
                or (raw.get("Randomization") and not simple_order(raw["Randomization"], "All"))
                or getattr(items[0], "option_sample_size", None)
                or any(not isinstance(v, dict) or v.get("DisplayLogic") for v in options.values())
                or test.get("LeftOperand") != f"q://{qid}/ChoiceDisplayed/{choice_id}"
                or any(
                    raw.get(key)
                    for key in (
                        "DynamicChoices",
                        "DynamicChoicesData",
                        "ChoiceDisplayLogic",
                        "CarryForwardChoices",
                    )
                )
                or items[0].question_options != self.picture_options.get(qid, labels(question.choices))
            ):
                return None
        elif not (
            locator == f"q://{qid}/DisplayableQuestion/1"
            and test.get("LeftOperand", locator)
            in (locator, f"q://{qid}/QuestionDisplayed")
        ):
            return None
        if not guard:
            return "True" if test["Operator"] == "Displayed" else "False"
        return f"not ({guard})" if test["Operator"] == "Displayed" else guard

    def piped_contains(self, test):
        """Compare an embedded string with the text produced by an earlier flow item."""
        if test.keys() - {
            "Type", "LogicType", "LeftOperand", "RightOperand", "Operator",
            "Conjunction", "Conjuction", "Description", "_HiddenExpression",
        } or test.get("_HiddenExpression") not in (False, None, ""):
            return None
        field = test.get("LeftOperand")
        if not isinstance(field, str) or field not in self.fields:
            return None
        if field not in self.recipient_fields and field not in self.guaranteed_field_domains:
            return None
        right = test["RightOperand"]
        question = re.fullmatch(r"\$\{q://([^/{}]+)/ChoiceTextEntryValue\}", right)
        embedded = re.fullmatch(r"\$\{e://[Ff]ield/([^/{}]+)\}", right)
        if question:
            earlier = self.earlier_answers.get(question[1])
            if not earlier:
                return None
            _, items = earlier
            raw = self.raw[question[1]]
            if (
                len(items) != 1 or items[0].question_type not in ("free_text", "numerical")
                or raw.get("QuestionType") != "TE" or raw.get("Selector") == "FORM"
                or self.question_placements[question[1]] != 1
            ):
                return None
            # Optional blank inputs must not turn into an empty substring
            # match. Apply the same nonempty check to both operators below.
            needle = items[0].question_name
            if items[0].question_type == "numerical":
                if (
                    self.pending_numeric_searches is None
                    or self.numeric_pipe_sources.get(question[1]) != needle
                ):
                    return None
                pending = self.pending_numeric_searches
                if question[1] not in pending:
                    pending[question[1]] = make_name("qsf_entry_text", question[1], self.names)
                needle = pending[question[1]]
        elif embedded and embedded[1] in self.fields:
            key = embedded[1]
            needle, domain = self.fields[key]
            if key in self.numeric_fields or (
                key not in self.recipient_fields and key not in self.piped_text_fields
                and (not domain or "" in domain or self.guaranteed_field_domains.get(key) != domain)
            ):
                return None
        else:
            return None
        # EDSL renders each .answer as a Python literal, retaining quotes,
        # backslashes and leading zeros. Compare the actual submitted strings.
        haystack = self.fields[field][0]
        ready = " and ".join(
            f"{name} is defined and {name}.answer is string" for name in (needle, haystack)
        )
        op = "in" if test["Operator"] == "Contains" else "not in"
        def answer(name):
            return "{{ " + name + ".answer if " + name + " and " + name + ".answer else 'None' }}"

        search = answer(needle)
        return f"('{{{{ {ready} }}}}' == 'True' and {search} != '' and {search} {op} {answer(haystack)})"

    def matrix_column_test(self, test, answer):
        """Test a submitted Likert column across rows, independent of display order."""
        if not answer or len(answer[1]) != 1:
            return None
        question, (item,) = answer
        qid = question.id
        raw = self.raw[qid]
        locator = test.get("ChoiceLocator")
        multiple = item.question_type == "checkbox_matrix"
        filtered = self.filtered_matrix_rules.get(item.question_name)
        if raw.get("QuestionType") == "SBS":
            # Qualtrics keeps the parent ID on the test but names a nested
            # matrix in the locator. Only the single-scale projection has
            # the same response shape as a native matrix.
            mapped = self.side_by_side.get(item.question_name, {})
            child = mapped.get("qid")
            if (not child or item.question_type != "matrix" or filtered
                    or test.get("QuestionID") != qid or not isinstance(locator, str)
                    or not self.valid_entry_locator(test, child, locator)
                    or child in self.raw or child.replace("#", "%23") in self.raw
                    or not isinstance(item.question_items, list)
                    or list(mapped["rows"].values()) != item.question_items
                    or any(raw.get(k) for k in ("QuestionJS", "DynamicChoices", "CarryForwardChoices"))):
                return None
            match = re.fullmatch(r"q://([^/]+)/(SelectedAnswerCount|SelectableAnswer)/([0-9]+)", locator)
            options = mapped["choices"]
            if (not match or match[1] not in (child, child.replace("#", "%23"))
                    or match[3] not in options or list(options.values()) != item.question_options):
                return None
            return self.column_comparison(test, item, match[2], options[match[3]], None)
        if (
            item.question_type not in ("matrix", "checkbox_matrix")
            or test.get("QuestionID") != qid or not isinstance(locator, str)
            or not self.valid_entry_locator(test, qid, locator)
            or raw.get("Selector") != "Likert"
            or raw.get("SubSelector") not in (
                ("MultipleAnswer",) if multiple else ("SingleAnswer", "DL", "DND")
            )
            or any(raw.get(k) for k in (
                "ChoiceDisplayLogic", "AnswerDisplayLogic", "DynamicAnswers",
                "DynamicChoicesData", "DynamicAnswersData", "QuestionJS", "CarryForwardChoices",
            ))
            or (raw.get("DynamicChoices") and not filtered)
        ):
            return None
        match = re.fullmatch(r"q://([^/]+)/(SelectedAnswerCount|SelectableAnswer)/([0-9]+)", locator)
        if not match or match[1] != qid:
            return None
        options = dict(zip((c.id for c in question.scale), labels(question.scale)))
        if (
            match[3] not in options or len(options) != len(question.scale)
            or list(options.values()) != item.question_options
            or (not filtered and (
                not isinstance(item.question_items, list)
                or sorted(labels(question.choices)) != sorted(item.question_items)
            ))
        ):
            return None
        return self.column_comparison(test, item, match[2], options[match[3]], filtered)

    @staticmethod
    def column_comparison(test, item, kind, option, filtered):
        operator = test.get("Operator")
        operand = test.get("RightOperand")
        if kind == "SelectableAnswer":
            if operator not in ("Selected", "NotSelected") or operand is not None:
                return None
            op, threshold = (">" if operator == "Selected" else "=="), 0
        else:
            op = {
                "EqualTo": "==", "NotEqualTo": "!=", "LessThan": "<", "GreaterThan": ">",
                "LessThanOrEqual": "<=", "GreaterThanOrEqual": ">=",
            }.get(operator)
            if not op or not re.fullmatch(r"[0-9]{1,12}", str(operand)):
                return None
            threshold = int(operand)
        if filtered:
            skip, rules = filtered
            visible = {"row_" + cid: rule for cid, rule in rules.items()}
            expr = matrix_column_condition(item, option, op, threshold, row_rules=visible)
            return f"(not ({skip}) and ({expr}))" if skip else expr
        return matrix_column_condition(item, option, op, threshold)

    def matrix_cell(self, test, question, item):
        return matrix_cell(test, question, item, self.raw[question.id])

    def answer_test(self, test, answer, *, allow_missing=False):
        if (
            not answer
            or test.get("QuestionIsInLoop") not in (None, "no")
            or test.get("LeftOperand", test.get("ChoiceLocator"))
            != test.get("ChoiceLocator")
        ):
            return None
        question, items = answer
        raw = self.raw.get(question.id, {})
        locator = test.get("ChoiceLocator")
        prefix = f"q://{question.id}/SelectableChoice/"
        if raw.get("QuestionType") == "DD":
            if (
                len(items) != 1 or items[0].question_type != "multiple_choice"
                or test.get("QuestionID") != question.id
                or not isinstance(locator, str)
                or not self.valid_entry_locator(test, question.id, locator)
            ):
                return None
            name = items[0].question_name
            return drill_down_test(test, question.id, name, self.drill_down_settings.get(name))
        if raw.get("QuestionType") == "PGR":
            if (
                len(items) != 1 or items[0].question_type != "group_rank"
                or test.get("QuestionID") != question.id
                or not isinstance(locator, str)
                or not self.valid_entry_locator(test, question.id, locator)
            ):
                return None
            mapping = self.group_ranks.get(items[0].question_name)
            rank_prefix = f"q://{question.id}/ChoiceNumericEntryValue/Rank/"
            if locator.startswith(rank_prefix):
                cid = locator[len(rank_prefix):]
                rank = str(test.get("RightOperand"))
                # The locator has no group ID. Multiple groups can each
                # have a first choice, so leave that case for review.
                if (
                    not mapping or len(mapping.groups) != 1 or cid not in mapping.choices
                    or test.get("Operator") != "EqualTo"
                    or not re.fullmatch(r"[1-9][0-9]{0,8}", rank)
                    or int(rank) > min(items[0].max_items, items[0].max_per_group)
                ):
                    return None
                return group_rank_condition(
                    items[0], mapping.choices[cid], mapping.groups[0], rank=int(rank)
                )
            if (
                test.get("Operator") not in ("Selected", "NotSelected")
                or test.get("RightOperand") not in ("", None)
                or not locator.startswith(prefix)
            ):
                return None
            match = re.fullmatch(r"Group/([0-9]+)/(0|[1-9][0-9]*)", locator[len(prefix):])
            if not match or not mapping or match[1] not in mapping.choices:
                return None
            group = next((g for i, g in enumerate(mapping.groups) if str(i) == match[2]), None)
            if group is None:
                return None
            return group_rank_condition(
                items[0], mapping.choices[match[1]], group,
                selected=test["Operator"] == "Selected",
            )
        if raw.get("QuestionType") == "MC" and isinstance(locator, str) and locator.startswith(prefix):
            # The parser can retain an order-only ID with a placeholder
            # label. It is neither an authored answer nor provably absent.
            cid = locator[len(prefix):]
            choices = raw.get("Choices")
            if isinstance(choices, dict) and cid not in choices and cid not in map(str, choices):
                return None
        if raw.get("QuestionType") in ("Matrix", "SBS"):
            column = self.matrix_column_test(test, answer)
            if column:
                return column
        if len(items) == 1 and items[0].question_type in ("matrix", "checkbox_matrix"):
            filtered = self.filtered_matrix_rules.get(items[0].question_name)
            if filtered:
                if (
                    test.get("QuestionID") != question.id
                    or test.get("RightOperand") not in (None, "")
                    or not self.valid_entry_locator(test, question.id, locator)
                ):
                    return None
                skip, rules = filtered
                cell = matrix_cell(test, question, items[0], raw, stable_rows=True)
                if not cell:
                    return None
                result = cell.expression(selected=test["Operator"] == "Selected")
                visible = rules.get(cell.row[4:])
                if visible:
                    result = f"({visible}) and ({result})"
                return f"(not ({skip}) and ({result}))" if skip else result
            cell = self.matrix_cell(test, question, items[0])
            return cell.expression(
                selected=test["Operator"] == "Selected",
                multiple=items[0].question_type == "checkbox_matrix",
            ) if cell else None
        rule = {
            "Condition": test.get("Operator"),
            "ChoiceLocator": test.get("ChoiceLocator"),
            "RightOperand": test.get("RightOperand"),
        }
        try:
            return predicate(
                rule, *answer, allow_missing=allow_missing, raw=self.raw.get(answer[0].id)
            )[0]
        except ValueError:
            return None

    def prior_page_display(self, logic, block_id, page, guard, preceding):
        if not isinstance(logic, dict) or logic.get("inPage") not in (
            True,
            "true",
            "True",
        ):
            return None

        def previous_choice(test):
            qid = test.get("QuestionID")
            if (
                test.get("Type") == "Expression" and test.get("LogicType") == "Question"
                and test.get("Operator") in ("Displayed", "NotDisplayed")
                and self.exposure_blocks.get(qid) in preceding
            ):
                # The source is on a completed page. Its visibility is
                # already known when the next page is served.
                return self.static_choice_display(test, self.flow_exposures[qid])
            if (
                test.get("Type") != "Expression"
                or test.get("LogicType") != "Question"
                or test.get("Operator")
                not in (
                    "Selected",
                    "NotSelected",
                )
            ):
                return None
            source = self.prior_choice_pages.get(qid)
            if not source or test.get("QuestionIDFromLocator", qid) != qid:
                return None
            previous_block, previous_page, previous_guard, answer = source
            if previous_block == block_id and previous_page >= page:
                return None
            if previous_guard is not None and previous_guard != guard:
                return None
            return self.answer_test(test, answer, allow_missing=True)

        return boolean_expression({**logic, "inPage": False}, previous_choice)

    def visit(
        self, node, guard=None, uncertain=False, *, arm_guard=None, root_writers=None,
        group_sources=None, position_tests=(),
    ):
        if node.type == "group" and compile_counter_pages(self, node, guard, uncertain, arm_guard):
            return
        node = selected_single_child(node)
        if node.type == "randomizer":
            # A category prompt inside the next attempt could refer to a
            # partial score. Only reuse totals outside the graded blocks.
            for draw, _, token, _ in self.quiz_attempts.values():
                if node is draw:
                    self.quiz_scores.pop(token, None)
            if self.randomizer(
                node,
                guard,
                uncertain,
                self.writers if root_writers is None else root_writers,
                arm_guard=arm_guard,
            ):
                return
            # An unresolved draw can overwrite its field. Later branches cannot
            # assume an earlier value survived it.
            for key in self.stratified_fields.intersection(
                writer_counts(node) if self.stratified_fields else ()
            ):
                self.invalidate_conditional_fields({key})
                self.stratified_fields.discard(key)
                self.fields.pop(key, None)
                self.positioned_fields.pop(key, None)
                self.guaranteed_field_domains.pop(key, None)
            uncertain = uncertain or (
                "Unresolved evenly presented flow randomizer"
                if node.randomizer.evenly
                else "Unresolved flow randomizer"
            )
        elif self.conditional_panel and node is self.conditional_panel.gate:
            if uncertain or not guard:
                self.report(node.id, "Authenticator", "Resolve the enclosing branch before importing protected pages")
                return
            self.bind_panel_section(node, guard)
            return
        elif node.type == "branch":
            condition = next((expr for branch, expr in position_tests if branch is node), None)
            self.visit_branch(node, guard, uncertain, condition)
            return
        elif node.type in ("block", "standard"):
            self.block(node, guard, uncertain, arm_guard, group_sources=group_sources)
        elif node.type == "end_survey":
            self.end_survey(node, guard, uncertain)
        elif (
            node.type == "embedded_data"
            and self.literal_writes
            and not (guard or uncertain)
            and self.bind_random_integer_fields(node)
        ):
            return
        elif node.type not in ("root", "group"):
            if node.type == "referencesurvey" and node.raw.get("ID") and node.raw.get("LibraryID"):
                # A library export may retain an outline of the flow while
                # omitting the actual blocks and their question definitions.
                missing = [
                    child.block_id for child in node.children
                    if child.type in ("block", "standard") and child.block_id not in self.blocks
                ]
                if not node.children or missing:
                    detail = "missing blocks " + ", ".join(map(str, missing)) if missing else "no local flow"
                    self.report(
                        node.id, "LibrarySurvey",
                        f"Referenced survey {node.raw['ID']} has {detail}. Supply the original library survey.",
                    )
            if node.type != "embedded_data":
                # An opaque action may replace any incoming field. A later
                # unconditional draw establishes fresh values at its own position.
                self.guaranteed_field_domains.clear()
            self.report(
                node.id,
                node.raw.get("Type") or "Flow",
                "flow action requires translation",
            )
            uncertain = uncertain or "Untranslated enclosing flow action"
        # A shuffle may move the whole group, but it never permutes the
        # ordered blocks inside it. Keep bindings private to this visit.
        ordered = (
            node.type == "group" and not (uncertain or self.scripted)
            and not node.raw.keys() - {"Type", "FlowID", "Description", "Flow"}
            and all(c.type in ("block", "standard") for c in node.children)
            and len({c.block_id for c in node.children}) == len(node.children)
        )
        sources = {} if ordered else None
        for child in node.children:
            self.visit(
                child, guard, uncertain, group_sources=sources, position_tests=position_tests,
                arm_guard=arm_guard if node.type == "group" else None,
            )

    def inherits_survey_ending(self, root):
        """Can a respondent complete via the survey-wide setting?"""
        def overrides(node):
            options = node.raw.get("Options") or {}
            return (node.type == "end_survey" and node.raw.get("EndingType") == "Advanced"
                    and isinstance(options, dict) and bool(options.get("SurveyTermination")))

        def guaranteed_override(node):
            if (node.type == "randomizer" and node.randomizer.present == 1 and node.children
                    and node.randomizer.evenly is not None and self.plain_draw(node)):
                return all(guaranteed_override(child) for child in node.children)
            if node.type == "group" and node.children and not node.branch_logic:
                return guaranteed_override(node.children[-1])
            return overrides(node)

        if not root.children or not guaranteed_override(root.children[-1]):
            return True
        pending = [root]
        while pending:
            node = pending.pop()
            pending.extend(node.children)
            if node.type == "end_survey" and not overrides(node):
                return True
            if node.type in ("block", "standard") and node.raw.get("ID") in self.blocks:
                block = self.blocks[node.raw["ID"]]
                for element in block.elements:
                    if any(isinstance(rule, dict) and rule.get("SkipToDestination") == "ENDOFSURVEY"
                           for rule in skip_statements(element)):
                        return True
                    raw_skip = self.raw.get(element.question_id, {}).get("SkipLogic")
                    if raw_skip and "ENDOFSURVEY" in str(raw_skip):
                        return True
        return False

    def pending_quota_exit(self, node):
        options = node.raw.get("Options")
        return (
            isinstance(options, dict) and options.get("CountQuotas") == "No"
            and (self.pending_branch_quotas or (
                self.pending_discard_quotas and options.get("IgnoreResponse") == "Yes"
                and options.get("ResponseFlag") in ("Screened", "QuotaMet")
            ))
            and _end_settings(self.source, node, quotas=True)
        )

    def end_survey(self, node, guard, uncertain):
        settings = _end_settings(self.source, node, quotas=bool(self.quotas or self.inactive_quotas))
        if not settings and not uncertain and (pending := self.pending_quota_exit(node)):
            settings = pending
            if self.pending_branch_quotas:
                self.report(
                    node.id, "EndSurvey",
                    "Survey stops here. Resolve the branch quotas before verifying this exit's exclusion.",
                )
            else:
                self.report(
                    node.id, "Quota",
                    "This exit stops and discards the response. Earlier automatic quota checks "
                    "still need review before fielding.",
                    category="pending_discard_quota",
                )
        if uncertain or not settings:
            self.report(
                node.id, "EndSurvey", "termination or ending options require review"
            )
            return
        options, flag, advanced, redirect_mode, redirect, message = settings
        inactive_email = (
            advanced and (node.raw.get("Options") or {}).get("EmailThankYou") in ("true", "Yes")
            and "EmailThankYou" not in options
        )
        review_redirect = (
            advanced and options == {"Advanced": "true"}
            and self.source.options.raw.get("SurveyTermination") == "Redirect"
        )
        review_message = (
            advanced and options == {"Advanced": "true"}
            and self.source.options.raw.get("SurveyTermination") == "DisplayMessage"
        )
        if review_message:
            self.report(
                node.id, "EndSurvey" if self.default_completion_text is None else "CompletionOverride",
                "Exit has no termination mode. Suppress the survey-wide library message on "
                "this path and confirm the intended text before deployment.",
            )
        if review_redirect:
            self.report(
                node.id, "EndSurvey",
                "Exit has no termination mode. The survey redirect is disabled here. "
                "Confirm the destination before deployment.",
            )
        if redirect_mode and redirect is None:
            self.report(
                node.id,
                "EndSurvey",
                "Survey ends here. Configure the unsupported redirect destination separately.",
                category="deployment_redirect",
            )
        text = completion_text(options, self.completion_messages) if message else None
        scope = unkeyed_message_scope(self.source, node, options) if message else None
        if scope:
            text = self.completion_messages.get(scope, {}).get(node.id)
        if message and text is None:
            self.report(
                node.id,
                "EndSurvey",
                (f"Supply literal completion text under {scope} and {node.id}."
                 if scope else "Survey ends here; restore the Qualtrics library message separately"),
            )
        # An explicit default screen overrides a survey-wide redirect. A plain
        # inherited ending uses the survey setting and needs no override.
        overrides_default = advanced and (
            message or redirect_mode or options.get("SurveyTermination") == "DefaultMessage"
        )
        marker_redirect = redirect is not None or (
            (overrides_default or review_redirect) and completion_url(self.source.options.raw)
        )
        # An explicit end mode suppresses any inherited text. A reached message
        # needs a marker even at the natural end so Coopr can pin it on submit.
        marker_text = text is not None or (advanced and self.default_completion_text is not None)
        summary = exit_summary_mode(node)
        review = {}
        if summary == "review":
            raw = node.raw["Options"]
            body = None
            if "ConfirmMessage" in raw:
                body = self.completion_messages.get(raw["ConfirmMessageLibrary"], {}).get(raw["ConfirmMessage"])
                if body is None:
                    review["confirmation_missing"] = True
                    self.report(node.id, "ConfirmationMessage",
                                "Restore the response review message from the Qualtrics library.",
                                category="question_content")
            name = make_name("qsf_review", node.id, self.names)
            review["review_question"] = name
            review["review_edits"] = self.source.options.raw.get("BackButton") in (True, "true")
            self.field_windows.append((len(self.items), len(self.items)))
            self.items.append(SurveyMessage(
                question_name=name, question_text=body or "Review your responses before submitting."
            ))
            if guard:
                self.rules.append((name, guard))
        elif summary == "receipt":
            review["response_summary"] = True
        if self.quotas and node is self.quotas.final:
            self.quotas.finish(self)
        elif isinstance(self.quotas, (EntryQuotaPlan, ExitDrawPlan)):
            self.quotas.at_exit(self, node, guard)
        if (
            not self.keep_terminal_marker and not inactive_email and not summary and not flag and not marker_redirect
            and not marker_text and not review_redirect and not review_message and not scope
            and self.execution_flow.children
            and node is selected_single_child(self.execution_flow.children[-1])
        ):
            return
        name = make_name("qsf_terminate_flag" if flag else "qsf_end_survey", node.id, self.names)
        self.items.append(
            QuestionCompute(question_name=name, question_text=flag or "end", result_type="text")
        )
        if guard:
            self.rules.append((name, guard))
        ending = {"flow_id": node.id, "question": name, "skip_if": guard}
        ending.update(review)
        if inactive_email:
            ending["inactive_thank_you_email"] = True
        if scope:
            ending["completion_scope"] = scope
        if flag:
            ending["response_flag"] = flag
        if (node.raw.get("Options") or {}).get("IgnoreResponse") == "Yes":
            ending["discard_response"] = True
        if marker_text:
            ending["completion_text"] = text
        if review_message:
            ending["review_message"] = True
        if review_redirect:
            ending["review_redirect"] = True
        if marker_redirect:
            ending["redirect_url"] = redirect
        self.flow_endings.append(ending)

    def duration_branch(self, node, guard):
        """Snapshot the whole-attempt clock once at a duration screen."""
        def threshold(test):
            seconds = test.get("RightOperand")
            if (
                test.get("Type") == "Expression"
                and test.get("LogicType") == "EmbeddedField"
                and test.get("Operator") in ("LessThan", "LessThanOrEqual")
                and test.get("_HiddenExpression", False) is False
                and isinstance(seconds, str) and re.fullmatch(r"[0-9]{1,9}", seconds)
                and not test.keys() - {"Type", "LogicType", "LeftOperand", "Operator",
                                       "RightOperand", "_HiddenExpression", "Description"}
            ):
                return ("<=" if test["Operator"] == "LessThanOrEqual" else "<", int(seconds), test)
            return None

        comparison = boolean_expression(node.branch_logic, threshold, lambda *_: None)
        if not comparison:
            return None
        operator, seconds, test = comparison
        operand = test.get("LeftOperand")
        if operand != CLOCK:
            if guard or not seconds or not inferred_clock(self, node, test):
                return None
            self.assignments.append(dict(
                kind="inferred_duration_screen", flow_id=node.id, operand=operand,
                clock=CLOCK, operator=operator, seconds=seconds, exit_id=node.children[-1].id,
            ))
            self.report(
                node.id, "InferredDurationScreen",
                f"Inferred {CLOCK} for {operand} from its declaration and the speeder exit. "
                f"Confirm the {operator} {seconds} second rule before launch. "
                "It discards responses and excludes them from quotas.",
            )
        if self.elapsed_seconds_field is None:
            self.elapsed_seconds_field = make_name(
                "qsf_elapsed_seconds", "duration", self.scenario_field_names
            )
        name = make_name("qsf_duration", node.id, self.names)
        clock = "scenario." + self.elapsed_seconds_field
        self.items.append(QuestionCompute(
            question_name=name,
            question_text="{{ " + clock + " if scenario is defined and "
            + clock + " is integer and " + clock + " >= 0 else -1 }}",
        ))
        if guard:
            self.rules.append((name, guard))
        answer = "{{ " + name + ".answer }}"
        self.allocation_gates.append((name, answer + " < 0"))
        return f"{answer} {operator} {seconds}"

    def adjacent_field_branch(self, branch):
        """Fold a direct assignment only at its immediately following branch.

        An opaque service or library elsewhere in the flow prevents global
        field analysis. Nothing can intervene between these two root steps.
        """
        if self.scripted or not branch.branch_logic or self.source.flow.type != "root":
            return None
        siblings = self.source.flow.children
        previous = next((a for a, b in zip(siblings, siblings[1:]) if b is branch), None)
        if previous is None or previous.type != "embedded_data":
            return None
        values = initial_literals(previous)
        if (
            not values or not self.supports_positioned_literal(previous)
            or len(values) != len(previous.raw["EmbeddedData"])
            or len({key.casefold() for key in values}) != len(values)
            or any(k.casefold().startswith("q_") for k in values)
        ):
            return None
        reads = set()

        def compare(test):
            field = test.get("LeftOperand")
            operand = test.get("RightOperand")
            if (
                test.get("LogicType") != "EmbeddedField" or test.get("Type") != "Expression"
                or not isinstance(field, str) or field not in values
                or operand is not None and (
                    not isinstance(operand, str) or any(c in operand for c in "{}<>")
                )
            ):
                return None
            matches = matching_field_values(test, {values[field]})
            if matches is None:
                return None
            reads.add(field)
            return str(bool(matches))

        result = boolean_expression(branch.branch_logic, compare)
        if result and reads:
            self.assignments.append(dict(
                kind="adjacent_field_branch", flow_id=branch.id, source_id=previous.id,
                read_fields=sorted(reads), expression=result,
            ))
            return result
        return None

    def retry_condition(self, branch):
        """Read the last attempt of a contiguous series of identical retries.

        If an attempt was skipped, the same test that would trigger another
        attempt already failed. Keep that gate once around the entire test,
        so a retained answer cannot restart the series after a respondent edit.
        """
        if not self.retry_choices or self.scripted or len(branch.children) != 1:
            return None
        target = branch.children[0]
        if target.type not in ("block", "standard"):
            return None
        siblings = self.source.flow.children
        prior = next((a for a, b in zip(siblings, siblings[1:]) if b is branch), None)
        if prior is None:
            return None
        if prior.type == "branch":
            if id(prior) not in self.retry_chains or prior.branch_logic != branch.branch_logic:
                return None
            source = prior.children[0]
        elif prior.type == "randomizer" and prior.randomizer.present == 1 and self.plain_draw(prior):
            matches = [c for c in prior.children if c.block_id == target.block_id]
            if len(matches) != 1:
                return None
            source = matches[0]
        else:
            source = prior
        if source.block_id != target.block_id or source.type not in ("block", "standard"):
            return None
        visit = (source.block_id, source.id)
        choices = self.retry_choices.get(visit)
        if not choices or (prior.type != "branch" and any(self.referenced[q] != 1 for q in choices)):
            return None

        def selected(test):
            qid = test.get("QuestionID")
            if (
                test.get("Type") != "Expression" or test.get("LogicType") != "Question"
                or test.get("Operator") != "Selected" or test.get("RightOperand") not in (None, "")
                or test.get("QuestionIDFromLocator", qid) != qid
                or not isinstance(qid, str) or qid not in choices
                or not isinstance(test.get("ChoiceLocator"), str)
                or not test["ChoiceLocator"].startswith(f"q://{qid}/SelectableChoice/")
            ):
                return None
            _, show, answer = choices[qid]
            match = self.answer_test(test, answer, allow_missing=True)
            if match and show:
                return f"(({show}) and ({match}))"
            return match

        expr = boolean_expression(branch.branch_logic, selected)
        if not expr:
            return None
        self.retry_chains[id(branch)] = (
            *self.retry_chains.get(id(prior), (visit,)), (target.block_id, target.id)
        )
        skipped = next(iter(choices.values()))[0]
        return f"(not ({skipped}) and ({expr}))" if skipped else expr

    def visit_branch(self, node, guard, uncertain, position_test=None, *, exit_fields=None):
        # A root branch with no actions cannot change the path. A branch
        # inside a draw can still affect which alternatives are eligible.
        if (
            not node.children and node.raw.get("Flow") in (None, [])
            and node.branch_logic and not uncertain and not self.scripted
            and not _uses_quota(node.branch_logic)
            and not node.raw.keys() - {"Type", "FlowID", "Description", "BranchLogic", "Flow"}
            and any(node is child for child in self.source.flow.children)
        ):
            self.assignments.append(dict(kind="empty_branch", flow_id=node.id))
            return
        if self.entry_selection_tests and node.id in self.entry_selection_tests and not guard and not uncertain:
            expr = self.entry_selection_tests[node.id]
        elif (self.country_exits and node.id in self.country_exits
                and not guard and not uncertain and not position_test):
            exit_input = self.country_exits.pop(node.id)
            if code := exit_input["replacement_code"]:
                test = dict(node.branch_logic["0"]["0"], RightOperand=code)
                expr = self.condition_test(test, flow_branch=True)
            else:
                expr = "False"
                self.report(
                    node.id, "UnreachableCountryExit",
                    f"Country code {exit_input['literal']!r} cannot match a two-letter code. "
                    f"Exit {exit_input['end_flow_id']} is unreachable. Confirm the literal or "
                    "supply country_code_replacements before fielding.",
                )
        elif (self.branch_decisions and node.id in self.branch_decisions and not position_test and not uncertain
                and node.branch_logic == {"Type": "BooleanExpression"}):
            expr = str(self.branch_decisions.pop(node.id))
        elif (self.entry_country_screens and node.id in self.entry_country_screens
              and guard and not uncertain and not position_test
              and self.active_answer_branch is not None
              and self.active_answer_branch.id == self.entry_country_screens[node.id]["parent_flow_id"]):
            plan = self.entry_country_screens[node.id]
            # The length of assignments determines later draw names.
            self.inferred_country_screens.append(plan)
            self.report(
                node.id, "InferredCountryScreen",
                f"The draft applies the enclosing country test to {plan['exit_flow_id']} "
                f"despite the blank inner test. Known countries other than {plan['country_code']} "
                "are screened out. Confirm this before fielding with empty_branch_conditions.",
            )
            expr = "True"
        elif (self.repeated_followups and node.id in self.repeated_followups
              and guard and not uncertain and not position_test):
            plan = self.repeated_followups[node.id]
            self.assignments.append(plan)
            self.report(
                node.id, "RepeatedFollowup",
                "Treated an empty wrapper as transparent in a repeated sequence. "
                f"Confirm the final test on {plan['source_qid']} or supply empty_branch_conditions.",
            )
            expr = "True"
        elif (not guard and not uncertain and not position_test
              and (inactive := inactive_slider_test(self, node))):
            self.inactive_branch_sources.append(inactive)
            qid = inactive["qid"]
            for entry in self.unbound_sliders[qid]["prompts"]:
                if not entry["language"]:
                    for visit in inactive["prompt_visits"]:
                        self.inactive_slider_pipes[visit, entry["qid"]] = entry["token"]
            expr = "False"
            self.report(
                node.id, "InactiveSelection",
                f"{qid} has no numeric answer. {inactive['flag']} remains zero and its dependent "
                "messages cannot be reached. Review slider_sources before changing eligibility.",
            )
        elif position_test:
            expr = position_test
        elif self.quotas and not uncertain and _uses_quota(node.branch_logic):
            expr = self.quotas.branch(self, node, guard)
        else:
            # Rule inputs contain numeric values. The renderer also has the
            # submitted spelling, so capture it before testing a substring.
            # Stage copies until the entire branch condition has compiled.
            pending = {}
            if not guard and not uncertain:
                self.pending_numeric_searches = pending
            expr = self.branch_condition(
                node.branch_logic, branch_id=node.id,
                preceding=self.preceding_blocks.get((node.block_id, node.id), ()),
            )
            self.pending_numeric_searches = None
            if expr:
                for qid, name in pending.items():
                    source = self.numeric_pipe_sources[qid]
                    text = NumericalEntry(source).expression()
                    self.items.append(QuestionCompute(
                        question_name=name, question_text="{{ " + text + " | verbatim }}",
                        result_type="text",
                    ))
                    self.field_windows.append((len(self.items) - 1, len(self.items) - 1))
                    self.assignments.append(dict(
                        kind="numeric_entry_search", flow_id=node.id,
                        source_id=qid, source_question=source, question=name,
                    ))
        if not expr and not uncertain and node.branch_logic and not guard:
            expr = self.retry_condition(node)
        if not expr and not uncertain and node.branch_logic:
            expr = self.duration_branch(node, guard)
        if not expr and not uncertain:
            expr = self.adjacent_field_branch(node)
        enclosing = self.branch_domains
        outer_path = self.choice_path
        selection = (
            self.branch_selection(node.branch_logic)
            if self.has_repeats and expr and not uncertain else None
        )
        if selection:
            name, labels = selection
            required = expr
            if name in outer_path:
                allowed, parent = outer_path[name]
                labels = labels & allowed
                required = f"({parent}) and ({expr})"
            self.choice_path = {**outer_path, name: (labels, required)}
        outer_branch, outer_answers = self.active_answer_branch, self.branch_answers
        self.active_answer_branch, self.branch_answers = node, {}
        outer_pipes, self.branch_choice_pipes = self.branch_choice_pipes, {}
        self.branch_domains = enclosing.copy()
        local_draws = set()
        try:
            if expr and self.literal_writes:
                for field, domain in self.guaranteed_field_domains.items():
                    binding = self.fields.get(field)
                    if binding and binding[1] == domain:
                        name = binding[0]
                        self.branch_domains[name] = field_values_for_logic(
                            node.branch_logic,
                            field,
                            enclosing.get(name, domain),
                            other_tests_match=True,
                        )
            if not exit_fields:
                exit_fields = self.shuffled_exit_checks.get(id(node))
            root_screen = (
                len(node.children) == 2
                and node.children[-1].type == "end_survey"
                and any(node is step for step in self.execution_flow.children)
            )
            if not exit_fields and (isinstance(self.quotas, EntryQuotaPlan) or root_screen):
                # Preserve a fixed screening code just like one in a moving
                # group, unless the ordinary field compiler already binds it.
                values = self.exit_literals(node)
                if values and self.conditional_fields.isdisjoint(values):
                    exit_fields = values
            if not exit_fields and expr and not uncertain:
                exit_fields = self.paged_exit_literals(node)
            if expr and not uncertain and exit_fields:
                self.bind_exit_literals(node, exit_fields, exclude_when(guard, f"not ({expr})"))
                return
            if self.conditional_fields and self.visit_literal_branch(
                node, expr if not uncertain else None, guard, local_draws
            ):
                return
            if expr:
                guard = exclude_when(guard, f"not ({expr})")
            elif node.branch_logic:
                self.report(
                    node.id,
                    "BranchLogic",
                    "untranslated predicate; children included in the draft",
                )
                uncertain = uncertain or "Untranslated branch predicate"
            for child in node.children:
                if guard and not uncertain and self.image_calculations.bind(self, child, guard):
                    continue
                if (
                    child.type == "embedded_data"
                    and guard and not uncertain and self.literal_writes
                    and self.bind_branch_integers(child, guard, local_draws)
                ):
                    continue
                self.visit(child, guard, uncertain)
            self.image_calculations.remember(self, node, guard)
        finally:
            # A skipped branch supplies no draw. A later sibling must not
            # assume the integer exists, even if this visit populated it.
            self.optional_numeric_fields.difference_update(local_draws)
            for key in local_draws:
                self.fields.pop(key, None)
                self.numeric_fields.pop(key, None)
                self.positioned_fields.pop(key, None)
                self.guaranteed_field_domains.pop(key, None)
            self.branch_domains = enclosing
            self.choice_path = outer_path
            self.active_answer_branch, self.branch_answers = outer_branch, outer_answers
            self.branch_choice_pipes = outer_pipes

    def conditional_draw_arms(self, node, *, quota_reads=None):
        """Read each immediate arm's admission condition before entering its body."""
        if not self.plain_draw(node) or not any(
            c.type == "branch" for c in node.children
        ):
            return None
        arms, conditions = [], []
        for child in node.children:
            if child.type != "branch":
                arms.append(child)
                conditions.append("True")
                continue
            if not child.branch_logic or child.raw.keys() - {
                "Type",
                "FlowID",
                "Description",
                "Flow",
                "BranchLogic",
            }:
                return None
            if quota_reads is not None and self.quotas and _uses_quota(child.branch_logic):
                condition = self.quotas.condition(self, child, quota_reads)
            else:
                condition = self.branch_condition(
                    child.branch_logic, admission_id=child.id,
                    preceding=self.preceding_blocks.get((child.block_id, child.id), ()),
                )
            if not condition:
                return None
            conditions.append(condition)
            arms.append(
                replace(
                    child,
                    type="group",
                    branch_logic=None,
                    raw={
                        **{k: v for k, v in child.raw.items() if k != "BranchLogic"},
                        "Type": "Group",
                    },
                )
            )
        return replace(node, children=arms), conditions

    def common_branch_draw(self, node):
        result = self.conditional_draw_arms(node)
        if result and len(set(result[1])) == 1:
            return result[0], result[1][0]
        return None

    def selected_arm_steps(self, node, *, nested=False, inside_group=False):
        """Check an ordered arm without promoting its internal decisions to eligibility."""
        if node.type == "end_survey" and not node.children:
            if inside_group or (
                not self.scripted and _end_settings(self.source, node, quotas=bool(self.quotas or self.inactive_quotas))
            ):
                return [node]
            return []
        # Preserve each reached draw and its own reservation. Flattening
        # nested sets of exits would change exposure probabilities.
        if (
            node.type == "randomizer" and self.plain_draw(node) and not self.scripted
            and node.randomizer.present == 1 and len(node.children) >= 2
            and node.randomizer.evenly is not None
            and (not node.randomizer.evenly or self.allocation_scope)
            and all(child.type == "end_survey" and self.selected_arm_steps(child)
                    for child in node.children)
        ):
            return [node]
        # A full inner permutation remains one executable arm. Validate
        # branch inputs before selection, then compile each branch at its
        # actual position when the chosen shuffle runs.
        if (
            node.type == "randomizer" and len(node.children) > 1
            and node.randomizer.present == len(node.children)
            and self.full_draw_with_conditional_arms(node, [])
        ):
            return [node]
        if inside_group and id(node) in self.rotation_scores:
            return [node]
        decision = inside_group and node.type == "branch"
        if node.type != "group" and not decision:
            return block_arm_steps(
                node, self.blocks, self.allocation_scope, nested=nested,
                branch_draw=self.common_branch_draw,
            )
        allowed = {"Type", "FlowID", "Description", "Flow"}
        if decision:
            if not node.branch_logic:
                return []
            allowed.add("BranchLogic")
        if not node.children or node.raw.keys() - allowed:
            return []
        steps = []
        for child in node.children:
            members = self.selected_arm_steps(child, nested=True, inside_group=True)
            if not members or (steps and steps[-1].type == "end_survey"):
                return []
            steps.extend(members)
        # Keep the branch intact so visit_branch evaluates it at its actual
        # position, after the preceding blocks in this alternative.
        return [node] if decision else steps

    def visit_selected_steps(
        self, arm, steps, guard, exposure_skip, plans=None, *, exit_fields=None, position_tests=()
    ):
        """Keep answers local to an ordered alternative or a shuffled group."""
        prior_scores = self.rotation_bindings.copy()
        local = any(id(s) in self.arm_calculations for s in steps)
        if local:
            prior = self.fields, self.numeric_fields, self.positioned_fields
            self.fields, self.numeric_fields, self.positioned_fields = (d.copy() for d in prior)
        outer, answers = self.active_answer_branch, self.branch_answers
        self.active_answer_branch, self.branch_answers = replace(arm, children=steps), {}
        try:
            for step in steps:
                if plans and step.id in plans and step is plans[step.id][0]:
                    self.emit_treatment_draw(step, guard, plans)
                elif id(step) in self.arm_calculations:
                    if not emit_batch(self, self.arm_calculations[id(step)], guard, arm.id):
                        self.report(step.id, "EmbeddedData", "Missing local inputs for the selected arm")
                elif id(step) in self.rotation_scores:
                    if not self.bind_rotation_score(step, guard):
                        self.report(step.id, "EmbeddedData", "Unable to establish the selected score inputs")
                elif exit_fields and id(step) in exit_fields:
                    condition = next((expr for branch, expr in position_tests if branch is step), None)
                    self.visit_branch(step, guard, False, condition, exit_fields=exit_fields[id(step)])
                else:
                    start = len(self.assignments)
                    self.visit(step, guard, arm_guard=exposure_skip, position_tests=position_tests)
                    if step.type == "branch":
                        for assignment in self.assignments[start:]:
                            if (assignment.get("kind") == "conditional_literal_write"
                                    and assignment["branch_flow_id"] == step.id):
                                assignment["arm_flow_id"] = arm.id
        finally:
            self.active_answer_branch, self.branch_answers = outer, answers
            if local:
                self.fields, self.numeric_fields, self.positioned_fields = prior
            if any(id(step) in self.rotation_scores for step in steps):
                self.rotation_bindings = {
                    token: name for token, name in prior_scores.items()
                    if self.rotation_bindings.get(token) == name
                }

    def treatment_group_arms(self, node, writers, *, target):
        """Recognize one literal row at the beginning of each ordered block arm."""
        if len(node.children) < 2 or node.randomizer.present != 1 or self.scripted:
            return None
        fields, arms = [], []
        for group in node.children:
            if (
                group.type != "group"
                or len(group.children) < 2
                or group.children[0].type != "embedded_data"
            ):
                return None
            field, *children = group.children
            blocks = self.selected_arm_steps(replace(group, children=children))
            if not blocks:
                return None
            fields.append(field)
            arms.append(blocks)
        try:
            rows = treatment_rows(
                replace(node, children=fields), writers, target=target
            )
        except ValueError:
            return None
        if any("{" in value or "}" in value for row in rows for value in row.values()):
            return None
        return rows, arms

    @staticmethod
    def branch_field_steps(child):
        """Expose sequential field declarations without moving any step across a draw."""
        if child.type != "group" or child.raw.keys() - {"Type", "FlowID", "Description", "Flow"}:
            return [child]
        steps = [selected_single_child(c) for c in child.children]
        if not steps or not all(
            step.type == "embedded_data" or (
                step.type == "randomizer" and step.children
                and all(c.type == "embedded_data" for c in step.children)
            ) for step in steps
        ):
            return [child]
        return steps

    def coalesce_field_arms(self, node):
        """Keep independent writes in a group together as one draw alternative."""
        if not node.children:
            return node
        if (
            node.type == "randomizer" and self.plain_draw(node)
            and len(node.children) >= 2
            and node.randomizer.evenly is not None
            # Balanced pick-one groups retain their individual write IDs
            # and reservation metadata via pick_one_arm_fields.
            and (
                node.randomizer.present == len(node.children)
                or (node.randomizer.present == 1 and not node.randomizer.evenly)
            )
            and any(c.type == "group" for c in node.children)
            and all(c.type in ("group", "embedded_data") for c in node.children)
        ):
            arms = []
            for arm in node.children:
                if arm.type != "group":
                    arms.append(arm)
                    continue
                if not arm.children or arm.raw.keys() - {"Type", "FlowID", "Description", "Flow"}:
                    return node
                fields = []
                seen = set()
                for step in arm.children:
                    entries = step.raw.get("EmbeddedData")
                    if (
                        step.type != "embedded_data" or not isinstance(entries, list)
                        or not entries or not all(isinstance(f, dict) for f in entries)
                        or not self.supports_positioned_literal(step)
                    ):
                        return node
                    try:
                        row = literal_field_row(step, scenario_rows=False)
                    except ValueError:
                        return node
                    if seen.intersection(row):
                        return node
                    seen.update(row)
                    fields.extend(entries)
                # Use the group ID for the permutation. The parsed source
                # still records the individual declarations and their IDs.
                arms.append(replace(
                    arm, type="embedded_data", children=[],
                    raw={"Type": "EmbeddedData", "FlowID": arm.id, "EmbeddedData": fields},
                ))
            return replace(node, children=arms)
        children = [self.coalesce_field_arms(c) for c in node.children]
        if node.type == "branch":
            # A group is sequential here. Inside a randomizer, the same
            # group would be a single alternative and must stay together.
            children = [step for c in children for step in self.branch_field_steps(c)]
        if len(children) == len(node.children) and all(a is b for a, b in zip(children, node.children)):
            return node
        return replace(node, children=children)

    def grouped_field_write(self, node):
        """A group with one ordinary embedded-data write preserves its position."""
        if (
            node.type == "group"
            and self.literal_writes
            and not node.raw.keys() - {"Type", "FlowID", "Description", "Flow"}
            and len(node.children) == 1
        ):
            child = node.children[0]
            if (
                child.type == "embedded_data"
                and isinstance(child.raw.get("EmbeddedData"), list)
                and all(isinstance(f, dict) for f in child.raw["EmbeddedData"])
                and self.supports_positioned_literal(child)
            ):
                return child
        return node

    def pick_one_field_draw(self, node):
        """Validate the single write in each plain group, retaining the original arm IDs."""
        if (
            node.randomizer.evenly is None
            or node.randomizer.present != 1
            or not self.plain_draw(node)
            or not any(arm.type == "group" for arm in node.children)
        ):
            return node
        # Keep the original groups and IDs for reporting and fallback traversal.
        return replace(node, children=[self.grouped_field_write(c) for c in node.children])

    def random_integer_copies(self, children):
        """Pair a root integer draw with its only later, unchanged self-copy."""
        draws, copies = {}, {}
        if not self.literal_writes:
            return copies
        for index, child in enumerate(children):
            entries = child.raw.get("EmbeddedData")
            if (
                child.type != "embedded_data" or not isinstance(entries, list)
                or len(entries) != 1 or not isinstance(entries[0], dict)
                or child.raw.get("BranchLogic") or child.children
            ):
                continue
            entry = entries[0]
            key = entry.get("Field")
            if not isinstance(key, str) or self.writers[key] != 2:
                continue
            # Validate the generator in isolation, then prove its second
            # declaration simply forwards the same key and type.
            values = random_integer_fields(child, {key: 1})
            if values:
                draws[key] = index, entry.get("VariableType"), values
            elif (
                key in draws and entry.get("VariableType") == draws[key][1]
                and self.supports_positioned_literal(child)
                and initial_literals(child, branch=True)
            ):
                match = BRANCH_PIPE.fullmatch(entry["Value"])
                if match and match[2] and self.field_key(match[2]) == key:
                    copies[draws[key][0]] = index, draws[key][2]
        return copies

    def bind_rescaled_scores(self, first, second):
        """Preserve both score snapshots and bind later reads to the second."""
        values = []
        for node in (first, second):
            if (
                node.type != "embedded_data" or node.raw.get("BranchLogic")
                or not isinstance(node.raw.get("EmbeddedData"), list)
                or not all(isinstance(row, dict) for row in node.raw["EmbeddedData"])
                or not self.supports_positioned_literal(node)
            ):
                return False
            writers = writer_counts(node)
            if not writers or any(
                n != 1 or self.writers[k] != 2 or self.writer_spellings[k.casefold()] != 2
                for k, n in writers.items()
            ):
                return False
            values.append(numeric_field_values(node, writers))
        result = score_percentages(self, *values)
        if not result:
            return False
        initial, tables, bounds = result
        self.bind_positioned_literals(first, values[0], calculations=initial)
        inputs = {k: self.fields[k][0] for k in initial}
        calculated = {
            k: (f"{json.dumps(table)}[{inputs[k]}.answer]", set(table.values()))
            for k, table in tables.items()
        }
        self.bind_positioned_literals(second, values[1], calculations=calculated)
        self.assignments[-1].update(score_ranges=bounds, field_inputs=inputs)
        for key, (_, domain) in calculated.items():
            self.guaranteed_field_domains[key] = domain
        return True

    def visit_root(self, root):
        # A direct root write replaces incoming values. Guarded arms can leave
        # those values intact, so nested draws still use the full writer count.
        writers = self.writers.copy()
        prefix = []
        constants = {}
        root_children = []
        for child in root.children:
            node = self.grouped_field_write(selected_single_child(child))
            # A plain root group of declarations is sequential. Preserve all
            # write positions and never lift a declaration out of a draw or branch.
            if (
                self.literal_writes and node.type == "group" and node.children
                and not node.raw.keys() - {"Type", "FlowID", "Description", "Flow"}
                and all(c.type == "embedded_data" for c in node.children)
            ):
                root_children.extend(node.children)
            else:
                root_children.append(node)
        for child in root_children:
            values = initial_literals(child, writers)
            # An authored script can update embedded data between questions.
            if values is None or (values and self.scripted):
                break
            if not self.scripted:
                writers.subtract(recipient_inputs(child))
            prefix.append((child, values))
            constants.update(values)

        children = root_children[len(prefix) :]
        draw = children[0] if children else None
        rows = arms = writes = last_field = None
        if (
            draw
            and draw.type == "randomizer"
            and (
                draw.randomizer.evenly is True
                or (self.attach_random_rows and draw.randomizer.evenly is False)
            )
            and not draw.raw.get("BranchLogic")
        ):
            try:
                rows = treatment_rows(
                    self.pick_one_field_draw(draw),
                    self.draw_writers(draw, writers),
                    target="scenario",
                    allow_sparse=self.literal_writes,
                )
            except ValueError:
                grouped = self.treatment_group_arms(draw, writers, target="scenario")
                if grouped:
                    rows, arms = grouped

        if (
            draw
            and draw.type == "randomizer"
            and self.attach_random_rows
            and not self.scripted
        ):
            writes = shuffled_field_writes(draw, writers)
            if writes:
                candidates = list(writes.values())
                names = candidates[0].keys()
                if all(r.keys() == names for r in candidates) and all(
                    name.isidentifier()
                    and not name.startswith("_")
                    and name not in {"agent", "scenario", "model", "shared_state"}
                    for name in names
                ):
                    rows = candidates
                    last_field = make_name("qsf_last_write", draw.id, set(self.writers))

        if constants or rows:
            combined = [constants | row for row in rows] if rows else [constants]
            if last_field:
                for row, flow_id in zip(combined, writes, strict=True):
                    row[last_field] = flow_id
            if arms:
                # Distinct alternatives can have identical authored field values.
                # Carry the selected arm on the same row as those values.
                arm_field = make_name("qsf_arm_index", draw.id, set(self.writers))
                for index, row in enumerate(combined):
                    row[arm_field] = str(index)
            self.scenario_field_names.update(key for row in combined for key in row)
            self.names.update(key for row in combined for key in row)
            self.scenario_list = ScenarioList([Scenario(row) for row in combined])
            self.scenario_list_method = "single_scenario"
            if rows:
                self.scenario_list_method = (
                    "balanced"
                    if draw.randomizer.evenly and not last_field
                    else "randomize"
                )
        routing, quality_reads, display_inputs, branch_inputs = (
            self.routing_fields(root) if self.literal_writes else (set(), {}, set(), set())
        )
        for i, step in enumerate(root.children):
            section = self.panel_sections.get(id(step))
            if self.literal_writes and section and section[2]:
                self.panel_prompts, self.panel_inputs_for_prompts = panel_fragments(
                    self, root.children[i + 2:], routing
                )
        service_inputs = service_routing_inputs(
            root, routing - quality_reads.keys(), self.writer_spellings, prompt_keys=self.prompt_keys
        ) if routing else {}
        for _, dependencies, _, _ in service_inputs.values():
            routing.update(dependencies)
        implicit, ordered_scores = quality_sources(
            quality_reads, self.writer_spellings, self.source.options.raw
        )
        if implicit:
            self.bind_quality_inputs(root, implicit, options=implicit)
        self.recipient_writes = {}
        recipient_draws = {}
        if self.literal_writes:
            declared = set()
            for node in root_children:
                declared.update(recipient_inputs(node))
                parsed = recipient_calculations(node)
                split = None if parsed else recipient_integer_fields(node, self.writers, self.writer_spellings)
                if split:
                    parsed, split = split
                if not parsed or not self.supports_positioned_literal(node):
                    continue
                _, calculations = parsed
                sources = {source for calc in calculations.values() for source in calc.columns}
                if sources <= declared and all(
                    self.writer_spellings[k.casefold()] == 1 for k in sources | calculations.keys()
                ):
                    self.recipient_writes[node.id] = parsed
                    if split:
                        recipient_draws[node.id] = split
                    routing.update(sources)
        prompts = set()
        if self.literal_writes:
            # A contact-list column can be used without a Flow declaration.
            # Do not infer fields from archived questions or from text in an
            # assignment, where a missing dependency must still fail review.
            prompts = {
                key for qid, count in self.question_placements.items() if count
                for match in PROMPT_FIELD.finditer(str(self.raw.get(qid, {}).get("QuestionText") or ""))
                if match[1] and (key := prompt_field_key(match[1]))
            }
            labels_from_quotas = (
                confirmed_quota_labels(self.quotas.definitions)
                if isinstance(self.quotas, (DirectQuotaPlan, EntryQuotaPlan)) else set()
            )
            external = contact_fields(
                self.source.flow, routing | prompts, quota_labels=labels_from_quotas - prompts
            )
            distinct = distinct_routing_inputs(
                self.source.flow, routing | prompts, display_inputs - prompts, branch_inputs - prompts
            )
            external.extend(sorted(distinct))
            if external:
                self.scenario_field_names.update(external)
                self.names.update(external)
                self.bind_recipient_fields(root, external, inferred=True)
                nearby = similar_contact_names(external, self.writers)
                if nearby:
                    self.assignments[-1]["similar_fields"] = nearby
                if distinct:
                    self.assignments[-1]["distinct_spellings"] = distinct
                    self.report(
                        root.id, "EmbeddedData", "Routing tests read different field spellings "
                        "separately. The undeclared spelling is blank unless supplied by scenario. "
                        "Check distinct_spellings before deployment.",
                    )
                self.report(
                    root.id, "PipedText" if prompts.intersection(external) else "EmbeddedData",
                    "Undeclared embedded fields use contact-list scenario columns. "
                    "Verify the exact names and supply values before deployment.",
                )
        inputs = {
            key for key in routing | prompts
            if key.isidentifier() and not key.startswith(("_", "Q_"))
        }
        if self.conditional_panel:
            inputs.update(self.conditional_panel.inputs)
        # Only resolve spaced names against exact declarations. In particular
        # do not invent a contact column from an encoded prompt token.
        spaced_inputs = {
            key for token in routing | prompts
            if (key := self.field_key(token)) in self.writers
            and " " in key and recipient_label(key)
        }
        spellings = self.writer_spellings
        fallback_keys = self.recipient_answer_defaults(root_children, inputs, spellings)
        if self.literal_writes:
            fallback_keys.update(self.guarded_recipient_inputs(root_children, inputs))

        panel_copies, replaced = self.ordered_panel_inputs(root_children, inputs)
        inputs.update(key for _, key in panel_copies.values())
        fallback_keys.update(replaced)

        def routed_inputs(node):
            return [
                key
                for key in recipient_inputs(node, include_self_pipes=True)
                if (key in inputs and (spellings[key.casefold()] == 1 or key in fallback_keys))
                or (key in spaced_inputs and spellings[key.casefold()] == 1)
            ]

        for node, values in prefix:
            if values:
                self.bind_scenario_fields(node, [values])
            quality = list(quality_inputs(node, routing, spellings, ordered_scores))
            if quality:
                self.bind_quality_inputs(node, quality)
            recipients = routed_inputs(node)
            if recipients:
                self.bind_recipient_fields(node, recipients)
            numeric = list(numeric_recipient_inputs(node, routing, spellings))
            if numeric:
                self.bind_numeric_recipients(node, numeric)
            bound = len(values) + len(recipients) + len(quality) + len(numeric)
            if not bound or bound != len(node.raw["EmbeddedData"]):
                self.report(
                    node.id, "EmbeddedData", "recipient fields require external inputs"
                )
        if rows:
            assignment = self.bind_scenario_fields(draw, rows)
            assignment["randomizer"] = True
            if last_field:
                assignment.update(
                    self.shuffled_writes(draw, writes, last_field=last_field)
                )
            if arms:
                name = make_name("qsf_assignment", draw.id, self.names)
                self.items.append(
                    QuestionCompute(
                        question_name=name,
                        question_text="{{ scenario[" + repr(arm_field) + "] }}",
                        result_type="text",
                    )
                )
                self.allocation_gates.append(
                    (
                        name,
                        "{{ "
                        + name
                        + ".answer }} not in "
                        + repr([str(i) for i in range(len(rows))]),
                    )
                )
                assignment.update(
                    question=name,
                    arm_index_field=arm_field,
                    alternatives=self.selected_blocks(draw, arms, name, None, rows),
                )
            children = children[1:]
        locations = {}
        mixed_defaults, sums, score_defaults = {}, {}, {}
        if self.literal_writes:
            # Analyze the remaining literal writes without treating an
            # adjacent location copy as an unknown calculation.
            for i, child in enumerate(children):
                columns = dict(location_aliases(child, inputs, spellings, routing))
                if columns:
                    remaining = [
                        entry for entry in child.raw["EmbeddedData"]
                        if not isinstance(entry, dict) or entry.get("Field") not in columns
                    ]
                    children[i] = replace(child, raw={**child.raw, "EmbeddedData": remaining})
                    locations[i] = columns
            mixed_defaults, sums = self.counter_declarations(children, spellings)
            self.conditional_fields, score_defaults = self.conditional_literal_fields(
                children, spellings, mixed_defaults
            )
            self.prepare_branch_recipients(children)
            if self.conditional_panel:
                self.conditional_fields.update(self.conditional_panel.targets)
                self.branch_recipients.update(self.conditional_panel.recipients)
            self.conditional_fields.update(fallback_keys)
            if self.has_repeats:
                self.quiz_attempts = shuffled_quizzes(self, children)
            self.routing_inputs = {
                key for key in routing if self.writers[key] == spellings[key.casefold()] == 1
            }
            self.ordered_literals = self.ordered_routing_literals(children, routing, spellings)
            self.ordered_literals.update(sums.values())
        defaults, subsets = (
            self.root_subset_writes(children, spellings)
            if self.literal_writes and self.allocation_scope
            else ({}, {})
        )
        copies = self.random_integer_copies(children)
        if self.literal_writes:
            self.exit_integers = exit_integer_fields(children, self.writers, self.writer_spellings)
        preserved = set()
        incoming = self.before_draw_inputs(children, routing) if routing else {}
        if self.literal_writes and self.conditional_fields:
            self.bind_early_draw_inputs(root, children)
        self.budget_math = BudgetMath(self, children)
        ordered = iter(enumerate(children))
        for index, child in ordered:
            if id(child) in self.exit_integers:
                self.bind_random_integer_fields(child, self.exit_integers[id(child)])
                continue
            if id(child) in self.response_copies:
                # A copy is a new name for the original code. Expose it
                # only from the write onward and never draw a second code.
                key = self.response_copies[id(child)]
                self.fields[key] = self.response_id_name, set()
                self.positioned_fields[key] = self.response_id_name
                continue
            if bind_moderated_text(self, child):
                continue
            if self.budget_math.visit(child):
                continue
            if index == len(children) - 1 and save_visit_prompts(self, child):
                continue
            if self.image_calculations.bind(self, child):
                continue
            if (child.type == "embedded_data" and index + 1 < len(children)
                    and children[index + 1].type == "randomizer" and index not in locations
                    and compile_ordinal_groups(self, child, children[index + 1])):
                next(ordered)
                continue
            # A later date assignment could run after a midnight rollover.
            if self.literal_writes and index == 0 and child is root.children[0] and self.bind_start_date(child):
                continue
            if (
                self.literal_writes and index + 1 < len(children)
                and index not in locations and index + 1 not in locations
                and self.bind_rescaled_scores(child, children[index + 1])
            ):
                next(ordered)
                continue
            if id(child) in service_inputs and self.bind_service_inputs(child, *service_inputs[id(child)]):
                if index + 1 < len(children):
                    self.guard_service_prompts(children[index + 1], self.assignments[-1])
                continue
            if index in locations:
                columns = {
                    key: self.location_column(kind, child.id)
                    for key, kind in locations[index].items()
                }
                self.bind_recipient_fields(child, columns, location_columns=columns)
                if not child.raw["EmbeddedData"]:
                    continue
            if self.literal_writes and id(child) in self.panel_sections:
                self.bind_panel_section(child)
                continue
            if self.literal_writes and id(child) in self.panel_inputs:
                self.bind_panel_input(child, routing)
                continue
            if (
                self.literal_writes and index + 1 < len(children)
                and self.superseded_declaration(child, children[index + 1], spellings)
            ):
                writers.subtract(writer_counts(child))
                self.assignments.append(dict(
                    kind="superseded_declaration", flow_id=child.id,
                    overwritten_by=children[index + 1].id,
                    source_fields=list(writer_counts(child)),
                ))
                continue
            if index in preserved:
                continue
            if self.conditional_fields and (count := grouped_row_count(self, child)):
                key, previous, expression, domain, checks = count
                name = make_name(f"qsf_{key}", child.id, self.names)
                self.items.append(QuestionCompute(
                    question_name=name, result_type="text", question_text="{{ " + expression + " }}",
                ))
                self.field_windows.append((len(self.items) - 1, len(self.items) - 1))
                self.fields[key] = name, domain
                self.positioned_fields[key] = name
                self.guaranteed_field_domains[key] = domain
                self.assignments.append(dict(
                    kind="numeric_row_count", flow_id=child.id, fields={key: name},
                    field_inputs={key: previous}, checks=checks,
                ))
                continue
            if id(child) in self.rotation_scores and self.bind_rotation_score(child, None):
                continue
            if self.allocation_scope and id(child) not in self.quiz_attempts:
                series = series_score(self, children, index)
                if series:
                    self.save_rotation_score(child, None, *series)
                    if child.type == "embedded_data":
                        continue
            if index in score_defaults:
                values = score_defaults[index]
                if id(child) in self.quiz_attempts and self.bind_quiz_attempt(child):
                    continue
                # Resolve every category at the original read, before a
                # following branch can change either the grade or the field.
                if all(
                    key in self.conditional_fields or self.writers[key] == 1 for key in values
                ):
                    if all(value.startswith("$e{") for value in values.values()):
                        if self.bind_arithmetic(child, values):
                            continue
                    elif compiled := compile_calculations(self, values, writer_counts(child)):
                        self.bind_positioned_literals(child, values, calculations=compiled[0])
                        continue
                self.invalidate_conditional_fields(values)
            if index in sums:
                # A total can replace its initial value only after every
                # operand was resolved. Never leave a stale default in scope.
                key = sums[index]
                if self.bind_computed_fields(child, overwrite=key):
                    continue
                self.fields.pop(key, None)
                self.positioned_fields.pop(key, None)
                self.guaranteed_field_domains.pop(key, None)
            if index in mixed_defaults:
                literals = mixed_defaults[index][1]
                if all(self.writers[k] == 1 or k in self.conditional_fields or k in self.ordered_literals
                       for k in literals):
                    self.bind_random_integer_fields(child, mixed_defaults[index])
                    continue
                self.invalidate_conditional_fields(literals)
            if index in copies:
                later, values = copies[index]
                self.bind_random_integer_fields(child, values, preserved_by=children[later].id)
                preserved.add(later)
                continue
            if child.type == "branch" and (length := stratified_prompts(self, children, index)):
                for _ in range(length - 1):
                    next(ordered)
                continue
            if compile_literal_rounds(self, child) or compile_repeated_literals(self, child):
                continue
            if compile_display_rounds(self, child) or compile_unseen_rounds(self, child):
                continue
            if index + 1 < len(children) and compile_distinct_rounds(
                self, child, children[index + 1]
            ):
                next(ordered)
                continue
            if self.known_entry_fields and self.visit_default_treatment(child, writers):
                continue
            if index in subsets:
                self.bind_subset_group(child, *subsets[index])
                continue
            # Recognizing an alias for branching does not translate other
            # uses (e.g. exporting a location name). Retain the source write
            # and its diagnostics for the ordinary embedded-data pass.
            if routing and child.type == "embedded_data":
                self.country_aliases.update(country_aliases(child, routing, spellings))
            quality = list(quality_inputs(child, routing, spellings, ordered_scores))
            numeric = list(numeric_recipient_inputs(child, routing, spellings))
            if quality or numeric:
                if quality:
                    self.bind_quality_inputs(child, quality)
                if numeric:
                    self.bind_numeric_recipients(child, numeric)
                remaining = [
                    entry for entry in child.raw["EmbeddedData"]
                    if not isinstance(entry, dict) or entry.get("Field") not in quality + numeric
                ]
                if not remaining:
                    continue
                child = replace(child, raw={**child.raw, "EmbeddedData": remaining})
            if child.id in recipient_draws:
                values, other = recipient_draws[child.id]
                self.bind_random_integer_fields(child, values)
                child = other
            if (
                self.literal_writes and child.type == "embedded_data"
                and not random_integer_fields(child, self.writers)
            ):
                if self.bind_rounded_draws(child):
                    continue
                if self.bind_scores_and_draws(child) or self.bind_score_exports(child):
                    continue
                split = independent_integer_fields(child, self.writers, spellings)
                if split:
                    values, declarations = split
                    self.bind_random_integer_fields(child, values)
                    child = declarations
            recipients = routed_inputs(child) if inputs or spaced_inputs else []
            if recipients and random_integer_fields(child, self.writers) is None:
                # Bind these inputs when the declaration executes. Its other
                # entries still go through the ordinary embedded-data handlers.
                self.bind_recipient_fields(child, recipients)
                writers.subtract(recipients)
                remaining = [
                    entry
                    for entry in child.raw["EmbeddedData"]
                    if not isinstance(entry, dict)
                    or entry.get("Field") not in recipients
                ]
                if not remaining:
                    continue
                child = replace(child, raw={**child.raw, "EmbeddedData": remaining})
            if id(child) in panel_copies:
                values, source = panel_copies[id(child)]
                if source in self.recipient_fields and source in self.fields:
                    reader = self.fields[source][0]
                    expressions = {next(iter(values)): reader + ".answer"}
                    self.bind_positioned_literals(child, values, pipes=(expressions, {source: reader}, {}))
                    self.assignments[-1].update(kind="recipient_copy", field_inputs={source: reader})
                    continue
            if child.id in self.recipient_writes and self.bind_recipient_calculations(child):
                continue
            values = defaults.get(index) or (
                initial_literals(child, writers) if self.literal_writes else None
            )
            if (
                not values and child.type == "embedded_data"
                and (self.conditional_fields or self.stratified_fields)
            ):
                # A root default may share a declaration with ordinary constants.
                literals = initial_literals(child)
                if literals and all(
                    key in self.conditional_fields
                    or key in self.stratified_fields
                    or key in self.ordered_literals
                    or self.writers[key] == 1
                    for key in literals
                ):
                    values = literals
                elif literals:
                    # An unbound joint declaration could have supplied the
                    # default. Never substitute an empty fallback in its place.
                    self.invalidate_conditional_fields(literals)
            if (
                not values and self.literal_writes and isinstance(self.quotas, EntryQuotaPlan)
                and index + 2 == len(children) and children[-1] is self.quotas.final
                and _end_settings(self.source, children[-1], quotas=True)
            ):
                # Other writes may be confined to earlier stops. This final
                # assignment still runs on every normal completion.
                values = self.exit_row(child, children[-1])
            if values and self.supports_positioned_literal(child):
                self.bind_positioned_literals(child, values)
                self.recipient_fields.difference_update(values)
            elif not (
                self.literal_writes
                and child.type == "embedded_data"
                and (
                    self.bind_computed_fields(child)
                    or self.bind_routing_literals(child)
                )
            ):
                early = incoming.get(index, {})
                if early:
                    self.bind_recipient_fields(child, sorted(early))
                    self.assignments[-1].update(kind="pre_draw_scenario_input", replaced_by=early)
                    self.report(
                        child.id, "EmbeddedData",
                        "Display logic reads a field before its first random assignment. "
                        "Check the incoming scenario value, which defaults to blank.",
                    )
                self.visit(child, root_writers=writers)
                # Scope these readers to the earlier block. Even if the draw
                # fails to compile, no later question may see a stale input.
                for key in early:
                    self.recipient_fields.discard(key)
                    self.fields.pop(key, None)
                    self.positioned_fields.pop(key, None)
            if not self.scripted:
                writers.subtract(recipient_inputs(child))

    def bind_early_draw_inputs(self, root, children):
        """A draw in one branch can read a field first assigned in a later branch."""
        if not self.allocation_scope or not self.closed_inventory:
            return
        later, inputs = {}, {}
        for child in reversed(children):
            if child.type != "branch":
                continue
            for draw in child.children:
                if not (
                    draw.type == "randomizer" and draw.randomizer.evenly
                    and self.complete_draw_fields(draw, allow_field_pipes=True)
                    and draw.id
                ):
                    continue
                for arm in draw.children:
                    for entry in arm.raw["EmbeddedData"]:
                        for match in BRANCH_PIPE.finditer(entry["Value"]):
                            key = match[2]
                            if key in later:
                                inputs.setdefault(id(draw), {})[key] = later[key]
            for write in child.children:
                for key in initial_literals(write) or {}:
                    if (
                        write.id and key in self.conditional_fields and self.supports_positioned_literal(write)
                        and self.writers[key] == self.writer_spellings[key.casefold()] == 1
                    ):
                        later[key] = write.id
        if not inputs:
            return
        # Match the exact spelling. Never substitute a similarly named field
        # or the future literal. The incoming scenario defaults to blank.
        fields = {k: v for values in inputs.values() for k, v in values.items()}
        reserved = {k.strip().casefold() for k in self.writers if k not in fields}
        keys = contact_fields(replace(root, children=[]), {
            key for key in fields if key not in self.fields and key.casefold() not in reserved
        })
        if not keys:
            return
        self.bind_recipient_fields(root, keys)
        self.piped_text_fields.update(keys)
        self.assignments[-1].update(
            kind="pre_branch_scenario_input", replaced_by={k: fields[k] for k in keys}
        )
        for draw, sources in inputs.items():
            self.incoming_draw_answers[draw] = {k: self.fields[k] for k in keys if k in sources}
        self.report(
            root.id, "EmbeddedData",
            "A guarded draw reads a field before its first conditional write. "
            "Supply the incoming scenario value if it should not be blank.",
        )

    def before_draw_inputs(self, children, routing):
        """Find ordinary display tests before a complete root treatment assignment."""
        if not self.closed_inventory or not any(c.type == "randomizer" for c in children):
            return {}
        incoming = {}
        reads = defaultdict(set)
        for index, node in enumerate(children):
            if node.type in ("block", "standard") and node.block_id in self.blocks:
                for element in self.blocks[node.block_id].elements:
                    raw = self.raw.get(element.question_id, {})
                    logic = raw.get("DisplayLogic")
                    if not isinstance(logic, dict) or raw.get("InPageDisplayLogic"):
                        continue
                    for group in logic.values():
                        if not isinstance(group, dict):
                            continue
                        for term in group.values():
                            if (
                                isinstance(term, dict) and term.get("LogicType") == "EmbeddedField"
                                and isinstance(key := term.get("LeftOperand"), str)
                                and key in routing and key not in self.fields
                                and term.get("Operator") in ("EqualTo", "NotEqualTo", "Empty", "NotEmpty")
                            ):
                                reads[key].add(index)
            elif reads and node.type == "randomizer" and node.id:
                keys = self.complete_draw_fields(node) & reads.keys()
                if not keys:
                    continue
                # All declarations must belong to this draw. Apply the same
                # reserved-name and external-writer checks as contact inputs.
                outside = replace(
                    self.source.flow,
                    children=[c for c in self.source.flow.children if c is not node],
                )
                for key in contact_fields(outside, keys):
                    if self.writer_spellings[key.casefold()] != len(node.children):
                        continue
                    for position in reads[key]:
                        incoming.setdefault(position, {})[key] = node.id
        return incoming

    def ordered_panel_inputs(self, children, inputs):
        """Find direct copies and branch reads before an unconditional replacement."""
        copies, replaced = {}, set()
        if not self.literal_writes:
            return copies, replaced
        declared = set()
        read = set()
        if isinstance(self.quotas, DirectQuotaPlan):
            # An automatic quota can read the incoming value before the
            # unconditional replacement, even without a separate flow branch.
            read.update(
                field for data in self.quotas.definitions.values()
                if data["QuotaAction"] == "EndCurrentSurvey"
                for group in data["Logic"].values() if isinstance(group, dict)
                for term in group.values() if isinstance(term, dict)
                and term.get("LogicType") == "EmbeddedField"
                and isinstance(field := term.get("LeftOperand"), str) and field in inputs
            )
        for node in children:
            if node.type == "branch" and isinstance(node.branch_logic, dict):
                read.update(
                    key for group in node.branch_logic.values() if isinstance(group, dict)
                    for test in group.values()
                    if isinstance(test, dict) and test.get("LogicType") == "EmbeddedField"
                    and isinstance(key := test.get("LeftOperand"), str) and key in declared
                )
            if node.type != "embedded_data":
                continue
            declared.update(recipient_inputs(node))
            values = initial_literals(node, field_pipes=True)
            if (not declared or not values or len(node.raw["EmbeddedData"]) != 1
                    or not self.supports_positioned_literal(node)):
                continue
            key, value = next(iter(values.items()))
            count = self.writer_spellings[key.casefold()]
            ref = BRANCH_PIPE.fullmatch(value)
            if ref and ref[2] in declared and key in inputs:
                # Only a unique earlier input can supply the copied text.
                source = ref[2]
                if (source.isidentifier() and not source.startswith(("_", "Q_"))
                        and self.writer_spellings[source.casefold()] == count == 1):
                    copies[id(node)] = (values, source)
            elif key in declared and key in read and self.writers[key] == count == 2 and initial_literals(node):
                # Keep the original panel value for the earlier decision.
                replaced.add(key)
        return copies, replaced

    def guarded_recipient_inputs(self, children, inputs):
        """Preserve incoming text until a known branch assigns a new value."""
        declared = set()
        writes = Counter()
        for index, node in enumerate(children):
            if node.type == "embedded_data":
                declared.update(recipient_inputs(node))
                continue
            if (
                node.type != "branch" or not node.branch_logic
                or node.raw.keys() - {"Type", "FlowID", "Description", "BranchLogic", "Flow"}
            ):
                continue
            for child in node.children:
                if child.type == "end_survey":
                    break
                values = initial_literals(child, branch=True)
                if not values or not self.supports_positioned_literal(child):
                    continue
                if all("{" not in v for v in values.values()):
                    writes.update(values.keys() & declared)
                    continue
                # A direct copy from an earlier required text field can replace
                # the incoming value. Optional or gated prompts need a proof
                # that the copy and the prompt have identical visibility.
                if not index or len(values) != 1 or child is not node.children[0]:
                    continue
                key, value = next(iter(values.items()))
                ref = BRANCH_PIPE.fullmatch(value)
                prior = children[index - 1]
                if not ref or not ref[1] or key not in declared or prior.type not in ("block", "standard"):
                    continue
                source = self.questions.get(ref[1])
                block = self.blocks.get(prior.block_id)
                if (
                    source and block and self.question_placements[ref[1]] == 1
                    and any(e.question_id == ref[1] for e in block.elements)
                    and source.validation and source.validation.force_response
                    and self.raw[ref[1]].get("QuestionType") == "TE"
                    and self.raw[ref[1]].get("Selector") in ("SL", "ML")
                    and not self.raw[ref[1]].get("DisplayLogic")
                ):
                    writes[key] += 1
        return {
            key for key in inputs & declared
            if writes[key] and writes[key] + 1 == self.writers[key] == self.writer_spellings[key.casefold()]
        }

    def recipient_answer_defaults(self, children, inputs, spellings):
        """Recognize a declared scenario value filled in by an empty-field branch."""
        declared, defaults = set(), set()
        for index, node in enumerate(children):
            if node.type == "embedded_data":
                declared.update(recipient_inputs(node))
                continue
            if (
                node.type != "branch" or len(node.children) not in (1, 2)
                or node.raw.keys() - {"Type", "FlowID", "Description", "BranchLogic", "Flow"}
            ):
                continue
            separate = len(node.children) == 1
            if separate and index == 0:
                continue
            block = children[index - 1] if separate else node.children[0]
            write = node.children[-1]
            values = initial_literals(write, branch=True)
            if (
                block.type not in ("standard", "block") or not values or len(values) != 1
                or not self.supports_positioned_literal(write)
                or len(write.raw["EmbeddedData"]) != 1
            ):
                continue
            key, value = next(iter(values.items()))
            if key not in declared or key not in inputs or spellings[key.casefold()] != 2:
                continue
            pipe = BRANCH_PIPE.fullmatch(value)
            if not pipe or not pipe[1]:
                continue

            def is_empty(test):
                if (
                    test.get("Type") == "Expression" and test.get("LogicType") == "EmbeddedField"
                    and test.get("LeftOperand") == key and test.get("Operator") == "Empty"
                    and test.get("RightOperand") in (None, "")
                    and test.get("_HiddenExpression") in (None, False)
                    and not test.keys() - {"LogicType", "Type", "LeftOperand", "RightOperand",
                                           "Operator", "Description", "_HiddenExpression"}
                ):
                    return "empty"

            if boolean_expression(node.branch_logic, is_empty) != "empty":
                continue
            if not self.single_text_prompt(block, pipe[1], separate=separate):
                continue
            if separate:
                # A standalone prompt followed by a copy is equivalent only
                # if they test the same incoming value with no step between.
                display = self.raw[pipe[1]].get("DisplayLogic")
                if boolean_expression(display, is_empty) != "empty":
                    continue
                self.recipient_prompt_copies[id(write)] = pipe[1]
            defaults.add(key)
        return defaults

    def single_text_prompt(self, node, qid, *, separate=False):
        """Check the one text entry whose answer can supply the missing field."""
        block = self.blocks.get(node.block_id)
        question = self.raw.get(qid) or {}
        if not block or self.question_placements[qid] != 1 or len(block.elements) != 1:
            return False
        element = block.elements[0]
        options = block.raw.get("Options") or {}
        validation = (question.get("Validation") or {}).get("Settings") or {}
        return (
            element.question_id == qid and not skip_statements(element)
            and not node.raw.get("Autofill")
            and options.get("RandomizeQuestions") in (None, False, "false")
            and options.get("Looping") in (None, False, "false", "None")
            and not options.get("LoopingOptions")
            and question.get("QuestionType") == "TE" and question.get("Selector") == "SL"
            and validation.get("Type") in (None, "None")
            and (separate or not question.get("DisplayLogic"))
            and not question.get("InPageDisplayLogic") and not question.get("SkipLogic")
        )

    def visit_default_treatment(self, branch, writers):
        """Draw a tuple only when its incoming condition field is empty."""
        if (
            branch.type != "branch"
            or len(branch.children) != 1
            or branch.raw.keys()
            - {"Type", "FlowID", "Flow", "Description", "BranchLogic"}
        ):
            return False
        draw = branch.children[0]
        if (
            draw.type != "randomizer"
            or draw.randomizer.evenly is None
            or (draw.randomizer.evenly and not self.allocation_scope)
            or not self.plain_draw(draw)
        ):
            return False

        def empty_input(test):
            key = test.get("LeftOperand")
            if (
                test.get("Type") == "Expression"
                and test.get("LogicType") == "EmbeddedField"
                and test.get("Operator") == "Empty"
                and test.get("RightOperand") in (None, "")
                and isinstance(key, str)
                and key.isidentifier()
            ):
                return key

        key = boolean_expression(branch.branch_logic, empty_input)
        if not key or not key.isidentifier():
            return False
        try:
            rows = treatment_rows(draw, writers, target="scenario")
        except ValueError:
            return False
        if key not in rows[0] or any(
            child.raw.keys() - {"Type", "FlowID", "EmbeddedData", "Description"}
            or any(
                not supported_field_metadata(field)
                for field in child.raw["EmbeddedData"]
            )
            for child in draw.children
        ):
            return False
        # A supplied code can bypass the entire draw. Carry all incoming fields
        # together on that path, including a supplied treatment label.
        inputs = [field for field in rows[0] if field not in self.fields]
        if set(inputs).intersection(item.question_name for item in self.items):
            return False
        self.names.update(rows[0])
        if inputs:
            self.bind_recipient_fields(branch, inputs)
        condition = self.branch_condition(branch.branch_logic)
        guard = f"not ({condition})"
        if draw.randomizer.evenly:
            self.balanced_fields(draw, rows, guard, preserve=rows[0])
        else:
            name = make_name(f"qsf_draw_{len(self.assignments)+1}", draw.id, self.names)
            self.uniform_fields(draw, name, rows, guard, preserve=rows[0])
        self.recipient_fields.difference_update(rows[0])
        return True

    def complete_group_visits(self, draw):
        """Moving a field out of a group requires a visit with no early jumps."""
        pending, ids = [draw], set()
        while pending:
            step = pending.pop()
            if not step.id or step.id in ids:
                return False
            ids.add(step.id)
            if step.type in ("block", "standard"):
                block = self.blocks.get(step.block_id)
                if not block or any(
                    skip_statements(e) or self.raw.get(e.question_id, {}).get("SkipLogic")
                    for e in block.elements
                ):
                    return False
            pending.extend(step.children)
        return True

    def root_subset_writes(self, children, spellings):
        """Prove each unselected field has one earlier literal or no other writer."""
        defaults, subsets, prior = {}, {}, {}

        def row(node):
            values = initial_literals(node)
            if (
                values
                and len(values) == len(node.raw["EmbeddedData"])
                and self.supports_positioned_literal(node)
            ):
                return values
            return None

        for index, node in enumerate(children):
            values = row(node)
            if values:
                prior.update({field: (index, values) for field in values})
                continue
            if node.type != "randomizer" or not self.plain_draw(node):
                continue
            # A full shuffle of independent balanced samples executes each
            # allocator once. Prove disjointness over the *whole* shuffle
            # before recording defaults or installing any of the draws.
            draws = [node]
            if node.randomizer.present == len(node.children) and len(node.children) > 1:
                if (
                    node.randomizer.evenly is None
                    or not all(child.type == "randomizer" for child in node.children)
                    or not node.id or not all(child.id for child in node.children)
                    or not distinct_draw_visits(node)
                ):
                    continue
                draws = node.children
            if not all(
                draw.randomizer.evenly is True and self.plain_draw(draw)
                and 1 < (draw.randomizer.present or 0) < len(draw.children)
                for draw in draws
            ):
                continue
            # A selected group can mark its membership before running pages
            # and inner draws. A field visible to a moving sibling would
            # require position-dependent writes, so do not lift that field.
            bodies = None
            if len(draws) == 1 and all(arm.type == "group" for arm in node.children):
                if not self.complete_group_visits(node) or any(
                    len(arm.children) < 2 for arm in node.children
                ):
                    continue
                bodies = [replace(arm, children=arm.children[1:]) for arm in node.children]
                if not all(block_arm_steps(
                    body, self.blocks, self.allocation_scope, nested=True
                ) for body in bodies):
                    continue
                groups = [[row(arm.children[0]) for arm in node.children]]
            else:
                groups = [[row(arm) for arm in draw.children] for draw in draws]
            if not all(values for rows in groups for values in rows):
                continue
            fields = [key for rows in groups for values in rows for key in values]
            keys = set(fields)
            if len(fields) != len(keys) or not all(
                self.writers[key] == spellings[key.casefold()]
                and (
                    self.writers[key] == 2 and prior[key][1].keys() <= keys
                    if key in prior
                    else self.writers[key] == 1 and not key.startswith("Q_")
                )
                for key in keys
            ):
                continue
            if bodies and (
                {key.casefold() for key in keys}
                & {key.casefold() for key in self.arm_field_references(node)}
            ):
                continue
            defaults.update(prior[key] for key in keys if key in prior)
            subsets[index] = groups, bodies
        return defaults, subsets

    def bind_subset_group(self, node, groups, bodies):
        if bodies:
            self.shuffle_flow_blocks(
                replace(node, children=bodies), None, sample_size=node.randomizer.present,
                membership_rows=groups[0],
            )
            return
        if len(groups) == 1:
            self.bind_subset_writes(node, groups[0])
            return

        def bind(index):
            self.bind_subset_writes(node.children[index], groups[index], parent=node.id)

        self.shuffle_flow_blocks(node, None, visit_round=bind)

    def bind_subset_writes(self, node, rows, *, parent=None):
        count = node.randomizer.present
        plan = self.allocate_at_entry(node, None, sample_size=count)
        if parent is not None:
            plan["parent_flow_id"] = parent
        self.bind_membership_fields(node, rows, plan)
        plan.update(
            kind="balanced_subset_writes",
            sample_size=count,
            alternatives=[
                dict(alternative=str(i), flow_id=child.id, values=values)
                for i, (child, values) in enumerate(zip(node.children, rows))
            ],
        )
        self.assignments.append(plan)

    def bind_membership_fields(self, node, rows, plan, *, guard=None):
        """Derive flags from the same reservation that selects the pages."""
        count = node.randomizer.present
        draw = plan["question"]
        fields = {}
        start = len(self.items)
        arms = []
        for index, row in enumerate(rows):
            arm = []
            for field, value in row.items():
                if self.writers[field] == 1:
                    plan.setdefault("blank_defaults", []).append(field)
                    fallback, old_values = "''", {""}
                else:
                    previous, old_values = self.fields[field]
                    fallback = f"{previous}.answer"
                name = make_name(f"qsf_{field}", node.id, self.names)
                (default,) = old_values
                arm.append((field, name, default, value))
                condition = f"'|{index}|' in {draw}.answer"
                if guard:
                    condition = f"{draw} is defined and {draw}.answer is string and " + condition
                expression = f"{json.dumps(value, ensure_ascii=False)} if {condition} else {fallback}"
                self.items.append(
                    QuestionCompute(
                        question_name=name,
                        question_text="{{ " + expression + " }}",
                        result_type="text",
                    )
                )
                domain = old_values | {value}
                self.fields[field] = name, domain
                self.guaranteed_field_domains[field] = domain
                fields[field] = name
            arms.append(arm)
        # A skipped parent selects zero arms. Only unconditional draws
        # establish an exact count for later coverage proofs.
        if not guard:
            self.subset_memberships.append((count, arms))
        self.field_windows.append((start, len(self.items) - 1))
        self.positioned_fields.update(fields)
        plan["fields"] = fields

    @staticmethod
    def plain_draw(node):
        return not node.raw.keys() - {
            "Type",
            "FlowID",
            "Flow",
            "SubSet",
            "Count",
            "EvenPresentation",
        } and (
            "Count" not in node.raw
            or str(node.raw["Count"]).strip() == str(node.randomizer.present)
        )

    def exit_literals(self, branch):
        """Values saved only on a reached stop cannot feed a later page."""
        if (
            branch.type != "branch" or not branch.branch_logic
            or not self.literal_writes or len(branch.children) != 2
            # exit_row verifies the quota exclusion or a countable
            # entry-plan write before binding the terminal field.
            or branch.children[1].type != "end_survey"
            or not (
                _end_settings(self.source, branch.children[1], quotas=bool(self.quotas or self.inactive_quotas))
                or self.pending_quota_exit(branch.children[1])
            )
        ):
            return None
        return self.exit_row(*branch.children)

    def exit_row(self, write, ending):
        values = initial_literals(write, branch=True)
        if (
            not values or not self.supports_positioned_literal(write)
            or len(values) != len(write.raw["EmbeddedData"])
            or any(key.casefold().startswith("q_") or key.casefold() in _SYSTEM_FIELDS
                   or self.writer_spellings[key.casefold()] != self.writers[key]
                   or "{" in value for key, value in values.items())
        ):
            return None
        if self.quotas and ending.id not in self.quotas.excluded and not (
            isinstance(self.quotas, EntryQuotaPlan) and self.quotas.can_record_literal_exit(ending, values)
        ):
            return None
        return values

    def paged_exit_literals(self, step):
        """A terminal section may save a code before showing its fixed pages."""
        if (
            step.type not in ("branch", "group") or not self.literal_writes
            or self.scripted or self.quotas or len(step.children) < 3
            or step.children[0].type != "embedded_data"
            or step.children[-1].type != "end_survey"
            or not _end_settings(self.source, step.children[-1], quotas=bool(self.inactive_quotas))
            or any(
                page.type not in ("block", "standard") or page.block_id not in self.blocks
                or page.children or page.raw.keys() - {"Type", "FlowID", "ID"}
                for page in step.children[1:-1]
            )
            or _has_jump(self, step)
        ):
            return None
        ids = [child.id for child in (step, *step.children)]
        if not all(ids) or len(set(ids)) != len(ids):
            return None
        values = self.exit_row(step.children[0], step.children[-1])
        # A local result column is safe only when the pages do not read
        # the new value. Never use a sibling's version for a pipe or rule.
        if values:
            reads = {key.casefold() for key in self.arm_field_references(step)}
            if reads.isdisjoint(key.casefold() for key in values):
                return values
        return None

    def bind_exit_literals(self, branch, values, guard):
        # Save each answer under the same skip rule as its exit. Publishing
        # it as a later field binding would leak a skipped sibling's value.
        write, *pages, ending = branch.children
        fields = {}
        for field, value in values.items():
            name = make_name(f"qsf_exit_{field}", write.id, self.names)
            start = len(self.items)
            self.items.append(QuestionCompute(
                question_name=name, question_text="{{ " + json.dumps(value) + " }}",
                result_type="text",
            ))
            self.field_windows.append((start, start))
            if guard:
                self.rules.append((name, guard))
            fields[field] = name
        self.assignments.append(dict(
            kind="exit_literal_write", flow_id=write.id,
            branch_flow_id=branch.id if branch.type == "branch" else None,
            exit_flow_id=ending.id, fields=fields,
            **({"group_flow_id": branch.id} if branch.type == "group" else {}),
        ))
        sources = {} if len({p.block_id for p in pages}) == len(pages) else None
        for page in pages:
            self.visit(page, guard, group_sources=sources)
        self.end_survey(ending, guard, uncertain=False)
        if (
            branch.type == "branch" and not pages
            and any(branch is step for step in self.execution_flow.children)
            and self.flow_endings and self.flow_endings[-1]["flow_id"] == ending.id
        ):
            for field in fields:
                self.root_exit_writes.setdefault(field, []).append(write.id)

    def independent_group_draw(self, shuffle, draw):
        """A shuffled task may record a condition before or after its pages."""
        if (
            not self.literal_writes or not self.plain_draw(draw)
            or draw.randomizer.present != 1 or draw.randomizer.evenly is None
            or (draw.randomizer.evenly and not self.allocation_scope)
            or not any(shuffle is step for step in self.execution_flow.children)
            or not self.complete_group_visits(shuffle)
        ):
            return False
        fields = None
        leading = None
        for arm in draw.children:
            if arm.type != "group" or len(arm.children) < 2:
                return False
            if leading is None:
                leading = arm.children[0].type == "embedded_data"
            write = arm.children[0 if leading else -1]
            pages = arm.children[1:] if leading else arm.children[:-1]
            values = initial_literals(write)
            if (
                not values or not all(values.values()) or len(values) != len(write.raw["EmbeddedData"])
                or not self.supports_positioned_literal(write)
                or not block_arm_steps(
                    replace(arm, children=pages), self.blocks, self.allocation_scope, nested=True
                )
            ):
                return False
            if fields is None:
                fields = set(values)
            elif values.keys() != fields:
                return False
        # Any sibling could run first. Require a complete, private bank
        # whose values are consumed only after the entire shuffle.
        return bool(fields) and all(
            not key.startswith("Q_") and key not in self.fields
            and self.writer_spellings[key.casefold()] == len(draw.children)
            for key in fields
        ) and not (
            {key.casefold() for key in fields}
            & {key.casefold() for key in self.arm_field_references(shuffle)}
        )

    def full_draw_with_conditional_arms(self, node, positions=None, *, enclosing_branch=None, enclosing_group=None):
        """A permutation visits every eligible child; each child keeps its own draws."""
        if (
            not self.plain_draw(node)
            or self.scripted
            or node.randomizer.evenly is None
            or node.randomizer.present != len(node.children)
            or not distinct_draw_visits(node)
        ):
            return False

        def movable(step, group=None, *, top_level=False, branch=None):
            if step.type == "end_survey":
                return bool(_end_settings(self.source, step, quotas=bool(self.quotas or self.inactive_quotas)))
            # Resolve at entry unless the controller precedes the branch
            # within one group or its presence follows from the saved order.
            if step.type in ("branch", "group"):
                allowed = {"Type", "FlowID", "Description", "Flow"}
                if step.type == "branch":
                    allowed.add("BranchLogic")
                    if id(step) in self.shuffled_exit_checks:
                        return True
                    if id(step) in self.shuffled_field_checks:
                        return self.shuffled_field_checks[id(step)] <= self.conditional_fields
                    # Preflight uses the same earlier submissions as visit(). The
                    # source order proof excludes other arms of this permutation.
                    if not self.branch_condition(
                        step.branch_logic,
                        preceding=self.preceding_blocks.get((step.block_id, step.id), ()),
                    ) and not (
                        enclosing_group and preceding_slider_test(self, enclosing_group, node, step)
                    ) and not (
                        group and group_condition(self, node, group, step, positions)
                    ) and not (
                        top_level and enclosing_branch
                        and branch_draw_condition(self, enclosing_branch, node, step)
                    ):
                        return False
                if step.raw.keys() - allowed or not step.children:
                    return False
                if top_level and step.type == "group" and self.paged_exit_literals(step):
                    return True
                if group and self.exit_literals(step):
                    return True
                parent = step if top_level and step.type == "group" else None
                scope = step if top_level and step.type == "branch" else None
                return all(movable(child, parent, branch=scope) for child in step.children)
            if step.type == "randomizer" and len(step.children) > 1:
                if step.randomizer.present == len(step.children):
                    return self.full_draw_with_conditional_arms(
                        step, enclosing_branch=branch, enclosing_group=group
                    )
                if self.exhausts_eligible_branches(step):
                    return True
                if (group or top_level) and self.independent_group_draw(node, step):
                    return True
            return bool(block_arm_steps(
                step, self.blocks, self.allocation_scope, nested=True,
                branch_draw=self.common_branch_draw,
            ))

        return all(movable(child, top_level=True) for child in node.children)

    def exhausts_eligible_branches(self, node):
        """A permutation of all arms restricts to a uniform permutation of the eligible arms."""
        if (
            node.randomizer.evenly is None
            or not node.randomizer.present
            or not self.literal_writes
            or not self.guaranteed_field_domains
            or not self.plain_draw(node)
        ):
            return False
        coverage = defaultdict(Counter)
        for child in node.children:
            logic = child.branch_logic
            if (
                child.type != "branch"
                or not isinstance(logic, dict)
                or set(logic) != {"Type", "0"}
                or not isinstance(logic["0"], dict)
                or set(logic["0"]) != {"Type", "0"}
                or child.raw.keys()
                - {"Flow", "Type", "FlowID", "Description", "BranchLogic"}
                or not child.children
                or not all(full_block_shuffle(step) for step in child.children)
                or not self.branch_condition(logic)
            ):
                return False
            test = logic["0"]["0"]
            key = test.get("LeftOperand")
            domain = self.guaranteed_field_domains.get(key)
            if (
                test.get("LogicType") != "EmbeddedField"
                or not domain
                or self.fields[key][1] != domain
            ):
                return False
            matches = matching_field_values(test, domain)
            if matches is None:
                return False
            coverage[key].update(matches)
        # Start with all defaults. Choosing any k arms gives a constant
        # count iff swapping one selected arm for any other has zero net
        # effect. Include untested arms (delta zero) in that proof too.
        total = 0
        for count, arms in self.subset_memberships:
            deltas = set()
            for arm in arms:
                delta = 0
                for key, name, default, selected in arm:
                    if key not in coverage:
                        continue
                    if self.fields[key][0] != name:
                        return False
                    counts = coverage.pop(key)
                    total += counts[default]
                    delta += counts[selected] - counts[default]
                deltas.add(delta)
            if len(deltas) != 1:
                return False
            total += count * deltas.pop()
        # Other fields can vary independently.
        for key, counts in coverage.items():
            frequencies = {
                counts[value] for value in self.guaranteed_field_domains[key]
            }
            if len(frequencies) != 1:
                return False
            total += frequencies.pop()
        return total == node.randomizer.present

    def grouped_draw_writers(self, node):
        """Count literal writes around fixed pages in independent pick-one draws.

        At this stage branch predicates cannot be evaluated yet. Count only
        direct writes in plain arms. The visit still has to prove eligibility,
        validate each page and place the writes before or after that page.
        """
        if not (
            node.randomizer.evenly is True and node.randomizer.present == 1
            and len(node.children) >= 2 and self.plain_draw(node)
        ):
            return None
        counts = Counter()
        # A balanced tree under one branch is one ordered writer. Its
        # nested allocators still execute independently on the reached path.
        if all(arm.type == "randomizer" for arm in node.children):
            for arm in node.children:
                child_counts = self.grouped_draw_writers(arm)
                if not child_counts:
                    return None
                counts.update(child_counts)
            return counts
        for arm in node.children:
            if arm.type in ("standard", "block"):
                continue
            if arm.type not in ("group", "branch"):
                return None
            for child in arm.children:
                if child.type in ("standard", "block"):
                    continue
                try:
                    row = literal_field_row(child, scenario_rows=False, allow_recipient=True)
                except ValueError:
                    return None
                if not row or not self.supports_positioned_literal(child):
                    return None
                counts.update(row.keys())
        if any(self.writer_spellings[k.casefold()] != self.writers[k] for k in counts):
            return None
        return counts

    def independent_default_inputs(self, node, literals):
        """Keep a root default when adjacent contact columns are independent.

        Quality and numeric inputs are split out later, when their use in
        routing is known. They cannot overwrite any of these defaults.
        """
        remaining = len(node.raw["EmbeddedData"]) - len(literals)
        if not remaining:
            return True
        for field in node.raw["EmbeddedData"]:
            key = field.get("Field")
            if field.get("Type") != "Recipient":
                continue
            if (
                not isinstance(key, str) or not key or field.get("Value") is not None
                or field.get("VariableType") not in (None, "String", "Nominal", "Scale")
                or field.get("DataVisibility") or field.get("AnalyzeText") not in (None, False)
                or self.writer_spellings[key.casefold()] != 1
            ):
                return False
            remaining -= 1
        return remaining == 0

    def stratified_draw_fields(self, root):
        """Version pick-one writes after an earlier draw, literal or full shuffle."""
        covered, draws = Counter(), Counter()
        # A declaration after a draw is an overwrite, not an initial value.
        # Count the entire declaration only if it can be bound at its position.
        defaults, prior = [], set()
        root_draws = set()
        for child in root.children:
            values = initial_literals(child)
            if (
                values and self.supports_positioned_literal(child)
                and self.independent_default_inputs(child, values)
                and not prior.intersection(values)
            ):
                defaults.append(set(values))
            counts = writer_counts(child)
            if child.type == "randomizer":
                root_draws.add(id(child))
            prior.update(counts)
        pending = [root]
        while pending:
            node = pending.pop()
            if node.type in ("root", "group", "branch"):
                pending.extend(node.children)
                continue
            if (
                node.type == "randomizer"
                and node.randomizer.evenly is not None
                and not node.raw.keys()
                - {"Flow", "Type", "FlowID", "EvenPresentation", "Count", "SubSet"}
                and all(
                    c.type == "embedded_data"
                    and isinstance(c.raw.get("EmbeddedData"), list)
                    and all(isinstance(field, dict) for field in c.raw["EmbeddedData"])
                    and self.supports_positioned_literal(c)
                    for c in node.children
                )
            ):
                counts = writer_counts(node)
                try:
                    treatment_rows(node, counts, target="scenario", allow_sparse=True)
                except ValueError:
                    # Count complete piped rows by shape. Resolve every
                    # dependency at the actual draw, before binding any output.
                    if any(
                        self.writer_spellings[k.casefold()] != self.writers[k]
                        for k in counts
                    ):
                        continue
                    # A full permutation of complete rows has the same
                    # writer inventory as a pick-one. Check pipes at entry.
                    if not self.complete_draw_fields(node, allow_field_pipes=True, full=True) and not (
                        id(node) in root_draws and self.plain_draw(node)
                        and shuffled_field_writes(node, counts)
                    ):
                        continue
            elif node.type == "randomizer":
                counts = self.grouped_draw_writers(node)
                if not counts:
                    continue
            else:
                continue
            covered.update(counts)
            draws.update(counts.keys())
        eligible = {
            key for key, n in draws.items()
            if n > 1 and covered[key] == self.writers[key]
        }
        for keys in defaults:
            if all(covered[key] + 1 == self.writers[key] for key in keys):
                eligible.update(keys.intersection(draws))
        return eligible

    def draw_writers(self, node, writers):
        """Count only this draw's writes for fields versioned across ordered draws."""
        if not self.stratified_fields or not all(
            child.type == "embedded_data" for child in node.children
        ):
            return writers
        local = writer_counts(node)
        return {
            **writers,
            **{k: n for k, n in local.items() if k in self.stratified_fields},
        }

    def bind_recipient_calculations(self, node):
        """Compute from an earlier scenario reader, never from a pasted formula."""
        literals, calculations = self.recipient_writes[node.id]
        repeated = {k for k in literals if self.writers[k] != 1 and k not in self.conditional_fields}
        if repeated:
            # A final disposition may also be written immediately before
            # excluded exits. None of those values reaches this declaration.
            tail = self.execution_flow.children
            if not (
                isinstance(self.quotas, DirectQuotaPlan) and len(tail) >= 2
                and tail[-2] is node and tail[-1] is self.quotas.final
            ):
                return False
            exits = Counter(
                k for a in self.assignments if a.get("kind") == "exit_literal_write"
                and a["exit_flow_id"] in self.quotas.excluded for k in a["fields"]
            )
            if any(self.writer_spellings[k.casefold()] != self.writers[k]
                   or self.writers[k] != 1 + exits[k] for k in repeated):
                return False
        inputs, expressions = {}, {}
        kind = "recipient_remainder_write"
        for key, calc in calculations.items():
            operands, guards = [], []
            for source in calc.columns:
                if source not in self.recipient_fields or source not in self.fields:
                    return False
                name = inputs[source] = self.fields[source][0]
                value = f"({name}.answer | string)"
                guards.append(f"{value}.isascii() and {value}.isdigit() and {value} | length <= 15")
                operands.append(f"({value} | int)")
            if calc.divisor:
                expression = f"({operands[0]} % {calc.divisor}) * {calc.factor}"
            else:
                kind = "recipient_difference_write"
                expression = f"{calc.factor} * {operands[0]} - {operands[1]}"
            expressions[key] = f"{expression} if {' and '.join(guards)} else ''", set()
        self.bind_positioned_literals(
            node, {entry["Field"]: entry["Value"] for entry in node.raw["EmbeddedData"]
                   if entry.get("Value") is not None},
            calculations=expressions,
        )
        self.assignments[-1].update(kind=kind, field_inputs=inputs)
        return True

    def sequential_literals(self, node):
        """Read repeated assignments to one routing field within a single element."""
        entries = node.raw.get("EmbeddedData")
        if (
            node.type != "embedded_data" or not isinstance(entries, list) or len(entries) < 2
            or not all(isinstance(entry, dict) for entry in entries)
            or not self.supports_positioned_literal(node)
        ):
            return None
        key = entries[0].get("Field")
        if not isinstance(key, str) or key.casefold().startswith("q_"):
            return None
        rows = []
        for entry in entries:
            if entry.get("Field") != key or entry.get("Type") != "Custom":
                return None
            step = replace(node, raw=dict(node.raw, EmbeddedData=[entry]))
            values = initial_literals(step)
            if not values or not values[key]:
                return None
            rows.append((step, values))
        return key, rows

    def bind_routing_literals(self, node):
        """Keep a declaration atomic, including copies of earlier free-text answers."""
        sequence = self.sequential_literals(node)
        if sequence and sequence[0] in self.ordered_literals:
            key, rows = sequence
            for index, (step, row) in enumerate(rows):
                self.bind_positioned_literals(step, row)
                self.assignments[-1].update(entry_index=index, entry_count=len(rows))
            self.report(
                node.id, "EmbeddedData",
                f"{key!r} is assigned {len(rows)} times within one element. "
                "Later rules read the last value. Confirm that the entries are sequential.",
            )
            return True
        values = initial_literals(node, branch=True, entry_labels=True)
        if (
            not values or not self.supports_positioned_literal(node)
            or any(f.get("VariableType") == "Scale" for f in node.raw["EmbeddedData"])
        ):
            return False
        if not values.keys() & (self.routing_inputs | self.ordered_literals):
            return False
        if len(values) == 1 and values.keys() <= self.ordered_literals:
            self.bind_positioned_literals(node, values)
            return True
        if any(self.writers[k] != 1 for k in values):
            return False
        # Unlike conditional writes, direct copies need no fallback. Keep
        # calculations and dependencies within the declaration under review.
        for value in values.values():
            if "{" in value:
                ref = BRANCH_PIPE.fullmatch(value)
                if not ref or not ref[1]:
                    return False
        pipes = self.branch_pipes(node, values)
        if pipes is None:
            return False
        for label in values.keys() & EDITOR_FIELDS.keys():
            qid = BRANCH_PIPE.fullmatch(values[label])[1]
            if qid in self.numeric_pipe_sources:
                pipes[0][label] = NumericalEntry(self.numeric_pipe_sources[qid]).expression()
        self.bind_positioned_literals(node, values, pipes=pipes)
        return True

    def ordered_routing_literals(self, children, routing, spellings):
        """Track unconditional literals, including siblings of branch defaults."""
        counts = Counter()
        siblings = set()
        for child in children:
            sequence = self.sequential_literals(child)
            if sequence:
                key, rows = sequence
                counts[key] += len(rows)
                continue
            # A root declaration can initialize both a branch default and
            # a flag that is later overwritten unconditionally. Keep the
            # declaration atomic. Require every later flag write to be a
            # standalone literal, and account for every writer below.
            if self.conditional_fields:
                defaults = initial_literals(child)
                if (
                    defaults and defaults.keys() & self.conditional_fields
                    and self.supports_positioned_literal(child)
                ):
                    for key in defaults.keys() - self.conditional_fields:
                        if not counts[key] and self.writers[key] > 1:
                            siblings.add(key)
                            counts[key] += 1
                    continue
            values = initial_literals(child, branch=True)
            if (
                values and len(values) == 1
                and self.supports_positioned_literal(child)
                and all(f.get("VariableType") != "Scale" for f in child.raw["EmbeddedData"])
                and "{" not in next(iter(values.values()))
            ):
                counts.update(values.keys())
        return {
            key for key in set(routing) | siblings
            if counts[key] > 1 and counts[key] == self.writers[key] == spellings[key.casefold()]
        }

    def complete_draw_fields(self, node, *, allow_field_pipes=False, full=False):
        """Fields assigned by every arm. Resolve pipes at the actual draw."""
        if (
            node.type != "randomizer"
            or (node.randomizer.present != 1 and not (full and node.randomizer.present == len(node.children)))
            or len(node.children) < 2 or not self.plain_draw(node)
            or node.randomizer.evenly is None
            or (node.randomizer.evenly and not self.allocation_scope)
        ):
            return set()
        keys = None
        for arm in node.children:
            values = initial_literals(arm, field_pipes=allow_field_pipes)
            if (
                not values or len(values) != len(arm.raw["EmbeddedData"])
                or not self.supports_positioned_literal(arm)
                or (keys is not None and keys != values.keys())
            ):
                return set()
            keys = set(values)
        return keys

    def superseded_declaration(self, child, draw, spellings):
        """Repeated static defaults immediately replaced on every possible path."""
        if child.type != "embedded_data" or draw.type != "randomizer":
            return False
        fields = child.raw.get("EmbeddedData")
        if not isinstance(fields, list) or len(fields) < 2:
            return False
        # Validate each entry independently. No pipe or other action may
        # observe intermediate values before the unconditional overwrite.
        keys = set()
        for field in fields:
            one = replace(child, raw={**child.raw, "EmbeddedData": [field]})
            values = initial_literals(one)
            if not values or not self.supports_positioned_literal(one):
                return False
            keys.update(values)
        if len(keys) != 1 or not keys <= self.complete_draw_fields(draw):
            return False
        key, = keys
        return (
            not key.startswith("Q_")
            and self.writers[key] == spellings[key.casefold()] == len(fields) + len(draw.children)
        )

    def counter_declarations(self, children, spellings):
        """Find root defaults alongside a random ID and later sums replacing a default."""
        mixed, sums, prior = {}, {}, set()
        for index, child in enumerate(children):
            if (
                child.type != "embedded_data" or not isinstance(child.raw.get("EmbeddedData"), list)
                or not all(isinstance(row, dict) for row in child.raw["EmbeddedData"])
                or not self.supports_positioned_literal(child)
            ):
                continue
            writers = writer_counts(child)
            if not writers or any(
                n != 1 or self.writers[k] != spellings[k.casefold()] for k, n in writers.items()
            ):
                continue
            literals = initial_literals(child)
            if not literals:
                # Check this declaration locally, then prove the global
                # writer counts for the defaults before binding the row.
                row = random_integer_fields(child, writers)
                if row and not row[2] and all(self.writers[k] == 1 for k in row[0]):
                    literals = row[1]
                    if any(self.writers[k] > 1 for k in literals):
                        mixed[index] = row
            if literals:
                prior.update(literals)
                continue
            if len(writers) != 1:
                continue
            key = next(iter(writers))
            if key not in prior or self.writers[key] != 2:
                continue
            value = (numeric_field_values(child, writers) or {}).get(key, "")
            if value.startswith("$e{") and value.endswith("}"):
                terms = value[3:-1].split("+")
                if len(terms) > 1 and all(arithmetic_field(t.strip()) for t in terms):
                    sums[index] = key
        return mixed, sums

    @staticmethod
    def math_defaults(node, writes):
        if node.raw.get("BranchLogic") or not isinstance(node.raw.get("EmbeddedData"), list):
            return None
        values = numeric_field_values(node, writes)
        if values and all(v.startswith("$e{") for v in values.values()):
            return values
        return None

    @staticmethod
    def branch_write_steps(branch):
        """Expose a mandatory one-of-one write at its original branch position."""
        for child in branch.children:
            effective = selected_single_child(child)
            yield effective if effective.type == "embedded_data" else child

    def branch_literals(self, child):
        if self.conditional_panel and id(child) in self.conditional_panel.writes:
            return self.conditional_panel.writes[id(child)]
        row = initial_literals(
            child, branch=True, calculations=True, written_choices=True,
            allow_label=lambda key, value: (
                key in self.panel_prompts and self.panel_prompts[key][0] == value
            ) or label_only(self, key, [value]),
        )
        if row and self.panel_prompts:
            for key in row.keys() & self.panel_prompts.keys():
                row[key] = self.panel_prompts[key][1].text
        return row

    def prepare_branch_recipients(self, children):
        """Recognize scenario reads alongside literal writes in ordered root branches."""
        counts = Counter()
        readers = {}
        for branch in children:
            if (
                branch.type != "branch" or not branch.branch_logic
                or branch.raw.keys() - {"Type", "FlowID", "Description", "Flow", "BranchLogic"}
                or any(child.type != "embedded_data" for child in branch.children)
            ):
                continue
            for child in branch.children:
                keys = list(recipient_inputs(child))
                if (
                    keys and len(set(keys)) == len(child.raw["EmbeddedData"])
                    and all(recipient_label(key) for key in keys)
                ):
                    readers[id(child)] = keys
                    counts.update(keys)
                    continue
                row = self.branch_literals(child)
                if row and self.supports_positioned_literal(child) and all(
                    "{" not in value for value in row.values()
                ):
                    counts.update(row.keys())
        # A second declaration might share a row with an unresolvable
        # field. Never treat a partially bound row as a complete writer.
        declarations = Counter(key for keys in readers.values() for key in keys)
        for identity, keys in readers.items():
            if all(
                declarations[k] == 1 and counts[k] == self.writers[k] == self.writer_spellings[k.casefold()]
                for k in keys
            ):
                self.branch_recipients[identity] = keys
                self.conditional_fields.update(keys)

    def shuffled_checks(self, draw):
        """Find local checks whose writes commute with every other moved arm."""
        if (
            not self.closed_inventory or self.scripted or not self.plain_draw(draw)
            or draw.randomizer.present != len(draw.children) or len(draw.children) < 2
            or draw.randomizer.evenly is None or not distinct_draw_visits(draw)
        ):
            return
        writes = writer_counts(draw)
        if not writes:
            return
        reads = {key.casefold() for key in self.arm_field_references(draw)}
        for arm in draw.children:
            if arm.type != "branch" or len(arm.children) < 2:
                continue
            *pages, check = arm.children
            if (
                any(p.type not in ("standard", "block") or _has_jump(self, p) for p in pages)
                or check.type != "branch" or len(check.children) not in (1, 2)
                or check.raw.keys() - {"Type", "FlowID", "Description", "Flow", "BranchLogic"}
                or not group_condition(self, draw, arm, check, None)
            ):
                continue
            if len(check.children) == 2:
                # Only a reached exit saves these fields. No other arm can
                # see its values and an excluded exit cannot update quotas.
                write, stop = check.children
                if (
                    stop.type == "end_survey"
                    and _end_settings(self.source, stop, quotas=bool(self.quotas or self.inactive_quotas))
                    and (not self.quotas or stop.id in self.quotas.excluded)
                    and (values := self.exit_row(write, stop))
                ):
                    yield check, values
                continue
            write, = check.children
            values = initial_literals(write, branch=True)
            if (
                values and self.supports_positioned_literal(write)
                and len(values) == len(write.raw["EmbeddedData"])
                and all(writes[key] == 1 and key.casefold() not in reads and "{" not in value
                        and self.writers[key] == self.writer_spellings[key.casefold()]
                        for key, value in values.items())
            ):
                yield check, values

    def conditional_literal_fields(self, children, spellings, mixed_defaults):
        """Only bind fields whose every write has a known position and guard."""
        counts = Counter()
        score_defaults = {}
        guarded = set()
        # A pick-one or full permutation of complete literal rows produces
        # one version at the draw. Its last selected row supplies the values.
        drawn = Counter()
        dynamic = set()
        first_draw = set()
        prior = set()
        pending = list(children)
        for index, child in enumerate(children):
            writes = writer_counts(child)
            if child.type == "randomizer":
                first_draw.update(writes.keys() - prior)
            if (
                child.type == "embedded_data" and not prior.intersection(writes)
                and any(self.writers[key] > 1 for key in writes)
                and all(self.writers[key] == spellings[key.casefold()] for key in writes)
                and self.supports_positioned_literal(child)
                and (scores := category_defaults(child, writes) or self.math_defaults(child, writes))
            ):
                score_defaults[index] = scores
                counts.update(scores.keys())
            prior.update(writes)
            values = mixed_defaults[index][1] if index in mixed_defaults else initial_literals(child)
            if child.id in self.recipient_writes:
                values = self.recipient_writes[child.id][0]
            if values and self.supports_positioned_literal(child):
                counts.update(values.keys())
        root_counts = counts.copy()
        for draw in children:
            if draw.type != "randomizer":
                continue
            for check, values in self.shuffled_checks(draw):
                if len(check.children) == 2:
                    self.shuffled_exit_checks[id(check)] = values
                else:
                    self.shuffled_field_checks[id(check)] = set(values)
                counts.update(values.keys())
                guarded.update(values)
        while pending:
            node = selected_single_child(pending.pop())
            if node.type == "randomizer":
                if isinstance(self.quotas, ExitDrawPlan) and id(node) in self.quotas.draws:
                    pending.extend(node.children)
                    continue
                keys = self.complete_draw_fields(node, allow_field_pipes=True)
                if not keys and self.plain_draw(node) and len(node.children) > 1:
                    # A complete literal shuffle can use the same field spelling
                    # as a branch write, including dotted source labels.
                    rows = [initial_literals(arm, branch=True) for arm in node.children]
                    if (rows[0] and all(row and row.keys() == rows[0].keys() for row in rows)
                            and all(self.supports_positioned_literal(arm) for arm in node.children)
                            and shuffled_field_writes(node, writer_counts(node))):
                        keys = set(rows[0])
                counts.update({key: len(node.children) for key in keys})
                drawn.update(keys)
                continue
            extra = node.raw.keys() - {"Type", "FlowID", "Description", "Flow"}
            if node.type == "group" and not extra:
                pending.extend(node.children)
                continue
            if node.raw.get("Options") == {"excludeFromProgressBar": ""}:
                extra.discard("Options")
            if node.type != "branch" or extra - {"BranchLogic"}:
                continue
            for child in self.branch_write_steps(node):
                if child.type == "end_survey":
                    break
                if child.type in ("branch", "group", "randomizer"):
                    pending.append(child)
                values = self.branch_literals(child)
                if values and self.supports_positioned_literal(child):
                    counts.update(values.keys())
                    guarded.update(values)
                    dynamic.update(k for k, v in values.items() if "{" in v)
        # A skipped draw can forward an open-ended answer. Do not infer a
        # finite domain for it from just the values in the randomizer.
        eligible = {
            key for key in guarded if counts[key] == self.writers[key]
            and (key not in drawn or (
                # A later conditional pipe can safely replace a completed
                # draw. It cannot be used as a finite input to another draw.
                (key not in dynamic or (key in first_draw and drawn[key] == 1))
                and not key.startswith("Q_")
                and counts[key] == spellings[key.casefold()]
            ))
        }
        for values in score_defaults.values():
            if any(key in drawn or root_counts[key] != 1 for key in values):
                eligible.difference_update(values)
        self.stratified_fields.update(eligible & drawn.keys())
        return eligible, score_defaults

    def invalidate_conditional_fields(self, keys):
        for field in self.conditional_fields.intersection(keys):
            if any(key == field for _, key, _, _ in self.quiz_attempts.values()):
                self.numeric_fields.pop(field, None)
                self.quiz_scores = {token: pair for token, pair in self.quiz_scores.items() if pair[0] != field}
            self.conditional_fields.remove(field)
            self.stratified_fields.discard(field)
            self.piped_text_fields.discard(field)
            self.fields.pop(field, None)
            self.positioned_fields.pop(field, None)
            self.guaranteed_field_domains.pop(field, None)

    def visit_literal_branch(self, branch, condition, parent_guard, local_draws):
        steps = list(self.branch_write_steps(branch))
        writes = []
        for child in steps:
            recipients = self.branch_recipients.get(id(child))
            if recipients:
                writes.append({k: None for k in recipients if k in self.conditional_fields})
                continue
            row = self.branch_literals(child) or {}
            values = {k: v for k, v in row.items() if k in self.conditional_fields}
            # A calculated row needs all its operands and sibling writes.
            # Never publish a literal fragment of an unresolved calculation.
            if values.keys() != row.keys() and any(formula(v) for v in row.values()):
                self.invalidate_conditional_fields(values)
                values = {}
            writes.append(values)
        if not any(writes):
            return False
        if not condition:
            # An untranslated condition may replace earlier values of these fields.
            for values in writes:
                self.invalidate_conditional_fields(values)
            return False
        # Snapshot both decisions at entry. Even when skipped, the compute
        # following the marker must run to forward the preceding value.
        skip = exclude_when(parent_guard, f"not ({condition})")
        marker = make_name("qsf_branch_taken", branch.id, self.names)
        index = len(self.items)
        self.items.append(
            QuestionCompute(
                question_name=marker,
                question_text="taken",
                result_type="text",
            )
        )
        self.rules.append((marker, skip))
        self.field_windows.append((index, index))
        for child, values in zip(steps, writes, strict=True):
            if id(child) in self.quiz_attempts and self.bind_quiz_attempt(child, marker, branch.id):
                continue
            if id(child) in self.score_predecessors and self.bind_computed_fields(
                child, guard=skip, local_draws=local_draws
            ):
                continue
            if values and self.conditional_fields.issuperset(values):
                if id(child) in self.branch_recipients:
                    self.bind_recipient_fields(
                        child, values, marker=marker, branch_id=branch.id,
                        location_columns=self.panel_recipient_columns.get(id(child)),
                    )
                    continue
                compiled = self.branch_values(branch, child, values, parent_guard)
                if compiled is not None:
                    pipes, calculations = compiled
                    self.bind_positioned_literals(
                        child, values, marker, branch.id, pipes, calculations
                    )
                    if not parent_guard and self.integer_scores and not pipes[0] and not calculations:
                        self.record_score_writes(branch, values)
                    continue
            self.invalidate_conditional_fields(values)
            self.visit(child, skip)
        return True

    def record_score_writes(self, branch, values):
        """Drop the empty fallback only when two root writes cover all scores."""
        for key, value in values.items():
            if self.writers[key] != 2 or not value:
                continue
            previous = self.score_write_complements.get(key)
            if previous is None:
                complement = integer_score_condition(
                    branch.branch_logic, self.integer_scores, negate=True
                )
                if complement is not None:
                    self.score_write_complements[key] = complement
            elif previous == integer_score_condition(branch.branch_logic, self.integer_scores):
                name, domain = self.fields[key]
                self.fields[key] = name, domain - {""}
                self.guaranteed_field_domains[key] = domain - {""}

    def field_key(self, key):
        # A literal source spelling takes precedence over a decoded alias.
        if key in self.writers or key in self.fields:
            return key
        try:
            return unquote(key, errors="strict")
        except UnicodeDecodeError:
            return key

    def branch_values(self, branch, child, values, parent_guard):
        row_inputs = {}
        compiled = compile_calculations(
            self, values, writer_counts(child), answer_inputs=row_inputs
        )
        if compiled is None:
            return None
        calculations, inputs = compiled
        pipes = self.branch_pipes(
            child, {k: v for k, v in values.items() if k not in calculations},
            branch=branch, parent_guard=parent_guard,
        )
        if pipes is None:
            return None
        expressions, fields, answers = pipes
        return (expressions, fields | inputs, answers | row_inputs), calculations

    def selected_pipe_source(self, branch, qid):
        """A selected answer proves a co-displayed entry was served in this block."""
        if not branch or qid not in self.exposure_blocks or self.question_placements[qid] != 1:
            return None

        def selected(test):
            source = test.get("QuestionID")
            if (
                test.get("LogicType") != "Question" or test.get("Operator") != "Selected"
                or not isinstance(source, str) or source not in self.submitted_answers
                or self.exposure_blocks.get(source) != self.exposure_blocks[qid]
                or self.flow_exposures[source][0] != self.flow_exposures[qid][0]
            ):
                return None
            return source

        # A single positive selection suffices. A disjunction could pass
        # without the entry ever appearing.
        source = boolean_expression(branch.branch_logic, selected, combine=lambda *_: None)
        if source:
            return self.flow_exposures[qid][1]
        return None

    def branch_pipes(self, child, values, *, branch=None, parent_guard=None):
        """Compile quoted fragments and prior answers, never source expressions."""
        expressions, fields, answers = {}, {}, {}
        outputs = writer_counts(child)
        for field, value in values.items():
            parts = []
            start = 0
            for match in BRANCH_COPY_PIPE.finditer(value):
                parts.append(json.dumps(value[start:match.start()], ensure_ascii=False))
                qid, key, written, cid = match.groups()
                if written:
                    previous = self.earlier_answers.get(written) or self.selected_pipe_source(branch, written)
                    if not previous or len(previous[1]) != 1 or self.question_placements[written] != 1:
                        return None
                    question, (item,) = previous
                    if item.question_type != "multiple_choice_with_other":
                        return None
                    source = write_in_sources(question, item, self.raw[written]).get(
                        (written, "ChoiceTextEntryValue", cid)
                    )
                    if not source:
                        return None
                    answers[written] = source.name
                    parts.append(source.expression())
                elif qid:
                    previous = self.earlier_answers.get(qid)
                    if not previous and (q := self.questions.get(qid)) and q.validation and (
                        q.validation.force_response is True
                    ):
                        previous = self.selected_pipe_source(branch, qid)
                    # A nested branch can copy an entry from its enclosing
                    # path. Require the exact skip rule recorded for the entry,
                    # including any display condition or earlier jump.
                    if parent_guard and qid in self.exposure_blocks:
                        exposure = self.flow_exposures.get(qid)
                        if exposure and exposure[0] == parent_guard:
                            previous = exposure[1]
                    if self.recipient_prompt_copies.get(id(child)) == qid:
                        # The preceding page and this exact write both test
                        # the same missing input. Keep other reads guarded.
                        exposure = self.flow_exposures.get(qid)
                        if exposure and exposure[0] and qid in self.exposure_blocks:
                            previous = exposure[1]
                    # An earlier direct block runs under this same branch guard.
                    # A skipped branch forwards the input without reading it.
                    local = self.branch_answers.get(qid)
                    if local and local[0] == self.referenced[qid]:
                        previous = local[1]
                    if qid in self.numeric_pipe_sources and match[0] == value:
                        name = self.numeric_pipe_sources[qid]
                        answers[qid] = name
                        parts.append(
                            f"({name}.answer if {name} is defined and {name}.answer is number else '')"
                        )
                        start = match.end()
                        continue
                    if not previous or self.question_placements[qid] != 1:
                        return None
                    _, items = previous
                    if (
                        self.raw[qid].get("QuestionType") != "TE"
                        or self.raw[qid].get("Selector") == "FORM"
                        or len(items) != 1
                        or items[0].question_type != "free_text"
                    ):
                        return None
                    answers[qid] = items[0].question_name
                    parts.append(text_answer_expression(answers[qid]))
                else:
                    key = self.field_key(key)
                    if key in outputs or key not in self.fields:
                        return None
                    name, domain = self.fields[key]
                    if key not in self.piped_text_fields and (
                        not domain or self.guaranteed_field_domains.get(key) != domain
                    ):
                        return None
                    fields[key] = name
                    parts.append(name + ".answer")
                start = match.end()
            if parts:
                parts.append(json.dumps(value[start:], ensure_ascii=False))
                expressions[field] = "(" + " ~ ".join(parts) + ")"
        return expressions, fields, answers

    @staticmethod
    def supports_positioned_literal(node):
        extra = node.raw.keys() - {"Type", "FlowID", "EmbeddedData", "Description"}
        if extra and not (
            extra == {"Options"} and node.raw["Options"] == {"VarTypes": "Yes"}
        ):
            return False
        return all(supported_field_metadata(field) for field in node.raw["EmbeddedData"])

    def bind_branch_integers(self, node, guard, local_draws):
        """Keep an independent draw and all of its readers under the branch gate."""
        values = self.exit_integers.get(id(node)) or random_integer_fields(node, self.writers)
        if not values:
            return self.bind_computed_fields(node, guard=guard, local_draws=local_draws)
        draws, literals, recipients = values
        if literals or recipients or draws.keys() & self.fields.keys():
            return False
        if id(node) not in self.exit_integers and any(self.writer_spellings[key.casefold()] != 1 for key in draws):
            return False
        self.bind_random_integer_fields(node, values, guard=guard)
        local_draws.update(draws)
        self.optional_numeric_fields.update(draws)
        return True

    def bind_rounded_draws(self, node):
        """Keep the draw and its rounded value together at the original step."""
        if not node.id or "rand://float/" not in str(node.raw.get("EmbeddedData")):
            return False
        values = random_integer_fields(node, self.writers, include_rounded=True)
        if not values:
            return False
        draws, literals, recipients = values
        if any(self.writer_spellings[k.casefold()] != 1 for k in draws):
            return False
        integers = {}
        for key, bounds in draws.items():
            if len(bounds) == 2:
                integers[key] = bounds
                continue
            low, high, places = bounds
            draw = make_name(f"qsf_draw_{key}", node.id, self.names)
            name = make_name(f"qsf_{key}", node.id, self.names)
            self.items.append(QuestionRandom(question_name=draw))
            self.items.append(QuestionCompute(
                question_name=name,
                question_text="{{ " + draw + f".answer | rounded_draw({low!r}, {high!r}, {places})" + " }}",
            ))
            self.field_windows.append((len(self.items) - 1, len(self.items) - 1))
            self.fields[key] = name, set()
            self.numeric_fields[key] = self.positioned_fields[key] = name
            self.assignments.append(dict(
                kind="rounded_draw", flow_id=node.id, field=key, question=name, draw=draw,
                minimum=low, maximum=high, places=places,
            ))
        if integers or literals or recipients:
            self.bind_random_integer_fields(node, (integers, literals, recipients))
        return True

    def bind_random_integer_fields(self, node, values=None, *, preserved_by=None, guard=None):
        if values is None:
            values = random_integer_fields(node, self.writers)
        if values is None:
            return False
        draws, literals, recipients = values
        fields = {}
        for key, (low, high) in draws.items():
            draw = make_name(f"qsf_draw_{key}", node.id, self.names)
            name = make_name(f"qsf_{key}", node.id, self.names)
            text_result = self.service_text.get(node.id, False)
            self.items.append(QuestionRandom(question_name=draw))
            width = high - low + 1
            self.items.append(
                QuestionCompute(
                    question_name=name,
                    result_type="text" if text_result else "auto",
                    question_text=integer_expression(draw, low, high),
                )
            )
            self.field_windows.append((len(self.items) - 1, len(self.items) - 1))
            # Keep small treatment domains for exhaustive page-eligibility proofs.
            # Large ID ranges only need the numeric comparison and runtime value.
            domain = {str(i) for i in range(low, high + 1)} if width <= 256 else set()
            self.fields[key] = name, domain
            if domain:
                self.guaranteed_field_domains[key] = domain
            if not text_result:
                self.numeric_fields[key] = name
            fields[key] = name
            self.assignments.append(
                dict(
                    kind="random_integer",
                    flow_id=node.id,
                    field=key,
                    question=name,
                    draw=draw,
                    minimum=low,
                    maximum=high,
                )
            )
            if node.id in self.service_groups:
                group, order = self.service_groups[node.id]
                self.assignments[-1].update(group_flow_id=group, shuffled_in=order)
            if guard:
                self.rules.extend([(draw, guard), (name, guard)])
                self.assignments[-1]["skip_if"] = guard
            if preserved_by:
                self.assignments[-1]["preserved_by"] = preserved_by
        self.positioned_fields.update(fields)
        if literals:
            literal_node = replace(
                node,
                raw={
                    **node.raw,
                    "EmbeddedData": [
                        f for f in node.raw["EmbeddedData"] if f["Field"] in literals
                    ],
                },
            )
            self.bind_positioned_literals(literal_node, literals)
        if recipients:
            self.bind_recipient_fields(
                node,
                [
                    f["Field"]
                    for f in node.raw["EmbeddedData"]
                    if f["Field"] in recipients
                ],
            )
        return True

    def bind_selected_choices(self, node, values):
        """Copy a submitted single-choice label or its explicit Qualtrics code."""
        inputs, expressions, domains = {}, {}, {}
        for key, value in values.items():
            match = re.fullmatch(
                r"\$\{q://([^/{}]+)/(ChoiceGroup/SelectedChoices|SelectedChoicesRecode)\}", value
            )
            if not match or self.question_placements[match[1]] != 1:
                return False
            locator = (match[1], "ChoiceGroup/SelectedChoices", None)
            sources = [
                pipes[locator] for pipes in self.block_answer_pipes.values() if locator in pipes
            ]
            if len(sources) != 1:
                return False
            if not isinstance(sources[0], str):
                return False
            source = inputs[key] = sources[0]
            expression = text_answer_expression(source)
            recode = match[2] == "SelectedChoicesRecode"
            answer = self.submitted_answers.get(match[1])
            bank = None
            if answer and len(answer[1]) == 1 and answer[1][0].question_name == source:
                bank = choice_field_values(
                    answer[0], answer[1][0], self.raw[match[1]], recode=recode
                )
            if recode:
                if not bank:
                    return False
                expression = ChoiceRecode(source, bank).expression()
            expressions[key] = expression
            domains[key] = {*bank.values(), ""} if bank else set()
        start = len(self.items)
        fields = {}
        for key, expression in expressions.items():
            name = make_name(f"qsf_{key}", node.id, self.names)
            self.items.append(QuestionCompute(
                question_name=name,
                question_text="{{ " + expression + " | verbatim }}",
                result_type="text",
            ))
            fields[key] = name
            self.fields[key] = name, domains[key]
            if domains[key]:
                self.guaranteed_field_domains[key] = domains[key]
            else:
                self.piped_text_fields.add(key)
        self.positioned_fields.update(fields)
        self.field_windows.append((start, len(self.items) - 1))
        self.assignments.append(dict(
            kind="selected_choice_write", flow_id=node.id, fields=fields, answer_inputs=inputs
        ))
        return True

    def bind_arithmetic(self, node, values):
        if any(self.writer_spellings[key.casefold()] != self.writers[key] for key in values):
            return False
        compiled = {key: calculation(self, value, values) for key, value in values.items()}
        extra = {}
        deleted = {
            key: sorted(ref.split("/")[2] for ref, reader in result[1].items() if reader is None)
            for key, result in compiled.items() if result and None in result[1].values()
        }
        if deleted:
            if len(deleted) != len(values) or not isolated_scores(self, node, values):
                return False
            extra["deleted_recode_inputs"] = deleted
            self.report(
                node.id, "DeletedRecode",
                "Inferred zero for trash-only binary choices. Check against exported scores for "
                + ", ".join(sorted(deleted)),
            )
        if not all(compiled.values()):
            # A score reading only prior choices cannot depend on a sibling
            # field. Keep unrelated or ambiguous writes under review.
            if not all("SelectedChoicesRecode" in v and "e://Field/" not in v for v in values.values()):
                return False
            compiled = {k: v for k, v in compiled.items() if v and v[2]}
            if not compiled:
                return False
            missing = sorted(values.keys() - compiled.keys())
            extra["unresolved_fields"] = missing
            self.report(node.id, "EmbeddedData", "Unresolved choice calculations for " + ", ".join(missing))
        start = len(self.items)
        fields, inputs = {}, {}
        for key, (expression, sources, recoded) in compiled.items():
            name = make_name(f"qsf_{key}", node.id, self.names)
            self.items.append(QuestionCompute(question_name=name, question_text=expression))
            self.fields[key] = name, set()
            if recoded:
                self.numeric_fields[key] = name
                self.optional_numeric_fields.add(key)
            else:
                self.numeric_pipe_names.add(name)
                self.piped_text_fields.add(key)
            fields[key], inputs[key] = name, sources
        self.positioned_fields.update(fields)
        self.field_windows.append((start, len(self.items) - 1))
        defaults = {}
        for operands in inputs.values():
            for ref in operands:
                if ref.endswith("/SelectedChoicesRecode"):
                    qid = ref.split("/")[2]
                    if codes := default_recodes(self.raw[qid]):
                        defaults[qid] = codes
        if defaults:
            extra["default_recodes"] = defaults
            self.report(node.id, "RecodeValues", "Verify inferred default codes for " + ", ".join(sorted(defaults)))
        self.assignments.append(dict(
            kind="arithmetic_write", flow_id=node.id, fields=fields, operands=inputs, **extra,
        ))
        return True

    def bind_score_arithmetic(self, node, values):
        if not self.score_domains or not all(
            op and op[0] in ("add", "linear") for op in map(formula, values.values())
        ):
            return False
        compiled = compile_calculations(self, values, writer_counts(node), integers_only=True)
        if (
            not compiled or not any(n in self.score_domains for n in compiled[1].values())
            or any("" in domain for _, domain in compiled[0].values())
        ):
            return False
        self.bind_positioned_literals(node, values, calculations=compiled[0])
        self.assignments[-1]["field_inputs"] = compiled[1]
        for key, (_, domain) in compiled[0].items():
            self.score_domains[self.fields[key][0]] = domain
        return True

    def score_slider_row(self, qid, row):
        raw = self.raw.get(qid, {})
        if (
            raw.get("QuestionType") != "Slider" or not isinstance(raw.get("Configuration"), dict)
            or str(raw["Configuration"].get("NumDecimals")) != "0"
            or self.question_placements[qid] != 1 or qid not in self.earlier_answers
        ):
            return None
        return self.numeric_row_item(
            {"QuestionID": qid, "ChoiceLocator": f"q://{qid}/ChoiceNumericEntryValue/{row}"},
            self.earlier_answers[qid],
        )

    def bind_rotation_score(self, node, guard):
        draw, key, token, repeat = self.rotation_scores[id(node)]
        result = rotation_expression(self, draw, token)
        if not result:
            return False
        return self.save_rotation_score(node, guard, key, token, repeat, *result)

    def save_rotation_score(self, node, guard, key, token, repeat, expression, extra):
        name = make_name(f"qsf_{key}" if key else "qsf_points", node.id, self.names)
        total = make_name(f"{name}_points", node.id, self.names) if repeat else name
        self.field_windows.append((len(self.items), len(self.items)))
        self.items.append(QuestionCompute(question_name=total, question_text=expression))
        if repeat:
            # Adjacent pipes concatenate as text. The category itself remains
            # numeric for any subsequent prompt or incentive calculation.
            self.field_windows.append((len(self.items), len(self.items)))
            text = "{{ " + total + ".answer }}"
            self.items.append(QuestionCompute(question_name=name, question_text=text * 2, result_type="text"))
        if guard:
            self.rules.append((total, guard))
            if repeat:
                self.rules.append((name, guard))
        elif key:
            self.fields[key] = name, set()
            self.positioned_fields[key] = name
            if not repeat:
                self.numeric_fields[key] = name
        self.rotation_bindings[token] = total
        extra["score_question"] = total
        self.assignments.append(dict(kind="score_field_write", flow_id=node.id, fields={key: name} if key else {}, **extra))
        return True

    def bind_quiz_attempt(self, node, marker=None, branch_id=None):
        draw, key, token, retry = self.quiz_attempts[id(node)]
        if key not in self.conditional_fields or retry != bool(marker):
            return False
        previous = self.numeric_fields.get(key)
        visit = visit_scores(self, node, {key: token}, shuffle=draw)
        if not visit or (retry and not previous):
            self.invalidate_conditional_fields({key})
            return False
        expressions, extra, defaults = visit
        expression = expressions[key]
        if retry:
            # Even a skipped retry must forward the last completed score.
            expression = (
                "{{ (" + expression[2:-2] + ") if " + marker + " is defined and "
                + marker + ".answer == 'taken' else " + previous + ".answer }}"
            )
            extra.update(condition_question=marker, previous_score=previous, branch_flow_id=branch_id)
        self.preselected_choices.update(defaults)
        name = make_name(f"qsf_{key}", node.id, self.names)
        self.field_windows.append((len(self.items), len(self.items)))
        self.items.append(QuestionCompute(question_name=name, question_text=expression))
        self.fields[key] = name, set()
        self.numeric_fields[key] = self.positioned_fields[key] = name
        self.quiz_scores[token] = (key, name)
        self.assignments.append(dict(kind="score_field_write", flow_id=node.id, fields={key: name}, **extra))
        return True

    def bind_score_exports(self, node):
        """Save scores alongside independent literal and answer columns.

        These writes read prior submissions only. A runtime date has no input
        to any sibling and stays visible as an unresolved export.
        """
        rows = node.raw.get("EmbeddedData")
        if (not isinstance(rows, list) or node.children or not all(isinstance(r, dict) for r in rows)
                or not any(str(r.get("Value")).startswith("${gr://") for r in rows)
                or not self.supports_positioned_literal(node)):
            return False
        scores, copies, dates = [], [], []
        expressions, answers = {}, {}
        for row in rows:
            key, value = row.get("Field"), row.get("Value")
            if (not isinstance(key, str) or not re.fullmatch(r"\w+(?:[ -]\w+)*", key)
                    or key.startswith("_") or key in {"scenario", "agent", "model", "shared_state"}
                    or self.writers[key] != 1 or self.writer_spellings[key.casefold()] != 1
                    or row.get("Type") != "Custom" or row.get("DataVisibility")
                    or row.get("VariableType") not in (None, "Nominal", "String")
                    or row.get("AnalyzeText") not in (None, False) or not isinstance(value, str)):
                return False
            if re.fullmatch(r"\$\{gr://SC_\w+/Score\}", value):
                scores.append(row)
                continue
            if re.fullmatch(r"\$\{date://CurrentDate/[A-Za-z]+\}", value):
                dates.append(key)
                continue
            match = re.fullmatch(r"\$\{q://(QID\d+)/(ChoiceTextEntryValue|ChoiceGroup/SelectedChoices)\}", value)
            if match:
                qid = match[1]
                source = self.earlier_answers.get(qid)
                if not source or self.question_placements[qid] != 1 or len(source[1]) != 1:
                    return False
                question, (item,) = source
                if match[2] == "ChoiceTextEntryValue":
                    if self.raw[qid].get("QuestionType") != "TE" or item.question_type != "free_text":
                        return False
                elif (item.question_type != "multiple_choice"
                        or not choice_field_values(question, item, self.raw[qid], recode=False)):
                    return False
                answers[qid] = item.question_name
                expressions[key] = text_answer_expression(item.question_name)
            elif "{" in value or not initial_literals(
                replace(node, raw={**node.raw, "EmbeddedData": [row]}), branch=True
            ):
                return False
            copies.append(row)
        if not (scores and expressions):
            return False
        scored = replace(node, raw={**node.raw, "EmbeddedData": scores})
        if not self.bind_computed_fields(scored):
            return False
        plan = self.assignments[-1]
        separate = replace(node, raw={**node.raw, "EmbeddedData": copies})
        self.bind_positioned_literals(
            separate, {r["Field"]: r["Value"] for r in copies}, pipes=(expressions, {}, answers)
        )
        plan["export_fields"] = self.assignments[-1]["fields"]
        if dates:
            plan["unresolved_fields"] = sorted(dates)
            self.report(node.id, "EmbeddedData", "Supply runtime dates for " + ", ".join(dates))
        return True

    def bind_scores_and_draws(self, node):
        """Handle direct score reads alongside independent integer draws at the same step."""
        rows = node.raw.get("EmbeddedData")
        if not isinstance(rows, list) or not all(
            isinstance(row, dict) and isinstance(row.get("Field"), str)
            and self.writer_spellings[row["Field"].casefold()] == 1 for row in rows
        ):
            return False
        scores, others = [], []
        for row in rows:
            value = row.get("Value")
            target = scores if isinstance(value, str) and value.startswith("${gr://") else others
            target.append(row)
        if not scores or not others:
            return False
        scored = replace(node, raw={**node.raw, "EmbeddedData": scores})
        remaining = replace(node, raw={**node.raw, "EmbeddedData": others})
        draws = random_integer_fields(remaining, self.writers)
        # Neither half can read the other. Reject partial formulas, duplicate
        # writers and unknown scores before emitting any of this declaration.
        if (
            not draws or draws[1] or not category_defaults(scored, self.writers)
            or not self.bind_computed_fields(scored)
        ):
            return False
        self.bind_random_integer_fields(remaining, draws)
        return True

    def bind_computed_fields(self, node, *, guard=None, local_draws=None, overwrite=None):
        if (
            not isinstance(node.raw.get("EmbeddedData"), list)
            or not all(isinstance(field, dict) for field in node.raw["EmbeddedData"])
            or not self.supports_positioned_literal(node)
        ):
            return False
        writers = self.writers if overwrite is None else {overwrite: 1}
        values = numeric_field_values(node, writers)
        if not values:
            return False
        totals = {}
        visit = visit_scores(self, node, values) if self.has_repeats else None
        extra = {}
        if visit:
            kind = "score_field_write"
            expressions, extra, defaults = visit
            self.preselected_choices.update(defaults)
        elif guard:
            # A conditional score is local to its enclosing branch.
            return False
        else:
            if self.bind_selected_choices(node, values):
                return True
            kind = "slider_field_write"
            expressions = slider_field_expressions(
                values, self.raw, self.earlier_answers, self.question_placements
            )
            if not expressions:
                scores = {key: slider_row_score(v, self.score_slider_row) for key, v in values.items()}
                if all(scores.values()):
                    expressions = {key: score[0] for key, score in scores.items()}
                    extra["row_inputs"] = {key: score[1] for key, score in scores.items()}
            if not expressions:
                kind = "score_field_write"
                inputs = {
                    key: (name, domain)
                    for key, (name, domain) in self.fields.items()
                    if self.guaranteed_field_domains.get(key) == domain
                }
                inputs.update({
                    key: (name, self.score_domains[name])
                    for key, (name, _) in self.fields.items() if name in self.score_domains
                })
                expressions = {}
                scored = self.earlier_answers | self.optional_score_answers
                for key, value in values.items():
                    domains = []
                    expression = score_expression(
                        value, self.raw, scored,
                        self.question_placements, self.referenced, fields=inputs, domains=domains,
                    )
                    if not expression:
                        # Arithmetic on an earlier score can also produce a
                        # new field, e.g. the number of points still needed.
                        return overwrite is None and (
                            self.bind_score_arithmetic(node, values)
                            or self.bind_arithmetic(node, values)
                        )
                    expressions[key] = expression
                    if domain := integer_totals(domains):
                        totals[key] = domain
        start = len(self.items)
        fields = {}
        for key, expression in expressions.items():
            name = make_name(f"qsf_{key}", node.id, self.names)
            self.items.append(
                QuestionCompute(question_name=name, question_text=expression)
            )
            if guard:
                self.rules.append((name, guard))
                local_draws.add(key)
                self.optional_numeric_fields.add(key)
            self.fields[key] = name, set()
            fields[key] = name
        if overwrite is not None:
            self.guaranteed_field_domains.pop(overwrite, None)
        if visit:
            for key, token in values.items():
                self.retry_bindings[token] = id(node), fields[key]
        if kind == "score_field_write" and not guard:
            self.integer_scores.update(fields)
        for key, domain in totals.items():
            self.score_domains[fields[key]] = domain
        self.numeric_fields.update(fields)
        self.positioned_fields.update(fields)
        self.field_windows.append((start, len(self.items) - 1))
        self.assignments.append(
            dict(kind=kind, flow_id=node.id, fields=fields, **extra)
        )
        return True

    def bind_positioned_literals(
        self, node, values, marker=None, branch_id=None, pipes=None, calculations=None,
        *, shuffled_in=None, eligibility=None,
    ):
        expressions, field_inputs, answer_inputs = pipes or ({}, {}, {})
        start = len(self.items)
        fields = {}
        for field, value in values.items():
            name = make_name(f"qsf_{field}", node.id, self.names)
            expression = expressions.get(field, json.dumps(value, ensure_ascii=False))
            domain = {value}
            if calculations and field in calculations:
                expression, domain = calculations[field]
            if marker:
                if branch_id and not shuffled_in and field not in expressions:
                    # While visiting this branch the marker is true. Its
                    # fallback belongs to the join, never to this path.
                    self.branch_domains[name] = domain.copy()
                prior, old_values = self.fields.get(field, (None, {""}))
                fallback = f"{prior}.answer" if prior else "''"
                expression += f" if {marker} is defined and {marker}.answer == 'taken' else {fallback}"
                domain.update(old_values)
            # Track the answer name, since a later write to the same field
            # might introduce free text. Check both sides of a guarded copy.
            ref = BRANCH_PIPE.fullmatch(value) if field in expressions else None
            if ref and (
                (ref[1] and ref[1] in self.numeric_pipe_sources)
                or (ref[2] and self.numeric_field_source(self.field_key(ref[2])))
            ) and (not marker or field not in self.fields or self.numeric_field_source(field)):
                self.numeric_pipe_names.add(name)
            if (
                marker and not calculations and field not in expressions
                and self.numeric_field_source(field) in self.numeric_pipe_names
                and numeric_code_domain({value})
            ):
                self.numeric_pipe_names.add(name)
            # Either side can forward respondent text. Keep it literal across
            # repeated renders and never infer a finite routing domain.
            if field in expressions or (marker and (
                field in self.piped_text_fields or field in self.recipient_fields
            )):
                self.piped_text_fields.add(field)
                self.guaranteed_field_domains.pop(field, None)
                domain.clear()
                expression = f"({expression}) | verbatim"
            self.items.append(
                QuestionCompute(
                    question_name=name,
                    question_text="{{ " + expression + " }}",
                    result_type="text",
                )
            )
            self.fields[field] = name, domain
            # Every conditional write runs its fallback too. The finite
            # domain includes the empty string until a default is established.
            if domain and (
                field in self.conditional_fields or field in self.stratified_fields
                or field in self.ordered_literals or self.writers[field] == 1
            ):
                self.guaranteed_field_domains[field] = domain
            fields[field] = name
        self.positioned_fields.update(fields)
        self.field_windows.append((start, len(self.items) - 1))
        plan = dict(kind="literal_write", flow_id=node.id, fields=fields)
        if shuffled_in is not None:
            plan.update(
                kind="shuffled_literal_write", parent_flow_id=shuffled_in,
                condition_question=marker, eligibility=eligibility,
            )
        elif marker:
            plan.update(
                kind="conditional_literal_write",
                branch_flow_id=branch_id,
                condition_question=marker,
            )
            if expressions or calculations:
                plan.update(
                    kind="conditional_calculated_write" if calculations else "conditional_piped_write",
                    field_inputs=field_inputs,
                    answer_inputs=answer_inputs,
                )
        elif calculations:
            plan.update(kind="score_field_write", result_type="text")
        elif expressions:
            plan.update(kind="answer_text_write", answer_inputs=answer_inputs)
        self.assignments.append(plan)
        if len(values) != len(node.raw["EmbeddedData"]):
            self.report(
                node.id,
                "EmbeddedData",
                (
                    "additional embedded fields require review"
                    if marker
                    else "recipient fields require external inputs"
                ),
            )

    def routing_fields(self, root):
        """Find live branch, display and quota dependencies."""
        quality_reads = {}
        fields = set()
        # Quota definitions can survive a deleted field. For automatic and entry plans,
        # allow an optional contact column only for positive literal matches.
        # A blank input must leave an obsolete condition unsatisfied.
        if self.quotas:
            fields.update(
                k for data in self.quotas.definitions.values()
                for group in data["Logic"].values() if isinstance(group, dict)
                for term in group.values()
                if isinstance(term, dict) and term.get("LogicType") == "EmbeddedField"
                and isinstance(k := term.get("LeftOperand"), str)
                and (k in self.writers or (
                    isinstance(self.quotas, (DirectQuotaPlan, EntryQuotaPlan))
                    and term.get("Operator") == "EqualTo"
                    and isinstance(term.get("RightOperand"), str) and term["RightOperand"]
                ))
            )
        conditions = []
        for qid, count in self.question_placements.items():
            raw = self.raw.get(qid, {})
            if count and raw.get("QuestionType") == "SBS" and isinstance(raw.get("Choices"), dict):
                conditions.extend(
                    row.get("DisplayLogic") for row in raw["Choices"].values() if isinstance(row, dict)
                )
            logic = raw.get("DisplayLogic")
            if (
                count and isinstance(logic, dict)
                and not raw.get("InPageDisplayLogic")
                and logic.get("inPage") in (None, False, "false", "False")
            ):
                conditions.append(logic)
        display_count = len(conditions)
        display, branch, other = set(), set(), set(fields)
        nodes = [root]
        while nodes:
            node = nodes.pop()
            nodes.extend(node.children)
            conditions.append(node.branch_logic)
        for index, logic in enumerate(conditions):
            if not isinstance(logic, dict):
                continue
            for group in logic.values():
                if not isinstance(group, dict):
                    continue
                for test in group.values():
                    if (
                        not isinstance(test, dict)
                        or test.get("LogicType") != "EmbeddedField"
                    ):
                        continue
                    key = test.get("LeftOperand")
                    if isinstance(key, str):
                        fields.add(key)
                        if (
                            test.get("Operator") == "EqualTo"
                            and isinstance(test.get("RightOperand"), str) and test["RightOperand"].strip()
                            and "$" not in test["RightOperand"]
                        ):
                            (display if index < display_count else branch).add(key)
                        else:
                            other.add(key)
                        if canonical := quality_key(key):
                            quality_reads.setdefault(canonical, []).append(test)
                            fields.add(canonical)
                    right = test.get("RightOperand")
                    if isinstance(right, str) and test.get("Operator") in (
                        "Contains", "DoesNotContain"
                    ):
                        ref = re.fullmatch(r"\$\{e://Field/([^/{}]+)\}", right)
                        if ref:
                            fields.add(ref[1])
                            other.add(ref[1])
        return fields, quality_reads, display - other - branch, branch - other - display

    def prompt_keys(self, steps):
        """Only consider prompts reachable in the supplied part of the flow."""
        pending = list(steps)
        keys = set()
        while pending:
            step = pending.pop()
            pending.extend(step.children)
            if step.type not in ("block", "standard") or step.block_id not in self.blocks:
                continue
            for element in self.blocks[step.block_id].elements:
                text = self.raw.get(element.question_id, {}).get("QuestionText")
                keys.update(
                    key for match in PROMPT_FIELD.finditer(str(text or ""))
                    if match[1] and (key := prompt_field_key(match[1]))
                )
        return keys

    def guard_service_prompts(self, branch, plan):
        """An early service exit may return just a status, without the later stimulus."""
        fields = plan["fields"]
        if (
            len(fields) < 2 or not plan.get("request_fields") or plan.get("allow_empty")
            or branch.type != "branch" or not branch.children
            or branch.children[-1].type != "end_survey"
            or any(step.type not in ("block", "standard") for step in branch.children[:-1])
        ):
            return
        test = boolean_expression(branch.branch_logic, lambda term: term, combine=lambda *_: None)
        if (
            not test or test.get("LogicType") != "EmbeddedField"
            or test.get("LeftOperand") != next(iter(fields))
            or test.get("Operator") not in ("EqualTo", "NotEqualTo")
        ):
            return
        condition = self.branch_condition(branch.branch_logic)
        if not condition:
            return
        used = self.prompt_keys(branch.children)
        for key, reader in list(fields.items())[1:]:
            if key not in used:
                self.rules.append((reader, condition))
                plan.setdefault("skip_on_exit", {})[key] = branch.id

    def bind_service_inputs(self, node, outputs, dependencies, session_ip, nullable):
        """Read provider values at the original call site, stopping if absent."""
        fields, columns, details = {}, {}, {}
        if dependencies:
            # Use the current version, including a correction typed on an
            # earlier page. A result for the starting contact code is stale.
            sources = {}
            for key in dependencies:
                current = self.fields.get(key)
                if (not current or current[0] != self.positioned_fields.get(key)
                        or self.writers[key] != self.writer_spellings[key.casefold()]):
                    return False
                sources[key] = current[0]
            details["request_fields"] = sources
            details["expected_fields"] = {
                k: make_name(f"qsf_expected_{k}", node.id, self.scenario_field_names) for k in sources
            }
            self.names.update(details["expected_fields"].values())
        if session_ip:
            details["requires_session_ip_provider"] = True
        if nullable:
            details["allow_empty"] = nullable
        for key in outputs:
            column = make_name(f"qsf_service_{key}", node.id, self.scenario_field_names)
            self.names.add(column)
            if key in nullable:
                check = make_name(f"qsf_supplied_{key}", node.id, self.names)
                self.items.append(QuestionCompute(
                    question_name=check, result_type="text",
                    question_text="{{ 'ok' if (scenario | default({}))[" + repr(column)
                                  + "] is string else 'missing' }}",
                ))
                self.allocation_gates.append((check, "{{ " + check + ".answer }} != 'ok'"))
                details.setdefault("presence_checks", {})[key] = check
            conditions = ["v is string", "v | trim"] if key not in nullable else ["v is string"]
            for source, expected in details.get("expected_fields", {}).items():
                answer = details["request_fields"][source]
                conditions.extend([
                    f"{answer} is defined", f"{answer}.answer is string", f"{answer}.answer | trim",
                    f"{answer}.answer == (scenario | default({{}}))[{expected!r}] | default(none)",
                ])
            name = make_name(f"qsf_{key}", node.id, self.names)
            self.items.append(QuestionCompute(
                question_name=name,
                question_text=(
                    "{% set v = (scenario | default({}))[" + repr(column) + "] | default(none) %}"
                    "{{ (v if " + " and ".join(conditions) + " else '') | verbatim }}"
                ),
                result_type="text",
            ))
            if key in nullable:
                # The presence check owns the stop rule. Give the reader
                # its own background page so prompt groups remain complete.
                self.field_windows.append((len(self.items) - 1, len(self.items) - 1))
            else:
                self.allocation_gates.append((name, "{{ " + name + ".answer }} == ''"))
            self.fields[key] = name, set()
            self.recipient_fields.add(key)
            self.positioned_fields[key] = fields[key] = name
            columns[key] = column
        self.assignments.append(dict(
            kind="service_scenario_input", flow_id=node.id, fields=fields,
            scenario_fields=columns, response_keys=outputs, **details,
        ))
        self.report(
            node.id, "WebService",
            "Supply trusted text results for this attempt and match any expected request fields. "
            "No request is sent. Review other service effects separately.",
        )
        return True

    def bind_numeric_recipients(self, node, keys):
        """Keep missing values blank and reject malformed inputs before routing."""
        mapping = {}
        for key in keys:
            name = make_name(f"qsf_{key}", node.id, self.names)
            self.items.append(QuestionCompute(
                question_name=name,
                question_text=(
                    "{% set v = (scenario | default({}))[" + repr(key) + "] | default(none) %}"
                    "{{ '' if v is none or v == '' else "
                    "(v if v is number and v is not boolean and v - v == 0 else 'invalid') }}"
                ),
            ))
            self.allocation_gates.append((name, "{{ " + name + ".answer }} == 'invalid'"))
            self.fields[key] = name, set()
            self.numeric_fields[key] = self.positioned_fields[key] = mapping[key] = name
            self.optional_numeric_fields.add(key)  # A blank reader needs a guarded comparison.
        self.assignments.append(dict(
            kind="numeric_recipient_input", flow_id=node.id, fields=mapping
        ))

    def bind_quality_inputs(self, node, keys, *, options=None):
        mapping = {}
        for key in keys:
            name = make_name(f"qsf_{key}", node.id, self.names)
            self.items.append(QuestionCompute(
                question_name=name, question_text=quality_expression(key)
            ))
            self.allocation_gates.append((name, "{{ " + name + ".answer }} < 0"))
            self.quality_bindings[key] = mapping[key] = name
        self.assignments.append(dict(
            kind="response_quality_input", flow_id=node.id, fields=mapping, survey_options=options or {}
        ))
        self.report(node.id, "ResponseQuality", "A trusted provider must supply the required flags and scores at survey entry")

    def bind_panel_section(self, node, guard=None):
        """Read a trusted outcome at the authenticator and guard only its subtree."""
        prior, terminal, late = self.panel_sections[id(node)]
        flag = make_name("qsf_panel_verified", node.id, self.scenario_field_names)
        name = make_name("qsf_panel_check", node.id, self.names)
        self.items.append(QuestionCompute(
            question_name=name,
            question_text=(
                "{% set ok = (scenario | default({}))[" + repr(flag) + "] | default(none) %}"
                "{{ 1 if ok is true else (0 if ok is false else -1) }}"
            ),
        ))
        if guard:
            self.rules.append((name, guard))
        self.allocation_gates.append((name, "{{ " + name + ".answer }} " + ("!= 1" if terminal else "< 0")))
        fields, columns, previous = {}, {}, {}
        start = len(self.items)
        keys = [late["field"], *self.panel_inputs_for_prompts] if late else prior
        for key in keys:
            if late:
                fallback = "''"
                self.recipient_fields.add(key)
                self.piped_text_fields.add(key)
            else:
                if key not in self.recipient_fields or key not in self.fields:
                    continue
                old = previous[key] = self.fields[key][0]
                fallback = old + ".answer"
            column = columns[key] = make_name("qsf_panel_" + key, node.id, self.scenario_field_names)
            reader = fields[key] = make_name("qsf_verified_value_" + key, node.id, self.names)
            supplied = repr(column) + " in row"
            if late:
                supplied += " and row[" + repr(column) + "] is string"
            self.items.append(QuestionCompute(
                question_name=reader, result_type="text",
                question_text=(
                    "{% set row = scenario | default({}) %}"
                    "{% set v = row[" + repr(column) + "] if " + name + " is defined and "
                    + name + ".answer == 1 and "
                    + supplied + " else " + fallback + " %}"
                    "{{ (v if v is not none else '') | verbatim }}"
                ),
            ))
            self.fields[key] = reader, set()
            self.positioned_fields[key] = reader
            if guard:
                self.piped_text_fields.add(key)
        if fields:
            self.field_windows.append((start, len(self.items) - 1))
        plan = dict(
            kind="panel_section", flow_id=node.id, question=name, verified_field=flag,
            terminal=terminal, allow_retake=node.raw["Options"].get("allowRetake", False),
            fields=fields, scenario_fields=columns, previous_fields=previous,
        )
        if late:
            plan["exit_field"] = late
            plan["prompt_inputs"] = self.panel_inputs_for_prompts
            plan["prompt_fragments"] = sorted(self.panel_prompts)
        if node.raw["Options"].get("loadExistingSession") is True:
            plan["load_existing_session"] = True
            self.report(node.id, "PanelSession",
                        "The panel provider must resume the respondent's existing attempt before "
                        "starting a new one. A verification flag alone cannot restore answers.")
        self.assignments.append(plan)
        self.report(node.id, "Authenticator",
                    "Supply a trusted panel outcome and matching contact values. The external provider handles retries and retakes.")
        first = len(self.items)
        # A skipped gate has no answer. Render the absence explicitly so
        # later rules never depend on a missing value during substitution.
        condition = "'{{ " + name + " is defined and " + name + ".answer == 1 }}' == 'True'"
        if guard:
            nested = self.conditional_panel
            plan["branch_flow_id"] = nested.branch_id
            plan["skip_if"] = guard
            contact = {}
            for identity, keys in nested.recipients.items():
                for key in keys:
                    if key not in contact:
                        contact[key] = make_name("qsf_panel_" + key, node.id, self.scenario_field_names)
                self.panel_recipient_columns[identity] = {k: contact[k] for k in keys}
                self.piped_text_fields.update(keys)
            plan["conditional_columns"] = contact
        if not guard or not self.visit_literal_branch(node, condition, guard, set()):
            skip = exclude_when(guard, f"not ({condition})") if guard else "{{ " + name + ".answer }} != 1"
            for child in node.children:
                self.visit(child, skip)
        if not terminal:
            plan["protected_questions"] = [item.question_name for item in self.items[first:]]

    def bind_panel_input(self, node, routing):
        recipients, values, placement = self.panel_inputs[id(node)]
        field = make_name("qsf_panel_verified", node.id, self.scenario_field_names)
        name = make_name("qsf_panel_check", node.id, self.names)
        self.items.append(QuestionCompute(
            question_name=name,
            question_text=(
                "{{ 1 if scenario is defined and scenario[" + repr(field)
                + "] is true else 0 }}"
            ),
        ))
        self.allocation_gates.append((name, "{{ " + name + ".answer }} != 1"))
        # Avoid materializing unrelated contact fields in the answer record.
        used = set(routing)
        for qid, count in self.question_placements.items():
            if not count:
                continue
            raw = self.raw.get(qid, {})
            texts = [raw.get("QuestionText")]
            choices = raw.get("Choices")
            if raw.get("QuestionType") == "MC" and raw.get("Selector") in (
                "SAVR", "SAHR", "SACOL", "DL"
            ) and isinstance(choices, dict):
                texts.extend(c.get("Display") for c in choices.values() if isinstance(c, dict))
            for text in texts:
                if isinstance(text, str):
                    used.update(self.field_key(k) for k in re.findall(r"\$\{e://Field/([^{}]+)\}", text))
        keys = [key for key in recipients if key in used]
        child, = node.children
        self.assignments.append(dict(
            kind="panel_lookup", flow_id=node.id, question=name,
            verified_field=field, recipient_fields=keys, declaration_flow_id=child.id,
            declaration_placement=placement,
        ))
        self.report(node.id, "Authenticator",
                    "A trusted external panel must verify the respondent and supply the matching scenario row")
        if keys:
            self.bind_recipient_fields(child, keys)
            self.piped_text_fields.update(keys)
        if values:
            self.bind_positioned_literals(child, values)

    def location_column(self, kind, flow_id):
        if kind not in self.location_columns:
            key = make_name("qsf_location_" + kind.lower(), "location", self.scenario_field_names)
            self.location_columns[kind] = key
            self.names.add(key)
            self.assignments.append(dict(
                kind="location_input", flow_id=flow_id, source=kind, scenario_field=key,
            ))
            self.report(flow_id, "LocationInput",
                        f"Supply {kind} in scenario column {key} before deployment")
        return self.location_columns[kind]

    def bind_start_date(self, node):
        from ...coop.start_date import StartDate

        entries = node.raw.get("EmbeddedData")
        if (
            node.type != "embedded_data" or node.children or not isinstance(entries, list)
            or len(entries) != 1 or not isinstance(entries[0], dict)
            or node.raw.keys() - {"Type", "FlowID", "EmbeddedData", "Description"}
        ):
            return False
        entry = entries[0]
        key = entry.get("Field")
        if (
            entry.get("Value") != "${date://CurrentDate/DM}"
            or self.source.language != "EN" or entry.get("Type") != "Custom"
            or not isinstance(key, str) or not key.isidentifier()
            or self.writer_spellings[key.casefold()] != 1
            or entry.get("VariableType") not in (None, "String")
            or entry.get("DataVisibility") or entry.get("AnalyzeText")
            or entry.keys() - {"Type", "Field", "Value", "Description", "VariableType", "DataVisibility", "AnalyzeText"}
        ):
            return False
        column = make_name("qsf_start_date", node.id, self.scenario_field_names)
        self.start_date = StartDate(
            field=column, time_zone=self.time_zone, format="weekday_month_day"
        ).model_dump()
        self.start_date_key = key
        self.names.add(column)
        name = make_name(f"qsf_{key}", node.id, self.names)
        clock = "scenario." + column
        self.items.append(QuestionCompute(
            question_name=name,
            question_text="{{ (" + clock + " if scenario is defined and " + clock
                          + " is string else '') | verbatim }}",
            result_type="text",
        ))
        self.allocation_gates.append((name, "{{ " + name + ".answer }} == ''"))
        self.fields[key] = name, set()
        self.piped_text_fields.add(key)
        self.positioned_fields[key] = name
        # The missing-input gate already owns this compute-only page.
        self.assignments.append(dict(kind="start_date", flow_id=node.id, fields={key: name},
                                     scenario_field=column))
        return True

    def bind_recipient_fields(
        self, node, keys, *, inferred=False, location_columns=None, marker=None, branch_id=None,
    ):
        start = len(self.items)
        mapping = {}
        previous = {k: self.fields[k][0] for k in keys if k in self.fields} if marker and location_columns else {}
        for field in keys:
            name = make_name(f"qsf_{field}", node.id, self.names)
            column = location_columns[field] if location_columns else field
            expression = "value if value is not none else ''"
            if marker:
                prior = self.fields.get(field)
                fallback = f"{prior[0]}.answer" if prior else "''"
                expression = (
                    f"({expression}) if {marker} is defined and {marker}.answer == 'taken' "
                    f"else {fallback}"
                )
                self.guaranteed_field_domains.pop(field, None)
            self.items.append(
                QuestionCompute(
                    question_name=name,
                    question_text=(
                        "{% set value = (scenario | default({}))["
                        + repr(column) + "] | default('') %}{{ (" + expression + ") | verbatim }}"
                    ),
                    result_type="text",
                )
            )
            self.fields[field] = name, set()
            self.recipient_fields.add(field)
            self.positioned_fields[field] = name
            mapping[field] = name
        self.field_windows.append((start, len(self.items) - 1))
        self.assignments.append(
            dict(
                kind=("conditional_recipient_input" if marker else
                      "location_alias" if location_columns else
                      "contact_scenario_input" if inferred else "recipient_scenario_input"),
                flow_id=node.id, fields=mapping,
                **({"scenario_fields": location_columns} if location_columns else {}),
                **({"previous_fields": previous} if previous else {}),
                **({"condition_question": marker, "branch_flow_id": branch_id} if marker else {}),
            )
        )

    def record_assigned_rows(self, rows, bindings):
        """Track jointly assigned literal columns by native answer version."""
        if len(rows) < 2 or len(bindings) < 2:
            return
        names = {
            key: name for key, name in bindings.items()
            if all(isinstance(row.get(key), str) for row in rows)
        }
        if len(names) >= 2:
            self.assigned_rows.append((names, rows))

    def bind_scenario_fields(self, node, rows):
        start = len(self.items)
        keys = dict.fromkeys(field for row in rows for field in row)
        for field in keys:
            name = make_name(f"qsf_{field}", node.id, self.names)
            missing = any(field not in row for row in rows)
            expression = "scenario[" + repr(field) + "]"
            if missing:
                expression += " | default('')"
                self.positioned_fields[field] = name
            self.items.append(
                QuestionCompute(
                    question_name=name,
                    question_text="{{ " + expression + " }}",
                    result_type="text",
                )
            )
            domain = {row.get(field, "") for row in rows}
            self.fields[field] = name, domain
            if (
                not missing
                or field in self.stratified_fields
                or self.writers[field] == sum(field in row for row in rows)
            ):
                self.guaranteed_field_domains[field] = domain
        self.field_windows.append((start, len(self.items) - 1))
        audit = dict(
            kind="scenario_list",
            flow_id=node.id,
            method=self.scenario_list_method,
            fields={key: self.fields[key][0] for key in keys},
        )
        self.record_assigned_rows(rows, audit["fields"])
        self.assignments.append(audit)
        return audit

    def draw_sources(self, node, guard=None):
        """Only read completed, unambiguous writes outside this draw."""
        if not self.literal_writes or not self.plain_draw(node):
            return None
        outputs = writer_counts(node)
        sources = {}
        for key, (name, domain) in self.fields.items():
            if key in outputs:
                continue
            if domain and (
                self.guaranteed_field_domains.get(key) == domain
                or (guard and self.guarded_draw_answers.get(name) == guard)
            ):
                sources[key] = name, domain
            elif guard and not domain and self.branch_domains.get(name):
                # Inside the writing branch, only its new literal can reach
                # the draw, even if the fallback is open-ended scenario text.
                sources[key] = name, self.branch_domains[name]
        return sources

    @staticmethod
    def record_pipes(audit, rows):
        inputs = {}
        for row in rows:
            for value in row.values():
                if isinstance(value, PipedWrite):
                    inputs.update(value.inputs)
        if inputs:
            audit["field_inputs"] = inputs

    def shuffled_writes(self, node, writes, guard=None, last_field=None):
        # At entry the scenario identifies the last writer. At a later draw,
        # every write is shuffled when the respondent reaches the randomizer.
        start = len(self.items)
        draws = []
        for index in range(len(writes) - 1 - int(last_field is not None)):
            name = make_name(f"qsf_{node.id}_draw_{index + 1}", node.id, self.names)
            draws.append(name)
            self.items.append(QuestionRandom(question_name=name))
            if guard:
                self.rules.append((name, guard))
        order = make_name(f"{node.id}_DO", "qsf_write_order", self.names)
        self.items.append(
            QuestionCompute(
                question_name=order,
                question_text=write_order_template(writes, draws, last_field),
                result_type="text",
            )
        )
        if guard:
            self.rules.append((order, guard))
        self.field_windows.append((start, len(self.items) - 1))
        audit = dict(
            write_order=order, writes={k: source_row(v) for k, v in writes.items()},
            order_draws=draws,
        )
        self.record_pipes(audit, writes.values())
        if last_field:
            audit["last_writer_field"] = last_field
            return audit

        start = len(self.items)
        fields = {}
        for field in dict.fromkeys(key for row in writes.values() for key in row):
            values = {flow: row[field] for flow, row in writes.items() if field in row}
            name = make_name(f"qsf_{field}", node.id, self.names)
            previous, prior_domain = self.fields.get(field, (None, {""}))
            fallback = previous + ".answer" if guard and previous else "''"
            self.items.append(
                QuestionCompute(
                    question_name=name,
                    question_text=last_write_template(order, values, fallback=fallback),
                    result_type="text",
                )
            )
            fields[field] = name
            domain = write_domain(values.values())
            if guard:
                domain.update(prior_domain)
                if previous:
                    audit.setdefault("fallback_fields", {})[field] = previous
            self.fields[field] = name, domain
            if guard is None:
                self.guaranteed_field_domains[field] = domain
        self.field_windows.append((start, len(self.items) - 1))
        self.positioned_fields.update(fields)
        if guard is None:
            # Columns present in every write share the same final writer.
            self.record_assigned_rows(list(writes.values()), fields)
        audit.update(kind="shuffled_field_writes", flow_id=node.id, fields=fields)
        if guard:
            audit["eligibility"] = guard
        return audit

    def sampled_treatment_groups(self, node, prepare):
        """Validate independent flags, local condition draws and their pages."""
        if not (
            self.allocation_scope and node.randomizer.evenly is True
            and 1 < (node.randomizer.present or 0) < len(node.children)
            and self.plain_draw(node) and self.complete_group_visits(node)
            and all(c.type == "group" and len(c.children) >= 3 for c in node.children)
        ):
            return None
        rows, arms = [], []
        outputs = {key.casefold() for key in writer_counts(node)}
        seen = set()
        for group in node.children:
            flag, *steps = group.children
            if (
                group.raw.keys() - {"Type", "FlowID", "Description", "Flow"}
                or flag.type != "embedded_data"
                or steps[-1].type not in ("block", "standard")
            ):
                return None
            values = initial_literals(flag)
            if not values or len(values) != len(flag.raw["EmbeddedData"]) or not self.supports_positioned_literal(flag) or any(
                key.startswith("Q_") or self.writer_spellings[key.casefold()] != 1
                or "{" in value or "}" in value for key, value in values.items()
            ):
                return None
            # Every computed value moves with its group. No sibling, earlier
            # page or other writer can depend on the order of the sample.
            available = {key.casefold() for key in values}
            local_draws = 0
            for step in steps:
                if step.type in ("block", "standard"):
                    if not block_arm_steps(step, self.blocks, self.allocation_scope, nested=True):
                        return None
                    reads = {key.casefold() for key in self.arm_field_references(step)}
                    if reads & (outputs - available):
                        return None
                elif (
                    step.type == "randomizer" and step.randomizer.present == 1
                    and all(c.type == "embedded_data" for c in step.children)
                    and prepare(step)
                ):
                    counts = writer_counts(step)
                    if any(
                        k.casefold() in available or self.writer_spellings[k.casefold()] != n
                        for k, n in counts.items()
                    ):
                        return None
                    available.update(k.casefold() for k in counts)
                    local_draws += 1
                else:
                    return None
            if not local_draws or seen & available:
                return None
            seen.update(available)
            rows.append(values)
            arms.append(steps)
        return rows, arms

    def nested_treatments(self, root, guard, writers):
        """Validate the complete tree before installing a draw or binding a field."""
        if not self.literal_writes or not (
            root.randomizer.present == len(root.children)
            or any(
                arm.type == "randomizer"
                or (arm.type == "group" and any(step.type == "randomizer" for step in arm.children))
                for arm in root.children
            )
        ):
            return False

        plans = {}

        def prepare(node):
            if not node.id or node.id in plans:
                return False
            if node.randomizer.present != 1:
                # A full permutation can move complete treatment draws. Keep
                # every allocator inside its own section and reject sibling
                # reads or writes that would depend on the realized order.
                if (
                    node is root and len(node.children) >= 2
                    and node.randomizer.present == len(node.children)
                    and self.plain_draw(node) and node.randomizer.evenly is not None
                    and distinct_draw_visits(node)
                    and any(c.type == "randomizer" and writer_counts(c) for c in node.children)
                    and all(c.id for c in node.children)
                ):
                    outputs = set()
                    for child in node.children:
                        counts = writer_counts(child)
                        if not counts:
                            if not block_arm_steps(child, self.blocks, self.allocation_scope, nested=True):
                                return False
                            continue
                        keys = {k.casefold() for k in counts}
                        if (
                            keys & outputs or child.type != "randomizer"
                            or child.randomizer.present != 1 or not prepare(child)
                        ):
                            return False
                        outputs.update(keys)
                    if any(k.casefold() in outputs for k in self.arm_field_references(node)):
                        return False
                    plans[node.id] = node, None, None  # Full shuffle of independent sections.
                    return True
                sample = self.sampled_treatment_groups(node, prepare)
                if sample:
                    plans[node.id] = node, *sample
                    return True
                shuffle = page_writes(self, node)
                if not shuffle:
                    return False
                plans[node.id] = node, shuffle, None
                return True
            if (
                not self.plain_draw(node)
                or node.randomizer.evenly is None or len(node.children) < 2
                or (node.randomizer.evenly and not self.allocation_scope)
            ):
                return False
            if all(child.type in ("embedded_data", "randomizer") for child in node.children):
                # Each nested draw is one alternative, irrespective of its leaf
                # count. Only a direct write belongs to this level's field row.
                rows, arms = [], []
                for child in node.children:
                    if child.type == "randomizer":
                        if not prepare(child):
                            return False
                        rows.append({})
                        arms.append([child])
                        continue
                    try:
                        row = literal_field_row(child, scenario_rows=False)
                    except ValueError:
                        return False
                    if (
                        not row or not self.supports_positioned_literal(child)
                        or any(key.startswith("Q_") or "{" in value or "}" in value
                               for key, value in row.items())
                    ):
                        return False
                    rows.append(row)
                    arms.append([])
                if node.id in plans:
                    return False
                plans[node.id] = node, rows, arms
                return True

            fields, arms = [], []
            trailing = node.randomizer.evenly and all(
                group.type == "group" and len(group.children) >= 2
                and group.children[-1].type == "embedded_data"
                and all(step.type in ("standard", "block") for step in group.children[:-1])
                for group in node.children
            )
            for group in node.children:
                if (
                    group.type != "group" or len(group.children) < 2
                    or group.raw.keys() - {"Type", "FlowID", "Description", "Flow"}
                ):
                    return False
                field = group.children[-1 if trailing else 0]
                if (
                    field.type != "embedded_data"
                    or not isinstance(field.raw.get("EmbeddedData"), list)
                    or not all(isinstance(f, dict) for f in field.raw["EmbeddedData"])
                    or not self.supports_positioned_literal(field)
                ):
                    return False
                fields.append(field)
                steps = []
                for child in (group.children[:-1] if trailing else group.children[1:]):
                    if steps and steps[-1].type == "end_survey":
                        return False
                    plain = self.selected_arm_steps(child, nested=True, inside_group=True)
                    if plain:
                        steps.extend(plain)
                    elif child.type == "randomizer" and prepare(child):
                        steps.append(child)
                    else:
                        return False
                arms.append(steps)
            draw = replace(node, children=fields)
            try:
                rows = treatment_rows(
                    draw, writer_counts(draw),
                    target="balanced" if node.randomizer.evenly else "uniform",
                    allow_sparse=trailing,
                )
            except ValueError:
                return False
            if trailing and self.arm_field_references(node).intersection(
                key for row in rows for key in row
            ):
                return False
            if node.id in plans or any(
                key.startswith("Q_") or "{" in value or "}" in value
                for row in rows for key, value in row.items()
            ):
                return False
            plans[node.id] = node, rows, arms
            return True

        if not prepare(root) or (len(plans) < 2 and not isinstance(plans[root.id][1], PageWrites)):
            return False
        # External writes need a complete, ordered inventory. Stratified
        # fields have one and forward the previous value on skipped paths.
        counts = writer_counts(root)
        folded = Counter()
        for key, count in writers.items():
            folded[key.casefold()] += count
        if any(
            key not in self.stratified_fields and folded[key.casefold()] != count
            for key, count in counts.items()
        ):
            return False
        self.emit_treatment_draw(root, guard, plans)
        return True

    def emit_treatment_draw(self, node, guard, plans):
        """Advance fields through skipped siblings without entering their allocators."""
        _, rows, arms = plans[node.id]
        if rows is None:
            def visit(index):
                child = node.children[index]
                if child.id in plans:
                    self.emit_treatment_draw(child, guard, plans)
                else:
                    self.visit(child, guard, arm_guard=guard)

            self.shuffle_flow_blocks(node, guard, visit_round=visit)
            if self.order_plans and self.order_plans[-1]["flow_id"] == node.id:
                order = self.order_plans[-1]
                order["treatment_sections"] = {
                    child.id: label for child, label in zip(node.children, order["blocks"], strict=True)
                    if child.id in plans
                }
            return
        if isinstance(rows, PageWrites):
            emit_page_writes(self, node, guard, rows)
            return
        if node.randomizer.present > 1:
            self.shuffle_flow_blocks(
                node, guard, sample_size=node.randomizer.present,
                membership_rows=rows, treatment_plans=plans,
            )
            return
        # An inactive sibling must forward every previously selected value,
        # including a field present in only the last arm of a sparse draw.
        preserve = {
            key for row in rows for key in row
            if guard or any(key not in other for other in rows)
        }
        if (
            node.children[0].type == "group"
            and node.children[0].children[-1].type == "embedded_data"
        ):
            audit = self.allocate_at_entry(node, guard)
            alternatives = self.selected_blocks(node, arms, audit["question"], guard, None)
            self.bind_selected_fields(node, rows, guard, audit, preserve=preserve)
            for key in preserve:
                self.guaranteed_field_domains.pop(key, None)
            for alternative, arm, row in zip(alternatives, node.children, rows):
                alternative.update(fields_flow_ids=[arm.children[-1].id], values=source_row(row))
            audit.update(alternatives=alternatives, fields_after_blocks=True)
            self.assignments.append(audit)
            return
        if node.randomizer.evenly:
            self.balanced_fields(node, rows, guard, preserve=preserve)
        else:
            draw = make_name(f"qsf_draw_{len(self.assignments)+1}", node.id, self.names)
            self.uniform_fields(node, draw, rows, guard, preserve=preserve)
        audit = self.assignments[-1]
        for key in preserve:
            self.guaranteed_field_domains.pop(key, None)
        for i, (arm, steps) in enumerate(zip(node.children, arms)):
            if arm.type == "embedded_data":
                continue  # The selected row already applied this write.
            start = len(self.items)
            if node.randomizer.evenly:
                name = audit["question"]
                answer = "{{ " + name + ".answer if " + name + " else 'None' }}"
                skip = answer + " != " + repr(str(i))
            else:
                answer = "{{ " + draw + ".answer if " + draw + " else -1 }}"
                skip = f"not ({i/len(arms)!r} <= {answer} and {answer} < {(i+1)/len(arms)!r})"
            inactive = exclude_when(guard, skip)
            self.visit_selected_steps(arm, steps, inactive, inactive, plans)
            members = [q.question_name for q in self.items[start:]]
            if not members:
                self.report(arm.id, "Randomizer", "treatment alternative yielded no questions")
            details = dict(flow_id=arm.id, questions=members)
            if arm.type == "group":
                details["fields_flow_id"] = arm.children[0].id
            if node.randomizer.evenly:
                audit["alternatives"][i].update(details)
            else:
                audit.setdefault("arms", []).append(details)

    def arms_with_writes(self, node):
        """Validate all writers before compiling ordered pick-one alternatives."""
        if not any(
            arm.type == "group" and any(step.type == "branch" for step in arm.children)
            for arm in node.children
        ):
            return None
        arms, branches = [], []
        fields = set()
        for arm in node.children:
            if arm.type != "group":
                steps = self.selected_arm_steps(arm, nested=True)
            else:
                if arm.raw.keys() - {"Type", "FlowID", "Description", "Flow"}:
                    return None
                steps = []
                for step in arm.children:
                    if steps and steps[-1].type == "end_survey":
                        return None
                    if not (
                        step.type == "branch" and step.branch_logic and step.children
                        and all(c.type == "embedded_data" for c in step.children)
                    ):
                        members = self.selected_arm_steps(step, nested=True, inside_group=True)
                        if not members:
                            return None
                        steps.extend(members)
                        continue
                    if not steps:
                        return None
                    for action in step.children:
                        values = initial_literals(action, branch=True)
                        if (
                            not values or len(values) != len(action.raw["EmbeddedData"])
                            or any("{" in value for value in values.values())
                        ):
                            return None
                        fields.update(values)
                    branches.append(step)
                    steps.append(step)
            if not steps:
                return None
            arms.append(steps)
        if not fields or any(
            key.startswith("Q_") or self.writers[key] != self.writer_spellings[key.casefold()]
            for key in fields
        ):
            return None
        eligible, _ = self.conditional_literal_fields(branches, self.writer_spellings, {})
        if fields != eligible:
            return None
        # visit_literal_branch guards the marker, leaving the computation
        # free to forward the previous value through every unselected arm.
        self.conditional_fields.update(fields)
        return arms

    def randomizer(self, node, guard, uncertain, writers, *, arm_guard=None):
        policy = node.randomizer
        if not uncertain and isinstance(self.quotas, ExitDrawPlan) and id(node) in self.quotas.draws:
            return self.quotas.emit(self, node, guard)
        if empty_flow_draw(node):
            return True
        if any(child.type == "end_survey" for child in node.children) and (
            not self.plain_draw(node) or not distinct_draw_visits(node)
        ):
            self.report(node.id, "Randomizer", "Ambiguous exit selection or repeated flow ID")
            return False
        if not uncertain:
            writers = self.draw_writers(node, writers)
        if len(node.children) == 1:
            self.report(
                node.id,
                "Randomizer",
                "Single-child draw has an unsupported count or setting",
            )
            return False
        if not (uncertain or self.scripted):
            writes = shuffled_field_writes(node, writers, sources=self.draw_sources(node, guard))
            if writes and not (guard and self.piped_text_fields.intersection(writer_counts(node))):
                self.assignments.append(self.shuffled_writes(node, writes, guard))
                return True
            if (self.service_groups and self.literal_writes and not guard and node.children
                    and all(child.type == "group" and child.children
                            and self.service_groups.get(child.children[0].id) == (child.id, node.id)
                            for child in node.children)):
                return self.shuffle_flow_blocks(node, guard)
            if shuffled_treatments(self, node, guard):
                return True
            if self.nested_treatments(node, guard, writers):
                return True
            if self.shuffle_blocks_and_literals(node, guard, arm_guard):
                return True
        if policy.evenly is True and policy.present == 1:
            if self.allocation_scope is None:
                self.report(
                    node.id,
                    "Randomizer",
                    "balanced allocation requires allocation_scope (CLI: --allocation-scope), stable agent.respondent_id values, and a persistent shared-state backend",
                )
                return False
            if (
                not (uncertain or node.raw.get("BranchLogic"))
                and len(node.children) >= 2
            ):
                # Qualtrics filters direct branch alternatives before allocation.
                # With one shared predicate, all arms become eligible together.
                candidate, eligible = node, guard
                conditions = None
                # Commit a shared set of quota reads only after every arm
                # and its body can be represented by a native allocation.
                reads = {}
                if not guard:
                    admission_display(self, node)
                gated = self.conditional_draw_arms(node, quota_reads=reads)
                if not gated:
                    reads.clear()
                else:
                    candidate, conditions = gated
                    if not reads and len(set(conditions)) == 1:
                        eligible = exclude_when(guard, f"not ({conditions[0]})")
                        conditions = None
                if services := self.service_arms(candidate):
                    arms, lookups = services
                    return self.balanced_randomizer(
                        candidate, arms, eligible, conditions=conditions, quota_reads=reads,
                        lookups=lookups,
                    )
                grouped = self.treatment_group_arms(candidate, writers, target="balanced")
                if grouped:
                    rows, arms = grouped
                    return self.balanced_randomizer(
                        candidate, arms, eligible, rows, conditions, quota_reads=reads
                    )
                if self.pick_one_arm_fields(
                    candidate, eligible, writers, conditions, quota_reads=reads
                ):
                    return True
                if candidate is node and not guard and self.literal_writes and self.plain_draw(node):
                    arms = self.arms_with_writes(node)
                    if arms:
                        return self.balanced_randomizer(node, arms)
                arms = [self.selected_arm_steps(child) for child in candidate.children]
                if not all(arms) and (calculated := calculated_arms(self, candidate)):
                    arms, plans = calculated
                    self.arm_calculations.update(plans)
                # Keep a blank alternative in the allocator. It consumes an
                # assignment like every other arm but has no question pages.
                if all(arms) or (
                    candidate is node and self.plain_draw(node) and any(arms)
                    and all(
                        steps or empty_flow_draw(selected_single_child(child))
                        for steps, child in zip(arms, node.children)
                    )
                ):
                    return self.balanced_randomizer(
                        candidate, arms, eligible, conditions=conditions, quota_reads=reads
                    )
            fields = self.pick_one_field_draw(node)
            if not (uncertain or node.raw.get("BranchLogic")) and all(
                child.type == "embedded_data" for child in fields.children
            ):
                try:
                    rows = treatment_rows(
                        fields,
                        writers,
                        target="balanced",
                        allow_sparse=self.literal_writes,
                        sources=(self.draw_sources(node, guard) or {})
                        | self.incoming_draw_answers.get(id(node), {}),
                    )
                except ValueError as exc:
                    if (
                        guard is None and not self.scripted
                        and any(
                            "<" in str(child.raw.get("EmbeddedData"))
                            or "/QuestionText}" in str(child.raw.get("EmbeddedData"))
                            for child in node.children
                        )
                    ):
                        try:
                            rows, bank = treatment_prompts(self, node, writers, allow_sparse=True)
                        except ValueError:
                            pass
                        else:
                            return self.balanced_fields(node, rows, guard, prompt_bank=bank)
                    self.report(node.id, "Randomizer", str(exc))
                    return False
                return self.balanced_fields(node, rows, guard)

        if (
            not uncertain
            and policy.evenly is not None
            and 1 < (policy.present or 0) < len(node.children)
            and self.plain_draw(node)
            and distinct_draw_visits(node)
            and all(
                block_arm_steps(child, self.blocks, self.allocation_scope, nested=True)
                for child in node.children
            )
        ):
            if policy.evenly and not self.allocation_scope:
                self.report(
                    node.id,
                    "Randomizer",
                    "balanced block sampling requires allocation_scope",
                )
                return False
            return self.shuffle_flow_blocks(node, guard, sample_size=policy.present)
        if (
            not uncertain and not self.scripted and policy.evenly is True
            and self.allocation_scope and 1 < (policy.present or 0) < len(node.children)
            and self.plain_draw(node) and distinct_draw_visits(node)
            and self.balanced_eligible_blocks(node, guard)
        ):
            return True
        positions = []
        if (
            len(node.children) >= 2
            and not uncertain
            and (
                (
                    full_block_shuffle(node)
                    and (not guard or block_arm_steps(node, self.blocks, self.allocation_scope))
                )
                or self.exhausts_eligible_branches(node)
                or self.full_draw_with_conditional_arms(node, positions)
            )
        ):
            # Plan a full permutation. A reached stop marker can end
            # execution before the remaining steps are served.
            return self.shuffle_flow_blocks(
                node, guard, arm_guard=arm_guard if full_block_shuffle(node) else None,
                positions=positions,
            )
        if (
            not uncertain and not self.scripted and policy.evenly is False
            and 1 <= (policy.present or 0) < len(node.children)
            and self.uniform_eligible_blocks(node, guard)
        ):
            return True
        if (
            policy.evenly is not False
            or policy.present != 1
            or not node.children
            or node.raw.get("BranchLogic")
        ):
            self.report(
                node.id,
                "Randomizer",
                f"selection count {policy.present}, even presentation {policy.evenly}; "
                "children included in source order without allocation",
            )
            return False
        # For a uniform pick-one with the same entry test on every arm,
        # the pool is either empty or complete. Apply that test once before
        # drawing, including when the entire draw moves inside a shuffle.
        # Distinct tests must never be approximated by post-draw filtering.
        if not uncertain and not self.scripted:
            common = self.common_branch_draw(node)
            if common:
                node, condition = common
                if condition != "True":
                    guard = exclude_when(guard, f"not ({condition})")
        if (
            not uncertain and not self.scripted
            and any(c.type == "group" for c in node.children)
            and self.pick_one_arm_fields(node, guard, writers)
        ):
            return True
        draw = make_name(f"qsf_draw_{len(self.assignments)+1}", node.id, self.names)
        direct = all(c.type in ("block", "standard") for c in node.children)
        ordered = None
        if not (direct or guard or uncertain) and self.literal_writes and self.plain_draw(node):
            ordered = self.arms_with_writes(node)
        if direct or ordered or (
            not uncertain
            and self.plain_draw(node)
            and not all(empty_flow_draw(selected_single_child(c)) for c in node.children)
            and all(
                empty_flow_draw(selected_single_child(child))
                or self.selected_arm_steps(child, nested=True)
                for child in node.children
            )
        ):
            self.items.append(QuestionRandom(question_name=draw))
            if guard:
                self.rules.append((draw, guard))
            self.assignments.append(
                dict(
                    flow_id=node.id,
                    draw=draw,
                    alternatives=[c.id for c in node.children],
                )
            )
            # A skipped inner draw has no answer. Its alternatives should all
            # be skipped even when the navigator evaluates their rules.
            answer = "{{ " + draw + ".answer }}"
            if guard:
                answer = "{{ " + draw + ".answer if " + draw + " else -1 }}"
            if not uncertain:
                self.index_pick_one(node, draw)
            for i, child in enumerate(node.children):
                n = len(node.children)
                skip = f"not ({i/n!r} <= {answer} and {answer} < {(i+1)/n!r})"
                self.uniform_arms[draw, i] = skip, i / n, (i + 1) / n
                with self.selected_path(draw, i, skip):
                    if child.type == "group":
                        steps = ordered[i] if ordered else self.selected_arm_steps(child, nested=True)
                        self.visit_selected_steps(child, steps, exclude_when(guard, skip), skip)
                    else:
                        self.visit(child, exclude_when(guard, skip), uncertain, arm_guard=skip)
            return True
        try:
            if uncertain:
                raise ValueError("assignment depends on earlier eligibility")
            rows = treatment_rows(
                self.pick_one_field_draw(node), writers, allow_sparse=self.literal_writes,
                sources=self.draw_sources(node, guard),
            )
        except ValueError as exc:
            self.report(node.id, "Randomizer", str(exc))
            return False
        return self.uniform_fields(node, draw, rows, guard)

    def balanced_eligible_blocks(self, node, guard):
        """Reserve up to K blocks from the pool admitted before this draw."""
        if not any(arm.type == "branch" for arm in node.children):
            return False
        for arm in node.children:
            if arm.type == "branch":
                # Branches keyed to a previous subset's field writes must
                # still prove their coverage. Never draw a second sample.
                if len(arm.children) != 1 or not boolean_expression(
                    arm.branch_logic,
                    lambda test: "True" if test.get("LogicType") == "Question" else None,
                ):
                    return False
                arm = arm.children[0]
            if arm.type not in ("standard", "block") or not block_arm_steps(
                arm, self.blocks, self.allocation_scope, nested=True
            ):
                return False
        gated = self.conditional_draw_arms(node)
        if not gated:
            return False
        candidate, conditions = gated
        pool, empty = self.eligible_pool(node, conditions, guard)
        return self.shuffle_flow_blocks(
            candidate, empty, sample_size=node.randomizer.present, pool=pool,
        )

    def uniform_eligible_blocks(self, node, guard):
        """Sample only eligible direct branch alternatives, before visiting their blocks."""
        if not distinct_draw_visits(node) or not all(
            arm.type == "branch" and len(arm.children) == 1
            and full_block_shuffle(arm.children[0])
            and block_arm_steps(arm.children[0], self.blocks, self.allocation_scope, nested=True)
            for arm in node.children
        ):
            return False
        gated = self.conditional_draw_arms(node)
        if not gated:
            return False
        candidate, conditions = gated
        if node.randomizer.present == 1 and len(set(conditions)) == 1:
            # Keep the existing single draw and shared entry guard.
            return False
        pool, empty = self.eligible_pool(node, conditions, guard)
        start = len(self.items)
        draws = []
        for i in range(node.randomizer.present):
            name = make_name(f"qsf_sample_{i+1}", node.id, self.names)
            draws.append(name)
            self.items.append(QuestionRandom(question_name=name))
            self.rules.append((name, empty))
        name = make_name("qsf_selected_arms", node.id, self.names)
        self.items.append(QuestionCompute(
            question_name=name, result_type="text",
            question_text=eligible_sample_template(pool.question_name, draws),
        ))
        self.rules.append((name, empty))
        self.field_windows.append((start, len(self.items) - 1))
        # The persisted sample supplies membership. Native block order
        # independently permutes the selected pages for this interview.
        sample = dict(question=name, pool=pool.question_name, draws=draws)
        return self.shuffle_flow_blocks(
            candidate, guard, sample_size=node.randomizer.present, uniform_sample=sample,
        )

    def shuffle_blocks_and_literals(self, node, guard, arm_guard):
        """Move independent field steps alongside pages in a full permutation."""
        if (
            not self.literal_writes or not self.plain_draw(node) or not node.id
            or node.randomizer.evenly is None
            or node.randomizer.present != len(node.children)
            or not any(c.type == "embedded_data" for c in node.children)
            or not any(c.type in ("standard", "block") for c in node.children)
            or not all(c.id for c in node.children)
            or node.id in {c.id for c in node.children}
            or len({c.id for c in node.children}) != len(node.children)
        ):
            return False
        writes = {}
        for child in node.children:
            if child.type == "embedded_data":
                values = initial_literals(child)
                if (
                    not values or len(values) != len(child.raw["EmbeddedData"])
                    or not self.supports_positioned_literal(child)
                    or any(
                        self.writers[k] != 1 or self.writer_spellings[k.casefold()] != 1
                        or k.startswith("Q_") or k in self.fields
                        for k in values
                    )
                ):
                    return False
                writes[child.id] = values
            elif not (
                child.type in ("block", "standard") and child.block_id in self.blocks
                and not child.children and not child.raw.keys() - {"Type", "FlowID", "ID"}
            ):
                return False
        # A sibling might run before or after the write. Never compile
        # such a read against a fixed version based on declaration order.
        outputs = {key.casefold() for values in writes.values() for key in values}
        if any(key.casefold() in outputs for key in self.arm_field_references(node)):
            return False

        def bind(index):
            child = node.children[index]
            if child.id not in writes:
                self.visit(child, guard, arm_guard=arm_guard)
                return
            marker = None
            if guard:
                marker = make_name("qsf_write_taken", child.id, self.names)
                start = len(self.items)
                self.items.append(QuestionCompute(
                    question_name=marker, question_text="taken", result_type="text",
                ))
                self.field_windows.append((start, start))
                self.rules.append((marker, guard))
            self.bind_positioned_literals(
                child, writes[child.id], marker=marker,
                shuffled_in=node.id, eligibility=guard,
            )

        return self.shuffle_flow_blocks(node, guard, visit_round=bind)

    def shuffle_flow_blocks(
        self, node, guard, *, sample_size=None, visit_round=None, uniform_sample=None,
        arm_guard=None, positions=(), pool=None, membership_rows=None, named_order=None, treatment_plans=None,
    ):
        allocation = uniform_sample
        if sample_size and node.randomizer.evenly:
            allocation = self.allocate_at_entry(node, guard, sample_size=sample_size, pool=pool)
            if membership_rows:
                self.bind_membership_fields(node, membership_rows, allocation, guard=guard)
        blocks = {}
        if named_order:
            order, labels = named_order
            tests = []
        else:
            order, labels, tests = bind_positions(self, node, positions, guard)
        exposure = None
        if not (order or positions or sample_size or visit_round or allocation or node.id in self.rejected_display_orders):
            exposure = first_display(self, node, guard)
            if exposure:
                order, labels = exposure
        if not (guard or sample_size or visit_round or allocation or arm_guard or pool):
            self.shuffled_sources.update(shuffled_sources(self, node))
        pending_exposures = {}
        first_occurrence = len(self.occurrences)
        before = len(self.diagnostics)
        for index, child in enumerate(node.children):
            start = len(self.items)
            child_guard = guard
            if allocation:
                draw = allocation["question"]
                answer = "{{ " + draw + ".answer if " + draw + " else None }}"
                child_guard = exclude_when(
                    guard, f"'|{index}|' not in ({answer} or '')"
                )
            before_arm = len(self.occurrences)
            exits = {}
            terminal = None
            if child.type == "group" and not (sample_size or visit_round or pool):
                terminal = self.paged_exit_literals(child)
                exits = {
                    id(step): values for step in child.children if (values := self.exit_literals(step))
                }
            if terminal:
                self.bind_exit_literals(child, terminal, child_guard)
            elif exits:
                self.visit_selected_steps(
                    child, child.children, child_guard, child_guard,
                    exit_fields=exits, position_tests=tests,
                )
            elif treatment_plans:
                steps = treatment_plans[node.id][2][index]
                self.visit_selected_steps(child, steps, child_guard, child_guard, treatment_plans)
            elif visit_round:
                visit_round(index)
            else:
                self.visit(
                    child, child_guard, arm_guard=child_guard if pool is not None else arm_guard,
                    position_tests=tests,
                )
            if pool is not None or exits or terminal:
                # Eligibility is known at entry, but presentation is not.
                # Hide the arm's exposure guards from unordered siblings.
                for _, _, _, rows, _, _ in self.occurrences[before_arm:]:
                    for qid in rows:
                        if qid in self.flow_exposures:
                            pending_exposures[qid] = self.flow_exposures.pop(qid)
            if sample_size and not allocation:
                # A later predicate cannot assume an answer from an omitted block.
                for _, _, _, rows, _, _ in self.occurrences[before_arm:]:
                    for qid in rows:
                        self.earlier_answers.pop(qid, None)
            name = labels.get(id(child)) or make_name("qsf_block", child.id, self.names)
            blocks[name] = [q.question_name for q in self.items[start:]]
            if exposure:
                # A permutation spanning the entire arm is reused by the
                # native block order. Keep its planned lookup key stable.
                for inner in self.question_plans:
                    if inner.get("questions") == blocks[name]:
                        inner["name"] = name
        self.flow_exposures.update(pending_exposures)
        locations = self.occurrences[first_occurrence:]
        reviews = self.block_question_reviews(before, locations)
        if reviews is None or not all(blocks.values()) or not valid_sources(self, positions, locations):
            self.unresolved_order(locations)
            self.report(
                node.id,
                "Randomizer",
                "shuffled subtree contains unresolved or empty blocks",
            )
        else:
            name = order or make_name("qsf_order", node.id, self.names)
            self.order_occurrences[name] = locations
            plan = dict(
                kind="block_order",
                source_id=node.id,
                flow_id=node.id,
                name=name,
                blocks=blocks,
            )
            if reviews:
                plan["question_reviews"] = reviews
            if sample_size and not allocation:
                plan["sample_size"] = sample_size
            self.order_plans.append(plan)
        if allocation:
            allocation.update(
                kind="uniform_eligible_subset" if uniform_sample else "balanced_block_subset",
                flow_id=node.id,
                sample_size=sample_size,
                alternatives=[
                    dict(alternative=str(i), flow_id=arm.id, questions=members,
                         **({"values": membership_rows[i]} if membership_rows else {}))
                    for i, (arm, members) in enumerate(
                        zip(node.children, blocks.values())
                    )
                ],
            )
            self.assignments.append(allocation)
        return True

    def uniform_fields(self, node, draw, rows, guard, *, preserve=()):
        self.items.append(QuestionRandom(question_name=draw))
        if guard:
            self.rules.append((draw, guard))
        start = len(self.items)
        names = {}
        for key, values, fallback, domain, inherited in self.field_options(
            rows, guard=guard, preserve=preserve
        ):
            name = make_name(key, f"qsf_field_{len(self.fields)+1}", self.names)
            self.items.append(
                QuestionCompute(
                    question_name=name,
                    question_text=field_template(
                        draw, values, conditional=bool(guard), fallback=fallback
                    ),
                    result_type="text",
                )
            )
            self.fields[key] = name, domain
            if guard is None and not inherited:
                self.guaranteed_field_domains[key] = domain
            elif guard and not inherited and None not in values:
                # A second draw under this exact condition sees the selected
                # row. Other paths may see the prior value or an empty string.
                self.guarded_draw_answers[name] = guard
            names[key] = name
        if names:
            self.field_windows.append((start, len(self.items) - 1))
        self.positioned_fields.update(names)
        if guard is None:
            self.record_assigned_rows(rows, names)
        assignment = dict(
            flow_id=node.id, draw=draw, fields=names, alternatives=[source_row(r) for r in rows]
        )
        self.record_pipes(assignment, rows)
        if guard:
            assignment["eligibility"] = guard
        self.assignments.append(assignment)
        return True

    def eligible_pool(self, node, conditions, guard, *, quota_reads=None):
        """Evaluate arm predicates with ordinary EDSL skip rules at this point in the flow."""
        if conditions is None:
            return None, guard
        if quota_reads:
            self.quotas.install_reads(self, node, guard, quota_reads)
        start = len(self.items)
        flags = []
        for index, condition in enumerate(conditions):
            name = make_name(f"qsf_eligible_{index}", node.id, self.names)
            self.items.append(
                QuestionCompute(question_name=name, question_text="eligible")
            )
            if guard:
                self.rules.append((name, guard))
            if condition != "True":
                self.rules.append((name, f"not ({condition})"))
            flags.append(
                f"(['{index}'] if {name} and {name}.answer == 'eligible' else [])"
            )
        name = make_name("qsf_eligible_arms", node.id, self.names)
        pool = QuestionCompute(
            question_name=name,
            question_text="{{ (" + " + ".join(flags) + ") | tojson }}",
            result_type="json",
        )
        self.items.append(pool)
        # The grouped Humanize walk executes these hidden pages in order.
        self.field_windows.extend((i, i) for i in range(start, len(self.items)))
        if guard:
            self.rules.append((name, guard))
        return pool, "{{ " + name + ".answer if " + name + " else [] }} == []"

    def allocate_at_entry(
        self, node, guard, alternatives=None, position=None, *, sample_size=1, pool=None, shared_block=None
    ):
        from ...sharedstate import (
            SharedState,
            SharedStateMap,
            balanced_allocator,
            current,
        )
        from ...sharedstate.balanced_allocation import allocation_answer_template

        if alternatives is None:
            alternatives = [str(i) for i in range(len(node.children))]
        name = make_name("qsf_assignment", node.id, self.names)
        if shared_block is not None and shared_block in self.page_allocators:
            machine_name, states = self.page_allocators[shared_block]
        else:
            machine_name = make_name("qsf_allocator", node.id, self.names)
            states = SharedStateMap(
                SharedState(
                    **{
                        machine_name: balanced_allocator(
                            alternatives,
                            sample_size=sample_size,
                            with_eligibility=pool is not None,
                            allow_shortfall=pool is not None and sample_size > 1,
                        )
                    }
                )
            )
            if shared_block is not None:
                self.page_allocators[shared_block] = machine_name, states
        handle = getattr(states.by(self.allocation_scope), machine_name)
        self.state_prefixes[name] = [
            handle.allocate(
                respondent_id=current.agent.respondent_id,
                **({"eligible": pool.answer} if pool is not None else {}),
            ),
            handle.read(),
        ]
        answer = "{{ " + name + ".answer }}"
        text = allocation_answer_template(
            machine_name, sample_size,
            eligible_question=pool.question_name if pool is not None and sample_size > 1 else None,
        )
        if sample_size == 1:
            invalid = answer + " not in " + repr(alternatives)
        else:
            # A missing or incomplete reservation must stop the interview.
            invalid = "not " + answer + " or " + answer + "[:1] != '|'"
        item = QuestionCompute(
            question_name=name, question_text=text, result_type="text"
        )
        self.items.insert(len(self.items) if position is None else position, item)
        self.allocation_gates.append((name, invalid))
        if guard:
            self.rules.append((name, guard))
        return dict(
            kind="balanced_allocation",
            flow_id=node.id,
            question=name,
            state_id=states.state_id,
            machine=machine_name,
            scope=self.allocation_scope,
            respondent_id_field="respondent_id",
            count_basis="allocation_at_randomizer_entry",
            **({"eligible_question": pool.question_name} if pool is not None else {}),
            **({"allow_shortfall": True} if pool is not None and sample_size > 1 else {}),
            initial_counts="zero",
            eligibility=None if guard is None else f"not ({guard})",
        )

    def field_options(self, rows, *, guard, preserve=()):
        for key in dict.fromkeys(key for row in rows for key in row):
            values = [row.get(key) for row in rows]
            inherited = (
                key not in self.stratified_fields
                and None in values
                and self.writers[key] > sum(value is not None for value in values)
            )
            fallback = (
                "(scenario[" + repr(key) + "] | default(''))" if inherited else "''"
            )
            if key in self.stratified_fields or key in preserve:
                # The field question always runs. A skipped draw forwards the
                # latest value, including a value set by an earlier stratum.
                previous, previous_values = self.fields.get(key, (None, {""}))
                fallback = previous + ".answer" if previous else "''"
                domain = write_domain(v for v in values if v is not None)
                if guard or None in values:
                    domain.update(previous_values)
            else:
                domain = write_domain(values)
                if guard:
                    # A skipped assignment with no prior value yields blank text.
                    domain.add("")
            yield key, values, fallback, domain, inherited

    def balanced_fields(self, node, rows, guard, *, preserve=(), prompt_bank=None):
        audit = self.allocate_at_entry(node, guard)
        self.bind_selected_fields(node, rows, guard, audit, preserve=preserve)
        if prompt_bank:
            self.stimulus_fields.update(
                bind_treatment_prompts(self, prompt_bank, audit["question"])
            )
            audit["prompt_fields"] = list(prompt_bank)
        self.record_pipes(audit, rows)
        audit["alternatives"] = [
            dict(alternative=str(i), flow_id=child.id, values=source_row(row))
            for i, (child, row) in enumerate(zip(node.children, rows))
        ]
        self.assignments.append(audit)
        return True

    def bind_selected_fields(self, node, rows, guard, audit, *, preserve=()):
        draw = audit["question"]
        fields = {}
        indices = [str(i) for i in range(len(rows))]
        start = len(self.items)
        for key, values, fallback, domain, inherited in self.field_options(
            rows, guard=guard, preserve=preserve
        ):
            name = make_name(f"qsf_{key}", node.id, self.names)
            value = (
                field_values_expression(values, fallback)
                + "["
                + draw
                + ".answer | int]"
            )
            if guard:
                # A skipped draw preserves the incoming value without allocating a row.
                value += f" if {draw} is defined and {draw}.answer in {indices} else {fallback}"
            if any(isinstance(v, PipedWrite) and not v.domain for v in values) or (
                key in self.piped_text_fields and (guard or None in values)
            ):
                # A free-text input makes the domain open even when another
                # arm supplies a constant or a later skipped draw forwards it.
                domain.clear()
                self.guaranteed_field_domains.pop(key, None)
                self.piped_text_fields.add(key)
                value = f"({value}) | verbatim"
            text = "{{ " + value + " }}"
            self.items.append(
                QuestionCompute(
                    question_name=name, question_text=text, result_type="text"
                )
            )
            self.fields[key] = name, domain
            if guard is None and not inherited:
                self.guaranteed_field_domains[key] = domain
            elif guard and not inherited and None not in values:
                # A second draw under this exact condition sees the selected
                # row. Other paths may see the prior value or an empty string.
                self.guarded_draw_answers[name] = guard
                if all(type(v) is str and v for v in values):
                    self.guarded_choice_domains[name] = set(values)
            fields[key] = name
        if fields:
            self.field_windows.append((start, len(self.items) - 1))
        self.positioned_fields.update(fields)
        audit["fields"] = fields
        if guard is None:
            self.record_assigned_rows(rows, fields)

    def arm_field_references(self, draw, *, live_text=False):
        """Embedded fields referenced by the flow, blocks, or questions in this draw."""
        pending = [draw]
        payloads = [draw.raw]
        while pending:
            node = pending.pop()
            pending.extend(node.children)
            if node.block_id in self.blocks and node.type in ("block", "standard"):
                block = self.blocks[node.block_id]
                payloads.append(block.raw)
                for item in block.elements:
                    if item.kind != "question":
                        continue
                    raw = self.raw.get(item.question_id)
                    if live_text and isinstance(raw, dict) and "QuestionText" in raw:
                        # An editor backup can still reference a copied sibling.
                        raw = {k: v for k, v in raw.items() if k != "QuestionText_Unsafe"}
                    payloads.append(raw)
        fields = set()
        while payloads:
            value = payloads.pop()
            if isinstance(value, dict):
                if value.get("LogicType") == "EmbeddedField" and isinstance(
                    value.get("LeftOperand"), str
                ):
                    fields.add(value["LeftOperand"])
                payloads.extend(value.values())
            elif isinstance(value, list):
                payloads.extend(value)
            elif isinstance(value, str) and "${e://Field/" in value:
                for key in re.findall(r"\$\{e://Field/([^{}]+)\}", value):
                    fields.add(key)
                    fields.add(unquote(key))
        return fields

    def pick_one_arm_fields(self, node, guard, writers, conditions=None, *, quota_reads=None):
        """Apply literal writes at their source position in the selected arm."""
        if not self.literal_writes or not self.plain_draw(node):
            return False
        # Groups can include just a field write, or a control can be a plain
        # block with no write at all. Mixing leading and trailing writes still
        # needs two update points and is rejected by block_arm_steps.
        leading = any(
            arm.type == "group" and arm.children
            and arm.children[0].type == "embedded_data"
            for arm in node.children
        )
        arms, rows, sources = [], [], []
        # Read only completed writes outside the draw. Never bind a pipe to
        # a value produced by this arm, a sibling arm, or a later question.
        prior_fields = self.draw_sources(node) if leading else None
        counts = Counter()
        for group in node.children:
            if group.type == "group":
                if group.raw.keys() - {"Type", "FlowID", "Description", "Flow"}:
                    return False
                boundary = 0 if leading else len(group.children)
                if leading:
                    while boundary < len(group.children) and group.children[boundary].type == "embedded_data":
                        boundary += 1
                    writes, body = group.children[:boundary], group.children[boundary:]
                else:
                    while boundary and group.children[boundary - 1].type == "embedded_data":
                        boundary -= 1
                    body, writes = group.children[:boundary], group.children[boundary:]
                steps = self.selected_arm_steps(replace(group, children=body))
                if quota_reads and any(
                    step.type in ("block", "standard")
                    and not self.blocks[step.block_id].elements
                    and not self.empty_local_block(step)
                    for step in steps
                ):
                    # A block with a missing element list is not proof of a
                    # deliberately empty arm. Keep the original review finding.
                    return False
                if not steps and (body or not writes):
                    return False
            elif group.type in ("standard", "block"):
                steps = block_arm_steps(
                    group, self.blocks, self.allocation_scope, nested=True
                )
                if not steps:
                    return False
                writes = []
            else:
                return False
            row = {}
            for write in writes:
                try:
                    values = literal_field_row(
                        write, scenario_rows=False, sources=prior_fields, allow_recipient=True
                    )
                except ValueError:
                    return False
                if (
                    not values or not self.supports_positioned_literal(write)
                    or any(key in row and value is None for key, value in values.items())
                ):
                    return False
                if any(
                    key.startswith("Q_") or (
                        isinstance(value, str) and ("{" in value or "}" in value)
                    )
                    for key, value in values.items()
                ):
                    return False
                row.update(values)
                counts.update(values.keys())
            arms.append(steps)
            rows.append(row)
            sources.append([write.id for write in writes])
        # Leave pure uniform field banks to the existing compact draw.
        if not counts or (
            not node.randomizer.evenly
            and (
                not any(arms)
                or any(step.type == "end_survey" for steps in arms for step in steps)
            )
        ):
            return False
        spellings = Counter()
        for field, total in writers.items():
            spellings[field.casefold()] += total
        # A respondent who reaches a later root draw skipped every earlier
        # screen-out write. Only a complete leading bank can replace that
        # field without needing an incoming value or reading a skipped answer.
        separate = {}
        for key, count in counts.items():
            total = spellings[key.casefold()]
            if key in self.stratified_fields or total == count:
                continue
            if (
                not leading or guard or conditions or quota_reads
                or not any(node is step for step in self.execution_flow.children)
                or self.writer_spellings[key.casefold()] != self.writers[key]
                or total != count + len(self.root_exit_writes.get(key, ()))
                or not all(isinstance(row.get(key), str) for row in rows)
            ):
                return False
            separate[key] = list(self.root_exit_writes[key])

        # The pages may read the incoming value. A skipped or partial write
        # must also forward it to the following block.
        pool, guard = self.eligible_pool(node, conditions, guard, quota_reads=quota_reads)
        retained = {
            key for key in counts if guard or any(row.get(key) is None for row in rows)
        }
        read_before_write = set() if leading else self.arm_field_references(node)
        # A closed quota pool is an ordinary route with no assignment.
        # A complete literal bank needs no incoming value on that route.
        needed = retained | read_before_write
        if quota_reads:
            needed = read_before_write | {
                key for key in retained if any(row.get(key) is None for row in rows)
            }
        inputs = [key for key in counts if key in needed and key not in self.fields]
        if node.randomizer.evenly:
            audit = self.allocate_at_entry(node, guard, pool=pool)
        else:
            # Persist the index as text, like a balanced allocation. Both the
            # block guard and every field read this one decision.
            draw = make_name(f"qsf_draw_{len(self.assignments)+1}", node.id, self.names)
            name = make_name("qsf_arm", node.id, self.names)
            self.items.append(QuestionRandom(question_name=draw))
            self.items.append(QuestionCompute(
                question_name=name,
                question_text=field_template(draw, [str(i) for i in range(len(arms))]),
                result_type="text",
            ))
            if guard:
                self.rules.extend([(draw, guard), (name, guard)])
            self.field_windows.append((len(self.items) - 1, len(self.items) - 1))
            audit = dict(kind="uniform_block_assignment", flow_id=node.id,
                         draw=draw, question=name, skip_if=guard)
        if inputs:
            self.bind_recipient_fields(node, inputs)
        if not leading:
            alternatives = self.selected_blocks(node, arms, audit["question"], guard, None)
        self.bind_selected_fields(node, rows, guard, audit, preserve=retained)
        for key in retained:
            self.guaranteed_field_domains.pop(key, None)
        self.recipient_fields.difference_update(counts.keys() - retained)
        if leading:
            alternatives = self.selected_blocks(node, arms, audit["question"], guard, None)
        for alternative, row, ids in zip(alternatives, rows, sources):
            alternative.update(values=source_row(row), fields_flow_ids=ids)
        self.record_pipes(audit, rows)
        if separate:
            audit["prior_exit_writes"] = separate
        audit.update(alternatives=alternatives, fields_after_blocks=not leading)
        if quota_reads:
            audit["quota_reads"] = quota_reads
        self.assignments.append(audit)
        return True

    def service_arms(self, node):
        """Plan each arm before committing a reservation or any field bindings."""
        if self.scripted or not self.plain_draw(node) or not distinct_draw_visits(node):
            return None
        arms, lookups = [], {}
        identities = {node.id}
        for arm in node.children:
            if (
                arm.type != "group" or len(arm.children) < 2
                or arm.raw.keys() - {"Type", "FlowID", "Description", "Flow"}
            ):
                return None
            call, *blocks = arm.children
            for step in (arm, call, *blocks):
                if not step.id or step.id in identities:
                    return None
                identities.add(step.id)
            if call.raw.get("Type") != "WebService" or not all(
                step.type in ("block", "standard") and self.selected_arm_steps(step, nested=True)
                for step in blocks
            ):
                return None
            plan = service_prompt_inputs(call, self.prompt_keys(blocks), self.writer_spellings, local=True)
            if not plan:
                return None
            arms.append(blocks)
            lookups[arm.id] = call, plan
        return arms, lookups

    def balanced_randomizer(
        self, node, arms, guard=None, rows=None, conditions=None, *, quota_reads=None, lookups=None
    ):
        from .block_quotas import BlockQuotaPlan

        if isinstance(self.quotas, BlockQuotaPlan) and node is self.quotas.draw:
            # Use the same pool that admitted the respondent. A later
            # change in counts must not invalidate an open interview.
            pool = self.quotas.pool
        else:
            pool, guard = self.eligible_pool(node, conditions, guard, quota_reads=quota_reads)
        audit = self.allocate_at_entry(node, guard, pool=pool)
        if quota_reads:
            audit["quota_reads"] = quota_reads
        if rows:
            self.bind_selected_fields(node, rows, guard, audit)
        audit["alternatives"] = self.selected_blocks(
            node, arms, audit["question"], guard, rows, lookups=lookups
        )
        self.assignments.append(audit)
        return True

    def empty_local_block(self, step):
        """A local empty control still consumes a pick-one reservation."""
        if step.type not in ("standard", "block") or step.children:
            return False
        block = self.blocks.get(step.block_id)
        if not block or block.elements:
            return False
        raw = block.raw
        # Some exports omit the array for an empty Standard block. Require
        # the local block type and account for every question, including trash.
        if "BlockElements" in raw:
            if raw["BlockElements"] != []:
                return False
        elif (
            raw.get("Type") != "Standard" or not self.closed_inventory
            or self.duplicate_qids or not self.raw
            or self.raw.keys() != self.question_placements.keys()
        ):
            return False
        options = raw.get("Options", {})
        if not isinstance(options, dict):
            return False
        return (
            not raw.keys() - {"Type", "SubType", "Description", "ID", "BlockElements", "Options"}
            and raw.get("SubType") in (None, "")
            and not step.raw.keys() - {"Type", "ID", "FlowID"}
            and not options.keys() - {"BlockLocking", "BlockVisibility", "RandomizeQuestions"}
            and options.get("RandomizeQuestions") in (None, False, "false", "None")
        )

    def selected_blocks(self, node, arms, name, guard, rows, *, lookups=None):
        mapping = []
        self.index_pick_one(node, name)
        for index, (child, steps) in enumerate(zip(node.children, arms)):
            alternative = str(index)
            start = len(self.items)
            rules_start = len(self.rules)
            first_occurrence = len(self.occurrences)
            skip = "{{ " + name + ".answer }} != " + repr(alternative)
            # The allocation is absent if its parent branch was skipped.
            # A later exposure test must then be false for every alternative.
            exposure_skip = (
                "{{ " + name + ".answer if " + name + " else 'None' }} != " + repr(alternative)
                if guard else skip
            )
            with self.selected_path(name, index, exposure_skip):
                if lookups:
                    # Different providers may write identically named fields.
                    # Limit these readers to this arm, including after reload.
                    call, plan = lookups[child.id]
                    outer = self.fields, self.positioned_fields, self.recipient_fields
                    self.fields, self.positioned_fields, self.recipient_fields = (
                        self.fields.copy(), self.positioned_fields.copy(), self.recipient_fields.copy()
                    )
                    try:
                        self.bind_service_inputs(call, *plan)
                        self.assignments[-1].update(allocation_question=name, alternative=alternative)
                        self.rules.extend((q.question_name, skip) for q in self.items[start:])
                        self.visit_selected_steps(child, steps, skip, exposure_skip)
                    finally:
                        self.fields, self.positioned_fields, self.recipient_fields = outer
                else:
                    self.visit_selected_steps(child, steps, skip, exposure_skip)
            members = [q.question_name for q in self.items[start:]]
            if guard:
                # Evaluate branch eligibility before any rule reading the draw:
                # a skipped allocation has no answer, and separate Jinja
                # placeholders do not short-circuit an outer Python expression.
                self.rules[rules_start:rules_start] = [(q, guard) for q in members]
            # An arm containing only validated writes has no pages to visit.
            if not members and not all(map(self.empty_local_block, steps)):
                self.report(
                    child.id, "Randomizer", "balanced alternative yielded no questions"
                )
            mapping.append(
                dict(
                    alternative=alternative,
                    flow_id=child.id,
                    questions=members,
                    **(
                        {
                            "block_ids": [
                                occ[0].id for occ in self.occurrences[first_occurrence:]
                            ]
                        }
                        if child.type not in ("block", "standard")
                        else {"block_id": child.block_id}
                    ),
                )
            )
            implicit = [
                step.block_id for step in steps
                if self.empty_local_block(step) and "BlockElements" not in self.blocks[step.block_id].raw
            ]
            if implicit:
                mapping[-1]["implicit_empty_blocks"] = implicit
            writes = [
                flow_id for step in steps if step.type == "branch" and step.children
                and all(c.type == "embedded_data" for c in step.children)
                for flow_id in (self.arm_calculations[id(step)].branch_ids
                                if id(step) in self.arm_calculations else [step.id])
            ]
            if writes:
                mapping[-1]["write_branches"] = writes
            if rows:
                mapping[-1].update(
                    fields_flow_id=child.children[0].id, values=rows[index]
                )
        return mapping

    def prompt_draws(self, node, block):
        """Draw once per expression and placement before forming respondent pages."""
        prompts = {}
        if self.scripted:
            return prompts
        ids = Counter(e.question_id for e in block.elements if e.kind == "question")
        for qid, count in ids.items():
            q = self.questions.get(qid)
            if count != 1 or not q or "${rand:" not in q.raw_text:
                continue
            raw = self.raw[qid]
            if raw.get("QuestionType") not in ("Slider", "TE", "MC") and (
                raw.get("QuestionType") != "DB" or raw.get("Selector") != "TB"
            ):
                continue
            text = q.raw_text
            draws = prompt_integers(text)
            if not draws or len(draws) != len(prompt_integers(display(text))):
                continue
            pieces = []
            last = 0
            for start, end, low, high, scale, offset in draws:
                draw = make_name(f"qsf_draw_{qid}", node.id, self.names)
                name = make_name(f"qsf_integer_{qid}", node.id, self.names)
                self.items.append(QuestionRandom(question_name=draw))
                self.items.append(QuestionCompute(
                    question_name=name, result_type="auto",
                    question_text=integer_expression(draw, low, high, scale, offset),
                ))
                self.field_windows.append((len(self.items) - 1, len(self.items) - 1))
                self.assignments.append(dict(
                    kind="prompt_integer", source_id=qid, flow_id=node.id,
                    draw=draw, question=name, minimum=low, maximum=high,
                    scale=scale, offset=offset,
                ))
                pieces.extend((text[last:start], "{{ " + name + ".answer }}"))
                last = end
            prompts[qid] = "".join(pieces) + text[last:]
        return prompts

    def exclusive_sample_visits(self, block_id):
        """Prove all placements belong to distinct outcomes of one prior pick-one."""
        visits = self.block_placements[block_id]
        if visits < 2 or self.scripted or not self.allocation_scope:
            return False
        seen = set()
        for branch in self.source.flow.children:
            if branch.type != "branch":
                continue
            for child in branch.children:
                if child.block_id != block_id:
                    continue
                test = boolean_expression(
                    branch.branch_logic, lambda term: question_exposure(term, self.questions),
                    combine=lambda *_: None,
                )
                if not test or test[1] != "Displayed" or test[0] in seen:
                    return False
                seen.add(test[0])
        return len(seen) == visits and any(
            p.get("kind") == "balanced_page_sample" and p.get("sample_size", 1) == 1
            and not p.get("eligibility") and seen <= p["alternatives"].keys()
            and all(
                self.question_placements[qid] == self.referenced[qid] == 1
                and qid in self.flow_exposures for qid in seen
            )
            for p in self.assignments
        )

    def block_layout(self, block):
        options = block.raw.get("Options") or {}
        config = options.get("Randomization")
        layout = config.get("Advanced") if isinstance(config, dict) else None
        if (
            options.get("RandomizeQuestions") == "Advanced" and isinstance(layout, dict)
            and not self.duplicate_qids and self.block_placements[block.id] == 1
            and not options.get("LoopingOptions")
        ):
            revised, evidence = edited_question_layout(
                block, layout, self.raw, self.reserved_question_ids,
                (b for b in self.blocks.values() if self.block_placements[b.id]),
            )
            if evidence:
                self.layout_repairs[block.id] = evidence
                options = {**options, "Randomization": {**config, "Advanced": revised}}
                block = replace(block, raw={**block.raw, "Options": options})
        return question_layout(
            block, self.raw,
            allow_balanced=bool(self.allocation_scope) and (
                self.block_placements[block.id] == 1 or self.exclusive_sample_visits(block.id)
            ),
            reserved_ids=self.reserved_question_ids, fixed_eligibility=self.first_display_rules,
        )

    def block(self, node, guard, uncertain, arm_guard=None, *, row_block=None, group_sources=None):
        block = row_block or self.blocks.get(node.block_id)
        if block is None:
            self.report(node.id, "Block", f"unresolved block ID {node.block_id!r}")
            return
        if block.raw.get("ReferencedBlockID") and not block.elements:
            self.report(
                block.id, "LibraryBlock",
                "Referenced library block has no local questions. Supply its contents before deployment.",
            )
            return
        options = block.raw.get("Options") or {}
        if row_block is None and options.get("LoopingOptions") and compile_loop(
            self, node, block, guard, uncertain, arm_guard
        ):
            return
        draw = None
        source_block = block
        intact_layout = True
        try:
            block, draw = self.block_layout(block)
        except ValueError as exc:
            intact_layout = False
            self.report(block.id, "RandomizeQuestions", str(exc))
            uncertain = uncertain or "Unresolved within-block question order"
        else:
            if draw is not None or block is not source_block:
                self.layout_blocks.add((node.id, block.id))
            if draw is None and block.id in self.layout_repairs:
                self.assignments.append(dict(
                    kind="fixed_question_order", source_id=block.id, flow_id=node.id,
                    recovered_slots=self.layout_repairs[block.id],
                ))
        for key in (
            "Looping",
            "LoopingOptions",
            "BlockRandomization",
        ):
            if options.get(key) not in (None, False, "false", "None", {}, []):
                intact_layout = False
                self.report(block.id, key, "block behavior requires review")
                uncertain = uncertain or f"Untranslated block option {key}"
        prompts = self.prompt_draws(node, block) if row_block is None else self.loop_draws
        block_start = len(self.items)
        findings_start = len(self.diagnostics)
        page_start = len(self.items)
        rows, eligibility = {}, {}
        # Publish exposure evidence only after leaving the source block.
        # An optional blank answer gives no evidence either way.
        exposure_skips = {}
        fixed_guards = {}
        visit_guards = {}
        entered_grids, entered_ranks = {}, {}
        plain_node = not any(
            value for key, value in node.raw.items() if key not in {"Type", "ID", "FlowID"}
        )
        known_placement = not uncertain and plain_node
        plain_placement = known_placement and draw is None
        no_script = not any(
            self.raw.get(element.question_id, {}).get("QuestionJS")
            for element in block.elements
        )
        fixed_display_pages = plain_placement and no_script
        # A permutation retains every item. For a subset use the actual
        # per-question draw below, never just the enclosing arm.
        track_arm = (
            arm_guard is not None and known_placement and no_script
            and (draw is None or draw.count == len(draw.qids))
        )
        fixed_within_block = plain_placement and not self.scripted
        fixed_pages = fixed_within_block and block.id in self.ordered_blocks
        source_reachable = fixed_pages
        text_answers = self.prior_answer_pipes(node)
        current_page = 1
        page_answers = set()
        page_text_answers = {}
        required_page_cells = set()
        # An unknown enclosing branch or draw can still contain an intact
        # sequence of pages. These answers belong only to this block visit.
        local_page_pipes = {}
        local_prior_pipes = (
            self.branch_entry_pipes(node) if fixed_within_block and row_block is None else {}
        )
        # A permutation changes the visit order within this block. Only a
        # later block can rely on the submitted answers from the whole draw.
        shuffled_answers = {}
        collect_permutation = (
            draw is not None and draw.count == len(draw.qids)
            and known_placement and not self.scripted and row_block is None
            and self.block_placements[block.id] == 1
        )

        preceding_choices = {
            qid: answer
            for earlier in self.preceding_blocks.get((block.id, node.id), ())
            for qid, answer in self.block_choice_answers.get(earlier, {}).items()
        }

        local_visibility = {}
        implicit_submissions = set()
        live_visibility = {}
        followup_page = set()
        followup_guard = None

        # A filtered matrix stores stable row keys. Keep the row's original
        # visibility test as well, so an old answer to a now hidden row
        # cannot enable a follow-up after an edit.
        matrix_rows = {}

        def prior_matrix_cell(test, *, rule):
            source = test.get("QuestionID")
            if (
                not ordered_page or source not in matrix_rows or source not in fixed_guards
                or source in eligibility or source not in rows
                or test.get("Type") != "Expression" or test.get("LogicType") != "Question"
                or test.get("RightOperand") not in (None, "")
                or not self.valid_entry_locator(test, source, test.get("ChoiceLocator"))
            ):
                return None
            previous, (grid,) = rows[source]
            cell = matrix_cell(test, previous, grid, self.raw[source], stable_rows=True)
            conditions, rules, display_condition, skip = matrix_rows[source]
            if not cell or cell.row not in conditions:
                return None
            selected = test["Operator"] == "Selected"
            if not rule:
                if display_condition is None:
                    return None
                visible = conditions[cell.row]
                if display_condition:
                    visible = f"({display_condition}) and ({visible})"
                return f"({visible}) and ({cell.template_test(selected=selected)})"
            # Use the rule version of the same predicate. Rule.evaluate
            # quotes submitted text whereas the item template reads it raw.
            visible = rules[cell.row[4:]]
            expr = f"({visible}) and ({cell.expression(selected=selected)})"
            return f"(not ({skip}) and ({expr}))" if skip else expr

        def row_cell(test, *, rule):
            source = test.get("QuestionID")
            if (
                not isinstance(source, str) or self.raw.get(source, {}).get("QuestionType") != "Matrix"
                or test.get("Type") != "Expression" or test.get("LogicType") != "Question"
                or not self.valid_entry_locator(test, source, test.get("ChoiceLocator"))
                or (source in page_answers and not submitted)
            ):
                return None
            if source in matrix_rows:
                return prior_matrix_cell(test, rule=rule)
            if source in rows:
                # A common enclosing branch guard applies to both pages.
                if (
                    source not in fixed_guards or fixed_guards[source] != guard
                    or source in eligibility or self.question_placements[source] != 1
                ):
                    return None
                answer = rows[source]
            elif group_prefix and source in group_sources:
                # The surrounding draw can move the entire group. Its
                # individual blocks still execute in the authored order.
                skipped, answer = group_sources[source]
                if skipped or self.question_placements[source] != 1:
                    return None
            elif self.exposure_blocks.get(source) in self.preceding_blocks.get((block.id, node.id), ()):
                skipped, answer = self.flow_exposures.get(source, (None, None))
                if skipped or source not in self.earlier_answers:
                    return None
            else:
                return None
            if not answer or len(answer[1]) != 1:
                return None
            item = answer[1][0]
            # A row's optional text is submitted separately from its rating.
            # Only expose inputs available on this path and visit.
            entries = {
                cid: field for cid, field in self.matrix_inputs.get(item.question_name, {}).items()
                if submitted_answers.get((source, "ChoiceTextEntryValue", cid)) == field.question_name
            }
            return submitted_cell_test(
                test, answer[0], item, self.raw[source], rule=rule, entries=entries
            )

        def prior_matrix_choice(source):
            # A negative selection needs proof of a submitted page. A
            # skipped sibling arm cannot establish that a choice was declined.
            raw_source = self.raw.get(source, {})
            if (
                raw_source.get("QuestionType") != "MC"
                or any(raw_source.get(k) for k in (
                    "ChoiceDisplayLogic", "DynamicChoices", "DynamicChoicesData",
                    "CarryForwardChoices", "SkipLogic", "DisplayLogic", "InPageDisplayLogic",
                ))
                or raw_source.get("Randomization") and not any(
                    simple_order(raw_source["Randomization"], kind) for kind in ("All", "None")
                )
                or any(
                    c.get("DisplayLogic") or c.get("TextEntry") or "${" in str(c.get("Display"))
                    for c in choice_definitions(raw_source).values() if isinstance(c, dict)
                )
            ):
                return None
            if source in preceding_choices and source in self.earlier_answers:
                return self.earlier_answers[source]
            local = self.branch_answers.get(source)
            if (
                local and local[0] == self.referenced[source]
                and self.active_answer_branch is not None
                and any(node is child for child in self.active_answer_branch.children)
            ):
                return local[1]
            return None

        def selected_on_visit(test):
            # Each visit to a repeated block has its own native answer names.
            # A skipped or unanswered choice cannot satisfy a positive selection.
            source = test.get("QuestionID")
            if (
                not fixed_within_block
                or test.get("Type") != "Expression"
                or test.get("LogicType") != "Question"
                or test.get("Operator") not in ("Selected", "NotSelected", "Empty", "NotEmpty")
                or test.get("QuestionIDFromLocator", source) != source
                or not source
            ):
                return None
            answer = rows.get(source)
            if answer is not None:
                if (
                    self.question_placements[source] != self.block_placements[block.id]
                    or source in eligibility
                ):
                    return None
            else:
                answer = preceding_choices.get(source)
                # A direct earlier block in this arm has submitted its answers.
                # When the same blocks occur on other routes, use only this
                # visit and never borrow an old answer for a later local item.
                local = self.branch_answers.get(source)
                if (
                    local and test["Operator"] == "Selected"
                    and local[0] == self.referenced[source]
                    and self.active_answer_branch is not None
                    and any(node is child for child in self.active_answer_branch.children)
                    and row_block is None
                    and all(e.question_id != source for e in block.elements)
                ):
                    answer = local[1]
            if test["Operator"] != "Selected":
                if not answer or len(answer[1]) != 1:
                    return None
                if answer[1][0].question_type != "matrix":
                    # A missing answer from another arm does not establish
                    # that the respondent saw this choice and declined it.
                    if source not in local_visibility:
                        return None
                    expr = self.answer_test(test, answer, allow_missing=True)
                    visible = local_visibility[source]
                    if expr and visible:
                        return f"({visible}) and ({expr})"
                    return expr
            return self.answer_test(test, answer, allow_missing=True)

        # Track early exits so a stale answer from beyond an exit cannot
        # make a later block's follow-up visible. Other jumps need a path map.
        full_shuffle = collect_permutation and not any(skip_statements(e) for e in block.elements)
        entry_order_known = fixed_within_block
        prior_exit = None
        ordered_page = fixed_within_block and not any(skip_statements(e) for e in block.elements)

        # A terminal skip can leave the survey but cannot jump into the
        # middle of a page. A respondent who reaches a later page must
        # have passed the screen, including an implicit break after a skip.
        def terminal_exits(element):
            return all(
                isinstance(rule, dict) and rule.get("SkipToDestination") == "ENDOFSURVEY"
                for rule in skip_statements(element)
            )

        # An unresolved enclosing action (e.g. authentication) still needs
        # review, but it does not change what happens *on* an intact page.
        # Never use this weaker placement proof to publish a prior answer.
        local_reactions = (
            plain_node and intact_layout and draw is None and not self.scripted
            and all(map(terminal_exits, block.elements))
        )
        local_piping = local_reactions and not known_placement and row_block is None
        local_form_pages = local_piping and not any(skip_statements(e) for e in block.elements)
        # An unresolved outer draw does not reorder direct siblings within
        # a branch. Keep answers private to this branch, never publishing
        # them to siblings, nested branches or the remainder of the survey.
        branch_sequence = (
            local_form_pages and self.active_answer_branch is not None
            and self.active_answer_branch.type == "branch"
            and any(node is step for step in self.active_answer_branch.children)
            and self.block_placements[block.id] == 1
        )
        if branch_sequence:
            for earlier in self.preceding_blocks.get((block.id, node.id), ()):
                local_prior_pipes.update(self.branch_choice_pipes.get(earlier, {}))

        sections = display_sections(block) if fixed_within_block and row_block is None else {}
        local_messages = {}
        entry_visits = {}
        group_prefix = group_sources is not None and fixed_within_block and row_block is None

        def quota_controller(source):
            return _uses_quota(self.raw.get(source, {}).get("DisplayLogic"))

        def display_test(test):
            if test.get("LogicType") == "Quota":
                if self.quotas and self.quotas.quota_key(test) in page_reads:
                    return self.quotas.quota_test(self, test, page_reads)
                return None
            source = test.get("QuestionID")
            if ordered_page and source in entered_ranks and source not in page_answers:
                from .matrix_entries import form_row_display

                return form_row_display(test, source, *entered_ranks[source])
            if (ordered_page and source in rows and source not in eligibility and quota_controller(source)
                    and test.get("LogicType") == "Question" and test.get("Type") == "Expression"):
                # A new observation can hide the prior controller. Its old
                # answer must not enable a dependent question.
                if test.get("Operator") == "Selected" and source in local_visibility:
                    return visible_selection(test)
                if (source in entry_visits and test.get("Operator") in ("Empty", "NotEmpty")
                        and self.valid_entry_locator(test, source, f"q://{source}/ChoiceTextEntryValue")):
                    skip, (_, entries) = entry_visits[source]
                    if len(entries) == 1 and skip and entries[0].question_type == "free_text":
                        match = entry_comparison(entries[0], test)
                        if match:
                            return f"not ({skip}) and ({match})"
            if test.get("QuestionIsInLoop") == "yes":
                current = None
                if row_block is not None:
                    source = test.get("QuestionID")
                    answer = next((value for k, value in rows.items()
                                   if self.loop_aliases[k][0] == source and k not in eligibility), None)
                    current = (block.id, answer)
                return row_condition(self, test, self.preceding_blocks.get((block.id, node.id), ()),
                                     current=current)
            if self.closed_inventory:
                unplaced = inactive_question_test(test)
                if unplaced and unplaced in self.raw and not self.question_placements[unplaced]:
                    unplaced_sources.add((unplaced, test["Operator"]))
                    return "False"
            excluded = self.excluded_display_source(test)
            if excluded:
                excluded_sources.add(excluded)
                return "False"
            choice = self.absent_choice(test)
            if choice:
                absent.add(choice)
                return "False"
            # A page break establishes that the answer has been submitted.
            # Same-page reactions require a separate Humanize condition.
            source = test.get("QuestionID")
            same_section = (
                source in sections and sections[source] == sections.get(qid)
                and source in fixed_guards and source in rows and source not in eligibility
            )
            if (
                same_section and fixed_guards[source]
                and test.get("Type") == "Expression" and test.get("LogicType") == "Question"
                and test.get("Operator") in ("Displayed", "NotDisplayed")
                and test.get("RightOperand") in (None, "") and not test.get("_HiddenExpression")
                and len(rows[source][1]) == 1
            ):
                # A message has no input and a visible box can be blank.
                # Both inherit the exact skip rule on this path.
                kind = self.raw[source].get("QuestionType")
                if ((kind in ("DB", "MC") and question_exposure(test, self.questions))
                        or (kind == "MC" and str(test.get("ChoiceLocator")).startswith(
                            f"q://{source}/SelectableChoice/"
                        ))
                        or (kind == "TE" and source in entry_visits
                            and test.get("ChoiceLocator") == f"q://{source}/ChoiceTextEntryValue")):
                    return self.static_choice_display(test, (fixed_guards[source], rows[source]))
            if self.raw.get(source, {}).get("QuestionType") == "HotSpot" and source in rows:
                if (not ordered_page or source in page_answers or source in eligibility
                        or source not in fixed_guards or fixed_guards[source] or len(rows[source][1]) != 1):
                    return None
                question, items = rows[source]
                return region_selected(test, source, question, items[0])
            if self.raw.get(source, {}).get("QuestionType") == "HeatMap" and source in rows:
                if not ordered_page or source in page_answers or source in eligibility:
                    return None
                if source not in entry_visits:
                    return None
                skip, (_, items) = entry_visits[source]
                index = region_index(test, source, len(self.raw[source].get("Regions", [])))
                if index is None:
                    return None
                match = items[0].region_condition(index)
                return f"(not ({skip}) and ({match}))" if skip else match
            if (draw and draw.dependent_pages and known_placement and not self.scripted
                    and source and draw.dependent_pages.get("display_source") == source
                    and qid in draw.dependent_pages["after"] and source in rows
                    and source not in page_answers and source not in eligibility
                    and source in local_visibility and not local_visibility[source]
                    and test.get("QuestionIDFromLocator", source) == source):
                return self.answer_test(test, rows[source], allow_missing=True)
            if source in rows and local_visibility.get(source) and (
                row_block is not None
                or (same_section and test.get("Operator") == "Selected")
                or (
                    ordered_page and source not in page_answers
                    and test.get("Operator") == "Selected" and self.block_placements[block.id] > 1
                )
            ):
                # An edit can hide an earlier question while its saved
                # answer is still present. Keep its own visibility guard.
                return visible_selection(test)
            if (
                group_prefix and source not in rows and source in group_sources
                and test.get("Type") == "Expression" and test.get("LogicType") == "Question"
                and test.get("QuestionIDFromLocator", source) == source
            ):
                skipped, prior = group_sources[source]
                if test.get("Operator") == "Selected":
                    match = self.answer_test(test, prior, allow_missing=True)
                    if match:
                        return f"(not ({skipped}) and ({match}))" if skipped else match
                if test.get("Operator") in ("Displayed", "NotDisplayed"):
                    visible = self.static_choice_display(test, (skipped, prior))
                    if visible:
                        return visible
            if (
                ordered_page and not prior_exit and source in fixed_guards
                and source not in page_answers and source not in eligibility
                and source in rows and len(rows[source][1]) == 1
                and test.get("Type") == "Expression" and test.get("LogicType") == "Question"
                and test.get("Operator") in ("Displayed", "NotDisplayed")
                and test.get("RightOperand") in (None, "")
                and self.raw[source].get("QuestionType") == "MC"
                and str(test.get("ChoiceLocator")).startswith(f"q://{source}/SelectableChoice/")
            ):
                # A submitted, unsampled option is visible whenever its page
                # and question are visible, including after a blank response.
                return self.static_choice_display(test, (fixed_guards[source], rows[source]))
            prior_entry = (
                fixed_pages and ordered_page
                and source in rows and source not in page_answers
            )
            if (
                test.get("Type") == "Expression" and test.get("LogicType") == "Question"
                and test.get("Operator") in ("Displayed", "NotDisplayed")
                and test.get("ChoiceLocator") == f"q://{source}/DisplayableQuestion/1"
            ):
                # A follow-up inside a repeated block refers to this visit.
                if source in local_messages:
                    return self.static_choice_display(test, local_messages[source])
                # A repeated sample has a distinct gate in each arm. Only
                # direct later siblings under the same guard can read it.
                sample = self.branch_samples.get(source)
                if (
                    sample and ordered_page and row_block is None
                    and sample[0] is self.active_answer_branch and sample[1] == guard
                    and any(node is child for child in sample[0].children)
                    and question_exposure(test, self.questions)
                ):
                    return self.static_choice_display(test, sample[2])
                # Outside that block, any earlier presentation counts. Require
                # complete coverage and fixed order for every source visit.
                visits = self.message_visits.get(source)
                if (
                    visits and len(visits) == self.question_placements[source]
                    and len(visits) > 1 and block.id in self.fixed_visits
                    and ordered_page
                ):
                    skipped = " and ".join(f"({skip})" for skip, _ in visits)
                    return self.static_choice_display(test, (skipped, visits[0][1]))
            if (
                test.get("Type") == "Expression" and test.get("LogicType") == "Question"
                and (
                    self.numeric_row_locator(test)
                    or (
                        test.get("ChoiceLocator") == f"q://{source}/ChoiceTextEntryValue"
                        and test.get("Operator") in (
                            "EqualTo", "NotEqualTo", "Contains", "DoesNotContain", "Empty",
                            "LessThan", "GreaterThan", "LessThanOrEqual", "GreaterThanOrEqual",
                        )
                    )
                )
            ):
                pair = self.numeric_entry_pair(
                    test, self.preceding_blocks.get((block.id, node.id), ()),
                    local=entry_visits if ordered_page else None, excluded=eligibility,
                )
                if pair:
                    return pair
                # A scalar entry can control the next page even when the
                # source omits an explicit page break. Recheck its visibility
                # so a stale answer cannot activate a now hidden route.
                evidence = None
                local_visit = False
                if source in rows and source not in eligibility and ordered_page:
                    evidence = entry_visits.get(source)
                    # A repeated block has a different answer name on each visit.
                    # Only use this visit's own scalar on a submitted page.
                    local_visit = row_block is None and source in visit_guards and source not in page_answers
                elif (
                    fixed_within_block and not ordered_page and source in fixed_guards
                    and source not in eligibility and source not in page_answers
                    and self.raw[source].get("QuestionType") == "TE"
                ):
                    # Recheck the path to a retry before using its answer.
                    # A prior jump can land on this page without visiting it.
                    guards = after_jump_guards(
                        block, rows, self.raw, fixed_guards, eligibility, through=source
                    )
                    if source in guards:
                        evidence = guards[source], rows[source]
                elif self.exposure_blocks.get(source) in self.preceding_blocks.get(
                    (block.id, node.id), ()
                ):
                    evidence = self.flow_exposures.get(source)
                if evidence:
                    skipped, answer = evidence
                    match = (
                        self.numeric_row_condition(test, answer) if self.numeric_row_locator(test)
                        else self.entry_condition(test, answer, local_visit=local_visit)
                    )
                    if match:
                        return f"(not ({skipped}) and ({match}))" if skipped else match
            if (
                test.get("Type") == "Expression" and test.get("LogicType") == "Question"
                and local_reactions and source in rows
                and self.question_placements[source] == self.block_placements[block.id]
                and self.raw[source].get("QuestionType") in ("Matrix", "SBS")
                and (
                    (ordered_page and source in exposure_skips and source not in eligibility)
                    or (source not in page_answers and unconditional_source(test, source))
                    or (source not in page_answers and self.raw[source].get("QuestionType") == "SBS"
                        and not self.raw[source].get("DisplayLogic")
                        and not self.raw[source].get("InPageDisplayLogic"))
                )
            ):
                # Only the order inside this visit matters for a fixed,
                # already submitted page. Keep enclosing flow diagnostics.
                column = self.matrix_column_test(test, rows[source])
                if column:
                    skipped = exposure_skips.get(source)
                    return f"(not ({skipped}) and ({column}))" if skipped else column
            cell = prior_matrix_cell(test, rule=True)
            if cell:
                return cell
            if ordered_page and test.get("Operator") == "NotEmpty":
                # Reactive rules use page_selection instead of submitting.
                filled = self.filled_entry(test, text_answers, page_text_answers)
                if filled:
                    return filled
            prior = prior_selection(self, qid, test) if not reactive else None
            if prior:
                name, match = prior
                prior_reads.add(name)
                return match
            return self.condition_test(
                test, prior_entry=prior_entry,
                preceding=self.preceding_blocks.get((block.id, node.id), ()),
                preceding_visits=self.preceding_visits.get((block.id, node.id), ()),
            ) or selected_on_visit(test)

        def unconditional_source(test, source):
            return (
                test.get("Type") == "Expression" and test.get("LogicType") == "Question"
                and source in rows and test.get("QuestionIDFromLocator", source) == source
                and not self.raw[source].get("DisplayLogic")
                and not self.raw[source].get("InPageDisplayLogic")
                and self.question_placements[source] == self.block_placements[block.id]
            )

        def visible_selection(test):
            source = test.get("QuestionID")
            match = selected_on_visit(test)
            if not match or (source not in local_visibility and source not in live_visibility):
                return None
            visible = local_visibility.get(source) or live_visibility.get(source)
            return f"(({visible}) and ({match}))" if visible else match

        def submitted_on_visit(test):
            # Ordinary display logic inserts a submit boundary even
            # without a Page Break element. A later in-page condition can
            # then read a saved choice, including a guarded follow-up.
            source = test.get("QuestionID")
            if (
                source in implicit_submissions and ordered_page
                and test.get("Operator") == "Selected"
            ):
                return visible_selection(test)
            # An earlier message with a known guard and no live page test
            # has fixed visibility throughout this visit. Reuse its guard
            # even before Next, without requiring an answer to the message.
            if (
                ordered_page and source in local_messages and source not in eligibility
                and question_exposure(test, self.questions)
            ):
                return self.static_choice_display(test, local_messages[source])
            # A FORM on a previous page is already submitted. Reuse its
            # individual field binding and the guard on that source visit.
            if (
                ordered_page and source in rows and source not in page_answers
                and source not in eligibility and test.get("Operator") == "NotEmpty"
                and self.raw[source].get("Selector") == "FORM"
            ):
                return self.filled_entry(test, text_answers, {})
            # A shuffle can move the whole block, but a submitted page
            # inside this visit still precedes every later page in it.
            if (
                not unconditional_source(test, source)
                or source in page_answers or source in eligibility
            ):
                return None
            if self.raw[source].get("QuestionType") == "TE":
                return self.entry_condition(test, rows[source])
            if test.get("Operator") in ("Selected", "NotSelected"):
                return selected_on_visit(test)
            return None

        def page_selection(test):
            source = test.get("QuestionID")
            if "Operator" not in test:
                test = legacy_page_selection(test, self.raw)
                if not test:
                    return None
                recovered.append({"locator": test["ChoiceLocator"], "operator": test["Operator"]})
            if test.get("Operator") == "NotEmpty":
                if source not in page_answers or source in eligibility:
                    return None
                key = self.entry_presence_key(test)
                name = page_text_answers.get(key)
                if not isinstance(name, str):
                    return None
                return TextNotEmpty(source=name, operator="text_not_empty")
            negative = test.get("Operator") == "NotSelected"
            if (
                test.get("Operator") not in ("Selected", "NotSelected")
                or source not in page_answers
                # A skipped source and an unanswered visible choice have
                # different meanings. Require a visible, fixed controller.
                or (negative and (source not in local_visibility or local_visibility[source]))
            ):
                return None
            question, items = rows[source]
            if fixed_within_block:
                if selected_on_visit(test) is None:
                    return None
            elif (
                source not in local_visibility or not unconditional_source(test, source)
                or self.answer_test(test, rows[source], allow_missing=True) is None
            ):
                return None
            item = items[0]
            if item.question_type == "matrix":
                return self.matrix_cell(test, question, item)
            if item.question_type not in (
                "multiple_choice", "checkbox", "multiple_choice_with_other", "checkbox_with_other"
            ):
                return None
            if not isinstance(item.question_options, list) or any(
                not isinstance(label, str) or "{{" in label for label in item.question_options
            ):
                return None
            _, option = predicate(
                {"Condition": "Selected", "ChoiceLocator": test["ChoiceLocator"]},
                question, items, raw=self.raw[source],
            )
            if item.question_type in ("multiple_choice_with_other", "checkbox_with_other"):
                labels = getattr(item, "write_in_options", None) or {item.other_option_text}
                if option in labels:
                    return WriteInChoice(
                        source=item.question_name, option=option,
                        operator="write_in_not_selected" if negative else "write_in_selected",
                    )
            if negative:
                return ChoiceNotSelected(
                    source=item.question_name, option=option, operator="not_selected"
                )
            return ChoiceSelected(source=item.question_name, option=option)

        per_page = automatic_page_size(self.source.options.raw) or 0
        # Randomization supplies its own page breaks. Applying the survey
        # limit a second time could split a shuffle or isolate its timer.
        if (node.id, block.id) in self.layout_blocks:
            per_page = 0
        positioned_sample = draw is not None and draw.sample_page is not None
        windows = []
        one_slot = positioned_sample or (
            draw is not None and draw.single_page and draw.count == 1
            and len(draw.qids) == sum(e.kind == "question" for e in block.elements)
        )
        standalone = set()
        if (
            # Positioned samples and full slot shuffles keep the timer
            # outside the pool. Identify isolated clocks only after the
            # advanced layout has established the page boundaries.
            known_placement and (draw is None or positioned_sample or draw.fixed_page_slots)
            and no_script and (not per_page or (draw is None and uses_source_order(block))) and row_block is None
            and any(self.raw.get(e.question_id, {}).get("QuestionType") == "Timing"
                    for e in block.elements)
        ):
            standalone = standalone_timer_pages(block, self.raw, per_page)
        quota_pages = {}
        if isinstance(self.quotas, QuestionQuotaPlan) and fixed_within_block and row_block is None:
            quota_pages = self.quotas.page_targets(self, node, block, per_page)
        page_reads = {}
        display_reads = {}
        if (isinstance(self.quotas, DirectQuotaPlan) and not isinstance(self.quotas, QuestionQuotaPlan)
                and ordered_page and fixed_display_pages and row_block is None
                and any(n is node for n in self.execution_flow.children)):
            display_reads = self.quotas.display_reads(self, block, per_page)
        quota_guards = {}
        for page_number, element in source_page_elements(block, self.raw, per_page):
            qid = element.question_id
            if page_number != current_page:
                windows.append((page_start, len(self.items)))
                page_start = len(self.items)
                current_page = page_number
                page_answers.clear()
                page_reads = {}
                required_page_cells.clear()
                followup_page.clear()
                text_answers.update(page_text_answers)
                page_text_answers.clear()
                local_prior_pipes.update(local_page_pipes)
                local_page_pipes.clear()
            if page_number in display_reads:
                page_reads = display_reads.pop(page_number)
                self.quotas.install_reads(self, node, guard, page_reads)
                for key in page_reads:
                    self.quotas.audit[key]["checks"][-1]["display_page"] = page_number
                page_start = len(self.items)
            if page_number in quota_pages:
                quota_guards = self.quotas.visibility_reads(self, quota_pages.pop(page_number), guard)
                page_start = len(self.items)
            if element.kind != "question":
                source_reachable = False
                track_arm = False
                self.report(
                    block.id,
                    element.raw.get("Type") or "BlockElement",
                    "block element requires review",
                )
                continue
            self.referenced[qid] += 1
            if qid not in self.questions:
                source_reachable = False
                track_arm = False
                self.report(
                    block.id, "Question", f"missing question definition {qid!r}"
                )
                continue
            raw = self.raw[qid]
            conditional_slots = conditional_checkbox_slots(self, self.questions[qid], raw)
            if conditional_slots:
                q, pins, slot_conditions = conditional_slots
            else:
                q, pins = choice_slot_order(self.questions[qid], raw)
            display = raw.get("DisplayLogic")
            reactive = raw.get("InPageDisplayLogic")
            if (
                not reactive
                and isinstance(display, dict)
                and display.get("inPage") in (True, "true", "True")
            ):
                reactive = display
            prior_reads = set()
            recovered = []
            page_test = None
            followup = None
            if reactive:
                show = None
                if (
                    fixed_pages
                    and raw.get("QuestionType") not in ("Timing", "Meta")
                    and (not display or display == reactive)
                ):
                    show = self.prior_page_display(
                        reactive, block.id, page_number, guard,
                        self.preceding_blocks.get((block.id, node.id), ()),
                    )
                if (show is None and local_reactions and isinstance(reactive, dict)
                        and reactive.get("inPage") in (True, "true", "True")
                        and (not display or display == reactive)
                        and raw.get("QuestionType") not in ("Timing", "Meta")):
                    submitted_logic = {**reactive, "inPage": False}
                    if fixed_within_block and row_block is None:
                        show = boolean_expression(submitted_logic, submitted_on_visit)
                    if show is None:
                        page_test = boolean_expression(
                            submitted_logic, page_selection,
                            combine=lambda op, terms: ChoiceGroup(
                                operator="all" if op == "and" else "any", terms=terms
                            ),
                        )
            else:
                absent = set()
                excluded_sources = set()
                unplaced_sources = set()
                if ordered_page and row_block is None and qid not in self.first_display_rules:
                    followup = branch_followup(self, node, guard, qid, display)
                if followup:
                    show, binding = followup
                    self.assignments.append(binding)
                else:
                    show = self.first_display_rules.get(qid)
                    if not show and entered_ranks and ordered_page and display:
                        from .matrix_entries import full_rank_display

                        show = full_rank_display(display, entered_ranks, page_answers)
                    show = show or boolean_expression(display, display_test)
                if show:
                    for source, operator in sorted(unplaced_sources):
                        self.inactive_display_sources.append(dict(
                            flow_id=node.id, display_qid=qid, qid=source, operator=operator,
                            reason="unplaced",
                        ))
                    for source, operator, draw_name, arm in sorted(excluded_sources):
                        self.inactive_display_sources.append(dict(
                            flow_id=node.id, display_qid=qid, qid=source, operator=operator,
                            draw=draw_name, source_arm=arm,
                        ))
                    for source, cid in sorted(absent):
                        self.inactive_choices.append(dict(
                            flow_id=node.id, display_qid=qid, qid=source, choice_id=cid,
                        ))
            complement = extreme = threshold = None
            if (ordered_page and row_block is None and not (reactive or uncertain or prior_exit)
                    and self.question_placements[qid] == 1 and raw.get("DynamicChoices")):
                threshold = threshold_binding(self, raw, rows, fixed_guards, guard, page_answers)
                extreme = extreme_choices(self, raw, rows, fixed_guards, guard, page_answers)
                complement = matrix_complement(self, raw, rows, fixed_guards, guard, page_answers)
                if complement:
                    show = complement[2]
            current_guard = exclude_when(guard, f"not ({show})") if show else guard
            if qid in quota_guards:
                current_guard = exclude_when(current_guard, quota_guards[qid])
            # A submitted follow-up starts its own page. Keep its adjacent
            # reactive descendants there so edits are visible before Next.
            extends_followup = (
                page_test is not None and bool(followup_page)
                and len(self.items) in self.display_page_breaks
                and all(source in followup_page for source in choice_sources(page_test))
            )
            if extends_followup:
                current_guard = followup_guard
            else:
                followup_page.clear()
            display_unknown = (display or reactive) and not (show or page_test)
            if display_unknown:
                self.report(
                    qid, "DisplayLogic", "source display condition requires review"
                )
            if uncertain or display_unknown:
                eligibility[qid] = (
                    uncertain or "Untranslated question display predicate"
                )
            subset = choice_subset(q, raw)
            label_fields = None
            if not subset and (bound_sample := field_sample(self, q, raw)):
                subset, label_fields = bound_sample
            row_sample = row_subset(q, raw)
            if (row_sample or (subset and subset.balanced)) and not (
                (self.allocation_scope or (row_sample and not row_sample.balanced))
                and ordered_page and not (display or reactive)
                and not (row_sample and not row_sample.balanced and (display_unknown or uncertain))
                and self.question_placements[qid] == 1
                and not any(i in self.display_page_breaks for i in range(page_start, len(self.items) + 1))
            ):
                subset = row_sample = None
            carry = threshold["rank_question"] if threshold else None
            rank_entries = selected_rank_source(raw)
            source_id = selected_choice_source(raw) or rank_entries
            source_answer = None
            source_skip = None
            if (
                source_id and ordered_page and source_id in rows
                and (source_id not in page_answers or (
                    fixed_display_pages and row_block is None and q.type == "single_choice"
                    and rows[source_id][0].type == "multi_choice"
                    and not self.raw[source_id].get("DisplayLogic")
                    and self.question_placements[qid] == 1
                ))
                and len(rows[source_id][1]) == 1
                and source_id in local_visibility and (
                    local_visibility[source_id] == show or (not show and q.type == "single_choice")
                )
                and not display_unknown and not reactive
                and source_id not in eligibility
            ):
                source_answer = rows[source_id]
                if local_visibility[source_id] and not show:
                    source_skip = f"not ({local_visibility[source_id]})"
            elif (
                source_id and ordered_page and source_id not in rows
                and q.type == "single_choice" and not (uncertain or display_unknown or reactive)
                and self.question_placements[source_id] == self.referenced[source_id] == 1
                and self.question_placements[qid] == 1
                and self.exposure_blocks.get(source_id) in self.preceding_blocks.get((block.id, node.id), ())
            ):
                # An earlier block may be conditional. Carry its original skip
                # rule too, so a stale answer cannot revive a skipped source.
                source_skip, source_answer = self.flow_exposures.get(source_id, (None, None))
            if source_answer and len(source_answer[1]) == 1:
                previous = source_answer[1][0]
                parent_options = getattr(previous, "question_options", None)
                # rows is local to this visit. A repeated block can safely
                # reuse a single answer when the source occurs once per visit.
                scalar = (
                    previous.question_type in ("multiple_choice", "multiple_choice_with_other")
                    and q.type == "single_choice"
                    and not previous.use_code and not getattr(previous, "option_content", None)
                    and (
                        source_id not in rows
                        or self.question_placements[source_id] == self.block_placements[block.id]
                    )
                    and not self.raw[source_id].get("DynamicChoices")
                )
                if (
                    isinstance(parent_options, list)
                    and (scalar or (
                        source_id in rows and previous.question_type in ("checkbox", "checkbox_with_other")
                        and previous.question_name in self.checkboxes
                        and self.question_placements[source_id] == 1
                    ))
                    and all(isinstance(x, str) and "{{" not in x and "${" not in x for x in parent_options)
                    and len(set(parent_options)) == len(parent_options)
                    and not getattr(previous, "option_labels", None)
                    and not getattr(previous, "write_in_options", None)
                    and (not rank_entries or (
                        previous.question_type == "checkbox" and not uncertain and not row_block
                        and not self.raw[source_id].get("DynamicChoices")
                        and not self.raw[source_id].get("DisplayLogic")
                        and not self.raw[source_id].get("ChoiceDisplayLogic")
                        and not self.raw[source_id].get("DefaultChoices")
                        and (previous.option_content or all(
                            isinstance(c, dict) and not c.get("Image")
                            and isinstance(c.get("Display"), str) and c["Display"].strip()
                            and not re.search(r"<img\b", c["Display"], re.I)
                            for c in choice_definitions(self.raw[source_id]).values()
                        ))
                        and self.question_placements[qid] == 1 and not self.scripted
                        and (not self.raw[source_id].get("Randomization")
                             or simple_order(self.raw[source_id]["Randomization"], "None")
                             or previous.option_sample_size or previous.question_name in self.shuffled_questions)
                    ))
                    and selection_identity(previous, self.raw[source_id], raw, q.type)
                    and (q.type != "rank" or (
                        previous.min_selections and previous.min_selections == previous.max_selections
                        and (not raw.get("RecodeValues") or isinstance(raw["RecodeValues"], dict))
                    ))
                ):
                    carry = previous.question_name
                    if source_skip and source_skip != current_guard:
                        current_guard = exclude_when(current_guard, source_skip)
                    if not (source_answer[0].validation and source_answer[0].validation.force_response):
                        self.response_reminders.setdefault(carry, False)
                    # Rule.evaluate passes strings through repr(), so the
                    # empty string has two quotes. Lists keep their real length.
                    minimum = "2" if scalar else "0"
                    test = "string" if scalar else "sequence"
                    empty = (
                        "'{{ " + carry + " is defined and " + carry
                        + ".answer is " + test + " and " + carry
                        + ".answer | length > " + minimum + " }}' != 'True'"
                    )
                    current_guard = exclude_when(current_guard, empty)
            # Ordinary display logic can submit the preceding page even
            # without an explicit Page Break element. Bind its answers before
            # compiling the follow-up, but never for reactive in-page logic.
            # A dependent radio cannot be answered before the checkbox is
            # submitted. Use the same implicit boundary as ordinary logic.
            submitted = bool(carry and source_id in page_answers)
            if fixed_display_pages and show and not reactive:
                submitted = any(
                    (
                        (rhs := self.numeric_rhs(test)) and rhs[1] in page_answers
                        and rhs[1] in entry_visits and test.get("LogicType") == "Question"
                    ) or
                    test.get("LogicType") == "Question"
                    and test.get("QuestionID") in page_answers
                    and (
                        test.get("Operator") in ("Selected", "NotSelected", "Empty", "NotEmpty")
                        or (
                            self.raw[test["QuestionID"]].get("QuestionType") == "Matrix"
                            and str(test.get("ChoiceLocator")).startswith(
                                f"q://{test['QuestionID']}/SelectedAnswerCount/"
                            )
                        )
                        or test.get("QuestionID") in entry_visits and (
                            self.numeric_row_locator(test)
                            or test.get("ChoiceLocator") == f"q://{test.get('QuestionID')}/ChoiceTextEntryValue"
                        )
                    )
                    for group_key, group in display.items()
                    if group_key.isdigit()
                    for key, test in group.items()
                    if key.isdigit()
                )
            # Compile references against the full source bank. The respondent
            # sees only the eligible labels, even when a branch uses a hidden ID.
            submitted_answers = (text_answers | page_text_answers) if submitted else text_answers
            row_conditions, empty, row_rules, row_display = self.matrix_entry_rows(
                q, raw, submitted_answers,
                prior_matrix_choice if fixed_within_block and row_block is None and not subset else None,
                row_cell if ordered_page and row_block is None and not (
                    reactive or display_unknown or subset
                ) else None,
            ) or (None, None, None, None)
            if q.type == "side_by_side" and fixed_within_block and not (subset or reactive or display_unknown):
                controllers = set()

                def table_source(source):
                    if (
                        source in rows and source in fixed_guards and not fixed_guards[source]
                        and source not in eligibility and self.question_placements[source] == 1
                        and self.raw[source].get("QuestionType") == "MC"
                        and not any(self.raw[source].get(k) for k in (
                            "DisplayLogic", "InPageDisplayLogic", "DynamicChoices", "ChoiceDisplayLogic", "SkipLogic",
                        ))
                    ):
                        controllers.add(source)
                        return rows[source]
                    return prior_matrix_choice(source)

                result = table_visibility(self, q, raw, table_source)
                if result:
                    row_conditions, empty = result
                    submitted = submitted or bool(controllers & page_answers)
            grid = None
            if (ordered_page and row_block is None and not row_conditions
                    and not (subset or reactive or display_unknown or uncertain)):
                # A page break makes a fixed source in this block available.
                # An answer from a prior visit or a hidden page may be stale.
                local_grids = None
                if raw.get("QuestionType") == "Matrix" and raw.get("Selector") == "TE":
                    local_grids = {
                        src: rows[src] for src, skip in fixed_guards.items()
                        if src in rows and src not in page_answers and src not in eligibility
                        and skip == guard and self.question_placements[src] == 1
                    }
                grid = cell_followup(
                    self, q, raw, self.preceding_blocks.get((block.id, node.id), ()),
                    submitted=local_grids,
                )
                if grid:
                    row_conditions, empty = grid.conditions, grid.empty
            recovered_form = None
            if not (display_unknown or reactive or uncertain):
                repair = recover_form_reference(q, self, block, submitted_answers)
                if repair:
                    q, recovered_form = repair
            form_rows = form_choices = checkbox_rows = None
            if (
                (ordered_page or local_form_pages) and row_block is None
                and not (subset or reactive or display_unknown or page_test)
                and self.question_placements[qid] == self.block_placements[block.id]
                and raw.get("DynamicChoices")
            ):
                # A repeated block has a distinct set of form fields on each
                # visit. Never bind to a prior visit or an unsubmitted field.
                entered = entered_form_rows(
                    self, q, raw, rows, visit_guards, current_guard,
                    local_prior_pipes if local_form_pages else text_answers,
                    local=local_form_pages,
                )
                selected = None
                if not prior_exit and fixed_display_pages and grid_source(raw) not in eligibility:
                    selected = selected_checkbox_rows(self, q, raw, rows, visit_guards, guard)
                if selected:
                    q, raw, row_conditions, empty, checkbox_rows = selected
                    source = checkbox_rows["source_id"]
                    submitted = submitted or source in page_answers
                    if not (rows[source][0].validation and rows[source][0].validation.force_response):
                        self.response_reminders.setdefault(checkbox_rows["question"], False)
                elif entered:
                    q, raw, row_conditions, empty, form_rows = entered
                    row_rules = {
                        key: entry_presence(field, "NotEmpty")
                        for key, field in form_rows["fields"].items()
                    }
                    row_display = ""
                else:
                    from .matrix_entries import filtered_form_rank

                    binding = None
                    if ordered_page and self.question_placements[qid] == 1:
                        binding = filtered_form_rank(q, raw, entered_grids, page_answers)
                        if not binding:
                            binding = form_choice_options(
                                self, q, raw, rows, fixed_guards, current_guard, text_answers
                            )
                    elif local_form_pages or ordered_page:
                        binding = form_choice_options(
                            self, q, raw, rows, visit_guards, current_guard,
                            local_prior_pipes if local_form_pages else text_answers, local=True
                        )
                    if binding:
                        form_choices, empty = binding
                if form := form_rows or form_choices:
                    parent = self.questions[form["source_id"]]
                    if parent.validation and parent.validation.type in (None, "None") and not parent.validation.force_response:
                        for field_name in form["fields"].values():
                            self.response_reminders.setdefault(field_name, False)
            matrix_form = None
            matrix_carry = field_conditions = None
            if (
                ordered_page and row_block is None and not subset and not reactive
                and self.question_placements[qid] == 1 and raw.get("DynamicChoices")
            ):
                # A ranking may have its own count threshold on the same source.
                # Keep that additional guard and also skip an empty selection.
                rank_source = matrix_rank_source(raw)
                inherited = None
                if not (display_unknown or page_test or uncertain or prior_exit):
                    form = matrix_entry_form(self, q, raw, rows, fixed_guards, current_guard, text_answers)
                    if form:
                        q, raw, field_conditions, matrix_form = form
                if not rank_source or not (display_unknown or page_test or uncertain):
                    inherited = carried_matrix_rows(
                        self, q, raw, rows, fixed_guards, guard if rank_source else current_guard
                    )
                if inherited:
                    q, raw, row_conditions, empty, matrix_carry = inherited
                    submitted = submitted or matrix_carry["source_id"] in page_answers
                    if rank_source:
                        matrix, = rows[rank_source][1]
                        if matrix.allow_partial:
                            self.response_reminders.setdefault(matrix.question_name, False)
                    if q.type == "slider":
                        field_conditions, row_conditions = row_conditions, None
            preference = None
            if (
                q.type == "rank" and not matrix_carry and fixed_pages and not guard
                and not (display or reactive or display_unknown or uncertain or subset)
                and self.question_placements[qid] == 1 and "${q://" in str(raw.get("Choices"))
            ):
                resolved = preference_ranking(self, q, raw, page_answers)
                if resolved:
                    q, raw, preference = resolved
            slider_sample = None
            if ordered_page and row_block is None and not (display or reactive or display_unknown or uncertain or matrix_carry):
                slider_sample = self.prior_slider_sample(node, q, raw)
            # In-page visibility can change without submitting an entry.
            # Preserve the original page, including any automatic page limit.
            redundant = None
            if (
                not (uncertain or display_unknown or self.scripted)
                and raw.get("QuestionType") == "DB" and raw.get("Selector") == "TB"
                and q.raw_text == raw.get("QuestionText")
            ):
                result = redundant_choice_pipe(self, raw, rows, submitted_answers, eligibility)
                if result:
                    text, redundant = result
                    q = replace(q, raw_text=text)
                    raw = {**raw, "QuestionText": text}
                    self.report(
                        qid, "RedundantChoicePipe",
                        "A missing choice reference contributes a blank. All alternatives "
                        "already have a submitted source. Review redundant_choice_pipes.",
                        category="question_content",
                    )
            blank_entries = []
            if (
                fixed_pages and ordered_page and page_text_answers and not followup_page
                and not (submitted or display_unknown or prior_exit)
                and (page_test or not (display or reactive))
                and qid not in self.loop_positions and self.question_placements[qid] == 1
                and (raw.get("QuestionType"), raw.get("Selector")) in {("DB", "TB"), ("TE", "FORM")}
                and automatic_page_size(self.source.options.raw) is not None
                and q.raw_text == raw.get("QuestionText")
                and all(raw.get(k, q.raw_text) == q.raw_text
                        for k in ("QuestionText_Safe", "QuestionText_Unsafe"))
            ):
                text, blank_entries = unsubmitted_entry_text(
                    q.raw_text, page_text_answers, text_answers, self.raw
                )
                if blank_entries:
                    self.report(
                        qid, "UnsubmittedEntry",
                        "Text entry on the same page appears blank. Insert a page break "
                        "before this prompt to show the submitted answer.",
                        category="question_content",
                    )
                    q = replace(q, raw_text=text)
                    raw = {**raw, "QuestionText": text}
            budget_inputs = raw.get("QuestionType") == "CS"
            if budget_inputs:
                entry_rows = budget_entry_choices(q, raw) if draw is None and not subset else {}
            elif q.type == "side_by_side" and draw is None and not subset and not row_conditions:
                raw, entry_rows = table_write_ins(q, raw)
            else:
                entry_rows = entry_choices(q, raw)
            visibility = {}
            if entry_rows and not row_conditions and draw is None and not subset:
                row_conditions, visibility = entry_visibility(self, q, raw)
                if visibility and len(visibility) == len(q.choices):
                    empty = "not (" + " or ".join(f"({rule})" for rule in visibility.values()) + ")"
            # Testing the addressed row already proves the grid is nonempty.
            # Avoid re-expanding every other row in each chained condition.
            row_guard = current_guard
            if empty:
                # Skip the entire grid if every authored row is hidden.
                current_guard = f"({current_guard}) or ({empty})" if current_guard else empty
            items = (
                []
                if raw.get("QuestionType") in {"Timing", "Meta"}
                else self.question(
                    q, raw, flow_id=node.id, drawn_prompt=(
                        prompts.get(qid) or (numbered_feedback(self, node, q, raw) if row_block is None else None)
                    ),
                    text_answers=(submitted_answers | local_prior_pipes if local_prior_pipes else submitted_answers),
                    row_conditions=row_conditions,
                    score_inputs={
                        key: answer for key, answer in self.earlier_answers.items()
                        if key not in page_answers and (
                            key in rows or self.submitted_blocks.get(key)
                            in self.preceding_blocks.get((block.id, node.id), ())
                        )
                    } if fixed_within_block and not draw and "${gr://" in q.raw_text else None,
                    pinned_choices=pins, subset=subset, label_fields=label_fields, carry=carry, row_sample=row_sample, form_choices=form_choices, complement=complement, extreme=extreme,
                    required_cells=(
                        required_page_cells
                        if raw.get("Selector") == "CS" and fixed_pages and source_reachable
                        and not (prior_exit or current_guard or page_test or display_unknown) else ()
                    ),
                    slider_sample=slider_sample, budget_inputs=budget_inputs and bool(entry_rows)
                )
            )
            if conditional_slots and items:
                item, = items
                parts = [
                    f"({label!r} if {slot_conditions[c.id]} else none)" if c.id in slot_conditions else repr(label)
                    for c, label in zip(q.choices, item.question_options, strict=True)
                ]
                self.conditional_options[item.question_name] = (
                    "{{ [" + ", ".join(parts) + "] | reject('none') | list }}"
                )
                self.assignments.append(dict(
                    kind="conditional_choice_slots", source_id=q.id, target=item.question_name,
                    conditions=slot_conditions,
                ))
            if recovered_form and items:
                self.report(
                    qid, "RecoveredFormReference",
                    f"Verify {recovered_form['original']} inferred as {recovered_form['replacement']} "
                    "from the answer choices and matching prompts in this block",
                    category="question_content",
                )
            if preference and len(items) == 1 and items[0].question_type == "rank":
                item = items[0]
                item.question_options = (
                    "{{ [" + ", ".join(preference.expressions.values()) + "] | reject('equalto', '') | list }}"
                )
                item.num_selections = None
                self.rankings[item.question_name] = preference
            if matrix_form:
                if len(items) != len(field_conditions) or any(item.question_type != "free_text" for item in items):
                    self.report(qid, "DynamicChoices", "Incomplete matrix text fields")
                    items = []
                for item in items:
                    self.response_reminders.setdefault(item.question_name, False)
            elif field_conditions and (
                len(items) != len(field_conditions)
                or any(item.question_name not in self.slider_settings for item in items)
            ):
                self.report(qid, "DynamicChoices", "Conditional slider settings require review")
                items = []
            elif field_conditions:
                matrix_carry["rows"] = {
                    key: item.question_name for key, item in zip(matrix_carry["rows"], items, strict=True)
                }
            companions = bind_entries(
                self, q, raw, entry_rows, items, visibility, drawn=draw is not None or bool(subset)
            )
            rendered_items = [*items, *companions.values()] if companions else items
            if draw and draw.timer_slot == qid:
                # Reserve the timer's random slot without displaying a prompt
                # or creating a response. The saved order includes skipped items.
                name = make_name(f"qsf_timer_slot_{qid}", node.id, self.names)
                rendered_items = [SurveyMessage(question_name=name, question_text="")]
                current_guard = "True"
            if (page_number, qid) in standalone:
                # Keep the page in the native order and under the block guard.
                # The message is navigational. Only the timer exports data.
                name = make_name(f"qsf_timer_page_{qid}", node.id, self.names)
                self.standalone_timer_pages[node.id, block.id, page_number, qid] = name
                rendered_items = [SurveyMessage(question_name=name, question_text="")]
            if row_sample:
                if q.type == "matrix_single" and len(items) == 1 and items[0].question_type == "matrix":
                    matrix, inserted = self.sample_matrix_rows(
                        node, q, items[0], row_sample, page_start, guard
                    )
                    items = rendered_items = [matrix]
                    page_start += inserted
                elif q.type == "slider" and len(items) == len(q.choices) and all(
                    item.question_name in self.slider_settings for item in items
                ):
                    page_start += self.allocate_slider_rows(node, q, items, row_sample, page_start, guard)
                else:
                    self.report(q.id, "Randomization", "Incomplete sampled row bank")
            if subset and len(items) == 1:
                rendered_items = [self.subset_question(node, q, items[0], subset, page_start, guard, label_fields)]
                if subset.balanced:
                    page_start += 1
            if page_test:
                if items:
                    # A later page can read this answer only if its own
                    # controller still makes it visible after an edit.
                    if ordered_page:
                        live = boolean_expression(submitted_logic, visible_selection)
                        if live:
                            live_visibility[qid] = live
                            # Carry a fixed page's full visibility chain across the
                            # page break. An edit can hide a previously answered quiz.
                            if (
                                unique_for_visit and self.question_placements[qid] == 1
                                and block.id in self.fixed_visits and not self.active_answer_branch
                                and not (self.scripted or uncertain or current_guard or row_block or subset)
                                and len(items) == 1 and items[0].question_type == "multiple_choice"
                                and not any(raw.get(k) for k in (
                                    "DynamicChoices", "DynamicChoicesData", "ChoiceDisplayLogic",
                                    "CarryForwardChoices", "Randomization",
                                ))
                            ):
                                self.guarded_choices[qid] = (
                                    self.referenced[qid], None, f"not ({live})", (q, items)
                                )
                    self.pending_in_page_conditions.append((qid, [item.question_name for item in rendered_items], page_test))
                else:
                    self.report(qid, "DisplayLogic", "conditional question could not be imported")
            if (
                row_conditions and len(items) == 1 and items[0].question_type == "matrix"
                and items[0].item_labels and not matrix_carry and not entry_rows and row_rules
            ):
                # A later grid may reference this one after an edit. Preserve
                # both the page and row predicates, never just the old answer.
                matrix_rows[qid] = row_conditions, row_rules, row_display, row_guard
                if ordered_page and self.question_placements[qid] == 1 and not (
                    reactive or page_test or display_unknown or row_block or subset
                ):
                    # Downstream branches need the same identity and edit
                    # protection as a later grid in this block.
                    self.filtered_matrix_rules[items[0].question_name] = row_guard, row_rules
                    if form_rows and not prior_exit:
                        entered_grids[qid] = (
                            form_rows, items[0], dict(zip((c.id for c in q.scale), labels(q.scale)))
                        )
            if form_choices and items and q.type == "rank" and raw.get("Selector") == "SB" and not prior_exit:
                entered_ranks[qid] = current_guard, form_choices
            if extends_followup and items:
                self.display_page_breaks.remove(len(self.items))
                self.display_page_breaks.add(len(self.items) + len(rendered_items))
                followup_page.update(item.question_name for item in rendered_items)
            if items and submitted:
                implicit_submissions.update(page_answers)
                followup_page.update(item.question_name for item in rendered_items)
                followup_guard = current_guard
                self.submitted_followups.add(items[0].question_name)
                self.display_page_breaks.update(
                    (len(self.items), len(self.items) + len(rendered_items))
                )
                text_answers.update(page_text_answers)
            # A repeated block gives each visit its own native answer. The
            # question must occur once per visit, never twice in the block or
            # in a different live block. Keep the binding local to this visit.
            placements = self.question_placements[qid]
            unique_for_visit = placements == 1 or (
                placements > 1 and placements == self.block_placements[block.id]
            )
            if (
                (fixed_within_block or collect_permutation or local_piping)
                and unique_for_visit and not display_unknown and items and not field_conditions
            ):
                fields = {}
                if (
                    raw.get("QuestionType") == "TE" and raw.get("Selector") == "FORM"
                    and len(items) == len(q.choices)
                    and all(item.question_type in ("free_text", "numerical") for item in items)
                ):
                    for choice, item in zip(q.choices, items, strict=True):
                        name = item.question_name
                        fields[qid, "ChoiceTextEntryValue", choice.id] = (
                            NumericalEntry(name) if item.question_type == "numerical" else name
                        )
                elif raw.get("QuestionType") == "TE" and len(items) == 1 and items[0].question_type == "free_text":
                    fields[qid, "ChoiceTextEntryValue", None] = items[0].question_name
                elif (
                    raw.get("QuestionType") == "TE" and raw.get("Selector") == "SL"
                    and len(items) == 1 and items[0].question_type == "numerical"
                ):
                    fields[qid, "ChoiceTextEntryValue", None] = NumericalEntry(items[0].question_name)
                    if not raw.get("Choices") and not raw.get("ChoiceOrder"):
                        fields[qid, "ChoiceNumericEntryValue", "1"] = fields[qid, "ChoiceTextEntryValue", None]
                elif (
                    raw.get("QuestionType") == "PGR" and len(items) == 1
                    and items[0].question_type == "group_rank"
                    and (items[0].max_items == 1 or len(items[0].group_labels) == 1)
                    and not items[0].choice_images
                ):
                    cards = items[0]
                    ranked = RankedChoices(
                        cards.question_name, tuple(cards.write_in_options), len(cards.group_labels) == 1
                    )
                    fields[qid, "ChoiceGroup/SelectedChoices", None] = ranked
                    if cards.write_in_options:
                        fields[qid, "ChoiceGroup/SelectedChoicesTextEntry", None] = ranked
                elif len(items) == 1 and items[0].question_type == "side_by_side":
                    table = items[0]
                    if table.question_name in self.side_by_side:
                        fields = table_entry_sources(table, self.side_by_side[table.question_name], self.raw)
                elif raw.get("QuestionType") == "RO" and len(items) == 1:
                    if form_choices and raw.get("Selector") == "SB":
                        from .piping import FirstRankedEntry

                        fields[qid, "ChoiceGroup/ChoiceWithLowestValue", None] = FirstRankedEntry(
                            items[0].question_name, form_choices["fields"], items[0].question_options[2:-2]
                        )
                    else:
                        fields = rank_sources(q, items[0], raw)
                elif raw.get("QuestionType") == "Matrix":
                    fields = matrix_sources(q, items, raw, row_entries=companions)
                    fields.update({
                        (qid, "ChoiceTextEntryValue", cid): entry.question_name
                        for cid, entry in companions.items() if cid not in visibility
                    })
                elif (
                    raw.get("QuestionType") == "CS" and len(items) == 1
                    and items[0].question_type == "budget" and not (page_test or show or prior_exit)
                    and not self.scripted
                ):
                    fields = budget_entries(q, items[0], raw)
                    if self.question_placements[qid] == 1 and qid not in self.duplicate_qids:
                        self.recap_sources.update(fields)
                elif raw.get("QuestionType") == "CS" and all(
                    item.question_name in self.numeric_row_settings for item in items
                ):
                    for choice, item in zip(q.choices, items):
                        fields[qid, "ChoiceNumericEntryValue", choice.id] = NumericalEntry(item.question_name)
                elif (raw.get("QuestionType") == "Slider" or independent_scales(raw)) and all(
                    item.question_name in self.slider_settings and not item.not_applicable_label
                    for item in items
                ):
                    names = tuple(item.question_name for item in items)
                    decimals = int(raw["Configuration"].get("NumDecimals", 0))
                    for choice, name in zip(q.choices, names):
                        fields[qid, "ChoiceNumericEntryValue", choice.id] = SliderValues((name,), decimals)
                    if len(names) == 1 or (q.validation and q.validation.force_response):
                        fields[qid, "TotalSum", None] = SliderValues(names, decimals)
                elif (raw.get("QuestionType") == "MC" and len(items) == 1
                      and items[0].question_type == "multiple_choice"
                      and isinstance(raw.get("Choices"), dict)
                      and not any(c.get("TextEntry") for c in raw["Choices"].values())
                      and isinstance(items[0].question_options, list)):
                    display_labels = items[0].option_labels
                    dynamic_picture = any(
                        isinstance(p, dict) and "numeric_answer" in p
                        for parts in (items[0].option_content or {}).values() for p in parts
                    )
                    if items[0].option_content:
                        # Pipe a respondent-facing caption only when every key
                        # has one. A library filename or answer ID is not a caption.
                        display_labels = {
                            key: " ".join("".join(p for p in parts if isinstance(p, str)).split())
                            for key, parts in items[0].option_content.items()
                        }
                    if items[0].option_content and not dynamic_picture and not any(display_labels.values()):
                        fields[qid, "ChoiceGroup/SelectedChoices", None] = SelectedPictures(
                            items[0].question_name, items[0].option_content
                        )
                    if not items[0].option_content or (not dynamic_picture and all(display_labels.values())):
                        fields[qid, "ChoiceGroup/SelectedChoices", None] = (
                            SelectedLabel(items[0].question_name, display_labels)
                            if display_labels else items[0].question_name
                        )
                    if (
                        q.validation and q.validation.force_response is True
                        and q.validation.raw.get("ForceResponseType") in (None, "ON")
                        and len(q.choices) == 2 and not subset and not carry and not items[0].option_content
                        and not items[0].option_sample_size
                        and not raw.get("ChoiceDisplayLogic")
                        and not any(c.get("DisplayLogic") for c in raw["Choices"].values())
                    ):
                        pair = choice_field_values(q, items[0], raw, recode=False)
                        if pair:
                            a, b = pair
                            fields[qid, "ChoiceGroup/UnselectedChoices", None] = ChoiceRecode(
                                items[0].question_name, {a: b, b: a}
                            )
                    if raw.get("RecodeValues"):
                        codes = choice_field_values(
                            q, items[0], raw, recode=True, decimal_codes=True, prompt=True
                        )
                        if codes:
                            fields[qid, "SelectedChoicesRecode", None] = ChoiceRecode(
                                items[0].question_name, codes
                            )
                    # A required draw of one has exactly one possible answer.
                    # Reuse its submitted label, never sample the option bank again.
                    if (
                        not items[0].option_content and (subset.count if subset else items[0].option_sample_size) == 1
                        and q.validation and q.validation.force_response is True
                        and q.validation.raw.get("ForceResponseType") in (None, "ON")
                    ):
                        fields[qid, "ChoiceGroup/DisplayedChoices", None] = items[0].question_name
                elif (
                    raw.get("QuestionType") == "MC" and len(items) == 1
                    and items[0].question_type in ("multiple_choice_with_other", "checkbox_with_other")
                    and isinstance(raw.get("Choices"), dict)
                    and isinstance(items[0].question_options, list)
                    and not items[0].use_code and not carry
                ):
                    fields.update(write_in_sources(q, items[0], raw))
                if (
                    raw.get("QuestionType") == "MC" and len(items) == 1
                    and items[0].question_type in ("checkbox", "checkbox_with_other")
                    and not subset and not carry and not form_choices and not pins
                ):
                    fields.update(checkbox_sources(q, items[0], raw, fields))
                if (
                    (entry_order_known or full_shuffle)
                    and not page_test and raw.get("QuestionType") == "TE"
                ):
                    for name in fields.values():
                        if isinstance(name, str):
                            self.text_entry_guards[name] = (
                                exclude_when(current_guard, prior_exit)
                                if prior_exit else current_guard
                            )
                if local_piping:
                    local_page_pipes.update(fields)
                    key = (qid, "ChoiceGroup/SelectedChoices", None)
                    if (
                        branch_sequence and placements == 1 and qid not in self.duplicate_qids
                        and key in fields and isinstance(fields[key], str)
                        and len(items) == 1 and items[0].question_type == "multiple_choice"
                        and not (display or reactive or page_test or carry or subset or prior_exit)
                        and not raw.get("DynamicChoices") and not raw.get("ChoiceDisplayLogic")
                    ):
                        self.branch_choice_pipes.setdefault(block.id, {})[key] = fields[key]
                elif collect_permutation:
                    shuffled_answers.update(fields)
                    if draw.dependent_pages and qid in draw.dependent_pages.get("answer_sources", ()):
                        page_text_answers.update(fields)
                else:
                    page_text_answers.update(fields)
                    if fields and self.block_placements[block.id] == 1:
                        self.block_answer_pipes.setdefault(block.id, {}).update(fields)
            if items:
                page_answers.add(qid)
            selected_rows = {}
            selected_keys = {}
            if (rank_entries or threshold) and carry and items:
                from ...surveys.in_page_conditions import literal

                selected_rows = {
                    cid: dict(option=key, question=item.question_name)
                    for (cid, key), item in zip(
                        (self.rankings if threshold else self.checkboxes)[carry].choices.items(), items, strict=True
                    )
                }
                selected_keys = {r["question"]: r["option"] for r in selected_rows.values()}
            for item_index, item in enumerate(rendered_items):
                self.items.append(item)
                item_guard = current_guard
                if selected_rows:
                    key = selected_keys[item.question_name]
                    condition = f"{carry} is defined and {literal(key)} in ({carry}.answer or [])"
                    if threshold:
                        # Humanize stores one-based positions. The model runner returns labels in order.
                        cutoff = threshold["threshold"]
                        condition = (
                            f"{carry} is defined and ("
                            f"({carry}.answer[{literal(key)}] | default(0) | int) > {cutoff} "
                            f"if {carry}.answer is mapping else "
                            f"{literal(key)} in ({carry}.answer or [])[{cutoff}:])"
                        )
                    item_guard = exclude_when(item_guard, "'{{ " + condition + " }}' != 'True'")
                if field_conditions:
                    condition = field_conditions[q.choices[item_index].id]
                    item_guard = exclude_when(item_guard, "'{{ " + condition + " }}' != 'True'")
                if item_guard:
                    self.rules.append((item.question_name, item_guard))
                    if show and prior_reads and item_guard == exclude_when(guard, f"not ({show})"):
                        self.prior_answers[item.question_name, item_guard] = tuple(sorted(prior_reads))
            rows[qid] = q, rendered_items if draw and draw.timer_slot == qid else items
            if (
                placements > 1 and unique_for_visit and ordered_page and row_block is None
                and qid not in self.duplicate_qids and qid not in eligibility
                and not (page_test or display_unknown or subset or carry or field_conditions)
                and current_guard == (exclude_when(guard, f"not ({show})") if show else guard)
                and len(items) == 1 and items[0].question_type in (
                    "multiple_choice", "checkbox", "linear_scale"
                )
                and not any(raw.get(k) for k in (
                    "DynamicChoices", "DynamicChoicesData", "ChoiceDisplayLogic", "CarryForwardChoices",
                ))
            ):
                self.retry_choices[block.id, node.id][qid] = guard, show, (q, items)
            # A later placement cannot change a decision made after
            # the first fixed visit. Within a pick-one arm, only direct
            # siblings can read this arm's copy of a conditional question.
            if (
                placements > 1 and unique_for_visit and ordered_page and row_block is None
                and show and not (page_test or display_unknown) and qid not in eligibility
                and len(items) == 1 and items[0].question_type in (
                    "multiple_choice", "checkbox", "linear_scale"
                )
                and not any(raw.get(key) for key in (
                    "DynamicChoices", "DynamicChoicesData", "ChoiceDisplayLogic",
                    "CarryForwardChoices", "InPageDisplayLogic",
                ))
            ):
                scope = self.active_answer_branch
                first_fixed = self.referenced[qid] == 1 and block.id in self.fixed_visits
                if first_fixed or (scope and any(node is child for child in scope.children)):
                    self.guarded_choices[qid] = (
                        self.referenced[qid], None if first_fixed else scope, current_guard, (q, items)
                    )
            if (
                ordered_page and not (page_test or display_unknown or field_conditions)
                and (
                    raw.get("QuestionType") == "TE" and len(items) == 1
                    or raw.get("QuestionType") == "HeatMap" and len(items) == 1 and unique_for_visit
                    or raw.get("QuestionType") in ("Slider", "CS") and unique_for_visit
                    or raw.get("QuestionType") == "RO" and unique_for_visit
                    and (open_rank_entries(raw) or (
                        len(items) == 1 and getattr(items[0], "unique_columns", False)
                    ))
                )
            ):
                entry_visits[qid] = current_guard, (q, items)
            if (
                len(items) == 1 and not (page_test or display_unknown)
                and items[0].question_type in (
                    "multiple_choice", "multiple_choice_with_other", "checkbox", "checkbox_with_other"
                )
            ):
                local_visibility[qid] = show
            if (
                fixed_within_block and not display_unknown
                and self.question_placements[qid] == 1 and len(items) == 1
                and items[0].question_type in ("checkbox", "multiple_choice", "linear_scale")
            ):
                self.block_choice_answers.setdefault(block.id, {})[qid] = q, items
            if (
                (ordered_page or group_prefix) and unique_for_visit and not (page_test or display_unknown)
                and raw.get("QuestionType") == "DB" and len(items) == 1
                and items[0].question_type == "survey_message"
            ):
                if show:
                    local_messages[qid] = (current_guard, (q, items))
                    if followup:
                        self.followup_messages[id(self.active_answer_branch), qid] = (
                            self.referenced[qid], local_messages[qid]
                        )
                if ordered_page and current_guard and block.id in self.fixed_visits:
                    self.message_visits[qid].append((current_guard, (q, items)))
            if (
                group_prefix and unique_for_visit and not (page_test or display_unknown)
                and len(items) == 1 and (
                    items[0].question_type in ("multiple_choice", "checkbox", "linear_scale", "survey_message")
                    or (
                        items[0].question_type in ("matrix", "checkbox_matrix")
                        and ordered_page and not (show or row_conditions or eligibility.get(qid))
                        and self.question_placements[qid] == 1
                    )
                )
            ):
                group_sources[qid] = (f"not ({show})" if show else None, (q, items))
            if items and not (page_test or display_unknown):
                if source_reachable:
                    exposure_skips[qid] = current_guard
                elif track_arm:
                    exposure_skips[qid] = (
                        exclude_when(arm_guard, f"not ({show})") if show else arm_guard
                    )
                if (fixed_within_block or local_form_pages) and unique_for_visit:
                    visit_guards[qid] = current_guard
                if fixed_within_block and unique_for_visit and self.question_placements[qid] == 1:
                    fixed_guards[qid] = current_guard
            if element.raw.get("SkipLogic") or raw.get("SkipLogic"):
                group_prefix = False
                track_arm = False
            if (
                items
                and not (uncertain or current_guard or page_test or display_unknown or field_conditions)
                and self.referenced[qid] == 1
            ):
                self.earlier_answers[qid] = q, items
            else:
                self.earlier_answers.pop(qid, None)
            # Scores count only submitted answers. A unique visit to a
            # guarded block leaves no answer when skipped, so the score
            # lookup contributes zero without publishing it for piping.
            if (
                current_guard and fixed_pages and entry_order_known
                and not (display_unknown or page_test or reactive or uncertain)
                and self.question_placements[qid] == 1 and len(items) == 1
                and raw.get("GradingData")
            ):
                self.optional_score_answers[qid] = q, items
            if (
                source_reachable
                and not (display or reactive)
                and self.referenced[qid] == 1
                and len(items) == 1
                and items[0].question_type
                in ("checkbox", "multiple_choice", "linear_scale")
            ):
                self.prior_choice_pages[qid] = (
                    block.id,
                    page_number,
                    guard,
                    (q, items),
                )
            else:
                self.prior_choice_pages.pop(qid, None)
            if skip_statements(element):
                source_reachable = source_reachable and terminal_exits(element)
                for rule in skip_statements(element):
                    if (
                        not entry_order_known or display or reactive or not unique_for_visit
                        or not isinstance(rule, dict) or rule.get("SkipToDestination") != "ENDOFBLOCK"
                    ):
                        entry_order_known = False
                        break
                    try:
                        exit_test, _ = skip_predicate(rule, q, items, raw=raw, allow_missing=True)
                    except ValueError:
                        entry_order_known = False
                        break
                    prior_exit = exclude_when(prior_exit, exit_test)
            self.crosswalk.append(
                dict(
                    **({"notes": self.item_notes[qid]} if qid in self.item_notes else {}),
                    flow_id=node.id,
                    block_id=block.id,
                    qid=qid,
                    export_tag=q.export_tag,
                    edsl_names=[item.question_name for item in items],
                    **({"cell_followup": grid.binding()} if grid and items else {}),
                    **self.item_mapping(q, items),
                    **({"selected_choice_source": carry} if carry and items and not threshold else {}),
                    **({"selected_rank_entries": selected_rows} if selected_rows and not threshold else {}),
                    **({"rank_threshold": dict(threshold, rows=selected_rows)} if threshold and items else {}),
                    **({"carried_matrix_rows": matrix_carry} if matrix_carry and items else {}),
                    **({"matrix_entry_form": dict(matrix_form, fields={
                        c.id: item.question_name for c, item in zip(q.choices, items, strict=True)
                    })} if matrix_form and items else {}),
                    **({"entered_form_rows": form_rows} if form_rows and items else {}),
                    **({"selected_checkbox_rows": checkbox_rows} if checkbox_rows and items else {}),
                    **({"rank_extreme": extreme[0]} if extreme and items else {}),
                    **({"unselected_matrix_rows": complement[0]} if complement and items else {}),
                    **({"form_choices": form_choices} if form_choices and items else {}),
                    **({"recovered_form_reference": recovered_form} if recovered_form and items else {}),
                    **({"blank_entry_pipes": blank_entries} if blank_entries else {}),
                    **({"redundant_choice_pipe": redundant} if redundant else {}),
                    **({"recovered_page_tests": recovered} if recovered and page_test else {}),
                    **({"row_text_questions": {cid: entry.question_name for cid, entry in companions.items()}}
                       if companions else {}),
                )
            )
            if qid in self.earlier_answers and self.question_placements[qid] == 1:
                for name, cell in self.crosswalk[-1].get("numeric_cells", {}).items():
                    if not self.numeric_row_settings[name]["optional"]:
                        required_page_cells.add(
                            f"q://{qid}/ChoiceNumericEntryValue/{cell['choice_id']}/{cell['answer_id']}"
                        )
        windows.append((page_start, len(self.items)))
        full_order = draw is None
        if draw is not None and draw.sample_runs:
            from .balanced_slots import emit_balanced_slots

            if not known_placement or row_block is not None or self.block_placements[block.id] != 1:
                self.report(block.id, "RandomizeQuestions", "Sample runs require a unique placement")
            else:
                windows = emit_balanced_slots(
                    self, node, block, draw, windows, guard, eligibility
                ) or windows
        elif draw is not None:
            # One authored slot can hold several numerical rows. Keep
            # the fixed prompts on the same page and gate each row of a
            # selected alternative together, just as for a full-page draw.
            expanded_slot = (
                draw.single_page and draw.count == 1 and len(draw.qids) > 1
                and any(len(rows[qid][1]) > 1 for qid in draw.qids if qid in rows)
            )
            uniform_one = (one_slot or expanded_slot) and not draw.balanced
            gate_inserted = False
            gate_position = block_start
            sample_end = len(self.items)
            if positioned_sample:
                # The gate runs at entry to its own page, after preceding
                # fixed pages. Store the original windows before inserting it.
                slot_pages = [
                    [item.question_name for item in self.items[start:end]]
                    for start, end in windows
                ]
                if draw.sample_page < len(windows):
                    gate_position, sample_end = windows[draw.sample_page]
                else:
                    uncertain = "Missing sample page"
            # A multi-row source question is a single unit of randomization.
            # Whole units can travel together on one page or as complete pages.
            grouped = (
                draw.count == len(draw.qids) and not draw.other_pool
                and any(len(items) > 1 for _, items in rows.values())
                and (
                    not draw.fixed_page_slots
                    or str(options["Randomization"]["Advanced"].get("QuestionsPerPage")) == "1"
                )
            )
            track_draw = known_placement and no_script and (
                arm_guard is not None or block.id in self.ordered_blocks
            )
            if (
                uncertain
                # A translated enclosing guard is already attached to each
                # item. Native order validation checks that its dependencies
                # precede every possible permutation of these questions.
                or (
                    not (draw.single_page or draw.fixed_page_slots or positioned_sample)
                    and self.order_unresolved_since(findings_start)
                )
                or eligibility
                or (draw.balanced and draw.count > 1 and any(
                    qid not in rows or len(rows[qid][1]) != 1 for qid in draw.qids
                ))
                or (positioned_sample and draw.other_pool and any(
                    qid not in rows or len(rows[qid][1]) != 1 for qid in draw.other_pool
                ))
                or any(self.raw[qid].get("QuestionJS") for qid in rows)
                or any(
                    not items or (len(items) != 1 and not (draw.balanced or uniform_one or grouped))
                    for qid, (_, items) in rows.items()
                    if not (
                        (draw.single_page or draw.fixed_page_slots or positioned_sample)
                        and (
                            self.raw[qid].get("QuestionType") == "Timing"
                            or draw.single_page and draw.balanced and qid not in draw.qids
                            and self.raw[qid].get("QuestionType") == "Meta"
                        )
                    )
                )
                or (draw.by_placement and (
                    not collect_permutation or grouped
                    or len(self.items) - block_start != len(draw.qids)
                ))
                or (not draw.by_placement and len(rows) != sum(
                    e.kind == "question" for e in block.elements
                ))
            ):
                self.report(
                    block.id,
                    "RandomizeQuestions",
                    "randomized questions must map one-to-one without unresolved eligibility",
                )
            elif uniform_one:
                # Each block draws independently when reached. The native survey
                # sampler is survey-wide, so keep this selection at its source page.
                name = make_name("qsf_draw", node.id, self.names)
                self.items.insert(gate_position, QuestionRandom(question_name=name))
                gate_inserted = True
                if guard:
                    self.rules.append((name, guard))
                answer = "{{ " + name + ".answer if " + name + " else -1 }}"
                alternatives = {}
                size = len(draw.qids)
                for index, qid in enumerate(draw.qids):
                    members = [item.question_name for item in rows[qid][1]]
                    skip = f"not ({index/size!r} <= {answer} and {answer} < {(index+1)/size!r})"
                    self.rules.extend((member, skip) for member in members)
                    if track_draw:
                        exposure_skips[qid] = skip
                    self.earlier_answers.pop(qid, None)
                    alternatives[qid] = members
                self.assignments.append(dict(
                    kind="uniform_page_sample", flow_id=node.id, source_id=block.id,
                    draw=name, alternatives=alternatives,
                    **({"inactive_timer": draw.inactive_timer} if draw.inactive_timer else {}),
                    **({"page_questions": [item.question_name for item in self.items[gate_position + 1:]]}
                       if expanded_slot and not positioned_sample else {}),
                ))
            elif draw.balanced:
                gate_inserted = True
                names = [q.question_name for q in self.items[gate_position:sample_end]]
                audit = self.allocate_at_entry(
                    node, guard, draw.qids, position=gate_position, sample_size=draw.count,
                    shared_block=block.id if self.block_placements[block.id] > 1 else None,
                )
                scope = self.active_answer_branch
                track_visit = (
                    scope and known_placement and guard and row_block is None
                    and draw.count == 1 and self.block_placements[block.id] > 1
                    and any(node is child for child in scope.children)
                    and not any(skip_statements(e) for e in block.elements)
                )
                alternatives = {}
                for qid in draw.qids:
                    members = [item.question_name for item in rows[qid][1]]
                    gate = audit["question"]
                    if draw.count > 1:
                        answer = "{{ " + gate + ".answer if " + gate + " else None }}"
                        skip = f"{'|' + qid + '|'!r} not in ({answer} or '')"
                    else:
                        skip = "{{ " + gate + ".answer }} != " + repr(qid)
                    self.rules.extend((name, skip) for name in members)
                    if track_draw or track_visit:
                        exposure = (
                            "{{ " + gate + ".answer if " + gate + " else 'None' }} != " + repr(qid)
                            if guard and draw.count == 1 else skip
                        )
                        if track_draw:
                            exposure_skips[qid] = exposure
                        # block_layout proved these visits mutually exclusive.
                        # A gate in the skipped arm can have no saved answer.
                        if (
                            track_visit
                            and self.question_placements[qid] == self.block_placements[block.id]
                            and not self.raw[qid].get("DisplayLogic")
                            and not self.raw[qid].get("InPageDisplayLogic")
                        ):
                            self.branch_samples[qid] = scope, guard, (exposure, rows[qid])
                    self.earlier_answers.pop(qid, None)
                    alternatives[qid] = members
                audit.update(
                    kind="balanced_page_sample",
                    source_id=block.id,
                    count_basis="allocation_at_page_entry",
                    alternatives=alternatives,
                    page_questions=names,
                )
                if block.id in self.layout_repairs:
                    audit["recovered_slots"] = self.layout_repairs[block.id]
                    self.report(
                        block.id, "RecoveredPageSlot",
                        "Verify the final fixed question inferred from a parallel sample page",
                        category="question_content",
                    )
                if draw.count > 1:
                    order = make_name("qsf_questions", block.id, self.names)
                    audit.update(sample_size=draw.count, companion_order=order)
                    plan = dict(
                        kind="question_order", name=order,
                        source_id=block.id, flow_id=node.id,
                        questions=[members[0] for members in alternatives.values()],
                        sample_size=len(draw.qids),
                    )
                    if draw.single_page:
                        plan["page_questions"] = names
                    else:
                        del audit["page_questions"]
                        audit["slot_pages"] = list(alternatives.values())
                    self.question_plans.append(plan)
                self.assignments.append(audit)
            elif grouped:
                units = {
                    qid: [item.question_name for item in items]
                    for qid, (_, items) in rows.items()
                }
                if not draw.single_page and not draw.fixed_page_slots:
                    # Basic full shuffles with one question per page replace
                    # manual breaks. Split on source IDs, never native rows.
                    windows = []
                    start = block_start
                    for unit in units.values():
                        windows.append((start, start + len(unit)))
                        start += len(unit)
                self.order_plans.append(dict(
                    kind="grouped_question_order",
                    name=make_name("qsf_questions", block.id, self.names),
                    source_id=block.id, flow_id=node.id,
                    blocks={
                        make_name("qsf_unit", qid, self.names): units[qid]
                        for qid in draw.qids
                    },
                    slot_pages=[
                        [item.question_name for item in self.items[start:end]]
                        for start, end in windows if start < end
                    ],
                ))
                full_order = True
            else:
                plan = dict(
                    kind="question_order",
                    source_id=block.id,
                    flow_id=node.id,
                    name=make_name("qsf_questions", block.id, self.names),
                    questions=(
                        [item.question_name for item in self.items[block_start:]]
                        if draw.by_placement else
                        [rows[qid][1][0].question_name for qid in draw.qids]
                    ),
                    sample_size=draw.count,
                )
                if block.id in self.layout_repairs:
                    plan["recovered_slots"] = self.layout_repairs[block.id]
                if draw.by_placement:
                    plan["source_placements"] = list(draw.qids)
                if draw.single_page:
                    plan["page_questions"] = [
                        q.question_name for q in self.items[block_start:]
                    ]
                elif draw.fixed_page_slots:
                    if draw.dependent_pages:
                        plan["dependent_pages"] = draw.dependent_pages
                        review = "Verify the submission boundary for the answer dependency"
                        if draw.dependent_pages.get("appended_message"):
                            review += " and the warning appended after the saved shuffle slots"
                        self.report(block.id, "RecoveredPageBreak", review, category="question_content")
                    if draw.other_pool:
                        plan["other_pool"] = {
                            "name": make_name("qsf_subset", block.id, self.names),
                            "questions": [rows[qid][1][0].question_name for qid in draw.other_pool],
                        }
                    plan["slot_pages"] = []
                    for number, page, _ in source_pages(block, self.raw):
                        names = [
                            q.question_name
                            for e in page
                            for q in rows[e.question_id][1]
                        ]
                        if len(page) == 1 and (number, page[0].question_id) in standalone:
                            key = (node.id, block.id, number, page[0].question_id)
                            names = [self.standalone_timer_pages[key]]
                        if names:
                            plan["slot_pages"].append(names)
                self.question_plans.append(plan)
                full_order = draw.count == len(draw.qids)
                if not full_order:
                    # A native sample can omit any member. Do not treat an
                    # omission as an answered page in downstream branches.
                    for qid in draw.qids:
                        self.earlier_answers.pop(qid, None)

            if full_order and shuffled_answers:
                self.block_answer_pipes[block.id] = shuffled_answers

            if gate_inserted:
                if positioned_sample:
                    sample = self.assignments[-1]
                    sample["slot_pages"] = slot_pages
                    if draw.other_pool:
                        # The sample gate controls membership only. The other
                        # pool permutes its own slots on the original pages.
                        name = make_name("qsf_questions", block.id, self.names)
                        sample["companion_order"] = name
                        self.question_plans.append(dict(
                            kind="question_order", source_id=block.id, flow_id=node.id,
                            name=name, slot_pages=slot_pages,
                            questions=[rows[qid][1][0].question_name for qid in draw.other_pool],
                            sample_size=len(draw.other_pool),
                        ))
                # Give the background draw its own group. Shift every
                # subsequent page, including the bank, by one question.
                windows = [
                    (start + 1, end + 1) if start >= gate_position else (start, end)
                    for start, end in windows
                ]

        self.pages.extend((block, start, end) for start, end in windows if start < end)
        if row_block is None:
            # Publish only after leaving the block. Unlike earlier_answers,
            # these bindings never imply that the question was reached. Keep
            # unresolved placement and display diagnostics on the source.
            partition = (
                self.field_partition(guard) if known_placement and full_order and not self.scripted
                and not any(skip_statements(e) for e in block.elements) else None
            )
            if (
                not self.scripted
                and options.get("Looping") in (None, False, "false", "None")
                and not options.get("LoopingOptions")
            ):
                for qid, answer in rows.items():
                    items = answer[1]
                    if (known_placement and qid in entry_visits and qid not in eligibility
                            and self.question_placements[qid] == self.referenced[qid] == 1
                            and any(item.question_type == "numerical" for item in items)):
                        self.submitted_numbers[qid] = (block.id, *entry_visits[qid])
                    if (
                        known_placement and qid not in eligibility
                        and self.question_placements[qid] == self.referenced[qid] == 1
                        and self.raw[qid].get("QuestionType") == "TE"
                        and self.raw[qid].get("Selector") != "FORM"
                        and len(items) == 1 and items[0].question_type == "numerical"
                    ):
                        self.numeric_pipe_sources[qid] = items[0].question_name
                    if (
                        self.question_placements[qid] > 1 and qid not in eligibility
                        and len(items) == 1 and items[0].question_type == "survey_message"
                    ):
                        # Keep flow-branch bindings, but never publish a
                        # predecessor for display logic if a jump can
                        # bypass the source or a row draw can omit it.
                        visit = (block.id, node.id) if ordered_page else None
                        self.submitted_messages[qid].append((visit, items[0].question_name))
                    if (partition and self.question_placements[qid] > 1 and qid not in eligibility
                            and not self.raw[qid].get("DisplayLogic") and not self.raw[qid].get("InPageDisplayLogic")
                            and len(items) == 1 and items[0].question_type == "multiple_choice"
                            and not items[0].option_sample_size):
                        self.partition_visits[qid].append((partition, answer))
                    if (
                        partition and self.question_placements[qid] > 1 and qid not in eligibility
                        and self.raw[qid].get("QuestionType") == "Slider"
                        and not self.raw[qid].get("DisplayLogic") and not self.raw[qid].get("InPageDisplayLogic")
                        and items and all(i.question_name in self.slider_settings for i in items)
                    ):
                        self.slider_visits[qid].append((partition, answer))
                    if (
                        known_placement and self.choice_path and draw is None
                        and self.question_placements[qid] > 1 and qid not in eligibility
                        and self.raw[qid].get("QuestionType") == "TE"
                        and self.raw[qid].get("Selector") in ("SL", "ML", "ESTB")
                        and len(items) == 1 and items[0].question_type == "free_text"
                        and not self.raw[qid].get("DisplayLogic")
                        and not any(skip_statements(e) for e in block.elements)
                        and (route := self.entry_route(guard))
                    ):
                        self.entry_routes[qid].append((self.choice_path, route, items[0].question_name))
                    if (
                        known_placement and self.choice_path
                        and self.question_placements[qid] > 1 and qid not in eligibility
                        and len(items) == 1 and items[0].question_type in (
                            "multiple_choice", "checkbox", "linear_scale"
                        )
                    ):
                        self.choice_visits[qid].append((self.choice_path, answer))
                    if (
                        self.question_placements[qid] == self.referenced[qid] == 1
                        and len(items) == 1
                        and items[0].question_type in (
                            "survey_message", "multiple_choice", "checkbox", "linear_scale",
                            "multiple_choice_with_other", "checkbox_with_other", "group_rank",
                        )
                    ):
                        self.submitted_answers[qid] = answer
                        if qid not in eligibility:
                            self.submitted_blocks[qid] = block.id
            if fixed_pages and fixed_guards and any(skip_statements(e) for e in block.elements):
                exposure_skips.update(
                    after_jump_guards(block, rows, self.raw, fixed_guards, eligibility)
                )
            self.flow_exposures.update(
                (qid, (skip, rows[qid])) for qid, skip in exposure_skips.items()
            )
            if fixed_pages:
                self.exposure_blocks.update(
                    (qid, block.id) for qid in exposure_skips
                    if qid not in eligibility and self.question_placements[qid] == 1
                )
        # Only direct, ordered siblings share the same enclosing decision.
        # A full question permutation preserves membership, a subset does not.
        if (
            self.active_answer_branch is not None
            and any(node is child for child in self.active_answer_branch.children)
            and row_block is None and known_placement and not self.scripted
            and full_order and not (draw and draw.by_placement)
            and not any(skip_statements(e) for e in block.elements)
        ):
            for qid, (question, items) in rows.items():
                if (
                    (
                        len(items) == 1 and items[0].question_type in (
                            "checkbox", "multiple_choice", "linear_scale", "free_text", "numerical",
                            "group_rank", "multiple_choice_with_other", "image_click",
                            "matrix", "checkbox_matrix",
                        )
                        or self.raw[qid].get("QuestionType") in ("Slider", "CS")
                        and items and all(item.question_type == "numerical" for item in items)
                    )
                    and not self.raw[qid].get("DisplayLogic")
                    and not self.raw[qid].get("InPageDisplayLogic")
                    and not self.raw[qid].get("SkipLogic")
                ):
                    self.branch_answers[qid] = self.referenced[qid], (question, items)
        # Snapshot the values available at this placement. A later assignment
        # or another placement of the same block can have a different domain.
        domains = {
            field: self.branch_domains.get(name, values)
            for field, (name, values) in self.fields.items()
            if not self.scripted and self.guaranteed_field_domains.get(field) == values
        }
        # The exact same entry guard proves a condition was selected on
        # this path. The fallback for a skipped draw cannot reach this page.
        if guard and self.literal_writes:
            for field, (name, _) in self.fields.items():
                if name in self.guarded_choice_domains and self.guarded_draw_answers[name] == guard:
                    domains[field] = self.guarded_choice_domains[name]
        # A contact input or the latest reached stratum's computed value
        # (possibly blank) is available before the page. Neither proves
        # that at least one prompt must be shown on every route.
        for key in self.recipient_fields | self.stratified_fields:
            if key in self.fields:
                domains.setdefault(key, None)
        self.occurrences.append(
            (block, node.id, len(self.items), rows, eligibility, domains)
        )

    def uniform_row_draw(self, node, q, sample, page_start, guard, kind):
        """Save a draw without replacement in a background group before the page."""
        draws = [make_name(f"qsf_row_draw_{i+1}", q.id, self.names) for i in range(sample.count)]
        steps = draw_steps(json.dumps(sample.ids), draws)
        steps.append("{{ '|' ~ (ordered | join('|')) ~ '|' }}")
        gate = make_name("qsf_selected_rows", q.id, self.names)
        prefix = [QuestionRandom(question_name=name) for name in draws]
        prefix.append(QuestionCompute(question_name=gate, result_type="text", question_text="".join(steps)))
        self.items[page_start:page_start] = prefix
        inserted = len(prefix)
        self.field_windows.append((page_start, page_start + inserted - 1))
        if guard:
            self.rules.extend((item.question_name, guard) for item in prefix)
        plan = dict(kind=kind, flow_id=node.id, question=gate,
                    draws=draws, pool=list(sample.ids))
        return plan, inserted

    def sample_matrix_rows(self, node, q, item, sample, page_start, guard):
        """Bind fixed rows and sampled IDs from a reservation or a local draw."""
        if sample.balanced:
            plan = self.allocate_at_entry(
                node, guard, list(sample.ids), position=page_start, sample_size=sample.count
            )
            plan.update(kind="balanced_matrix_subset", count_basis="allocation_at_page_entry")
            inserted = 1
        else:
            plan, inserted = self.uniform_row_draw(
                node, q, sample, page_start, guard, "uniform_matrix_subset"
            )
        answer = plan["question"] + ".answer"
        keys = iter([answer] if sample.balanced and sample.count == 1 else [
            f'{answer}.split("|")[{i + 1}]' for i in range(sample.count)
        ])
        rows = {c.id: f"row_{c.id}" for c in q.choices}
        pins = [rows[cid] for cid in sample.slots if cid != "{~SubSet~}"]
        entries = [
            "'row_' ~ " + next(keys) if cid == "{~SubSet~}" else repr(rows[cid])
            for cid in sample.slots
        ]
        plan.update(
            source_id=q.id, target=item.question_name, rows=rows, sample_size=sample.count,
        )
        if sample.fixed_export_ids:
            plan["fixed_export_ids"] = dict(sample.fixed_export_ids)
            self.report(
                q.id, "Matrix", "Saved fixed slots use row export numbers. "
                "Verify the recovered positions against the original questionnaire.",
            )
        self.assignments.append(plan)
        return type(item)(**{
            **item.data, "question_items": "{{ [" + ", ".join(entries) + "] }}",
            "item_labels": {rows[c.id]: display(c.text) for c in q.choices},
            "randomize_items": sample.count > 1, "items_to_pin": pins,
        }), inserted

    def prior_slider_sample(self, node, q, raw):
        """Reuse a saved row draw only when the source precedes this page."""
        dynamic = raw.get("DynamicChoices")
        if not isinstance(dynamic, dict) or raw.get("QuestionType") != "Slider":
            return None
        match = re.fullmatch(r"q://([^/{}]+)/ChoiceGroup/((?:Not)?DisplayedChoices)", str(dynamic.get("Locator")))
        if not match:
            return None
        source = match[1]
        if any(self.question_placements[key] != 1 or key in self.duplicate_qids for key in (source, q.id)):
            return None
        plans = [a for a in self.assignments if a.get("kind") == "uniform_slider_subset"
                 and a["source_id"] == source]
        if len(plans) != 1:
            return None
        plan, = plans
        if match[2] == "DisplayedChoices":
            # The source must be an unconditional earlier sibling on this
            # path. A subsequent nested branch or allocation can narrow it.
            def follows(parent):
                if parent.type in ("root", "branch", "group"):
                    for i, step in enumerate(parent.children):
                        if step.id == plan["flow_id"] and step.type in ("block", "standard"):
                            return any(contains(child) for child in parent.children[i+1:])
                return any(follows(child) for child in parent.children)

            def contains(step):
                return step.id == node.id or any(contains(child) for child in step.children)

            if (not node.id or not plan["flow_id"] or self.scripted or not follows(self.execution_flow)
                    or raw.get("Randomization") and not simple_order(raw["Randomization"], "None")):
                return None
            return plan, match[2]

        def single(step, qid):
            block = self.blocks.get(step.block_id)
            return (step.type in ("block", "standard") and block and len(block.elements) == 1
                    and block.elements[0].question_id == qid)

        def adjacent(parent):
            if parent.type in ("root", "branch", "group"):
                for first, second in zip(parent.children, parent.children[1:]):
                    if (first.id == plan["flow_id"] and second.id == node.id
                            and single(first, source) and single(second, q.id)):
                        return True
            return any(adjacent(child) for child in parent.children)

        return (plan, match[2]) if adjacent(self.execution_flow) else None

    def allocate_slider_rows(self, node, q, items, sample, page_start, guard):
        """Reserve membership at page entry. Shuffle the original row slots independently."""
        rows = {c.id: item.question_name for c, item in zip(q.choices, items, strict=True)}
        if sample.balanced:
            plan = self.allocate_at_entry(
                node, guard, list(sample.ids), position=page_start, sample_size=sample.count
            )
            inserted = 1
            plan.update(kind="balanced_slider_subset", count_basis="allocation_at_page_entry")
        else:
            plan, inserted = self.uniform_row_draw(
                node, q, sample, page_start, guard, "uniform_slider_subset"
            )
        gate = plan["question"]
        answer = "{{ " + gate + ".answer if " + gate + " else None }}"
        for cid, name in rows.items():
            if sample.balanced and sample.count == 1:
                skip = f"{answer} != {cid!r}"
            else:
                skip = f"{'|' + cid + '|'!r} not in ({answer} or '')"
            self.rules.append((name, skip))
        plan.update(source_id=q.id, rows=rows, sample_size=sample.count)
        self.assignments.append(plan)
        return inserted

    def subset_question(self, node, q, item, subset, page_start, guard, label_fields=None):
        by_id = dict(zip((c.id for c in q.choices), item.question_options, strict=True))
        pool = {cid: by_id[cid] for cid in subset.ids}
        if not subset.balanced:
            # Preserve source order in the native bank. Sampling determines
            # display order, and hidden IDs never enter the draw.
            options = [label for cid, label in by_id.items() if cid in pool]
            return type(item)(**{
                **item.data, "question_options": options, "option_sample_size": subset.count,
            })
        plan = self.allocate_at_entry(
            node, guard, alternatives=list(pool), position=page_start, sample_size=subset.count
        )
        plan.update(
            kind="balanced_choice_subset", source_id=q.id, target=item.question_name,
            alternatives=pool, sample_size=subset.count, count_basis="allocation_at_page_entry",
        )
        self.assignments.append(plan)
        # The saved allocator returns a source ID or a pipe-delimited sample.
        # Render one native option per selected ID, without a second draw.
        lookup = json.dumps(pool, ensure_ascii=False).replace("'", r"\u0027").replace(r'\"', r"\u0022")
        if label_fields:
            plan["label_fields"] = label_fields
            lookup = option_lookup(pool, label_fields)
        answer = plan["question"] + ".answer"
        keys = [answer] if subset.count == 1 else [
            f'{answer}.split("|")[{i + 1}]' for i in range(subset.count)
        ]
        options = ["{{ " + lookup + "[" + key + "] }}" for key in keys]
        spec = {**item.data, "question_options": options}
        if item.option_content:
            spec["option_content"] = {key: item.option_content[key] for key in pool.values()}
        return type(item)(**spec)

    def item_mapping(self, question, items, *, archived=False):
        raw = self.raw.get(question.id, {})
        mapping = {}
        if len(items) == 1 and question.id not in self.duplicate_qids and raw.get("QuestionType") == "MC":
            from .comprehension import radio_setting

            if required := radio_setting(raw, items[0]):
                mapping["required_radio"] = required
        if (items and raw.get("QuestionType") == "DB" and raw.get("Selector") == "GRB"
                and raw.get("Language") and raw.get("Graphics") and items[0].question_name in self.graphic_captions):
            variants = raw["Language"]
            if not archived or any(v != {"QuestionText": raw["QuestionText"]} for v in variants.values()):
                key = raw["Graphics"], str(raw.get("GraphicVersion", ""))
                mapping["graphic_caption_languages"] = {
                    "primary": self.source.language, "selected": self.source.language,
                    "field": self.graphic_fields[key][0],
                    "texts": {self.source.language: raw["QuestionText"],
                              **{code: v["QuestionText"] for code, v in variants.items()}},
                }
                self.report(question.id, "Language", "The graphic uses its primary caption. "
                            "Call with_graphic_caption_language to select an alternative.", category="question_content")
        if items and raw.get("QuestionType") == "Captcha" and raw.get("Selector") == "V1":
            mapping["verification_prompt"] = {
                "selector": "V1", "original": raw["QuestionText"], "replacement": items[0].question_text,
            }
        if (raw.get("QuestionType") == "TE" and raw.get("Selector") == "FORM"
                and len(items) == 1 and items[0].question_type == "survey_message"):
            return {"form_without_fields": True}
        if (items and raw.get("QuestionType") == "HeatMap"
                and str((raw.get("Configuration") or {}).get("TextPosition")).lower() == "inline"):
            return {"image_text_position": "inline"}
        if items and raw.get("QuestionType") == "HL":
            item, = items
            return {"text_highlight": {
                "words": {str(k): raw["Choices"][str(k)]["Display"] for k in raw["ChoiceOrder"]},
                "categories": {k: v["Display"] for k, v in raw["Answers"].items()},
                "unmarked": item.neutral_option,
                "minimum": item.min_non_neutral, "maximum": item.max_non_neutral,
            }}
        if len(items) == 1 and items[0].question_type == "checkbox_matrix" and items[0].exact_selections:
            message = raw["Validation"]["Settings"]["CustomValidation"].get("Message")
            if message:
                mapping["profile_message"] = message
                self.report(question.id, "ProfileMessage", "The grid uses standard validation feedback. "
                            "Review the message reference in profile_message before deployment.")
        if items and (count := exact_region_count(raw)):
            mapping["hot_spot_count"] = count
            if count["message"] and count["message"].get("messageID"):
                self.report(question.id, "HotSpotMessage", "The count rule uses standard validation feedback. "
                            "Review the library reference in hot_spot_count before deployment.")
        if items and raw.get("QuestionType") == "HotSpot" and raw.get("Selector") == "LikeDislike":
            item, = items
            return {"region_ratings": {
                "regions": {c.id: row for c, row in zip(question.choices, item.question_items, strict=True)},
                "ratings": {key: entry["Display"] for key, entry in raw["Answers"].items()},
                "min_non_neutral": item.min_non_neutral,
                "max_non_neutral": item.max_non_neutral,
            }}
        if items and question.id in self.matrix_displays:
            mapping["matrix_display"] = self.matrix_displays[question.id]
        if items and not archived and question.id in self.deleted_entry_pipes:
            mapping["deleted_entry_pipes"] = self.deleted_entry_pipes[question.id]
        if items and question.id in self.excluded_entry_pipes:
            mapping["excluded_entry_pipe"] = self.excluded_entry_pipes[question.id]
        if items and question.id in self.recovered_entry_pipes:
            mapping["recovered_entry_pipe"] = self.recovered_entry_pipes[question.id]
        if items and question.id in self.copied_banks:
            mapping["copied_choices"] = {
                "source_id": self.copied_banks[question.id],
                "choice_ids": {c.id[1:]: c.id for c in question.choices},
            }
        if (
            len(items) == 1 and items[0].question_type == "survey_message"
            and not items[0].question_text.strip()
            and (raw.get("QuestionType") == "DB" and raw.get("Selector") in ("TB", "PTB")
                 or choice_spacer(raw))
        ):
            return {"spacer": True}
        if items and question.id in self.archived_flash_objects:
            return {"archived_flash_object": self.archived_flash_objects[question.id].copy()}
        if items and items[0].question_name in self.archived_video_urls:
            return {"archived_video_url": self.archived_video_urls[items[0].question_name]}
        if items and items[0].question_name in self.budget_recaps:
            return {"budget_recap": self.budget_recaps[items[0].question_name]}
        if items and items[0].question_name in self.passage_fields:
            return {"passage_fields": self.passage_fields[items[0].question_name]}
        if items and question.id in self.carried_sliders:
            source, choices, fields = self.carried_sliders[question.id]
            question = replace(question, choices=choices)
            mapping["carried_slider_rows"] = {
                "source_id": source, "scenario_fields": fields,
                "rows": {c.id: item.question_name for c, item in zip(choices, items, strict=True)},
            }
        if (raw.get("QuestionType") == "Slider" or independent_scales(raw)) and len(question.choices) == len(items):
            if items and raw.get("QuestionType") == "CS":
                mapping["independent_scales"] = {
                    choice.id: item.question_name for choice, item in zip(question.choices, items, strict=True)
                }
            captions = [
                item.question_name for item in items if getattr(item, "scale_labels", None)
            ]
            if captions:
                mapping["scale_labels"] = captions
            starts = {
                c.id: item.question_name for c, item in zip(question.choices, items)
                if self.slider_settings.get(item.question_name, {}).get("format", {}).get("keyboard_start")
                == "midpoint"
            }
            if starts:
                mapping["midpoint_keyboard_starts"] = starts
            return mapping
        if len(items) == 1 and items[0].question_type == "budget":
            item = items[0]
            if item.min_value is not None or item.max_value is not None:
                return {"budget_limits": dict(min_value=item.min_value, max_value=item.max_value,
                                              budget_sum=item.budget_sum)}
            starts = self.matrix_settings.get(item.question_name, {}).get("budget_slider_positions")
            if starts is not None:
                return {"budget_sliders": {
                    c.id: {"option": key, "position": starts[key]}
                    for c, key in zip(question.choices, item.question_options, strict=True)
                }}
        if raw.get("Selector") == "CS" and items and items[0].question_type == "budget":
            return {"budget_cells": budget_cells(
                question, items, vertical=raw.get("SubSelector") == "WVTB"
            )}
        if (not archived and items and raw.get("QuestionType") == "DB"
                and raw.get("Selector") == "GRB" and raw.get("Files") and raw.get("Graphics")):
            key = raw["Graphics"], str(raw.get("GraphicVersion", ""))
            self.report(
                question.id, "GraphicFileReference",
                "Using the library graphic and its caption. The separate file ID is retained "
                "in graphic_file_reference. Confirm that no download is intended before launch.",
                category="question_content",
            )
            return {"graphic_file_reference": {
                "graphic_id": key[0], "version": key[1], "field": self.graphic_fields[key][0],
                "file_id": raw["Files"], "file_description": raw.get("FilesDescription"),
                "subselector": raw["SubSelector"],
                "include_description": raw["Configuration"]["IncludeDescription"],
                **({"editor_draft": raw["QuestionText_Unsafe"]}
                   if raw.get("QuestionText_Unsafe") and raw["QuestionText_Unsafe"] != raw.get("QuestionText")
                   else {}),
            }}
        if raw.get("Selector") == "GRB" and raw.get("Files") and not raw.get("Graphics") and items:
            field, file = self.graphic_fields[raw["Files"], ""]
            return {"library_document": {"id": raw["Files"], "field": field, "suffix": file.suffix}}
        if raw.get("QuestionType") == "TE" and raw.get("Selector") == "FORM" and items:
            required = self.form_requirements(question, raw)
            if required and len(items) == len(question.choices) and all(i.question_type == "free_text" for i in items):
                mapping["required_form_fields"] = {
                    c.id: i.question_name for c, i in zip(question.choices, items) if c.id in required
                }
            pictures = {
                c.id: {"name": item.question_name, "field": node["field"]}
                for c, item in zip(question.choices, items)
                for node in self.message_prompts.get(item.question_name, ())
                if isinstance(node, dict) and node.get("tag") == "img"
            }
            if pictures:
                mapping["form_images"] = pictures
            rows = {
                c.id: {"name": item.question_name, "min_value": item.min_value, "max_value": item.max_value}
                for c, item in zip(question.choices, items) if item.question_type == "numerical"
            }
            if rows:
                mapping["form_bounds"] = rows
        if not items or items[0].question_name not in self.numeric_row_settings:
            return mapping
        if raw.get("Selector") == "CS" and question.validation.type == "CustomValidation":
            cells = ((c.id, a.id) for c in question.choices for a in question.scale)
            return {"numeric_cells": {
                item.question_name: {"choice_id": cid, "answer_id": aid}
                for item, (cid, aid) in zip(items, cells, strict=True)
            }}
        if selected_rank_source(raw) or threshold_locator(raw):
            return mapping
        if open_rank_entries(raw):
            mapping["rank_text_boxes"] = raw["Selector"]
        return {**mapping, "numeric_rows": {
            c.id: item.question_name for c, item in zip(question.choices, items, strict=True)
        }}

    def question(self, q, raw, *, archived=False, drawn_prompt=None, score_inputs=None, text_answers=None, flow_id=None, pinned_choices=None, subset=None, label_fields=None, carry=None, row_conditions=None, row_sample=None, slider_sample=None, budget_inputs=False, deleted_rating=None, form_choices=None, complement=None, extreme=None, required_cells=()):
        if (not archived and q.type == "matrix_single" and raw.get("Selector") == "Likert"
                and not q.scale and not drawn_prompt and q.id not in self.loop_positions):
            messages = display_matrix(self, q, raw, flow_id)
            if messages is not None:
                return messages
        inherited = None
        if raw.get("QuestionType") == "Slider" and raw.get("DynamicChoices"):
            inherited = carried_slider_rows(
                q, raw, self.questions, self.raw, archived=archived,
                slider_group=slider_sample[1] if slider_sample else None,
            )
            if inherited:
                _, choices, fields = inherited
                q = replace(q, choices=choices)
                raw = {
                    **raw, "DynamicChoices": None,
                    "Choices": {c.id: {"Display": c.text} for c in choices},
                    "ChoiceOrder": [c.id for c in choices],
                }
                if archived and (raw.get("Randomization") or {}).get("Type") == "Advanced":
                    # carried_slider_rows proved that every position trades.
                    raw["Randomization"] = {"Type": "All"}
                self.carried_sliders[q.id] = inherited
        entry_grid = bool(row_conditions and raw.get("QuestionType") == "Matrix" and raw.get("Selector") == "TE")
        if row_conditions and q.type != "side_by_side":
            # Display conditions are now represented on question_items. Let
            # ordinary row-order handling operate on the remaining settings.
            raw = {**raw, "Choices": {
                key: {k: v for k, v in row.items() if k != "DisplayLogic"}
                for key, row in raw["Choices"].items()
            }}
        elif (
            not archived and raw.get("QuestionType") == "Matrix"
            and isinstance(raw.get("Choices"), dict)
            and any(isinstance(c, dict) and c.get("DisplayLogic") for c in raw["Choices"].values())
        ):
            # Eligibility of a row does not change the containing block draw.
            self.report(
                q.id, "DisplayLogic", "matrix row visibility requires review",
                category="question_content",
            )
        if raw.get("QuestionType") == "Captcha":
            legacy = transcription_prompt(raw) if raw.get("Selector") == "V1" else None
            supported = (
                (raw.get("Selector") in {"V2", "Captcha"} or legacy is not None)
                and not raw.get("QuestionJS")
                and raw.get("Validation") in (None, "None", {})
            )
            outcome = (
                "The humanize_schema in the report configures Turnstile on the mapped message."
                if supported
                else "This CAPTCHA variant requires manual translation."
            )
            if supported and legacy:
                q = replace(q, raw_text=legacy)
                outcome += " Review the original and replacement wording in verification_prompt."
            self.diagnostics.append(
                QSFDiagnostic(
                    q.id,
                    "Captcha",
                    f"Qualtrics CAPTCHA ({raw.get('Selector') or 'unspecified'}). {outcome}",
                    category="human_verification",
                )
            )
            if not supported:
                return []
        separate_scales = independent_scales(raw)
        if separate_scales:
            q = replace(q, type="slider")
        max_diff = raw.get("QuestionType") == "Matrix" and raw.get("Selector") == "MaxDiff"
        sum_matrix = raw.get("QuestionType") == "Matrix" and raw.get("Selector") == "CS"
        row_pool = slider_row_pool(q, raw, allow_hidden=not archived) if q.type == "slider" else None
        if row_sample and q.type == "slider":
            row_pool = row_sample.ids
        number_formats = None
        rank_pictures = None
        required_numbers = False
        required_rows, group_minimum = self.numeric_row_requirements(q, raw)
        if required_rows or group_minimum is not None:
            # The formatter handles bounds and row ordering. Keep the per-ID
            # requirements separate until the question names are finalized.
            settings = dict(raw["Validation"]["Settings"], Type="None")
            del settings["CustomValidation"]
            raw = dict(raw, Validation=dict(raw["Validation"], Settings=settings))
        if shuffle_rank_entries(q, raw):
            raw = dict(raw, Randomization={"Type": "All"})
            row_pool = [choice.id for choice in q.choices]
        elif independent_numbers(raw) and simple_order(raw.get("Randomization"), "All"):
            row_pool = [choice.id for choice in q.choices]
        shuffle, sample_size = simple_choice_draw(q, raw)
        flip_options = choice_reversal(q, raw) if not carry else None
        group_flip = checkbox_group_reversal(q, raw) if not (carry or subset or shuffle or sample_size) else None
        budget_shuffle = raw.get("QuestionType") == "CS" and shuffles_budget(raw)
        if carry or form_choices:
            shuffle = simple_order(raw.get("Randomization"), "All")
        for key in (
            "SkipLogic",
            "QuestionJS",
            "Randomization",
            "DynamicChoices",
            "DynamicChoicesData",
            "DynamicAnswers",
            "DynamicAnswersData",
            "GradingData",
            "Language",
            "ChoiceDisplayLogic",
        ):
            if (carry or form_choices or complement or extreme) and key in ("DynamicChoices", "Randomization"):
                continue
            if key == "Randomization" and (
                subset is not None
                or budget_shuffle
                or (not q.choices and not q.scale and choice_spacer(raw))
                or shuffle
                or pinned_choices is not None
                or sample_size
                or shuffles_all_choices(raw)
                or (
                    raw.get("QuestionType") == "HeatMap" and raw.get("Selector") == "Image"
                    and uniform_click_slots(raw)
                    and not any(raw.get(k) for k in (
                        "ChoiceOrder", "ChoiceRandomization", "AnswerRandomization", "DynamicChoices",
                        "ChoiceDataExportTags", "RecodeValues",
                    ))
                    and any(simple_order(raw.get(key), kind) for kind in ("All", "None"))
                )
                or ((max_diff or raw.get("QuestionType") == "PGR") and any(
                    simple_order(raw.get(key), k) for k in ("All", "None")
                ))
                or row_pool is not None
                or row_sample is not None
                or (raw.get("QuestionType") == "CS" and simple_order(raw.get(key), "None"))
                or (sum_matrix and (fixed_matrix_order(q, raw) or shuffled_matrix_budget(q, raw)))
                or flip_options or group_flip or (not row_conditions and matrix_reversal(q, raw) is not None)
                or matrix_row_layout(q, raw) is not None
                or (
                    (q.type == "side_by_side" or entry_grid)
                    and any(
                        simple_order(raw.get(key), kind) for kind in ("All", "None")
                    )
                )
            ):
                continue
            if raw.get(key):
                self.report(q.id, key, "source question setting requires review")
        bounds = self.form_bounds(q, raw)
        required = self.form_requirements(q, raw)
        if (
            q.type == "rank"
            and q.validation
            and q.validation.type == "ConsecutiveNumberRange"
        ):
            settings = q.validation.raw
            if not q.validation.force_response:
                self.report(
                    q.id,
                    "Validation",
                    "Review optional rank submission; blank export cells are preserved",
                )
            if set(settings) - {
                "ForceResponse",
                "ForceResponseType",
                "Type",
                "MinConsecutiveChoices",
                "MaxConsecutiveChoices",
            }:
                self.report(
                    q.id,
                    "Validation",
                    "Additional source rank validation settings require review",
                )
        elif q.type == "matrix_multi" and raw.get("Selector") == "Profile":
            # profile_checkboxes validates the full rule against the original axes.
            pass
        elif not (bounds or required or required_rows or group_minimum is not None or max_diff or entry_grid or checkbox_column_limits(q, raw)) and not sum_matrix and raw.get("QuestionType") not in ("PGR", "HotSpot", "HL") and q.validation and (
            q.validation.force_response
            or (
                q.validation.type not in (None, "None")
                and not (
                    has_numeric_validation(raw, q.validation.raw)
                    and not q.validation.raw.keys()
                    - {
                        "Type",
                        "ContentType",
                        "ValidNumber",
                        "ForceResponse",
                        "ForceResponseType",
                    }
                )
            )
        ):
            self.report(
                q.id, "Validation", "review input constraints and required responses"
            )
        content = " ".join([q.raw_text] + [str(c.text) for c in q.choices + q.scale])
        if any(tag in display(content) for tag in ("{{", "{%", "{#")):
            self.report(
                q.id,
                "Template",
                "source text contains EDSL template delimiters; item omitted",
            )
            return []
        if inherited and fields:
            q = replace(q, choices=[archived_slider_label(c) for c in q.choices])
            content = " ".join([q.raw_text] + [str(c.text) for c in q.choices])
        if drawn_prompt is not None:
            q = replace(q, raw_text=drawn_prompt)
            content = " ".join([drawn_prompt] + [str(c.text) for c in q.choices + q.scale])
        if (
            raw.get("QuestionType") == "DB" and raw.get("Selector") == "TB"
            and not self.scripted and not raw.get("QuestionJS") and drawn_prompt is None
            and not q.choices and not q.scale
        ):
            visible = visible_message_html(q.raw_text)
            if visible is None:
                self.report(q.id, "Visibility", "Cannot safely extract visible message text")
                return []
            if visible != q.raw_text:
                q = replace(q, raw_text=visible)
                raw = {**raw, "QuestionText": visible}
                content = visible
        has_static_prompt = False
        # Bundles can be the fixed-choice arm of an experiment whose
        # other arm asks respondents to build their own set of cards.
        # Reuse the same files in the instructions and every option.
        if (
            raw.get("QuestionType") == "MC" and q.id not in self.loop_positions
            and q.choices and self.graphics and not q.scale
            and has_graphic(self.graphics, q.raw_text)
            and all(has_graphic(self.graphics, c.text) for c in q.choices)
            and not any(mark in content for mark in ("${", "<iframe", "<script"))
        ):
            q = replace(
                q, raw_text=prompt_graphic(self, q.raw_text),
                choices=[replace(c, text=prompt_graphic(self, c.text, option=True)) for c in q.choices],
            )
            raw = {**raw, "QuestionText": q.raw_text}
            content = " ".join([q.raw_text] + [str(c.text) for c in q.choices])
            self.picture_options[q.id] = labels(q.choices)
        # Keep static slider pictures and those repeated in later summaries.
        # Bind only after checking every image and before substituting fields.
        picture_rules = []
        slider = raw.get("QuestionType") == "Slider"
        if (
            (slider or (raw.get("QuestionType") == "MC" and re.search(r"\$\{(?:q|e)://", q.raw_text)))
            and self.graphics and q.id not in self.loop_positions
            and "<img" in q.raw_text.lower()
            and not re.search(r"<[^>]*\$\{|<(?:script|iframe|audio|video|object|embed)\b", q.raw_text, re.I)
        ):
            text, styles = slider_pictures(q.raw_text) if slider else (q.raw_text, [])
            if has_graphic(self.graphics, text):
                picture_rules = styles
                q = replace(q, raw_text=prompt_graphic(self, text))
                raw = {**raw, "QuestionText": q.raw_text}
                content = " ".join([q.raw_text] + [str(c.text) for c in q.choices + q.scale])
        if self.static_prompts and q.id not in self.loop_positions:
            text = q.raw_text
            if "${q://" in text:
                text = expand_prompt(text, self.static_prompts)
            # Both the original and every copy use the same scenario file.
            has_static_prompt = q.id in self.static_prompts or text != q.raw_text
            if has_static_prompt:
                if re.search(r"<img\b", text, re.I):
                    if has_graphic(self.graphics, text):
                        text = prompt_graphic(self, text)
                    else:
                        text = q.raw_text
                q = replace(q, raw_text=text)
                raw = {**raw, "QuestionText": text}
                content = " ".join([text] + [str(c.text) for c in q.choices + q.scale])
        if q.id in self.loop_positions:
            ordinal, count = self.loop_positions[q.id]
            text = q.raw_text.replace("${lm://CurrentLoopNumber}", ordinal).replace(
                "${lm://TotalLoops}", count
            )
            text = prompt_graphic(self, text)
            if re.search(r"<img\b", str(raw.get("Choices")), re.I):
                q = replace(q, choices=[
                    replace(c, text=prompt_graphic(self, c.text, option=True)) for c in q.choices
                ])
            q = replace(q, raw_text=text)
            raw = {**raw, "QuestionText": text}
            content = " ".join([text] + [str(c.text) for c in q.choices + q.scale])
        if (self.rotation_bindings or self.retry_bindings) and not archived:
            cells = raw.get("GradingData")
            for cell in cells if isinstance(cells, list) else ():
                grades = cell.get("Grades") if isinstance(cell, dict) else None
                if isinstance(grades, dict):
                    for category in grades:
                        token = "${gr://" + category + "/Score}"
                        self.rotation_bindings.pop(token, None)
                        self.retry_bindings.pop(token, None)
            bindings = self.rotation_bindings
            if flow_id in self.retry_feedback:
                bindings = bindings | {
                    token: name for token, (write, name) in self.retry_bindings.items()
                    if write == self.retry_feedback[flow_id]
                }
            text = q.raw_text if drawn_prompt else rotation_prompt(q.raw_text, bindings)
            if text != q.raw_text:
                q = replace(q, raw_text=text)
                content = " ".join([text] + [str(c.text) for c in q.choices + q.scale])
        if self.quiz_scores and not archived and not drawn_prompt and "${gr://" in q.raw_text:
            text = q.raw_text
            if "$e{" not in text and not re.search(r"<[^>]*\$\{gr:", text):
                for token, (_, binding) in self.quiz_scores.items():
                    text = text.replace(token, "{{ " + binding + ".answer }}")
            if text != q.raw_text:
                q = replace(q, raw_text=text)
                content = " ".join([text] + [str(c.text) for c in q.choices + q.scale])
        if score_inputs and not drawn_prompt and q.id not in self.loop_positions:
            text = score_prompt(
                q.raw_text, self.raw, score_inputs, self.question_placements, self.referenced
            )
            if text != q.raw_text:
                q = replace(q, raw_text=text)
                content = " ".join([text] + [str(c.text) for c in q.choices + q.scale])
        default_column = matrix_default(q, raw) if raw.get("DefaultChoices") else None
        stable_matrix_rows = bool(row_conditions)
        choice_labels = None
        column_bank = None
        original_choices = q.choices
        if self.entry_routes and not archived and "/ChoiceTextEntryValue}" in q.raw_text:
            text_answers = {**self.routed_text_pipes(q.raw_text), **(text_answers or {})}
        if not archived and (token := self.inactive_slider_pipes.get((flow_id, q.id))):
            q = replace(q, raw_text=q.raw_text.replace(token, ""))
            content = content.replace(token, "")
        if self.slider_visits and not archived and "ChoiceNumericEntryValue/" in q.raw_text:
            text_answers = {**(text_answers or {}), **self.routed_slider_pipes(q.raw_text)}
        if (text_answers or self.choice_path) and ("${q://" in content or "$e{" in content):
            text_answers = text_answers or {}
            column_bank = self.matrix_entry_columns(q, raw, text_answers)
            if (not column_bank and q.type == "matrix_multi" and q.id not in self.choice_logic_targets
                    and not archived and not (row_conditions or row_sample)):
                from .piping import ranked_entry_matrix

                bank = ranked_entry_matrix(q, raw, text_answers)
                if bank:
                    choice_labels, column_bank = bank
                    q = replace(q, choices=[
                        replace(choice, text="row_" + choice.id) for choice in q.choices
                    ])
            if column_bank:
                q = replace(q, scale=[
                    replace(choice, text="column_" + choice.id) for choice in q.scale
                ])
            text = pipe_answer_math(q.raw_text, text_answers) if "$e{" in q.raw_text else q.raw_text
            if (not archived and q.id not in self.loop_positions and "/ChoiceTextEntryValue}" in text
                    and raw.get("QuestionType") in ("DB", "TE")):
                repair = transcript_entry_pipe(self, q.id, text, text_answers)
                if repair:
                    text, proof = repair
                    self.recovered_entry_pipes[q.id] = proof
                    self.report(
                        q.id, "EntryReference",
                        f"Inferred {proof['local_id']} in place of {proof['referenced_id']} "
                        "from matching transcript prompts. Verify before launch.",
                        category="question_content",
                    )
            if not archived and q.type == "single_choice" and q.id not in self.loop_positions:
                repair = copied_entry_pipe(self, q.id, text, text_answers)
                if repair:
                    text, proof = repair
                    self.recovered_entry_pipes[q.id] = proof
                    self.report(
                        q.id, "EntryReference",
                        f"Inferred {proof['local_id']} in place of {proof['referenced_id']} "
                        f"from matching alternative {proof['witness_id']}. Verify before launch.",
                        category="question_content",
                    )
                elif text == raw.get("QuestionText"):
                    excluded = excluded_entry_pipe(self, q.id, text, text_answers)
                    if excluded:
                        text, proof = excluded
                        self.excluded_entry_pipes[q.id] = proof
                        self.report(
                            q.id, "ExcludedEntry",
                            f"{proof['source_id']} belongs to another pick-one arm. "
                            "Its text is blank here. Check the original prompt before launch.",
                            category="question_content",
                        )
            q = replace(q, raw_text=pipe_text(text, text_answers, prompt=True))
            # Field names remain stable when a slider or form expands into
            # separate questions. MC answers and matrix rows are keyed by label.
            expanded = q.type == "slider" or raw.get("Selector") == "FORM" or (
                raw.get("QuestionType") == "Matrix" and raw.get("Selector") == "TE"
            )
            keyed = (
                q.type in ("single_choice", "multi_choice", "matrix_single")
                and (q.id not in self.choice_logic_targets or (q.type == "matrix_single" and row_conditions))
                and (not raw.get("DefaultChoices") or default_column is not None)
                and not any(raw.get(k) for k in (
                    "ChoiceDisplayLogic", "DynamicChoices",
                    "DynamicChoicesData", "ChoiceRandomization",
                ))
            )
            columns = raw.get("AdditionalQuestions")
            if (q.type == "side_by_side" and not archived and not row_conditions
                    and isinstance(columns, dict) and len(columns) == 1
                    and all(isinstance(c, dict) and c.get("Selector") == "Likert"
                            and c.get("SubSelector") in ("SingleAnswer", "DL") for c in columns.values())
                    and not any("{{" in str(c.text) for c in q.choices)):
                # Only bind plain text answers. The table renderer keeps the
                # original row ID even if two displayed statements coincide.
                entries = {key: value for key, value in text_answers.items()
                           if key[1:] == ("ChoiceTextEntryValue", None) and isinstance(value, str)}
                q = replace(q, choices=pipe_choices(q.choices, entries, used_as_keys=False))
            if expanded or keyed:
                choices = pipe_choices(
                    q.choices, text_answers, used_as_keys=keyed and not row_conditions, expanded=expanded
                )
                # Recalled ratings may change on a backtrack. A row key must
                # remain stable when its displayed score changes.
                if keyed and q.type == "matrix_single" and any(
                    " | matrix_answer(" in str(c.text) for c in choices
                ):
                    stable_matrix_rows = True
                # Rows with the same displayed text must remain separate answers.
                # Preserve existing label keys when distinctness is guaranteed.
                if (
                    keyed and q.type == "matrix_single" and len(q.choices) > 1
                    and raw.get("Selector") == "Likert"
                    and raw.get("SubSelector") == "SingleAnswer"
                    and not any(raw.get(k) for k in ("GradingData", "DynamicAnswers", "SkipLogic"))
                    and isinstance(raw.get("Choices"), dict)
                    and all(isinstance(c, dict) and not c.get("DisplayLogic")
                            and not c.get("TextEntry") for c in raw["Choices"].values())
                    and any("${q://" in str(c.text) or "$e{" in str(c.text) for c in choices)
                ):
                    bound = pipe_choices(q.choices, text_answers, used_as_keys=False)
                    bound = [
                        replace(c, text=pipe_answer_math(c.text, text_answers))
                        if isinstance(c.text, str) and "$e{" in c.text else c for c in bound
                    ]
                    if all(not re.search(r"\$\{(?!\{)|\$e\{", str(c.text)) for c in bound):
                        choices = bound
                        stable_matrix_rows = True
                q = replace(q, choices=choices)
            content = " ".join([q.raw_text] + [str(c.text) for c in q.choices + q.scale])
        if (
            self.fields and "${e://Field/" in content
            and (
                (
                    raw.get("QuestionType") in ("MC", "Matrix", "SBS")
                    and q.type in ("single_choice", "multi_choice", "matrix_single", "side_by_side")
                )
                or (raw.get("QuestionType") == "Slider" and q.type == "slider" and not archived)
            )
            and q.id not in self.choice_logic_targets
            and not any(raw.get(k) for k in (
                "DefaultChoices", "ChoiceDisplayLogic", "DynamicChoices",
                "DynamicChoicesData", "ChoiceRandomization", "GradingData",
                "DynamicAnswers", "DynamicAnswersData", "SkipLogic",
            ))
        ):
            q = replace(q, choices=pipe_field_labels(
                q.choices, self.fields, self.guaranteed_field_domains, self.assigned_rows
            ))
            if (
                q.type == "matrix_single" and not (archived or row_conditions or row_sample or stable_matrix_rows)
                and self.recipient_fields and any("${e://Field/" in str(c.text) for c in q.choices)
            ):
                # Contact values can collide or be replaced on a later path.
                # Each rating belongs to the source row ID even after a shuffle.
                keyed_rows = stable_choice_labels(q, raw, {}, self.fields, self.recipient_fields)
                if keyed_rows:
                    q = replace(q, choices=[
                        replace(c, text=keyed_rows["choice_" + c.id]) for c in q.choices
                    ])
                    stable_matrix_rows = True
            if (
                q.type == "matrix_single" and raw.get("Selector") == "Likert"
                and raw.get("SubSelector") == "SingleAnswer"
                and not raw.get("AnswerDisplayLogic")
                and isinstance(raw.get("Answers"), dict)
                and all(isinstance(v, dict) and not v.get("DisplayLogic")
                        and not v.get("TextEntry") for v in raw["Answers"].values())
                and any("${e://Field/" in str(c.text) for c in q.scale)
            ):
                # Blank Likert anchors use their existing [ID] keys. Include
                # them in the uniqueness proof for every treatment row.
                scale = [
                    c if display(c.text) else replace(c, text=f"[{c.id}]")
                    for c in q.scale
                ]
                bound = pipe_field_labels(
                    scale, self.fields, self.guaranteed_field_domains, self.assigned_rows
                )
                if bound is not scale:
                    q = replace(q, scale=bound)
            content = " ".join([q.raw_text] + [str(c.text) for c in q.choices + q.scale])
        calculated = None if archived else calculated_content(self.budget_math, q, raw)
        if calculated:
            q, raw, choice_labels = calculated
            content = " ".join([q.raw_text, *(choice_labels or {}).values()])
        if (
            not (calculated or carry or subset or sample_size)
            and (q.type == "single_choice" or raw.get("QuestionType") == "CS")
            and (budget_shuffle or (
                not archived and any("${" in str(c.text) for c in q.choices)
            ))
        ):
            eligible = self.recipient_fields | {
                k for k, (name, domain) in self.fields.items()
                if domain and (
                    self.guaranteed_field_domains.get(k) == domain
                    or name in self.guarded_draw_answers
                )
                and k not in self.stimulus_fields
                and all(isinstance(v, str) and not re.search(r"[{}<>]", v) for v in domain)
            }
            choice_labels = stable_choice_labels(
                replace(q, choices=original_choices), raw, text_answers, self.fields, eligible,
                budget_inputs=budget_inputs,
            )
            if not choice_labels and not archived and "/ChoiceTextEntryValue}" in content:
                absent = deleted_entry_labels(self, replace(q, choices=original_choices), raw)
                if absent:
                    choice_labels, missing = absent
                    self.deleted_entry_pipes[q.id] = missing
                    self.report(
                        q.id, "DeletedEntry",
                        f"Options {sorted(missing)} read deleted text entries {sorted(set(missing.values()))}. "
                        "Those values are blank. Confirm the wording before fielding.",
                    )
            if choice_labels:
                content = " ".join([q.raw_text, *choice_labels.values(), *(str(c.text) for c in q.scale)])
            if budget_shuffle:
                if choice_labels:
                    shuffle = len(choice_labels) > 1
                else:
                    self.report(q.id, "Randomization", "Budget shuffle requires stable option keys")
        treatment_css = []
        slider_prompt_css = []
        if (
            raw.get("QuestionType") == "DB" and raw.get("Selector") == "TB"
            and q.id not in self.loop_positions and not has_static_prompt
            and "/ChoiceGroup/SelectedChoicesForAnswer/" not in str(raw.get("QuestionText"))
            and "<img" in q.raw_text.lower() and not re.search(r"<(?:video|audio|iframe|embed|object)\b", q.raw_text, re.I)
        ):
            sheet = fixed_sheet(self, q.raw_text)
            if sheet:
                q = replace(q, raw_text=sheet.text)
                treatment_css.extend(sheet.css)
                content = " ".join([sheet.text] + [str(c.text) for c in q.choices + q.scale])
        caption_numbers = {}
        response_id = self.response_id_name if (
            not archived and q.id not in self.duplicate_qids
            and "${e://Field/ResponseID}" in q.raw_text
        ) else None
        if (self.fields or response_id) and "${e://Field/" in q.raw_text and not (
            self.budget_math and self.budget_math.enabled and "$e{" in q.raw_text
        ):

            def render_field(match):
                key = match[1] and prompt_field_key(match[1])
                if not key:
                    return match[0]
                if response_id and key == "ResponseID":
                    return "{{ " + response_id + ".answer }}"
                field = self.field_key(key)
                if field in self.stimulus_fields:
                    prompt = self.stimulus_fields[field]
                    treatment_css.extend(prompt.css)
                    return prompt.text
                if field in self.positioned_fields:
                    if field in self.panel_prompts:
                        styles = self.panel_prompts[field][1].css
                        if raw.get("QuestionType") == "Slider":
                            slider_prompt_css.extend(styles)
                        else:
                            treatment_css.extend(styles)
                    if self.numeric_fields.get(field) == self.positioned_fields[field]:
                        caption_numbers[match[0]] = self.positioned_fields[field]
                    suffix = " | verbatim" if (
                        field in self.piped_text_fields or field in self.recipient_fields
                    ) else ""
                    name = self.positioned_fields[field]
                    if q.raw_text.strip() == match[0] and any(
                        a.get("kind") == "moderated_text" and a["question"] == name
                        and a["empty_field"] != field for a in self.assignments
                    ):
                        # This branch tests a different answer. A blank generation
                        # is valid, but EDSL requires a nonempty prompt string.
                        return "{{ (" + name + ".answer or ' ') | verbatim }}"
                    return "{{ " + name + ".answer" + suffix + " }}"
                if (
                    self.scenario_list is not None
                    and field in self.fields
                    and field in self.scenario_list[0]
                ):
                    return "{{ scenario[" + repr(field) + "] }}"
                return match[0]

            template = q.raw_text
            if raw.get("QuestionType") == "DB" and raw.get("Selector") == "TB":
                for key, prompt in self.stimulus_fields.items():
                    if prompt.foreground:
                        template = formatted_message(template, "${e://Field/" + key + "}")
            text = PROMPT_FIELD.sub(render_field, template)
            q = replace(q, raw_text=text)
            rendered = choice_labels.values() if choice_labels else (str(c.text) for c in q.choices + q.scale)
            content = " ".join([text, *rendered])
        if not archived and "${loc://" in q.raw_text:
            def render_location(match):
                if not match[1]:
                    return match[0]
                key = self.location_column(match[1], flow_id or q.id)
                return (
                    "{{ (scenario | default({}))[" + repr(key)
                    + "] | default('', true) | verbatim }}"
                )

            text = LOCATION_TEXT.sub(render_location, q.raw_text)
            q = replace(q, raw_text=text)
            content = " ".join([text] + [str(c.text) for c in q.choices + q.scale])
        if drawn_prompt is not None:
            raw = {**raw, "QuestionText": q.raw_text}
        name = make_name(q.export_tag, q.id, self.names)
        flash = self.archived_flash_objects.get(q.id)
        passage = player = code_message = None
        video = None
        missing_player = False
        direct_video = None
        descriptive = (
            q.type == "descriptive" and raw.get("QuestionType") == "DB"
            and raw.get("Selector") == "TB" and not q.choices and not q.scale
        )
        if (
            not self.scripted and not raw.get("QuestionJS") and drawn_prompt is None
            and q.id not in self.loop_positions and q.raw_text == raw.get("QuestionText")
            and raw.get("QuestionText_Safe", q.raw_text) == q.raw_text
        ):
            if not archived and not carry and not q.choices and not q.scale:
                code_message = completion_code(raw, name)
            frame = None if archived else responsive_frame(q.raw_text)
            if frame and (descriptive or video_matrix(self, q, raw)):
                video = youtube_message(frame, {}, responsive=True)
                if video and not descriptive:
                    self.matrix_displays[q.id] = dict(kind="video", rows={})
                if not video and descriptive and q.id not in self.duplicate_qids:
                    binding = replacement_video(frame, q.id)
                    if binding:
                        direct_video = self.media_urls.get(binding["key"])
                        self.video_bindings[q.id] = dict(binding, applied=bool(direct_video))
                if (video or direct_video) and raw.get("QuestionText_Unsafe", q.raw_text) != q.raw_text:
                    self.report(
                        q.id, "VideoEditorDraft",
                        "The saved editor draft differs from QuestionText. Verify the active clip and playback settings.",
                        category="question_content",
                    )
                if not video and not direct_video and descriptive:
                    missing_player = True
                    self.report(
                        q.id, "UnresolvedVideoPlayer",
                        "The responsive player requires review. Supply a supported video before deployment.",
                        category="question_content",
                    )
            elif descriptive and raw.get("QuestionText_Unsafe", q.raw_text) == q.raw_text:
                video = youtube_message(q.raw_text, {} if archived else text_answers or {})
                if archived and not video:
                    player = archived_embed(q.raw_text, self.media_urls)
                elif not video and (legacy := legacy_youtube(q.raw_text)):
                    video = legacy, dict(allow_fullscreen=False)
            elif not archived and not carry and not q.choices and not q.scale:
                video = choice_video(raw)
            if flash or video or direct_video or player or missing_player or code_message:
                content = ""
        recap = None
        if raw.get("QuestionType") == "MC" and not q.choices and not q.scale and not carry:
            if archived:
                player = archived_player(raw)
            if not drawn_prompt and q.id not in self.loop_positions and "<table" in q.raw_text:
                from .budget_recaps import budget_recap

                recap = budget_recap(raw, q.raw_text, name, self.recap_sources if archived else text_answers or {},
                                     archived=archived)
                if recap:
                    content = recap[0]
            passage = bound_choice_passage(raw, q.raw_text, name, archived=archived)
            if passage:
                content = passage[0]
        if subset and label_fields:
            # Only the checked labels are rendered later by subset_question.
            # Leave any unresolved references in the prompt visible to the audit.
            content = content.removesuffix(" " + " ".join(str(c.text) for c in q.choices))
        option_content = None
        option_css = []
        if (q.type in ("single_choice", "multi_choice") and raw.get("QuestionType") == "MC"
                and raw.get("Selector") in ("SAVR", "SAHR", "SACOL", "MAVR", "MAHR", "MACOL")
                and not carry and not choice_labels
                and q.id not in self.loop_positions
                and q.id not in self.choice_logic_targets and q.choices and not q.scale
                and not any(raw.get(k) for k in (
                    "DefaultChoices", "ChoiceDisplayLogic", "DynamicChoices", "DynamicChoicesData"
                ))):
            definitions = choice_definitions(raw)
            if any(isinstance(item, dict) and (
                item.get("Image") or re.search(r"<img\b", str(item.get("Display")), re.I)
            ) for item in definitions.values()):
                try:
                    option_content, option_css = picture_options(self, raw, q.choices, text_answers)
                except ValueError as exc:
                    self.report(q.id, "Media", str(exc))
                else:
                    self.picture_options[q.id] = list(option_content)
                    content = q.raw_text
        picture_message = None
        if (
            not archived and not drawn_prompt and q.id not in self.loop_positions
            and q.type == "descriptive" and raw.get("QuestionType") == "DB"
            and raw.get("Selector") in ("TB", "PTB") and not q.choices and not q.scale
            and text_answers and q.raw_text == raw.get("QuestionText")
            and "ChoiceNumericEntryValue/" in q.raw_text and "<img" in q.raw_text.lower()
        ):
            try:
                picture_message = slider_feedback(self, q.raw_text, name, text_answers)
            except ValueError as exc:
                self.report(q.id, "Media", str(exc))
            if picture_message is not None:
                content = ""
        if (
            not archived and not drawn_prompt and q.id not in self.loop_positions
            and q.type == "descriptive" and raw.get("QuestionType") == "DB"
            and raw.get("Selector") == "TB" and not q.choices and not q.scale
            and text_answers and isinstance(raw.get("QuestionText"), str)
            and "/ChoiceGroup/SelectedChoicesForAnswer/" in raw["QuestionText"]
            and "<img" in q.raw_text.lower()
            and q.raw_text == pipe_text(raw["QuestionText"], text_answers, prompt=True)
        ):
            from .display_graphics import matrix_summary

            try:
                picture_message = matrix_summary(self, raw["QuestionText"], name, text_answers)
            except ValueError as exc:
                self.report(q.id, "Media", str(exc))
            else:
                content = ""
        bipolar_labels = None
        if (raw.get("Selector") == "Bipolar" and not archived and text_answers
                and not (stable_matrix_rows or row_conditions or row_sample or drawn_prompt)
                and q.id not in self.choice_logic_targets and q.id not in self.loop_positions
                and r"q\://" in content):
            from .questions import piped_bipolar_cells

            bipolar_labels = piped_bipolar_cells(q, raw, text_answers)
            if bipolar_labels:
                content = " ".join([q.raw_text, *(str(c.text) for c in q.scale)])
        # A currency sign can precede an EDSL expression inserted above.
        # Authored template delimiters were already rejected before piping.
        # A Qualtrics arithmetic expression can contain bare answer locators.
        if re.search(r"\$\{(?!\{)|\$e\{[^{}]*q://", content):
            self.report(q.id, "PipedText", "Qualtrics piped text retained literally")
        reading = (
            raw.get("QuestionType") == "MC" and not q.choices and not q.scale
            and not carry and not passage and not drawn_prompt
            and isinstance(q.raw_text, str) and raw.get("QuestionText") == q.raw_text
            and re.search(r"""<(?:img|a)\b|class=["'](?:cursor-hover|il)["']""", q.raw_text, re.I)
        )
        if (
            q.type == "single_choice" and raw.get("QuestionType") == "MC"
            and raw.get("Selector") in ("SAVR", "SAHR", "SACOL") and q.choices and not q.scale
            and not carry and not choice_labels and not drawn_prompt
            and q.id not in self.loop_positions and q.raw_text == raw.get("QuestionText")
            and self.graphics and has_graphic(self.graphics, q.raw_text)
            and not any(c.get("TextEntry") for c in choice_definitions(raw).values() if isinstance(c, dict))
        ):
            try:
                caption = bound_passage(self, q.raw_text, name)
            except ValueError as exc:
                self.report(q.id, "Media", str(exc))
            else:
                q = replace(q, raw_text=caption.question_text)
                raw = {**raw, "QuestionText": q.raw_text}
                content = q.raw_text if option_content else " ".join([q.raw_text] + [str(c.text) for c in q.choices])
        # A single numeric row can carry the full prompt above its control.
        # Preserve the source row label and units separately from the stimulus.
        numeric_prompt = (
            independent_numbers(raw) and len(q.choices) == 1 and display(q.choices[0].text)
            and "<img" in q.raw_text.lower() and q.raw_text == raw.get("QuestionText")
        )
        # A display-only item can contain several inline library pictures,
        # including a stimulus or feedback following a submitted answer.
        # Bind the complete fragment or keep the original media diagnostic.
        # Humanize prompt nodes are static. Only inline a field whose
        # unique, earlier assignment proves the same literal for every visit.
        if (
            not archived and not drawn_prompt and q.id not in self.loop_positions
            and self.graphics and not q.choices and not q.scale
            and (q.type, raw.get("QuestionType"), raw.get("Selector")) in (
                ("text", "TE", "SL"), ("text", "TE", "ML"), ("text", "TE", "ESTB"),
                ("descriptive", "DB", "TB"), ("descriptive", "DB", "PTB"),
            )
            and "<img" in q.raw_text.lower()
            and (fragment := fixed_graphic_text(self, raw.get("QuestionText"), q.raw_text))
        ):
            if q.type == "descriptive":
                raw = {**raw, "QuestionText": fragment}
                q = replace(q, raw_text=fragment)
            else:
                try:
                    caption = bound_passage(self, fragment, name)
                except ValueError as exc:
                    self.report(q.id, "Media", str(exc))
                else:
                    q = replace(q, raw_text=caption.question_text)
                content = ""
        if (
            picture_message is None and q.type == "descriptive" and raw.get("QuestionType") == "DB"
            and raw.get("Selector") in ("TB", "PTB")
            and not q.choices and not q.scale and not drawn_prompt
            and q.id not in self.loop_positions and q.raw_text == raw.get("QuestionText")
            and self.graphics and re.search(r"<img\b", q.raw_text, re.I)
        ):
            try:
                picture_message = bound_passage(self, q.raw_text, name)
            except ValueError as exc:
                self.report(q.id, "Media", str(exc))
            # Either the whole fragment is bound or its specific failure
            # has already been recorded. Avoid a second generic warning.
            content = ""
        # Group/rank and side-by-side handle pictures in their typed parsers.
        # Missing or unsupported references reject the question there.
        if not reading and not numeric_prompt and raw.get("QuestionType") not in ("PGR", "SBS") and re.search(
            r"<(?:img|iframe|video|audio|object|embed)\b", content, re.I
        ):
            self.report(
                q.id,
                "Media",
                "source media requires a runner-specific attachment or rendering",
            )
        if q.type == "descriptive":
            self.report(
                q.id,
                "StimulusContext",
                "a display step is retained; configure carry-forward for model prompts",
            )
        notes = []
        pictures = None
        try:
            if (
                q.id in self.navigation_messages and not archived and not carry and not q.choices and not q.scale
                and drawn_prompt is None and q.id not in self.loop_positions and q.raw_text == raw.get("QuestionText")
            ):
                nodes, css = styled_prompt(q.raw_text, name, passage=True)
                items = [SurveyMessage(question_name=name, question_text=display(q.raw_text))]
                self.message_prompts[name] = nodes
                self.message_css[name] = css
                self.assignments.append(dict(
                    kind="navigation_message", source_id=q.id, target=name, **self.navigation_messages[q.id]
                ))
                self.report(
                    q.id, "NavigationMessage",
                    "No choices remain. Check the navigation instruction, unused recodes and force-response flag.",
                    category="question_content",
                )
            elif code_message:
                instructions, nodes, css = code_message
                items = [SurveyMessage(question_name=name, question_text=instructions)]
                self.message_prompts[name] = nodes
                self.message_css[name] = css
                self.completion_code_providers[name] = "turkprime"
                notes.append("Humanize displays a TurkPrime completion code. Verify it in a provider session.")
                if raw.get("QuestionText_Unsafe", q.raw_text) != q.raw_text:
                    self.report(q.id, "CompletionCodeEditorDraft",
                                "The editor draft differs from the active code instructions. Check the provider.",
                                category="question_content")
            elif video:
                url, settings = video
                items = [SurveyMessage(question_name=name, question_text=url)]
                if archived:
                    self.report(q.id, "Media", "Archived video link requires review before reuse")
                    self.archived_video_urls[name] = url
                    self.message_prompts[name] = [dict(tag="a", href=url, children=[url])]
                    notes.append("Archived video URL retained. Review playback before reuse.")
                else:
                    self.video_settings[name] = {"youtube_video": settings}
                    notes.append("Humanize embeds YouTube. Verify external playback and browser autoplay rules.")
            elif flash:
                identifier = flash["url"].rsplit("=", 1)[1]
                items = [SurveyMessage(question_name=name, question_text=(
                    f"Archived Flash object {identifier} ({flash['width']} × {flash['height']}). "
                    "Replace this object before using the block."
                ))]
                self.report(q.id, "ArchivedFlashObject", "Library reference only. Playback requires replacement.")
            elif direct_video:
                items = [SurveyMessage(question_name=name, question_text=f"[video] [{direct_video}]")]
                self.video_settings[name] = {"media_player": dict(
                    kind="video", src=direct_video, responsive=True, preload="none", **binding["settings"]
                )}
                notes.append("Author-supplied video. Check the clip, player controls and timing before deployment.")
            elif missing_player:
                items = [SurveyMessage(question_name=name, question_text="[Video unavailable]")]
                notes.append("Unresolved video player. Replace this message before deployment.")
            elif player:
                items = [SurveyMessage(question_name=name, question_text=player)]
                self.message_prompts[name] = [dict(tag="a", href=player, children=[player])]
                self.archived_video_urls[name] = player
                notes.append("Archived video URL retained. Review playback before reuse.")
            elif recap:
                body, css, cells = recap
                items = [SurveyMessage(question_name=name, question_text=body)]
                self.budget_recaps[name] = cells
                if css:
                    self.message_css[name] = css
                notes.append("Optional choice-free table displays prior budget amounts")
                if raw.get("QuestionText_Unsafe", raw["QuestionText"]) != raw["QuestionText"]:
                    notes.append("The editor draft differs. Check the active table and source budget IDs.")
            elif passage:
                body, underline, columns, css = passage
                if css:
                    self.message_css[name] = css
                items = [SurveyMessage(question_name=name, question_text=body)]
                if columns:
                    self.passage_fields[name] = columns
                if underline:
                    self.message_css[name] = (
                        f'.edsl-survey-item[data-question-name="{name}"] .edsl-question-text strong '
                        '{ text-decoration: underline; }'
                    )
                notes.append("Optional choice-free passage uses piped text")
            elif reading:
                items = [reading_passage(self, raw, name)]
                notes.append("Optional choice-free passage preserves its pictures and links")
            elif extreme:
                items = [QuestionMultipleChoice(
                    question_name=name, question_text=display(q.raw_text) or "Ranked choice",
                    use_code=False, **extreme[1],
                )]
                if not display(q.raw_text):
                    self.message_css[name] = hidden_prompt_css(name)
                notes.append("All checked items tied at the requested numeric value are offered. Review ties before reuse.")
            elif complement:
                items = [QuestionCheckBox(
                    question_name=name, question_text=display(q.raw_text), use_code=False, **complement[1]
                )]
            elif form_choices:
                cls = {
                    "single_choice": QuestionMultipleChoice,
                    "multi_choice": QuestionCheckBox,
                    "rank": QuestionRank,
                }[q.type]
                items = [cls(
                    question_name=name, question_text=display(q.raw_text), use_code=False,
                    **form_option_params(form_choices),
                )]
            elif carry and (selected_rank_source(raw) or threshold_locator(raw)):
                from .numeric_rows import selected_rank_entries

                parent = next(item for item in self.items if item.question_name == carry)
                items, number_formats, rank_pictures = selected_rank_entries(
                    q, raw, name, parent, (self.rankings if threshold_locator(raw) else self.checkboxes)[carry].choices
                )
                notes.append("Each selected option takes a required number. No consecutive-rank rule was specified.")
            elif carry:
                parent = next(item for item in self.items if item.question_name == carry)
                scalar = parent.question_type in ("multiple_choice", "multiple_choice_with_other")
                text = display(q.raw_text)
                blank = scalar and not text and re.fullmatch(r"(?:\s|&nbsp;)*", q.raw_text or "", re.I)
                params = dict(
                    question_name=name, question_text="Previous selection" if blank else text,
                    question_options=selected_options(parent),
                )
                if q.type == "rank":
                    # Recode tables may include obsolete IDs or omit new ones.
                    # Rank columns follow the source labels that can be selected.
                    codes = raw.get("RecodeValues")
                    if codes and set(codes) != {"x" + cid for cid in self.checkboxes[carry].choices}:
                        self.report(q.id, "RecodeValues", "Stale rank recodes retained in source metadata")
                    items = [QuestionRank(**params, num_selections=parent.min_selections)]
                elif q.type == "single_choice":
                    items = [QuestionMultipleChoice(**params)]
                    if blank:
                        self.message_css[name] = hidden_prompt_css(name)
                elif q.type == "multi_choice":
                    items = [QuestionCheckBox(**params)]
                else:
                    raise ValueError("Unsupported carry-forward target")
            elif picture_message is not None:
                items = [picture_message]
            elif raw.get("QuestionType") == "DB" and raw.get("Selector") == "GRB":
                self.scenario_field_names.update(self.names)
                items = [graphic_message(
                    raw, name, self.graphics, self.graphic_fields, self.scenario_field_names,
                    self.message_css, archived=archived, prompts=self.message_prompts,
                    graphic_captions=self.graphic_captions,
                    numbers=caption_numbers if not archived else None, primary_language=self.source.language,
                )]
                self.names.update(field for field, _ in self.graphic_fields.values())
            elif raw.get("QuestionType") == "HL":
                item, settings = highlight(raw, name, self.message_css)
                self.matrix_settings[name] = settings
                items = [item]
            elif raw.get("QuestionType") == "HotSpot":
                unused = {} if archived or self.scripted or q.id in self.duplicate_qids else trailing_region_labels(
                    q, raw, self.source_data
                )
                if unused:
                    q = replace(q, choices=q.choices[:-len(unused)])
                    raw = dict(raw, Choices={c.id: raw["Choices"][c.id] for c in q.choices},
                               ChoiceOrder=[c.id for c in q.choices])
                self.scenario_field_names.update(self.names)
                exact = exact_region_count(raw)
                if exact and exact["source_id"] != q.id and (
                    archived or not prior_region_count(self, exact["source_id"], q.id, exact["count"])
                ):
                    raise ValueError("Hot Spot count depends on an unverified earlier answer")
                item, settings = hot_spot(
                    q, raw, name, self.graphics, self.graphic_fields, self.scenario_field_names, self.message_css,
                    exact=exact,
                )
                self.names.update(field for field, _ in self.graphic_fields.values())
                self.hot_spot_settings[name] = settings
                if unused:
                    self.assignments.append(dict(
                        kind="hot_spot_labels", source_id=q.id, target=name,
                        region_ids=[c.id for c in q.choices], labels_without_regions=unused,
                    ))
                    self.report(
                        q.id, "HotSpotLabels", "Trailing labels have no clickable regions. "
                        "Check the original image and source IDs before launch.", category="question_content",
                    )
                items = [item]
            elif q.type == "matrix_multi" and raw.get("Selector") == "Profile":
                items = [profile_checkboxes(self, q, raw, name)]
            elif sum_matrix:
                items, number_formats, required_numbers = constant_sum_matrix(q, raw, name, required_cells)
                shuffle = bool(items and items[0].question_type == "budget" and items[0].option_labels)
                if shuffle:
                    choice_labels = items[0].option_labels
            elif numeric_prompt:
                fields = dict(self.graphic_fields)
                used = self.scenario_field_names | self.names
                text, nodes, css, pictured = graphic_prompt(q.raw_text, name, self.graphics, fields, used)
                if not pictured:
                    raise ValueError("Numerical prompt requires a bound image")
                items, number_formats = numeric_rows(q, raw, name, prompt=text)
                number_formats[0]["heading"] = ""
                self.message_prompts[name] = nodes
                if css:
                    self.message_css[name] = css
                self.graphic_fields.update(fields)
                self.scenario_field_names.update(used)
                self.names.update(field for field, _ in fields.values())
            elif q.id in self.loop_text_ranges:
                from ...questions import QuestionFreeText

                items = [QuestionFreeText(
                    question_name=name, question_text=display(q.raw_text) or "Enter your response.",
                    numeric_range=self.loop_text_ranges[q.id],
                )]
            elif open_rank_entries(raw):
                if (
                    len(q.choices) < 2 or not isinstance(raw.get("Choices"), dict)
                    or any(raw.get(key) for key in (
                        "ChoiceRandomization", "AnswerRandomization", "Answers", "AnswerOrder",
                        "ChoiceGroups", "ChoiceDataExportTags", "RecodeValues", "CarryForwardChoices",
                    ))
                    or any(
                        not isinstance(choice, dict) or set(choice) != {"Display"}
                        for choice in raw["Choices"].values()
                    )
                ):
                    raise ValueError("Customized rank text boxes need review")
                items, number_formats = numeric_rows(q, raw, name)
                notes.append("Rank text boxes have no consecutive-rank validation. "
                             "Review duplicate values, gaps and numeric bounds before fielding.")
            elif independent_numbers(raw):
                items, number_formats = numeric_rows(q, raw, name)
                if group_minimum is not None:
                    if all(i.max_value is not None and i.max_value < group_minimum for i in items):
                        raise ValueError("No numeric row can reach the group minimum")
                    for fmt in number_formats:
                        fmt["at_least_one_min"] = group_minimum
            elif raw.get("QuestionType") == "HeatMap":
                items = [heat_map(q, raw, name, self.graphics, self.message_css, self.map_prompts)]
            elif raw.get("QuestionType") == "SS":
                self.scenario_field_names.update(self.names)
                item, settings = graphic_rating(
                    raw, q, name, self.graphic_fields, self.scenario_field_names, self.message_css,
                    answers=text_answers, deleted_source=deleted_rating,
                )
                self.names.update(field for field, _ in self.graphic_fields.values())
                self.slider_settings[name] = settings
                items = [item]
            elif raw.get("QuestionType") == "DD":
                item, settings = drill_down_question(raw, name, self.message_css, notes)
                self.drill_down_settings[name] = settings
                items = [item]
            elif raw.get("QuestionType") == "PGR":
                item, mapping, presentation = group_rank_question(raw, name, self.message_css, compiler=self)
                self.group_ranks[name] = mapping
                self.group_rank_settings[name] = presentation
                if simple_order(raw.get("Randomization"), "All"):
                    self.shuffled_questions.append(name)
                items = [item]
            elif max_diff:
                item, binding, content, css = best_worst(raw, name)
                self.message_prompts[name] = content
                self.message_css[name] = css
                self.assignments.append(binding)
                items = [item]
            elif q.type == "matrix_single" and raw.get("SubSelector") == "SACV":
                settings = carousel_matrix_settings(raw)
                items = convert_item(q, raw, name, notes, archived=archived)
                self.matrix_settings[name] = settings
                if (raw.get("Configuration") or {}).get("ShowProgress") is False:
                    self.message_css[name] = (
                        f'.edsl-survey-item[data-question-name="{name}"] '
                        '.edsl-matrix-carousel-status { display: none; }'
                    )
            elif q.type == "matrix_single" and raw.get("SubSelector") == "DND":
                settings = drag_drop_matrix_settings(raw)
                items = convert_item(q, raw, name, notes)
                self.matrix_settings[name] = settings
            elif entry_grid:
                items = [entry_table(q, raw, name, row_conditions)]
            elif q.type == "side_by_side":
                item, mapping = side_by_side_question(q, raw, name, notes, compiler=self, row_conditions=row_conditions)
                self.side_by_side[name] = mapping
                items = [item]
            else:
                if raw.get("QuestionType") == "Slider" and raw.get("Selector") == "STAR":
                    raw = star_slider(raw)
                pictures = picture_form(self, q, raw)
                if pictures:
                    q = pictures[0]
                option_groups = None
                if group_flip:
                    choice_labels = {"choice_" + c.id: display(c.text) for c in q.choices}
                    option_groups = {
                        "choice_" + cid: group["label"] for group in group_flip for cid in group["choices"]
                    }
                item_content = None
                if (
                    raw.get("QuestionType") == "Matrix" and raw.get("Selector") == "Likert"
                    and raw.get("SubSelector") == "SingleAnswer"
                    and any(isinstance(c, dict) and c.get("Image") for c in choice_definitions(raw).values())
                ):
                    if (
                        stable_matrix_rows or row_sample or row_conditions or default_column
                        or any(raw.get(k) for k in ("DefaultChoices", "ChoiceDisplayLogic", "DynamicChoices"))
                        or any(c.get("TextEntry") for c in choice_definitions(raw).values())
                    ):
                        raise ValueError("Picture rows need a static matrix without defaults or write-ins")
                    row_pictures, option_css = picture_options(self, raw, q.choices)
                    item_content = {"row_" + c.id: row_pictures["choice_" + c.id] for c in q.choices}
                items = convert_item(
                    q,
                    raw,
                    name,
                    notes,
                    message_css=self.message_css,
                    message_prompts=self.message_prompts,
                    column_bank=column_bank, bipolar_labels=bipolar_labels,
                    stable_matrix_rows=stable_matrix_rows, row_conditions=row_conditions,
                    choice_labels=choice_labels, budget_inputs=budget_inputs, form_bounds=bounds,
                    option_groups=option_groups,
                    option_content=option_content, item_content=item_content,
                    option_sample_size=sample_size,
                    archived=archived,
                )
        except (ValueError, TypeError, KeyError, QuestionErrors) as exc:
            self.report(
                q.id, raw.get("QuestionType") or "Question", f"item omitted: {exc}"
            )
            return []
        if (raw.get("Selector") == "Bipolar" and len(items) == 1
                and items[0].question_type == "matrix" and items[0].cell_labels):
            self.matrix_settings[name] = {"format": {"type": "bipolar"}}
        if treatment_css and items:
            self.message_css[name] = "\n".join(
                f'.edsl-survey-item[data-question-name="{name}"] {rule}'
                for rule in dict.fromkeys(treatment_css)
            )
        if option_css and items:
            self.message_css[name] = "\n".join(filter(None, [
                self.message_css.get(name),
                *(f'.edsl-survey-item[data-question-name="{name}"] {rule}' for rule in option_css),
            ]))
        if (
            not treatment_css and has_static_prompt and raw.get("Selector") == "TB" and len(items) == 1
            and items[0].question_type == "survey_message"
            and "<" in q.raw_text
        ):
            try:
                nodes, css = styled_prompt(q.raw_text, name)
            except ValueError:
                pass  # Mixed media and unsupported markup use the native prompt.
            else:
                self.message_prompts[name] = nodes
                self.message_css[name] = css
        if group_flip:
            if len(items) == 1 and getattr(items[0], "option_groups", None):
                self.reversed_scales.append(items[0].question_name)
                self.assignments.append(dict(
                    kind="choice_group_reversal", source_id=q.id,
                    target=items[0].question_name, groups=group_flip,
                ))
            else:
                self.report(q.id, "Randomization", "choice group reversal requires a grouped checkbox")
        if flip_options:
            if len(items) == 1 and items[0].question_type in ("multiple_choice", "linear_scale"):
                self.reversed_scales.append(items[0].question_name)
                if flip_options.pinned:
                    self.pinned_options[items[0].question_name] = [
                        key for cid, key in zip(flip_options.order, items[0].question_options)
                        if cid in flip_options.pinned
                    ]
            else:
                self.report(q.id, "Randomization", "choice reversal requires fixed options")
        columns = raw.get("AnswerRandomization")
        if raw.get("QuestionType") == "Matrix" and columns and columns != {"TotalRandSubset": ""}:
            mode = matrix_column_order(q, raw)
            if len(items) != 1 or not (
                items[0].question_type == "matrix" or
                (items[0].question_type == "checkbox_matrix" and items[0].cell_content)
            ):
                mode = None
            if (len(items) == 1 and items[0].question_type == "checkbox_matrix"
                    and items[0].cell_content and simple_order(columns, "None")):
                pass  # The inactive order is explicit in some Profile exports.
            elif mode == "All":
                self.shuffled_questions.append(items[0].question_name)
            elif mode == "ScaleReversal" and (
                (columns.get("ConsistentScaleReversal") in (True, "true"))
                == bool(self.shared_reversals)
            ):
                self.reversed_scales.append(items[0].question_name)
            else:
                self.report(q.id, "AnswerRandomization", "matrix column order requires review")
        reminder = response_reminder(q.validation.raw) if q.validation else None
        if (carry or form_choices or complement or extreme or bounds or pictures) and reminder is None and not (q.validation and q.validation.force_response):
            reminder = False
        if raw.get("QuestionType") == "SBS" and items and raw.get("AdditionalQuestions"):
            # One reminder for the entire table is faithful only when all
            # columns agree. A required column must stay required.
            parent = (q.validation.raw if q.validation else {}) or {}
            modes = set()
            for column in raw["AdditionalQuestions"].values():
                child = (column.get("Validation") or {}).get("Settings") or {}
                modes.add(response_reminder({**parent, **child}))
            if len(modes) == 1:
                reminder = modes.pop()
            else:
                reminder = None
                self.report(q.id, "RequestResponse", "Table columns have different response reminders")
        if reminder is not None and not pictures:
            from ...coop.coop_humanize_schema import OptionalQuestionHumanizeSchema, QUESTION_TYPE_TO_HUMANIZE_CLASS

            for item in items:
                model = QUESTION_TYPE_TO_HUMANIZE_CLASS.get(item.question_type)
                if model and issubclass(model, OptionalQuestionHumanizeSchema):
                    self.response_reminders[item.question_name] = reminder
                else:
                    self.report(q.id, "RequestResponse", "Humanize cannot request a response for this item")
        defaults = raw.get("DefaultChoices")
        if (
            default_column is not None and len(items) == 1
            and items[0].question_type == "matrix"
            and items[0].question_options.count(default_column) == 1
        ):
            item = items[0]
            self.preselected_choices[item.question_name] = {
                "preselection": {"rules": [{
                    "match": {"type": "all"},
                    "option": {"type": "text", "value": default_column},
                }]},
                "optional": not (q.validation and q.validation.force_response is True),
            }
            item.question_presentation = (
                str(item.question_presentation)
                + "\nThe initially selected option in every row is: " + default_column + "."
            )
        elif defaults and raw.get("QuestionType") == "TE":
            starts = text_prefills(self, q, raw, items, text_answers or {}, flow_id)
            if starts:
                self.preselected_choices.update(starts)
            else:
                self.report(q.id, "DefaultChoices", "source question setting requires review")
        elif defaults and raw.get("QuestionType") not in ("Slider", "HotSpot", "PGR"):
            selected = None
            if (
                isinstance(defaults, dict)
                and len(defaults) == 1
                and len(items) == 1
                and items[0].question_type == "multiple_choice"
                and not sample_size
                and not any(
                    raw.get(key)
                    for key in (
                        "DynamicChoices",
                        "DynamicChoicesData",
                        "ChoiceDisplayLogic",
                    )
                )
            ):
                choice_id, setting = next(iter(defaults.items()))
                options = items[0].question_options
                if (
                    isinstance(setting, dict)
                    and set(setting) == {"Selected"}
                    and setting["Selected"] is True
                    and options == labels(q.choices)
                ):
                    selected = next(
                        (
                            option
                            for c, option in zip(q.choices, options)
                            if c.id == str(choice_id)
                        ),
                        None,
                    )
            if selected is None:
                self.report(
                    q.id, "DefaultChoices", "source question setting requires review"
                )
            else:
                item = items[0]
                self.preselected_choices[item.question_name] = {
                    "preselected_option": selected,
                    "optional": not (
                        q.validation and q.validation.force_response is True
                    ),
                }
                item.question_presentation = (
                    str(item.question_presentation)
                    + "\nThe initially selected option is: "
                    + selected
                    + "."
                )
        if not items and not notes:
            notes.append("Source item yielded no questions")
        if items and notes and (raw.get("Selector") == "NPS" or raw.get("QuestionType") == "DD"):
            # Preserve presentation decisions on the source question receipt.
            self.item_notes[q.id] = notes
        else:
            for note in notes:
                # Conversion notes describe the rendered item. If conversion produced
                # nothing, its absence still prevents a faithful block shuffle.
                self.report(
                    q.id,
                    raw.get("QuestionType") or "Question",
                    note,
                    category="question_content" if items else "import_review",
                )
        if not archived and len(items) == 1:
            if choice_labels or option_content:
                self.assignments.append(dict(
                    kind="choice_keys", source_id=q.id, target=items[0].question_name,
                    keys={c.id: key for c, key in zip(q.choices, choice_labels or option_content, strict=True)},
                ))
            appended = appended_choice_ids(q, raw, pinned_choices)
            if appended:
                inferred = dict(
                    kind="appended_choices", source_id=q.id,
                    target=items[0].question_name, fixed_ids=appended,
                )
                if raw.get("QuestionType") == "MC":
                    ids = [choice.id for choice in q.choices]
                    after = ids.index(appended[-1]) + 1
                    if after < len(ids):
                        inferred["before_fixed_id"] = ids[after]
                layout = raw["Randomization"]["Advanced"]
                pool = list(map(str, position_list(layout.get("RandomizeAll", []))))
                if pool:
                    fixed = [str(x) for x in position_list(layout["FixedOrder"]) if x != "{~Randomized~}"]
                    live = set(choice_definitions(raw))
                    retired = sorted(set(pool + fixed) - live)
                    if retired:
                        inferred.update(
                            retired_ids=retired, remaining_pool_ids=[cid for cid in pool if cid in live]
                        )
                self.assignments.append(inferred)
        for item in items:
            if item.question_type == "drawing":
                config = raw.get("Configuration", {})
                self.drawing_settings[item.question_name] = {
                    "drawing_size": config.get("BoxSize", "Medium").lower(),
                    "show_background_text": config.get("ShowBackgroundText", False),
                    "optional": not (q.validation and q.validation.force_response is True),
                }
            if item.question_type == "file_upload":
                self.file_uploads[item.question_name] = {
                    "max_files": 1,
                    "max_file_size_bytes": 50 * 1024**2,
                    "blocked_extensions": ["bat", "cmd", "com", "exe", "msi", "scr"],
                    "optional": not (
                        q.validation and q.validation.force_response is True
                    ),
                }
            if item.question_type == "budget" and raw.get("Selector") == "HSLIDER":
                starts = budget_slider_positions(raw, item.budget_sum)
                if starts is not None:
                    self.matrix_settings[item.question_name] = {
                        "budget_slider_positions": {
                            option: starts[c.id] for option, c in zip(item.question_options, q.choices, strict=True)
                        },
                        "optional": not (q.validation and q.validation.force_response),
                    }
            if item.question_type == "budget" and not (
                q.validation and q.validation.force_response
            ):
                self.optional_budgets.append(item.question_name)
            if pinned_choices is not None and len(q.choices) - len(pinned_choices) > 1:
                self.shuffled_questions.append(item.question_name)
                if pinned_choices:
                    self.pinned_options[item.question_name] = [
                        label for choice, label in zip(q.choices, item.question_options, strict=True)
                        if choice.id in pinned_choices
                    ]
            elif shuffle:
                self.shuffled_questions.append(item.question_name)
            if carry and item.question_type == "checkbox":
                self.checkboxes[name] = self.checkboxes[carry]
            elif complement and item.question_type == "checkbox":
                binding = complement[0]
                self.checkboxes[name] = CheckboxChoices({key: key for key in binding["keys"]})
                if binding["shuffle"]:
                    self.shuffled_questions.append(name)
                    if binding["pins"]:
                        self.pinned_options[name] = binding["pins"]
            elif form_choices and item.question_type == "checkbox":
                self.checkboxes[name] = CheckboxChoices(form_option_keys(form_choices))
            elif item.question_type in ("checkbox", "checkbox_with_other"):
                choices = {
                    c.id: label for c, label in zip(q.choices, option_content or labels(q.choices))
                }
                write_in = getattr(item, "other_option_text", None)
                self.checkboxes[name] = CheckboxChoices(
                    choices,
                    next(
                        (cid for cid, label in choices.items() if label == write_in),
                        None,
                    ),
                    write_in_options=getattr(item, "write_in_options", None),
                )
            if raw.get("QuestionType") == "RO" and getattr(item, "unique_columns", False):
                if item.allow_partial:
                    self.response_reminders[item.question_name] = False
                self.assignments.append(dict(
                    kind="rank_grid", source_id=q.id, target=item.question_name,
                    rows={c.id: "row_" + c.id for c in q.choices},
                    allow_partial=item.allow_partial, randomize_items=item.randomize_items,
                ))
            if item.question_type == "rank":
                self.rankings[name] = RankColumns(
                    form_option_keys(form_choices) if form_choices else
                    {"x" + cid: label for cid, label in self.checkboxes[carry].choices.items()}
                    if carry else {c.id: label for c, label in zip(
                        q.choices, labels(q.choices) if row_conditions else item.question_options, strict=True
                    )},
                    item.num_selections,
                    item.choice_fields,
                    optional_on_interaction=(
                        not (q.validation and q.validation.force_response)
                        if (raw.get("Selector") == "DND" or (
                            raw.get("Selector") == "SB" and q.validation and q.validation.type == "None"
                        )) and not item.choice_fields
                        and (
                            not q.validation
                            or q.validation.type in (None, "None", "Consecutive")
                        )
                        else None
                    ),
                )
                if shuffles_all_choices(raw):
                    self.shuffled_questions.append(name)
            # display() keeps an unsupported iframe's source as bracketed
            # plain text. Bind that text only, never an HTML attribute.
            if (response_id and isinstance(item, SurveyMessage) and name not in self.message_prompts
                    and "<iframe" in q.raw_text.lower() and "${e://Field/ResponseID}" in item.question_text):
                item.question_text = item.question_text.replace(
                    "${e://Field/ResponseID}", "{{ " + response_id + ".answer }}"
                )
            if item.question_name != name:
                item.question_name = make_name(item.question_name, q.id, self.names)
        if pictures:
            attach_picture_form(self, q, items, pictures)
            if reminder is not None:
                self.response_reminders.update({item.question_name: reminder for item in items})
        if required and len(items) == len(q.choices) and all(item.question_type == "free_text" for item in items):
            for choice, item in zip(q.choices, items, strict=True):
                if choice.id in required:
                    self.response_reminders.pop(item.question_name, None)
                else:
                    self.response_reminders[item.question_name] = False
        elif required:
            self.report(q.id, "Validation", "Could not bind required fields to plain text entries")
        if number_formats is not None:
            optional = not (required_numbers or q.validation.force_response)
            if sum_matrix and q.validation.type == "CustomValidation":
                # Use the first final name in each row, after collision handling.
                for i, fmt in enumerate(number_formats):
                    fmt["group"] = items[i - i % len(q.scale)].question_name
            self.numeric_row_settings.update({
                item.question_name: {"optional": optional, "format": fmt}
                for item, fmt in zip(items, number_formats, strict=True)
            })
            if required_rows:
                for choice, item in zip(q.choices, items, strict=True):
                    self.numeric_row_settings[item.question_name]["optional"] = choice.id not in required_rows
            if rank_pictures:
                for item, nodes in zip(items, rank_pictures, strict=True):
                    if nodes:
                        self.numeric_row_settings[item.question_name]["prompt_content"] = nodes
            if numeric_prompt:
                self.numeric_row_settings[name]["prompt_content"] = self.message_prompts[name]
        if raw.get("QuestionType") == "Slider" or separate_scales:
            settings = slider_settings(
                raw, q, items, self.message_css, row_pool=row_pool, compiler=self,
                answers=text_answers, archived=archived,
            )
            if not settings and raw.get("Labels") and any(
                token in str(raw["Labels"]).lower() for token in ("<img", "${")
            ):
                self.report(q.id, "Slider", "Scale label needs a supplied picture or an earlier value")
            if separate_scales and not settings:
                self.report(q.id, "CS", "Cannot preserve independent scale settings")
                return []
            if inherited and not settings:
                self.report(q.id, "DynamicChoices", "Inherited slider settings require review")
                return []
            if inherited and slider_sample:
                membership, group = slider_sample
                gate = membership["question"]
                answer = "{{ " + gate + ".answer if " + gate + " else None }}"
                rows = {c.id[1:]: item.question_name for c, item in zip(q.choices, items, strict=True)}
                follower = dict(source_id=q.id, flow_id=flow_id, rows=rows)
                if group == "DisplayedChoices":
                    leader = next(p for p in self.question_plans
                                  if p["kind"] == "slider_row_order" and p["source_id"] == inherited[0])
                    follower["follow_order_of"] = leader["name"]
                    membership.setdefault("displayed", []).append(follower)
                    self.question_plans.append(dict(
                        kind="slider_row_order", source_id=q.id, flow_id=flow_id,
                        follow_order_of=leader["name"], rows=list(rows.values()),
                        name=make_name(f"{name}_row_order", q.id, self.names),
                        questions=list(rows.values()), sample_size=len(rows),
                    ))
                    for cid, target in rows.items():
                        self.rules.append((target, f"{'|' + cid + '|'!r} not in ({answer} or '')"))
                else:
                    for cid, target in rows.items():
                        self.rules.append((target, f"not {answer} or {'|' + cid + '|'!r} in ({answer} or '')"))
                    membership["not_displayed"] = follower
            self.slider_settings.update(settings)
            if picture_rules or slider_prompt_css:
                for item in items:
                    target = item.question_name
                    self.message_css[target] = "\n".join(filter(None, [
                        self.message_css.get(target),
                        *(f'.edsl-survey-item[data-question-name="{target}"] {rule}'
                          for rule in dict.fromkeys([*picture_rules, *slider_prompt_css])),
                    ]))
            if defaults and not settings:
                self.report(q.id, "DefaultChoices", "source slider defaults require review")
        if raw.get("QuestionType") == "Slider" or number_formats is not None:
            if row_pool and raw.get("QuestionType") == "Slider" and not row_sample and not archived:
                advanced = raw["Randomization"].get("Advanced") or {}
                hidden = set(map(str, position_list(advanced.get("Undisplayed", []))))
                if hidden and len(items) == len(q.choices):
                    omitted = {c.id: item.question_name for c, item in zip(q.choices, items) if c.id in hidden}
                    self.rules.extend((name, "True") for name in omitted.values())
                    self.assignments.append(dict(kind="hidden_slider_rows", flow_id=flow_id,
                                                 source_id=q.id, rows=omitted))
            if row_pool and len(row_pool) > 1 and len(items) == len(q.choices):
                pool_ids = set(row_pool)
                self.question_plans.append(dict(
                    kind="numeric_row_order" if number_formats else "slider_row_order",
                    source_id=q.id,
                    flow_id=flow_id,
                    name=make_name(f"{name}_row_order", q.id, self.names),
                    rows=[item.question_name for item in items],
                    questions=[
                        item.question_name for choice, item in zip(q.choices, items)
                        if choice.id in pool_ids
                    ],
                    sample_size=len(row_pool),
                ))
        if (not archived and not self.scripted and not raw.get("QuestionJS")
                and len(items) == 1 and items[0].question_type in ("survey_message", "multiple_choice")
                and items[0].question_name not in self.message_prompts
                and items[0].question_name not in self.video_settings
                and re.search(r"<(?:video|audio)\b", q.raw_text or "", re.I)):
            item = items[0]
            result = native_player(q.raw_text, item.question_text, self.media_urls)
            if result:
                settings, item.question_text = result
                self.video_settings[item.question_name] = {"media_player": settings}
                if raw.get("QuestionText_Unsafe", q.raw_text) != q.raw_text:
                    self.report(
                        q.id, "VideoEditorDraft",
                        "Check the active media against the different saved editor draft.",
                        category="question_content",
                    )
        return items
