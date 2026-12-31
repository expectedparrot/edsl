"""Import a QSF draft without losing source mappings or review findings."""

import codecs
from dataclasses import asdict
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError

import click

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_NOT_FOUND,
    EXIT_REMOTE,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    output,
    prepare_private_file,
    save_new_edsl_object,
)


def _read_mapping(path, description):
    def unique_pairs(pairs):
        record = dict(pairs)
        if len(record) != len(pairs):
            raise ValueError(f"Duplicate key in {description}")
        return record

    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_pairs)
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object mapping {description}")
    return data


def _scenario_attachment(package):
    if package.scenario_list is None:
        return {}
    return {
        "scenario_list": package.scenario_list.to_dict(),
        "scenario_list_method": package.scenario_list_method,
    }


@click.command("import-qsf")
@click.argument("source")
@click.option(
    "--output",
    "-o",
    "output_path",
    required=True,
    type=click.Path(path_type=Path, dir_okay=False),
    help="New Survey .ep, .json, or .json.gz file.",
)
@click.option(
    "--report",
    "report_path",
    type=click.Path(path_type=Path, dir_okay=False),
    help="New JSON report file. Defaults to OUTPUT.qsf-report.json.",
)
@click.option(
    "--encoding", default="utf-8", show_default=True, help="Source QSF text encoding."
)
@click.option(
    "--time-zone", default="UTC", show_default=True,
    help="IANA time zone for survey-start date fields. Use the Qualtrics account's time zone.",
)
@click.option(
    "--allocation-scope",
    help=(
        'Enable shared-state balancing for Qualtrics “Evenly Present Elements” '
        'on supported pick-one and subset draws, including nested blocks. '
        'Supply stable agent.respondent_id values and a persistent backend. '
        'Reservations count on entry. Inspect data.allocations. The same scope '
        'enables completion quotas starting at zero. Inspect data.completion_quotas. '
        'Check alternatives[].implicit_empty_blocks against the original control groups. '
        'For grouped arms, match alternatives[].write_branches to '
        'branch_flow_id in the report to audit conditional field values.'
    ),
)
@click.option(
    "--completion-model", metavar="OPENAI_GPT_MODEL",
    help="Replace a retired completion model for moderated background text. "
         "Running sends prior answers to OpenAI. Review data.moderated_text.",
)
@click.option(
    "--quota-references", type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="JSON from data.quota_references with a confirmed replacement_id for each missing "
         "branch counter. Requires --allocation-scope.",
)
@click.option(
    "--quota-membership", type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="JSON from data.quota_membership with include set to true or false for each unlisted "
         "automatic counter. Requires --allocation-scope.",
)
@click.option(
    "--quota-exit-priority", multiple=True, metavar="QUOTA_ID",
    help="Repeat in confirmed order, highest first, for every ID at a conflicting page. "
         "See data.quota_exit_conflicts for potential counting_pairs and trial orders. Requires --allocation-scope.",
)
@click.option(
    "--include-archived-questions",
    is_flag=True,
    help="Include a separate native bank for source questions outside the live flow in the JSON report.",
)
@click.option(
    "--graphic", "graphic_paths", multiple=True,
    type=(str, click.Path(exists=True, dir_okay=False, path_type=Path)),
    metavar="IMAGE_ID[@VERSION]|DOCUMENT_ID|URL FILE",
    help="Map a library image ID, exact image URL or standalone F_ document ID (DOCX or PDF) to a local file. No URLs are fetched. Use IM_id@version for each Heat Map revision and inspect data.field_calculations for coordinate operands. For loop prompts ending in ?IM=${lm://Field/1}, supply each row's image ID and file. For picture cards inspect choice_images by answer key. Standalone graphics accept PNG, JPEG, GIF, WebP and BMP. Repeat for caption pictures, the trailing graphic and every arm of a balanced draw. Check archived graphic_source for file references and visibility. Inspect allocations[].prompt_fields for selected stimuli and field_inputs for earlier draws. Supply every fixed and assigned image in a single-row table.",
)
@click.option(
    "--library-block", "library_sources", multiple=True,
    type=(str, click.Path(exists=True, dir_okay=False, path_type=Path), str),
    metavar="LOCAL_ID FILE SOURCE_ID",
    help="Attach a missing library block from another QSF. Preserve original question IDs. Repeat per block.",
)
@click.option(
    "--scale-total-evidence", type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Review ambiguous scale totals against a local Qualtrics CSV with ImportIds. Reports counts only.",
)
@click.option(
    "--apply-scale-total-evidence", is_flag=True,
    help="Draft independent bars or sliders only with complete responses on both sides of the listed totals.",
)
@click.option(
    "--scale-totals", type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="JSON from data.scale_totals confirming independent controls or one listed whole total.",
)
@click.option(
    "--slider-sources", type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="JSON from data.slider_sources with a confirmed replacement_qid for each missing slider.",
)
@click.option(
    "--country-code-replacements", type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="JSON from data.country_code_replacements with confirmed ISO replacement_code values.",
)
@click.option(
    "--admission-displays", type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="JSON from data.admission_displays with external set to true for verified display flags. "
         "Requires --allocation-scope and a trusted Boolean scenario column per missing question.",
)
@click.option(
    "--arm-formula-repairs", type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="JSON from data.arm_formula_repairs with a confirmed replacement formula per flow ID. "
         "Requires --allocation-scope.",
)
@click.option(
    "--restored-screens", type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="JSON from data.restored_screens confirming placement and Selected or NotSelected for a deleted radio item.",
)
@click.option(
    "--empty-branch-conditions", type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="JSON from data.empty_branch_conditions with a confirmed Boolean take_branch per supplied flow ID.",
)
@click.option(
    "--order-evidence", type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Review CSV display sequences, two-item ranks or matrix coverage, or SPSS DO_Q_<tag>Pt<number> orders. "
         "Inspect data.order_evidence and data.proposed_choice_layouts. Review only by default.",
)
@click.option(
    "--apply-order-evidence", is_flag=True,
    help="Draft all missing orders from --order-evidence. Requires support for every missing layout. "
         "Inspect data.applied_order_evidence and confirm with --choice-layouts before launch.",
)
@click.option(
    "--choice-layouts", type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="JSON mapping QIDs to confirmed choice_ids and randomization for missing advanced layouts. Start with data.choice_layouts.",
)
@click.option(
    "--media-urls", type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="JSON mapping original HTTPS clips or video_bindings keys to verified playback URLs. No media is fetched.",
)
@click.option(
    "--completion-messages", type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="UTF-8 JSON with literal text by library and message ID or by @flow:SV_id and exit ID.",
)
@click.option(
    "--strict",
    is_flag=True,
    help="Save the report but refuse a draft with any review findings.",
)
def import_qsf_command(
    source,
    output_path,
    report_path,
    encoding,
    strict,
    allocation_scope,
    quota_exit_priority,
    quota_references,
    quota_membership,
    completion_model,
    time_zone,
    include_archived_questions,
    graphic_paths,
    library_sources,
    media_urls,
    completion_messages,
    choice_layouts,
    order_evidence,
    apply_order_evidence,
    scale_totals,
    scale_total_evidence,
    apply_scale_total_evidence,
    slider_sources,
    country_code_replacements,
    admission_displays,
    arm_formula_repairs,
    restored_screens,
    empty_branch_conditions,
):
    """Convert a local QSF or HTTP(S) QSF URL into a reviewable Survey draft.

    No model calls or Expected Parrot uploads are made. Review the companion
    report before running the survey; unsupported questions may be omitted.
    Review data.choice_layouts for missing choice or row orders. Keep
    choice_ids intact and fill randomization only from confirmed settings.
    Check the matching question IDs in data.order_evidence before using
    data.proposed_choice_layouts. For full shuffles compare witnesses to
    fixed_controls in graded quizzes or shuffled_controls in parallel grids.
    Check data.required_radio_answers for required labels in single-answer
    checks. See data.inferred_option_orders for paired checks, graded text
    answers and numbered scales. The local report can contain answer keys
    in required_radio_answers and choice_scoring.
    Use --apply-order-evidence with a local export to draft all missing
    layouts when every one has support. For matching grids and
    legacy scales, check data.inferred_matrix_orders for fixed, shuffled
    or pinned rows in the draft. See data.inferred_scale_shuffles for missing row
    order among shuffled scales. Check data.inferred_card_shuffles
    and data.inferred_slider_shuffles for draft full shuffles in balanced
    picture and two-row slider tasks. Confirm or override
    these with --choice-layouts before launch.
    Omit unresolved questions from the --choice-layouts file.
    For ambiguous bar or slider totals, check data.scale_total_evidence.
    Use --apply-scale-total-evidence to draft independent controls when
    matching responses contradict both bounds. Confirm the validation
    and fielded version before launch. In confirmed
    data.scale_totals records set independent to true for separate inputs
    or false with a listed integer total for a budget.
    For data.slider_sources, confirm the missing ID against the branch and
    every referenced prompt before filling in replacement_qid.
    Inspect data.paired_branch_operands before fielding copied routes.
    Check qid against the two local choice paths and copied_qid against
    the opposite route's witness_flow_id. Test both choices in each route.
    In data.inactive_branch_sources, missing_slider_threshold identifies
    an absent amount whose comparison cannot enable its own feedback.
    Check the flag against exported outcomes, including a zero threshold.
    Review unreachable exits in data.country_code_replacements.
    Supply replacement_code only if the author confirms which country
    should trigger the exit. Keep the original IDs and literal.
    Inspect country_screen in data.empty_branch_conditions for the
    effect of each decision on a screened exit. Keep the complete entry,
    including flow_sha256. Set only take_branch. A true value still
    requires every parent condition. Omit unresolved entries.
    Review data.inferred_country_screens for country exits with a blank
    inner test. Confirm or disable one with --empty-branch-conditions.
    Inspect data.inferred_quota_references for an inferred overall limit.
    Review data.inferred_quota_membership before fielding a panel with an
    unlisted duplicate. Confirm inclusion or exclusion via --quota-membership.
    Confirm the completion counter with --quota-references before launch.
    Check data.inferred_duration_screens before launch. A transposed
    clock field can control a screen that discards the response.
    Check data.repeated_followups for inferred wrappers around the last
    selection test of a repeated series. Confirm the final visit.
    Check data.discard_on_exit for server stops that remove the human response.
    Check data.numeric_entry_searches for numeric answers used as text in
    a Contains branch. Test the original spelling, including leading zeros.
    Inspect data.selected_rank_entries for required number boxes fed by a checkbox selection.
    Inspect data.rank_thresholds for number boxes shown after a rank cutoff.
    For deleted pairs with blank cutoffs, --include-archived-questions lists
    the original locators and accepted ranges in data.rank_threshold_restoration.
    Check data.rank_extremes for lowest or highest values and review ties.
    Check data.choice_copy_restoration for missing choice sources and display tests.
    Inspect data.rank_text_boxes for optional, independent rank entries.
    Look for ties, gaps and shuffled row IDs. A select box uses a rank list.
    For independent numeric boxes, data.numeric_rows maps original choice IDs
    to numerical answers. Check required_choice_ids for boxes that cannot
    be left blank. With at_least_one_min, any one box can meet the threshold.
    See data.archived_numeric_rows for inactive questions. The optional running total is display-only.
    Check data.form_bounds for inclusive limits on individual text form rows.
    Inspect data.form_images and data.archived_form_images for picture fields.
    Review default_recodes in data.field_calculations against the source codes.
    For repeated feedback in a balanced group, match data.arm_calculations
    to the allocation by arm_flow_id. Test both choices and every draw range.
    Check data.arm_calculation_reviews for malformed source formulas.
    Check deleted_recode_inputs against exported scores. These infer zero for
    binary choices found only in Trash in isolated output calculations.
    Check data.anonymous_link_only before distributing a survey. It requires
    a public browser link without login, invitations or Prolific attribution.
    Check data.inactive_thank_you_emails for exits where survey-wide
    anonymization prevents respondent email. Keep the browser message.
    In data.budget_recaps, inspect each cell's source question, choice
    and option. For data.archived_budget_recaps supply a keyed budget per
    source QID in the scenario before reusing the message.
    Inspect data.passage_fields for scenario inputs to display-only choice
    stems and data.archived_passage_fields before reusing old messages.
    Check data.reading_passages and data.archived_reading_passages for
    link and image counts. Review the destinations before fielding.
    For table images, supply each --graphic ID FILE and check data.picture_tables
    and data.archived_picture_tables for the column keys with image headings.
    See data.shuffled_tables and data.archived_shuffled_tables for tables
    that shuffle whole rows using the same draw across every column.
    Check data.slider_ticks for the answer at each rounded slider position.
    Inspect data.slider_captions and data.archived_slider_captions for
    piped text and picture bindings on the scale.
    Check data.star_ratings for the maximum whole stars on each numerical row.
    Check data.vertical_ratings for vertical bar styles and bounds.
    Check data.slider_value_labels for numeric codes shown as text.
    Review data.deleted_ratings for archived ticks and retained choice links before reuse.
    For incomplete slider position tables, data.midpoint_keyboard_starts lists
    the rows with a minimum visual start and midpoint keyboard start.
    Check data.numeric_row_counts for grouped increments on submitted ratings.
    For On/Off regions check preselected_options under
    humanize_schema.questions in the saved report. Each label starts checked.
    For budgets with keyed labels, follow data.budget_label_guide and check data.choice_keys.
    For budget write-ins, map data.budget_row_inputs to the saved free-text answers.
    Check data.rank_grids for one-based radio ranks and optional unanswered rows.
    Inspect data.matrix_row_content and data.archived_matrix_row_content for picture rows.
    Review data.navigation_messages for choice-free instructions and their original response settings.
    Check data.hot_spot_labels for trailing labels with no selectable polygon.
    Match data.hot_spot_counts to the source_id that owns each exact count.
    A library error message is retained as a reference for review.
    Inspect data.best_worst for MaxDiff row keys, column labels and export tags.
    For repeated budgets, trace each field version in data.budget_calculations.
    Review blank_thresholds before launch. Those comparisons evaluate to false.
    Supply comparison_inputs under their exact scenario names. Check
    data.rounded_draws for each unit draw, range and rounding precision.
    For constrained allocations, data.budget_limits gives the inclusive per-option bounds and required sum.
    For whole-number slider allocations, data.budget_sliders maps choice IDs to options and starting positions.
    For independently validated numeric matrices, data.numeric_cells maps each field to row and column IDs.
    For fixed-total matrices, data.budget_cells maps budget options to row and column IDs.
    Supply standalone documents with --graphic F_id notes.docx or --graphic F_id notes.pdf.
    Match library_documents and archived_library_documents to their own scenario lists.
    For graphic_file_references, provide the graphic_id with --graphic.
    Confirm that the separate file_id is only an editor reference before launch.
    For inline pictures in display text, pass --graphic ID FILE for each
    original and compare data.reading_passages with the source image counts.
    For device branches and question visibility, data.device_types_field
    names the scenario field for replaying mobile, desktop and unknown devices.
    Check fields_outside_order in data.browser_metadata before publishing a Meta capture.
    For skip_if_empty in browser_metadata or page_timers in the saved report, replay
    a route with no visible prompts and verify that its export cells stay blank.
    Match repeated page timers by qid and flow_id. A reason on any visit
    blocks the companion even when another visit has a valid timer.
    With --include-archived-questions, inspect data.timer_restoration_guide
    for deleted or unplaced timers. They remain outside the live survey.
    Check data.spacers and data.archived_spacers for blank display steps.
    Check data.branch_answer_copies for answers written to fields inside
    branches and data.conditional_choice_slots for fixed checkbox choices
    filtered by field values before the shuffle.

    Check data.matrix_column_limits for caps across rows in checkbox matrices.
    Check data.unselected_matrix_rows for filtered checkboxes and pinned keys.
    Check data.matrix_entry_forms for text fields shown by a matrix column.
    Check data.form_choices for radios, checkboxes and rankings supplied
    by earlier form fields. Use the stable field keys for answers.
    For a rank filtered by a matrix, confirm matrix_id, answer_id and
    flow_id. Test identical names, a blank field and a changed rating.
    Check data.text_prefills for editable text starts. Attach the indicated
    scenario columns, then test both unchanged and corrected answers.
    Match data.loop_media_players to page_timers in the saved report by flow_id and loop_row.
    Inspect data.media_players for audio and video. Pass --media-urls with
    a JSON mapping for clips that need a verified direct URL.
    Check data.completion_code_providers in a participant session before fielding.
    Inspect data.youtube_videos and preview live players with representative
    answers. Check third-party playback, autoplay and privacy before launch.
    Check data.video_editor_drafts against QuestionText and resolve every
    data.unresolved_video_players entry before fielding. For eligible third-party
    frames, map data.video_bindings keys to public HTTPS video files without
    query strings and check autoplay, controls and pointer behavior.
    Replace data.archived_flash_objects before reusing an unused block.
    Only the file reference and dimensions survive. No plugin runs.
    Review data.archived_video_urls before restoring an archived player.
    These messages retain the source link and do not embed executable HTML.
    Review data.dependent_shuffles for submission boundaries and appended warnings.
    Inspect data.score_draw_steps for scores saved alongside independent draws.
    Test ties and missing answers when comparing two submitted numbers.
    Check data.youtube_videos for timed clips in optional zero-choice items.
    Edit a prior matrix response and verify its selected-row recap.
    Inspect data.ordinal_groups for instructions based on shuffled task positions.
    Check trial_position for between-trial messages and saved answer names.
    Check data.counter_pages for each visit's row ID and stopping column.
    Test an early exit, a segment boundary and the final counter value.
    Inspect data.matrix_displays for shuffled lists, video and timed pictures with no
    response cells. Verify following_grid when an empty picture has a saved shuffle.
    Inspect data.matrix_carousels for one-row-at-a-time rating controls.
    Check data.bipolar_matrices for row-specific scale endpoints. Compare
    each cell_labels pair with the original left and right statements.
    Inspect data.recovered_page_tests for live choice operators restored from editor labels.
    Verify data.recovered_form_references against the listed prompts and choices.
    Review data.deleted_entry_pipes for blank text from deleted questions in radio labels.
    Inspect data.excluded_entry_pipes for absent answers in other pick-one groups.
    Check data.recovered_question_orders for fixed positions copied from another block.
    Inspect data.recovered_entry_pipes for inferred text answers in alternative blocks and transcripts.
    For kind=transcript, verify local_id against the pages in witness_ids before launch.
    Review first_visit_ranges in data.loop_rows. These source limits are
    not enforced on free text. Verify each recovered_operand
    in data.loop_feedback against the copied prompt and all source rows.
    Verify each data.redundant_choice_pipes gate and all its write-in alternatives.
    Inspect data.timed_jumps for the timer ID and the message that starts its page.
    If slider_difference has inferred_from, confirm that prior_qid is the
    intended baseline for both the comparison and the score difference.
    Review data.blank_entry_pipes for messages and forms that share the entry page.
    Confirm the local_id and witness_entry against the two original prompts.
    Inspect data.appended_choices for inferred pins, including before_fixed_id.
    Inspect data.shuffled_write_ins for text box labels on shuffled questions.
    For deleted empty Hot Spots and group rankings, inspect data.interaction_restoration.
    Inspect data.timer_presence for branches testing a submitted timer value.
    Check data.control_page_timers for group clocks that run only when
    none of the listed prompts is served. Check the control and each treatment.
    Check data.conditional_page_timers for clocks that run only when a
    specific group member is served. Rehearse both paths through the page.
    Review data.archived_timer_inputs before reusing an unused timed page.
    Check data.timer_visibility_defaults and data.archived_timer_visibility_defaults
    for inferred hidden clocks. Supply clock_direction for data.archived_timer_clocks.
    Check data.archived_editor_passages for deleted drafts with blank prompts.
    For deleted and added choices, compare retired_ids and remaining_pool_ids
    with the source. A single surviving choice cannot change position.
    For formatted matrix anchors, compare the raw allocation values with
    branch tests and the rendered plain labels with the intended scale.
    For draws backed by scenario rows, check data.scenario_attachment.randomizer_flow_id.
    For branches based on relative group order, check data.block_precedence.
    For assignments at the end of shuffled pages, check data.shuffled_page_writes.
    For checkbox grids with cell labels, data.profile_checkboxes and
    data.archived_profile_checkboxes list rows, columns, file fields and any
    exact_selections required for practice checks. Review profile_message references.
    For grids built from submitted fields, data.matrix_column_keys lists the possible keys.
    Check data.exclusive_matrix_options for columns that must be selected alone in a row.
    Check data.graphic_caption_languages for caption alternatives. Use
    with_graphic_caption_language(code) to switch only the graphic captions.
    Check data.selected_checkbox_rows for matrix rows supplied by a
    checkbox or a one-column checkbox matrix. Match each row key to its
    source choice and check answer_id for the matrix column.
    Check data.entered_form_rows for submitted text fields used as matrix rows
    and data.required_form_fields for fields required by local validation.
    Check data.choice_group_reversals for shared direction and source group membership.
    Check data.displayed_choice_loops for loops driven by one saved option draw.
    Check data.cell_followups for tables filtered by submitted matrix cells.
    Match source IDs and column IDs before checking shuffled row order.
    Check entry_kind for text or number validation on entry grids.
    For follow-ups on a matrix, check data.carried_matrix_rows for the
    source, scale ID and row keys, rank columns or slider names.
    Check data.piped_rankings for rankings built from earlier preferences.
    Review data.entry_selection_fields against panel screening records.
    Each requires a verified Boolean before the respondent can start.
    Check data.response_quality_fields for provider inputs and
    data.response_quality_options for signals inferred from survey settings.
    For shuffled field assignments, check data.field_shuffles for the order
    question and the fields each child writes.
    Check data.sequential_writes when one element assigns the same field
    repeatedly. Each entry has its own compute question in source order.
    For a field moving alongside pages, inspect data.shuffled_literal_writes.
    For data.branch_followups, match source_question to the choice
    submitted in the assigned branch before the repeated page.
    For data.grouped_integers, check that the draw and computation precede
    their group's first page in each saved order.
    Check data.shuffled_checks for conditional writes that move with a page.
    For conditional writes between pages of a pick-one group, inspect
    data.arm_writes in order. Match arm_flow_id to the selected group.
    For a shuffled group that records a field and ends the interview,
    match data.exit_writes[].exit_flow_id to the stop in the report.
    Match data.shuffled_treatments[].treatment_sections to the draw flow IDs.
    For gated sections, inspect allocations[].section_flow_id and verify
    alternatives[].integer_fields against the saved random_integer draws.
    A balanced_slot_sample in data.allocations uses one reservation across
    several runs. Compare runs[].offset and count to the authored slots,
    then use runs[].members to recover the displayed copy for each source ID.
    Inspect data.matrix_carry_restoration for missing row sources, scale
    points or column orders in deleted Likert follow-ups.
    With --include-archived-questions, inspect data.total_confirmation_restoration
    for deleted allocations needing a reviewed numeric source and two prompts.
    With --include-archived-questions, data.matrix_followup_restoration lists
    retired row IDs and unassigned rows for deleted matrix follow-ups.
    With --include-archived-questions, data.matrix_slider_restoration lists
    deleted sliders that need an explicit replacement matrix answer ID.
    Run data.scale_restoration_guide before rebinding them.
    For one-of-N draws with a passive timer, check data.inactive_timer_draws.
    The timer consumes its slot without a page or measurement.
    For uniform matrix samples, check data.matrix_row_pools and the saved draw IDs.
    For balanced slider and matrix samples, check data.allocations[].rows
    against source row IDs. Run data.row_sample_guide to check the draw.
    For repeated slider samples, data.slider_row_pools[].displayed lists
    each follow-up and the order it follows. Check the displayed IDs even
    when a respondent leaves a rating blank.
    Review fixed_export_ids in data.allocations for recovered fixed matrix slots.
    Inspect data.pre_branch_inputs when a draw reads an incoming scenario
    value before a later branch can overwrite it.
    Match separate balanced samples in data.allocations by parent_flow_id.
    For sampled groups with field assignments, check data.group_membership_fields
    and the matching allocation's alternatives, question names and values.
    For nested topic assignments, match data.sampled_group_draws by
    flow ID to the shared-state allocation for each selected topic.
    Inspect data.excluded_question_placements for questions hidden by
    Advanced block randomization. Check always_hidden before assuming
    the same question cannot be shown elsewhere in the survey.
    Compare data.repeated_choice_ids with the original order and recode
    values for adjacent copies of a fixed radio option.
    Check data.renumbered_radios for inferred choice IDs. Confirm each
    screening rule before launch. In data.inactive_branch_sources,
    deleted_radio and missing_entry identify tests without a submitted answer.
    For missing_numeric_entry, verify the missing question and any field
    write guarded by equality to a positive integer.
    A completion quota with display_only_selections has a selection test
    on a text page. Inspect the saved report before starting a fresh count.
    In data.inactive_branch_sources, reason=before_first_placement marks a
    positive test that runs before its source can be shown. Check the flow
    order and any other conditions. Inspect data.empty_branches for root
    branches with no actions.
    Match inactive_branch_sources[].flow_id to allocation alternatives.
    Review InactiveAdmission findings before deployment. A missing consent
    item can make every arm ineligible.
    A deleted_choice_locator has conflicting IDs and no possible answer.
    Review both IDs and restore any required consent step before fielding.
    Check data.inline_maps and data.archived_inline_maps for the prompt
    position and verify each map on narrow and wide screens.
    Check data.inactive_field_draws for zero-count draws of unused literals.
    For shared page samples, follow the assignment on the current branch
    when checking Displayed and NotDisplayed rules on subsequent pages.
    In data.inactive_display_sources, reason=unplaced means a positive
    test refers to a defined question outside the live survey flow.
    Use --library-block LOCAL_ID FILE SOURCE_ID for each available block.
    Verify data.library_blocks against the library IDs and original question IDs.
    Check data.missing_library_blocks for placed references without local
    content. Each entry identifies the block in the source QSF.
    data.missing_library_surveys lists Flow IDs for references with
    no local survey or missing blocks. Check data.adjacent_field_branches
    for conditions resolved by a literal written just before the branch.
    Check data.block_question_reviews for question settings still requiring
    review inside a saved block draw. Strict import still refuses the draft.
    Check data.placement_shuffles for repeated source IDs in a single-page
    shuffle. Each occurrence gets a separate answer name.
    For build and rehearsal examples, run the matching ep skills show
    commands in data.randomization_guides when present.
    For a sampled slot alongside a full permutation, follow
    data.sampled_page_shuffles and match companion_order to the saved shuffle.
    For balanced question banks, sample_size counts reserved questions.
    The companion shuffle permutes the full bank before skip rules apply.
    For uniform draws with distinct eligibility tests, inspect
    data.uniform_eligible_subsets. Check the pool, draws and selected
    alternatives before reviewing the order within a chosen block group.
    For pictures with prices, data.numeric_option_answers lists the source
    questions for each answer key in display order within the caption.
    For shared-state draws, check data.allocations. Later steps after an
    unconditional root stop appear in data.after_end_flow_ids.
    For nested allocations, check fields_after_blocks on the inner draw.
    Match prior_exit_writes to data.exit_writes by flow ID. Screened
    respondents keep their exit code and skip the later allocation.
    Omitted fields retain their previous value or start blank.
    Inspect data.inactive_quotas for counters proven unreachable in a fresh study.
    Other members of the same group can appear in data.completion_quotas.
    For balanced draws with repeated exits, check eligible_question and
    quota_reads on each allocation. Match alternatives[].flow_id to
    data.completion_quotas[].exit_records[].flow_ids. Those exits share
    one counter write and retain separate slots in the draw.
    For a draw that hides full blocks, match data.entry_quota.all_of in
    order to the machines in data.completion_quotas. Check block_id,
    alternative, displayed_qid and optional entry_qid for each arm.
    For cross quotas, match subquota_id (the exported index) to cell_id
    (the coordinate). Compare source_occurrences with the integer limit.
    A confirmed override_occurrences supersedes percentage_target.
    Test the automatic exit_question at each cell's own limit.
    For a block jump after a quota check, inspect data.deferred_jumps.
    Compare after_check with each matching page's exit_question before fielding.
    A question quota reads before_qid at page entry. Check hidden_qid
    against counted_qid because a different question may drive the count.
    Check data.show_response_summary for a printable summary after submission.
    Check data.response_summary_on_exit for receipts on selected exits only.
    Check data.response_reviews for pre-submit pages and whether edits are enabled.
    Restore data.missing_confirmation_messages with the completion message library.
    Confirm exits in data.completion_messages_to_review before publishing.
    For data.unkeyed_exit_messages, supply literal text by scope and flow_id
    in --completion-messages. A missing library entry keeps its original IDs.
    For discarded attempts, a marker-specific message lasts only for the current browser visit.
    Check data.service_inputs for branch and prompt values from a trusted provider.
    For a selected service, match allocation_question and alternative to data.allocations.
    Supply verified text in scenario_fields. Match expected_fields to the
    current request_fields. Only allow_empty columns accept explicit blanks.
    Check requires_session_ip_provider before deployment. No requests are sent.
    Check data.contact_inputs for undeclared fields that need scenario columns.
    Preserve exact case and spaces in data.distinct_spellings for display and branch tests.
    Check data.completion_quotas[].contact_inputs for counters that depend on them.
    Check recipient_versions for updates and checks[].display_page for page visibility reads.
    Check segment_versions for successive branch codes and terminal_matches for
    the explicit endings that count a completion code. Check data.deferred_jumps
    when the last response on a quota page also skips ahead.
    For an entry quota, question_exit_record identifies the count reached
    by an end-of-survey question skip. Verify both exit paths with a matching row.
    Inspect data.country_name_checks for literal country name tests.
    Simulate each match with a Boolean. Reopen archived timed blocks with
    the prior questions listed in their timer records.
    Review data.location_maps for US region and metro selections. Supply Boolean
    membership in each field for simulations. Humanize requires a trusted provider.
    Inspect data.location_inputs for text the study must supply per respondent.
    For panel lookups, data.panel_lookups lists the external verification
    flag, declaration_placement and recipient columns for each lookup.
    Inspect data.table_scales for nested column IDs and matrix response keys.
    For data.graded_tables, compare the score categories and row IDs with
    the original column. Check data.score_exports for runtime date fields.
    For data.panel_sections, supply a trusted Boolean verified_field.
    When exit_field is present, supply its scenario_fields value as text.
    Confirm inferred prompt_inputs and check prompt_fragments on both paths.
    When load_existing_session is true, resolve existing attempts in the panel host.
    For branch_flow_id, check skip_if and use conditional_columns for
    contact reads inside the panel. Skipping the branch needs no outcome.
    At a reached check, False skips protected pages and missing outcomes stop the interview.
    For a V1 CAPTCHA, compare verification_prompt.original and replacement
    in the saved report's questions before publishing with Turnstile.
    Inspect data.rotation_scores for the allocation question and the answer
    keys used to grade each complete order of a counterbalanced quiz.
    With score_parts, select one order per part, then add fixed_inputs once.
    Check data.score_visits for quiz attempts and their source questions.
    A shuffled retry lists condition_question and the previous_score to keep if skipped.
    Inspect data.choice_keys for source choice IDs mapped to stable answer keys.
    Match data.keyed_write_ins to these keys before testing filled and skipped labels.
    Check data.text_highlights and data.archived_text_highlights for span IDs, category codes and limits.
    Check data.region_ratings and data.archived_region_ratings for image regions, answer IDs and limits.
    Inspect data.replaced_recipient_inputs for scenario values replaced by branch writes.
    After a start-over choice, replay the next attempt with a different answer.
    Check that image-only selection pipes show the current attempt's pictures.
    Existing output files are never replaced.
    """
    from edsl import FileStore
    from edsl.interop.qsf import import_qsf

    if allocation_scope is not None and not allocation_scope.strip():
        error(
            "USAGE_ERROR", "--allocation-scope must not be blank.", exit_code=EXIT_USAGE
        )

    if output_path.suffix not in {".ep", ".json"} and not output_path.name.endswith(
        ".json.gz"
    ):
        error(
            "USAGE_ERROR",
            "--output requires a .ep, .json, or .json.gz filename.",
            exit_code=EXIT_USAGE,
        )
    report_path = report_path or Path(str(output_path) + ".qsf-report.json")
    if report_path.suffix != ".json":
        error(
            "USAGE_ERROR", "--report requires a .json filename.", exit_code=EXIT_USAGE
        )
    remote = source.startswith(("http://", "https://"))
    paths = [output_path.resolve(), report_path.resolve()]
    if not remote:
        paths.append(Path(source).resolve())
    if len(paths) != len(set(paths)):
        error(
            "USAGE_ERROR",
            "Source, survey output, and report must have different paths.",
            exit_code=EXIT_USAGE,
        )
    for path in (output_path, report_path):
        if path.exists() or path.is_symlink():
            error(
                "USAGE_ERROR",
                f"Output already exists: {path}",
                suggestion="Choose new survey and report filenames.",
                exit_code=EXIT_USAGE,
            )

    try:
        codecs.lookup(encoding)
    except LookupError as exc:
        error(
            "USAGE_ERROR",
            str(exc),
            suggestion="Choose a valid --encoding.",
            exit_code=EXIT_USAGE,
        )
    try:
        graphics = {}
        for reference, path in graphic_paths:
            match = re.fullmatch(r"(IM_[A-Za-z0-9]+)(?:@([0-9]+))?", reference)
            if match:
                image_id, version = match.groups()
                key = (image_id, version) if version else image_id
            elif re.fullmatch(r"F_[A-Za-z0-9]+", reference):
                key = reference
            elif re.fullmatch(r'https?://[A-Za-z0-9.-]+/[^\s<>"{}]+', reference, re.I):
                key = reference
            else:
                error("USAGE_ERROR", f"Invalid graphic reference {reference!r}.", exit_code=EXIT_USAGE)
            if key in graphics:
                error("USAGE_ERROR", f"Duplicate graphic reference {reference!r}.", exit_code=EXIT_USAGE)
            if reference.startswith("F_"):
                # Respondents receive the file itself. Skip document text extraction.
                graphics[key] = FileStore(str(path), extracted_text="")
            else:
                graphics[key] = FileStore(str(path))
        bindings = {local: (path, donor) for local, path, donor in library_sources}
        if len(bindings) != len(library_sources):
            raise ValueError("Supply each local library block only once")
        report = import_qsf(
            source,
            library_blocks=bindings or None,
            encoding=encoding,
            graphics=graphics,
            media_urls=_read_mapping(media_urls, "media URLs to playback URLs") if media_urls else None,
            order_evidence=order_evidence,
            apply_order_evidence=apply_order_evidence,
            choice_layouts=_read_mapping(choice_layouts, "QIDs to choice layouts") if choice_layouts else None,
            scale_total_evidence=scale_total_evidence,
            apply_scale_total_evidence=apply_scale_total_evidence,
            scale_totals=_read_mapping(scale_totals, "question IDs to total decisions") if scale_totals else None,
            slider_sources=_read_mapping(slider_sources, "missing slider IDs to bindings") if slider_sources else None,
            country_code_replacements=(
                _read_mapping(country_code_replacements, "flow IDs to country code replacements")
                if country_code_replacements else None
            ),
            admission_displays=_read_mapping(admission_displays, "draw IDs to confirmed external display records")
            if admission_displays else None,
            arm_formula_repairs=_read_mapping(arm_formula_repairs, "flow IDs to confirmed formula corrections")
            if arm_formula_repairs else None,
            restored_screens=_read_mapping(restored_screens, "flow IDs to confirmed screens")
            if restored_screens else None,
            empty_branch_conditions=(
                _read_mapping(empty_branch_conditions, "flow IDs to empty branch conditions")
                if empty_branch_conditions else None
            ),
            completion_messages=json.loads(completion_messages.read_text(encoding="utf-8")) if completion_messages else None,
            allocation_scope=allocation_scope,
            quota_exit_priority=quota_exit_priority or None,
            completion_model=completion_model,
            quota_references=_read_mapping(quota_references, "missing quota IDs to replacement counters")
            if quota_references else None,
            quota_membership=_read_mapping(quota_membership, "quota IDs to membership decisions")
            if quota_membership else None,
            time_zone=time_zone,
            include_archived_questions=include_archived_questions,
        )
    except FileNotFoundError as exc:
        error("FILE_NOT_FOUND", str(exc), exit_code=EXIT_NOT_FOUND)
    except URLError as exc:
        error("REMOTE_ERROR", f"Could not download QSF: {exc}", exit_code=EXIT_REMOTE)
    except json.JSONDecodeError as exc:
        error(
            "INVALID_JSON",
            str(exc),
            suggestion="Provide a Qualtrics QSF JSON export.",
            exit_code=EXIT_USAGE,
        )
    except UnicodeError as exc:
        error(
            "USAGE_ERROR",
            str(exc),
            suggestion="Check --encoding against the QSF export.",
            exit_code=EXIT_USAGE,
        )
    except OSError as exc:
        error("QSF_READ_ERROR", str(exc), exit_code=EXIT_ERROR)
    except Exception as exc:
        error(
            "QSF_IMPORT_ERROR",
            str(exc),
            suggestion="Check the QSF structure and supported importer features.",
            exit_code=EXIT_VALIDATION,
        )

    from edsl.surveys.in_page_conditions import choice_sources

    diagnostic_count = len(report.diagnostics)
    if report.archived_questions is not None:
        diagnostic_count += len(report.archived_questions.diagnostics)
    review_required = bool(diagnostic_count)
    summary = {
        "response_ids": [a for a in report.assignments if a.get("kind") == "response_id"],
        "unselected_matrix_rows": [
            {"qid": row["qid"], "flow_id": row["flow_id"], **row["unselected_matrix_rows"]}
            for row in report.questions if row.get("unselected_matrix_rows")
        ],
        "matrix_entry_forms": [
            {"qid": row["qid"], "flow_id": row["flow_id"], **row["matrix_entry_form"]}
            for row in report.questions if row.get("matrix_entry_form")
        ],
        "form_choices": [
            {"qid": row["qid"], "flow_id": row["flow_id"], **row["form_choices"]}
            for row in report.questions if row.get("form_choices")
        ],
        "selected_checkbox_rows": [
            {"qid": row["qid"], "flow_id": row["flow_id"], **row["selected_checkbox_rows"]}
            for row in report.questions if row.get("selected_checkbox_rows")
        ],
        "entered_form_rows": [
            {"qid": row["qid"], "flow_id": row["flow_id"], **row["entered_form_rows"]}
            for row in report.questions if row.get("entered_form_rows")
        ],
        "required_form_fields": [
            {"qid": row["qid"], "fields": row["required_form_fields"]}
            for row in report.questions if row.get("required_form_fields")
        ],
        "choice_group_reversals": [
            p for p in report.assignments if p.get("kind") == "choice_group_reversal"
        ],
        "displayed_choice_loops": [
            {"block_id": p["block_id"], "flow_id": p["flow_id"],
             **p["displayed_choice"], "rows": list(p["rows"])}
            for p in report.assignments if p.get("displayed_choice")
        ],
        "cell_followups": [
            {"qid": row["qid"], "target": row["edsl_names"][0], "archived": archived,
             **row["cell_followup"]}
            for archived, package in ((False, report), (True, report.archived_questions))
            if package for row in package.questions if row.get("cell_followup")
        ],
        "carried_matrix_rows": [
            {"qid": row["qid"], **row["carried_matrix_rows"]}
            for row in report.questions if row.get("carried_matrix_rows")
        ],
        "question_count": len(report.survey.questions),
        "ordinal_groups": [
            a for a in report.assignments
            if a.get("kind") in ("ordinal_fields", "ordinal_result", "trial_position")
        ],
        "counter_pages": [a for a in report.assignments if a.get("kind") == "counter_pages"],
        "matrix_displays": [
            {"qid": row["qid"], "flow_id": row["flow_id"], "heading": row["edsl_names"][0],
             **row["matrix_display"]}
            for row in report.questions if row.get("matrix_display")
        ],
        "bipolar_matrices": [
            {"qid": row["qid"], "question": name, "archived": bank is not report}
            for bank in (report, report.archived_questions) if bank is not None
            for row in bank.questions for name in row["edsl_names"]
            if bank.matrix_settings.get(name, {}).get("format", {}).get("type") == "bipolar"
        ],
        "matrix_carousels": [
            {"qid": row["qid"], "question": name, **report.matrix_settings[name]["format"]}
            for row in report.questions for name in row["edsl_names"]
            if report.matrix_settings.get(name, {}).get("format", {}).get("type") == "carousel"
        ],
        "redundant_choice_pipes": [
            {"flow_id": row["flow_id"], "qid": row["qid"], **row["redundant_choice_pipe"]}
            for row in report.questions if row.get("redundant_choice_pipe")
        ],
        "blank_entry_pipes": [
            {"flow_id": row["flow_id"], "qid": row["qid"], "sources": row["blank_entry_pipes"]}
            for row in report.questions if row.get("blank_entry_pipes")
        ],
        "deleted_entry_pipes": [
            {"flow_id": row["flow_id"], "qid": row["qid"], "choices": row["deleted_entry_pipes"]}
            for row in report.questions if row.get("deleted_entry_pipes")
        ],
        "excluded_entry_pipes": [
            {"flow_id": row["flow_id"], "qid": row["qid"], **row["excluded_entry_pipe"]}
            for row in report.questions if row.get("excluded_entry_pipe")
        ],
        "recovered_entry_pipes": [
            {"flow_id": row["flow_id"], "qid": row["qid"], **row["recovered_entry_pipe"]}
            for row in report.questions if row.get("recovered_entry_pipe")
        ],
        "recovered_page_tests": [
            {"flow_id": row["flow_id"], "qid": row["qid"], **test}
            for row in report.questions for test in row.get("recovered_page_tests", ())
        ],
        "in_page_sources": {
            name: list(dict.fromkeys(choice_sources(test)))
            for name, test in report.in_page_conditions.items()
        },
        "diagnostic_count": diagnostic_count,
        "requires_review": review_required,
        "paired_branch_operands": [
            a for a in report.assignments if a.get("kind") == "paired_branch_operand"
        ],
        "inactive_branch_sources": report.inactive_branch_sources,
        "library_blocks": report.library_blocks,
        "choice_layouts": report.choice_layouts,
        "order_evidence": report.order_evidence,
        "applied_order_evidence": report.applied_order_evidence,
        "proposed_choice_layouts": report.proposed_choice_layouts,
        "inferred_card_shuffles": report.inferred_card_shuffles,
        "inferred_option_orders": report.inferred_option_orders,
        "inferred_scale_shuffles": report.inferred_scale_shuffles,
        "inferred_matrix_orders": report.inferred_matrix_orders,
        "inferred_slider_shuffles": report.inferred_slider_shuffles,
        "scale_totals": report.scale_totals,
        "scale_total_evidence": report.scale_total_evidence,
        "applied_scale_total_evidence": report.applied_scale_total_evidence,
        "video_bindings": report.video_bindings,
        "slider_sources": report.slider_sources,
        "country_code_replacements": report.country_code_replacements,
        "admission_displays": report.admission_displays,
        "arm_formula_repairs": report.arm_formula_repairs,
        "restored_screens": report.restored_screens,
        "empty_branch_conditions": report.empty_branch_conditions,
        "text_prefills": {
            name: entry["initial_text"] for name, entry in report.preselected_choices.items()
            if "initial_text" in entry
        },
        "video_editor_drafts": [d.source_id for d in report.diagnostics if d.feature == "VideoEditorDraft"],
        "unresolved_video_players": [
            d.source_id for d in report.diagnostics if d.feature == "UnresolvedVideoPlayer"
        ],
        "completion_code_providers": report.completion_code_providers,
        "youtube_videos": {
            name: entry["youtube_video"] for name, entry in report.video_settings.items()
            if "youtube_video" in entry
        },
        "loop_media_players": [
            dict(flow_id=row["flow_id"], block_id=row["block_id"], loop_row=row["loop_row"],
                 qid=row["qid"], question=name)
            for row in report.questions if "loop_row" in row
            for name in row["edsl_names"] if "media_player" in report.video_settings.get(name, {})
        ],
        "media_players": {
            name: entry["media_player"] for name, entry in report.video_settings.items()
            if "media_player" in entry
        },
        "repeated_choice_ids": report.repeated_choice_ids,
        "renumbered_radios": [a for a in report.assignments if a.get("kind") == "renumbered_radio"],
        "empty_branches": [a["flow_id"] for a in report.assignments if a.get("kind") == "empty_branch"],
        "inactive_field_draws": report.inactive_field_draws,
        "inactive_display_sources": report.inactive_display_sources,
        "inactive_quotas": report.inactive_quotas,
        "quota_references": report.quota_references,
        "inferred_quota_references": report.inferred_quota_references,
        "quota_membership": report.quota_membership,
        "inferred_quota_membership": report.inferred_quota_membership,
        "quota_exit_conflicts": report.quota_exit_conflicts,
        "excluded_question_placements": report.excluded_question_placements,
        "inactive_choices": report.inactive_choices,
        "inactive_regions": report.inactive_regions,
        "slider_alternatives": report.slider_alternatives,
        "block_question_reviews": [
            {"flow_id": a["flow_id"], "question_reviews": a["question_reviews"]}
            for a in report.assignments if a.get("kind") == "block_order" and a.get("question_reviews")
        ],
        "dependent_shuffles": [
            {"block_id": a["source_id"], "flow_id": a["flow_id"], **a["dependent_pages"]}
            for a in report.assignments if a.get("dependent_pages")
        ],
        "recovered_question_orders": [
            {"block_id": a["source_id"], "flow_id": a["flow_id"], **a["recovered_slots"]}
            for a in report.assignments if a.get("recovered_slots")
        ],
        "appended_choices": [
            a for a in report.assignments if a.get("kind") == "appended_choices"
        ],
        "entry_selection_fields": report.entry_selection_fields,
        "response_quality_fields": report.response_quality_fields,
        "response_quality_options": {
            key: option for a in report.assignments
            for key, option in a.get("survey_options", {}).items()
        },
        "after_end_flow_ids": report.after_end_flow_ids,
        "country_code_field": report.country_code_field,
        "device_types_field": report.device_types_field,
        "location_maps": report.location_maps,
        "country_name_checks": report.country_name_checks,
        "start_date": report.start_date,
        "country_branch_fields": report.country_branch_fields,
        "unkeyed_exit_messages": [
            {"scope": e["completion_scope"], "flow_id": e["flow_id"],
             "supplied": e.get("completion_text") is not None}
            for e in report.flow_endings if e.get("completion_scope")
        ],
        "completion_messages_to_review": [
            {"flow_id": e["flow_id"], "question": e["question"]}
            for e in report.flow_endings if e.get("review_message")
        ],
        "redirects_to_review": [
            {"flow_id": e["flow_id"], "question": e["question"]}
            for e in report.flow_endings if e.get("review_redirect")
        ],
        "score_draw_steps": [
            {"flow_id": step["flow_id"], "scores": step["fields"], "draws": draws}
            for step in report.assignments if step.get("kind") == "score_field_write"
            if (draws := {
                a["field"]: a["question"] for a in report.assignments
                if a.get("kind") == "random_integer" and a["flow_id"] == step["flow_id"]
            })
        ],
        "score_fields": [
            {"flow_id": a["flow_id"], "fields": a["fields"]}
            for a in report.assignments if a.get("kind") == "score_field_write"
        ],
        "inferred_duration_screens": [
            a for a in report.assignments if a.get("kind") == "inferred_duration_screen"
        ],
        "inferred_country_screens": report.inferred_country_screens,
        "repeated_followups": [a for a in report.assignments if a.get("kind") == "repeated_followup"],
        "branch_followups": [
            a for a in report.assignments if a.get("kind") == "branch_followup"
        ],
        "grouped_integers": [
            a for a in report.assignments if a.get("kind") == "random_integer" and "group_flow_id" in a
        ],
        "rotation_scores": [
            a for a in report.assignments if a.get("kind") == "score_field_write" and ("rotation_inputs" in a or "score_parts" in a)
        ],
        "score_visits": [
            a for a in report.assignments if a.get("kind") == "score_field_write" and "visit_flow_id" in a
        ],
        "choice_keys": [a for a in report.assignments if a.get("kind") == "choice_keys"],
        "moderated_text": [a for a in report.assignments if a.get("kind") == "moderated_text"],
        "service_inputs": [
            a for a in report.assignments if a.get("kind") == "service_scenario_input"
        ],
        "location_inputs": {
            a["source"]: a["scenario_field"] for a in report.assignments
            if a.get("kind") == "location_input"
        },
        "recipient_inputs": {
            key: name for a in report.assignments
            if a.get("kind") == "recipient_scenario_input"
            for key, name in a["fields"].items()
        },
        "matrix_column_keys": {
            q.question_name: list(q.column_labels) for q in report.survey.questions
            if q.question_type in ("matrix", "checkbox_matrix") and q.column_labels
        },
        "matrix_column_limits": {
            q.question_name: q.column_limits for q in report.survey.questions
            if q.question_type == "checkbox_matrix" and q.column_limits
        },
        "exclusive_matrix_options": {
            q.question_name: q.exclusive_options for q in report.survey.questions
            if q.question_type == "checkbox_matrix" and q.exclusive_options
        },
        "matrix_jumps": [
            s for s in report.skips
            if s.get("source_item") and report.survey[s["source_item"]].question_type in ("matrix", "checkbox_matrix")
        ],
        "timed_jumps": [s for s in report.skips if s.get("timer_companion")],
        "deferred_jumps": [s for s in report.skips if s.get("after_check")],
        "recipient_copies": [a for a in report.assignments if a.get("kind") == "recipient_copy"],
        "recipient_differences": [
            a for a in report.assignments if a.get("kind") == "recipient_difference_write"
        ],
        "recipient_remainders": [
            a for a in report.assignments if a.get("kind") == "recipient_remainder_write"
        ],
        "numeric_recipient_inputs": {
            key: name for a in report.assignments
            if a.get("kind") == "numeric_recipient_input"
            for key, name in a["fields"].items()
        },
        "pre_branch_inputs": [
            a for a in report.assignments if a.get("kind") == "pre_branch_scenario_input"
        ],
        "pre_draw_inputs": [
            a for a in report.assignments if a.get("kind") == "pre_draw_scenario_input"
        ],
        "rounded_draws": [a for a in report.assignments if a.get("kind") == "rounded_draw"],
        "contact_inputs": {
            key: name for a in report.assignments
            if a.get("kind") == "contact_scenario_input"
            for key, name in a["fields"].items()
        },
        "similar_contact_fields": {
            key: candidates for a in report.assignments
            if a.get("kind") == "contact_scenario_input"
            for key, candidates in a.get("similar_fields", {}).items()
        },
        "distinct_spellings": {
            key: assigned for a in report.assignments
            for key, assigned in a.get("distinct_spellings", {}).items()
        },
        "panel_lookups": [a for a in report.assignments if a.get("kind") == "panel_lookup"],
        "panel_sections": [a for a in report.assignments if a.get("kind") == "panel_section"],
        "missing_library_blocks": sorted({
            d.source_id for d in report.diagnostics if d.feature == "LibraryBlock"
        }),
        "missing_library_surveys": sorted({
            d.source_id for d in report.diagnostics if d.feature == "LibrarySurvey" and d.source_id
        }),
        "adjacent_field_branches": [
            a for a in report.assignments if a.get("kind") == "adjacent_field_branch"
        ],
        "sampled_page_shuffles": [
            {key: a[key] for key in (
                "kind", "flow_id", "source_id", "question", "draw",
                "alternatives", "companion_order", "slot_pages", "sample_size", "page_questions",
            ) if key in a}
            for a in report.assignments if "companion_order" in a
        ],
        "placement_shuffles": [
            {key: a[key] for key in ("flow_id", "source_id", "source_placements", "questions")}
            for a in report.assignments if "source_placements" in a
        ],
        "inactive_essay_orders": [
            a for a in report.assignments if a.get("kind") == "inactive_essay_order"
        ],
        "exit_writes": [
            a for a in report.assignments if a.get("kind") == "exit_literal_write"
        ],
        "arm_writes": [
            a for a in report.assignments
            if a.get("kind") == "conditional_literal_write" and "arm_flow_id" in a
        ],
        "sequential_writes": [
            a for a in report.assignments if a.get("kind") == "literal_write" and "entry_count" in a
        ],
        "shuffled_literal_writes": [
            a for a in report.assignments if a.get("kind") == "shuffled_literal_write"
        ],
        "field_shuffles": [
            {
                **{key: a[key] for key in (
                    "flow_id", "write_order", "fields", "last_writer_field", "eligibility", "fallback_fields"
                ) if key in a},
                "written_fields": {child: list(row) for child, row in a["writes"].items()},
            }
            for a in report.assignments
            if "write_order" in a and "writes" in a
        ],
        "uniform_block_assignments": [
            a for a in report.assignments if a.get("kind") == "uniform_block_assignment"
        ],
        "shuffled_treatments": [
            {key: a[key] for key in ("flow_id", "name", "treatment_sections")}
            for a in report.assignments if "treatment_sections" in a
        ],
        "matrix_row_pools": [
            a for a in report.assignments if a.get("kind") == "uniform_matrix_subset"
        ],
        "slider_row_pools": [
            a for a in report.assignments if a.get("kind") in ("uniform_slider_subset", "hidden_slider_rows")
        ],
        "uniform_eligible_subsets": [
            a for a in report.assignments if a.get("kind") == "uniform_eligible_subset"
        ],
        "allocations": [
            a
            for a in report.assignments
            if "state_id" in a and "respondent_id_field" in a
        ],
        "report": {"path": str(report_path), "format": "json"},
    }
    from edsl.skills.randomization import guide_command as _guide_command
    from .surveys import QUOTA_GUIDE, _answer_piping_guidance, _randomization_guides

    if summary["service_inputs"]:
        summary["service_input_guide"] = "ep skills show edsl-surveys --reference references/qualtrics-migration.md"
    if summary["matrix_row_pools"] or summary["slider_row_pools"] or any(
        a.get("kind") in ("balanced_slider_subset", "balanced_matrix_subset") for a in summary["allocations"]
    ):
        summary["row_sample_guide"] = "ep skills show edsl-surveys --reference references/qualtrics-migration.md"
    discard = [e["question"] for e in report.flow_endings if e.get("discard_response")]
    if discard:
        summary["discard_on_exit"] = discard
        summary["discard_guide"] = "ep skills show edsl-human-survey --reference references/discard-on-exit.md"
    if summary["score_fields"] or summary["redirects_to_review"]:
        summary["score_exit_guide"] = "ep skills show edsl-surveys --reference references/score-based-exits.md"
    batches = [a for a in report.assignments if a.get("kind") == "arm_calculation"]
    if batches:
        summary["arm_calculations"] = batches
    invalid = [{"flow_id": d.source_id, "reason": d.message}
               for d in report.diagnostics if d.feature == "ArmCalculation"]
    if invalid:
        summary["arm_calculation_reviews"] = invalid
    calculations = [
        a for a in report.assignments if a.get("kind") in ("arithmetic_write", "image_calculation")
    ]
    if calculations:
        summary["field_calculations"] = calculations
        if any(a["kind"] == "image_calculation" for a in calculations):
            summary["image_calculation_guide"] = "ep skills show edsl-surveys --reference references/image-regions.md"
        summary["field_calculation_guide"] = "ep skills show edsl-surveys --reference references/qualtrics-migration.md"
    slider_scores = [a for a in report.assignments if a.get("row_inputs")]
    if slider_scores:
        summary["slider_row_scores"] = slider_scores
    percentages = [a for a in report.assignments if a.get("score_ranges")]
    if percentages:
        summary["score_percentages"] = percentages
        summary["score_percentage_guide"] = "ep skills show edsl-surveys --reference references/score-percentages.md"
    slider_updates = [
        plan for plan in report.assignments
        if plan.get("kind") == "conditional_calculated_write"
        and any("/ChoiceNumericEntryValue/" in ref for ref in plan.get("answer_inputs", {}))
    ]
    if slider_updates:
        summary["conditional_slider_updates"] = slider_updates
        summary["conditional_slider_guide"] = (
            "ep skills show edsl-surveys --reference references/qualtrics-migration.md"
        )
    versioned = {
        field for a in report.assignments
        if a.get("kind") == "score_field_write" and a.get("result_type") == "text"
        for field in a["fields"]
    }
    if versioned:
        summary["score_replacements"] = [
            {**a, "fields": {k: v for k, v in a["fields"].items() if k in versioned}}
            for a in report.assignments
            if a.get("kind") in ("conditional_literal_write", "conditional_calculated_write")
            and versioned.intersection(a["fields"])
        ]
        summary["score_replacement_guide"] = "ep skills show edsl-surveys --reference references/score-snapshots.md"
    keyed = {
        item.question_name: item.write_in_options for item in report.survey.questions
        if item.question_type == "multiple_choice_with_other" and item.option_labels
    }
    if keyed:
        summary["keyed_write_ins"] = keyed
    incoming = {
        field: name for plan in report.assignments if plan.get("kind") == "recipient_scenario_input"
        for field, name in plan["fields"].items()
    }
    replacements = [
        {"field": field, "initial": incoming[field], "replacement": name,
         "branch_flow_id": plan["branch_flow_id"]}
        for plan in report.assignments
        if plan.get("kind") in ("conditional_literal_write", "conditional_piped_write")
        for field, name in plan.get("fields", {}).items() if field in incoming
    ]
    copies = [
        {key: plan[key] for key in ("flow_id", "branch_flow_id", "fields", "answer_inputs")}
        for plan in report.assignments if plan.get("kind") == "conditional_piped_write"
        and plan.get("answer_inputs")
    ]
    if copies:
        summary["branch_answer_copies"] = copies
    slots = {
        plan["target"]: {"qid": plan["source_id"], "choice_ids": list(plan["conditions"])}
        for plan in report.assignments if plan.get("kind") == "conditional_choice_slots"
    }
    if slots:
        summary["conditional_choice_slots"] = slots
    if replacements:
        summary["replaced_recipient_inputs"] = replacements
    for prefix, bank in (("", report), ("archived_", report.archived_questions)):
        if bank is None:
            continue
        ratings = {
            row["edsl_names"][0]: {"qid": row["qid"], **row["region_ratings"]}
            for row in bank.questions if row.get("region_ratings")
        }
        if ratings:
            summary[prefix + "region_ratings"] = ratings
        highlights = {
            row["edsl_names"][0]: {"qid": row["qid"], **row["text_highlight"]}
            for row in bank.questions if row.get("text_highlight")
        }
        if highlights:
            summary[prefix + "text_highlights"] = highlights
            summary["text_highlight_guide"] = "ep skills show edsl-surveys --reference references/text-highlights.md"
        records = (
            [row for package in bank.timed_blocks.values() for row in package.page_timers]
            if prefix else bank.page_timers
        )
        if prefix:
            templates = {**bank.timer_templates, **bank.unplaced_timer_templates}
            records.extend({"qid": qid, **timer} for qid, timer in templates.items())
            clocks = {qid: t["clock_input"] for qid, t in templates.items() if "clock_input" in t}
            if clocks:
                summary["archived_timer_clocks"] = clocks
        presence = {
            row["qid"]: {"metrics": row["presence_metrics"], "field": row["timer"]["page_submit_field"]}
            for row in records if row.get("presence_metrics")
        }
        if presence:
            summary[prefix + "timer_presence"] = presence
        conditional = {
            row["timer"]["key"]: row["timer"]["when_served"]
            for row in records if row.get("timer", {}).get("when_served")
        }
        if conditional:
            summary[prefix + "conditional_page_timers"] = conditional
        controls = {
            row["timer"]["key"]: row["timer"]["when_none_served"]
            for row in records if row.get("timer", {}).get("when_none_served")
        }
        if controls:
            summary[prefix + "control_page_timers"] = controls
        defaults = {row["qid"]: row["visibility_default"] for row in records if "visibility_default" in row}
        if defaults:
            summary[prefix + "timer_visibility_defaults"] = defaults
        if prefix:
            inputs = [
                {key: row[key] for key in ("qid", "block_id", "prior_answers", "choice_history") if key in row}
                for package in bank.timed_blocks.values() for row in package.page_timers
                if row.get("prior_answers") or row.get("choice_history")
            ]
            if inputs:
                summary["archived_timer_inputs"] = inputs
            inactive = [
                {"block_id": block_id, **choice}
                for block_id, package in bank.timed_blocks.items()
                for choice in package.inactive_choices
            ]
            if inactive:
                summary["archived_timer_inactive_choices"] = inactive
            drafts = [
                {key: row[key] for key in ("qid", "edsl_names", "editor_passage")}
                for row in bank.questions if row.get("editor_passage")
            ]
            if drafts:
                summary["archived_editor_passages"] = drafts
            objects = [
                {"qid": row["qid"], "question": name, "locations": row["locations"],
                 **row["archived_flash_object"]}
                for row in bank.questions if row.get("archived_flash_object") for name in row["edsl_names"]
            ]
            if objects:
                summary["archived_flash_objects"] = objects
            archived_checks = {
                key: block.country_name_checks for key, block in bank.timed_blocks.items()
                if block.country_name_checks
            }
            if archived_checks:
                summary["archived_country_name_checks"] = archived_checks
            summary["archived_video_urls"] = {
                name: row["archived_video_url"] for row in bank.questions
                if row.get("archived_video_url") for name in row["edsl_names"]
            }
        spacers = [
            {k: row[k] for k in ("qid", "edsl_names", "flow_id", "locations") if k in row}
            for row in bank.questions if row.get("spacer")
        ]
        if spacers:
            summary[prefix + "spacers"] = spacers
        shuffled_write_ins = {}
        for name in bank.survey.questions_to_randomize or ():
            item = bank.survey[name]
            if item.question_type not in ("multiple_choice_with_other", "checkbox_with_other"):
                continue
            modes = item.write_in_options or {
                item.other_option_text: getattr(item, "inline_other", None) or "optional"
            }
            shuffled_write_ins[name] = {
                "fields": modes,
                "pinned": [label for label in (bank.survey.options_to_pin or {}).get(name, []) if label in modes],
            }
        if shuffled_write_ins:
            summary[prefix + "shuffled_write_ins"] = shuffled_write_ins
        drafts = [name for name, mapping in bank.group_ranks.items() if mapping.alternate_prompt]
        if drafts:
            summary[prefix + "group_rank_drafts"] = drafts
        for key, attr in (
            ("ranked_write_ins", "write_in_options"),
            ("initial_groups", "initial_groups"),
            ("required_matches", "required_matches"),
        ):
            values = {
                name: getattr(bank.survey[name], attr) for name in bank.group_ranks
                if getattr(bank.survey[name], attr)
            }
            if values:
                summary[prefix + key] = values
                summary["group_rank_guide"] = "ep skills show edsl-surveys --reference references/group-rank.md"
    image_cards = {
        q.question_name: q.choice_images for q in report.survey.questions
        if q.question_type == "group_rank" and q.choice_images
    }
    if image_cards:
        summary["choice_images"] = image_cards
    picture_options = {
        q.question_name: q.option_content for q in report.survey.questions
        if getattr(q, "option_content", None)
    }
    if picture_options:
        summary["option_content"] = picture_options
        numeric = {}
        for name, bank in picture_options.items():
            for key, parts in bank.items():
                sources = [p["numeric_answer"] for p in parts if isinstance(p, dict) and "numeric_answer" in p]
                if sources:
                    numeric.setdefault(name, {})[key] = sources
        if numeric:
            summary["numeric_option_answers"] = numeric
    if report.browser_metadata:
        summary["browser_metadata"] = report.browser_metadata
    agents = {
        row["qid"]: row["capture"]["user_agent_field"] for row in report.browser_metadata
        if row.get("capture", {}).get("user_agent_field")
    }
    if agents:
        summary["user_agent_fields"] = agents
    inactive = [a for a in report.assignments
                if a.get("kind") == "uniform_page_sample" and a.get("inactive_timer")]
    if inactive:
        summary["inactive_timer_draws"] = inactive
    samples = {}
    for plan in report.assignments:
        if plan.get("kind") == "balanced_page_sample":
            samples.setdefault(plan["source_id"], []).append(plan)
    shared = {
        key: {"state_id": visits[0]["state_id"], "questions": [v["question"] for v in visits]}
        for key, visits in samples.items()
        if len(visits) > 1 and len({v["state_id"] for v in visits}) == 1
    }
    if shared:
        summary["shared_page_allocators"] = shared
    memberships = {
        a["flow_id"]: a["fields"] for a in summary["allocations"]
        if a.get("kind") == "balanced_block_subset" and a.get("fields")
    }
    if memberships:
        summary["group_membership_fields"] = memberships
        by_question = {
            p["question"]: p["flow_id"] for p in report.assignments
            if p.get("question") and p.get("flow_id") and p.get("kind") == "balanced_allocation"
        }
        nested = {}
        for allocation in summary["allocations"]:
            if allocation.get("flow_id") not in memberships:
                continue
            for arm in allocation["alternatives"]:
                local = [by_question[q] for q in arm["questions"] if q in by_question]
                if local:
                    nested.setdefault(allocation["flow_id"], {})[arm["flow_id"]] = local
        if nested:
            summary["sampled_group_draws"] = nested
    table_scales = []
    for bank, archived in ((report, False), (report.archived_questions, True)):
        if not bank or not bank.side_by_side:
            continue
        for row in bank.questions:
            for name in row["edsl_names"]:
                scale = bank.side_by_side.get(name)
                if scale and "column_id" in scale:
                    table_scales.append(dict(
                        qid=row["qid"], question=name, archived=archived,
                        column_qid=scale["qid"], rows=scale["rows"], choices=scale["choices"],
                        recodes=scale["recodes"], row_text_questions=row.get("row_text_questions", {}),
                        archived_row_translations=row.get("archived_row_translations", {}),
                    ))
    if table_scales:
        summary["table_scales"] = table_scales
    graded = [
        dict(row, score_categories=report.side_by_side[row["question"]]["score_categories"])
        for row in table_scales if not row["archived"]
        and report.side_by_side[row["question"]].get("score_categories")
    ]
    if graded:
        summary["graded_tables"] = graded
    exports = [a for a in report.assignments if a.get("kind") == "score_field_write" and a.get("export_fields")]
    if exports:
        summary["score_exports"] = exports
    summary.update(_answer_piping_guidance(report.survey))
    if (report.humanize_schema or {}).get("survey", {}).get("show_response_summary"):
        summary["show_response_summary"] = True
    for key in ("response_reviews", "response_summary_on_exit"):
        if value := (report.humanize_schema or {}).get("survey", {}).get(key):
            summary[key] = value
    missing = [step["flow_id"] for step in report.flow_endings if step.get("confirmation_missing")]
    if missing:
        summary["missing_confirmation_messages"] = missing
    if report.source.options.raw.get("AnonymizeResponse") == "Yes":
        summary["anonymous_link_only"] = True
        inactive = [step["flow_id"] for step in report.flow_endings if step.get("inactive_thank_you_email")]
        if inactive:
            summary["inactive_thank_you_emails"] = inactive
        summary["anonymous_link_guide"] = "ep skills show edsl-human-survey --reference references/anonymous-links.md"
    for key, bank in (("picture_tables", report), ("archived_picture_tables", report.archived_questions)):
        if bank is None:
            continue
        picture_rows = {
            q.question_name: q.item_content for q in bank.survey.questions
            if q.question_type == "matrix" and q.item_content
        }
        if picture_rows:
            summary[key.replace("picture_tables", "matrix_row_content")] = picture_rows
            summary["matrix_row_guide"] = "ep skills show edsl-surveys --reference references/matrix-rows.md"
        messages = {name: row["profile_message"] for row in bank.questions
                    if row.get("profile_message") for name in row["edsl_names"]}
        summary[key.replace("picture_tables", "profile_checkboxes")] = {
            q.question_name: {
                "rows": q.question_items, "columns": q.question_options,
                "image_fields": sorted(set(q.option_image_fields())),
                **({"exact_selections": q.exact_selections} if q.exact_selections else {}),
                **({"profile_message": messages[q.question_name]} if q.question_name in messages else {}),
            } for q in bank.survey.questions
            if q.question_type == "checkbox_matrix" and q.cell_content
        }
        conditional = {
            name: list(bank.survey[name].item_labels) for name in bank.side_by_side
            if bank.survey[name].question_type == "side_by_side"
            and isinstance(bank.survey[name].question_items, str)
        }
        if conditional:
            summary[key.replace("picture_tables", "conditional_tables")] = conditional
        dynamic_columns = {
            name: [c["key"] for c in bank.survey[name].question_columns if "{{" in c["label"]]
            for name in bank.side_by_side if bank.survey[name].question_type == "side_by_side"
        }
        if any(dynamic_columns.values()):
            summary[key.replace("picture_tables", "piped_table_headings")] = {
                name: ids for name, ids in dynamic_columns.items() if ids
            }
        shuffled = [name for name in bank.side_by_side
                    if bank.survey[name].question_type == "side_by_side"
                    and bank.survey[name].randomize_items]
        if shuffled:
            summary[key.replace("picture_tables", "shuffled_tables")] = shuffled
        tables = {
            name: list(settings.get("column_content", {}))
            for name, settings in bank.matrix_settings.items()
            if name in bank.side_by_side and "prompt_content" in settings
        }
        if tables:
            summary[key] = tables
    for prefix, bank in (("", report), ("archived_", report.archived_questions)):
        if bank is None:
            continue
        checks = [
            {"qid": row["qid"], "question_name": row["edsl_names"][0], **row["required_radio"]}
            for row in bank.questions if row.get("required_radio")
        ]
        if checks:
            summary[prefix + "required_radio_answers"] = checks
        scales = [
            {"qid": row["qid"], "flow_id": row.get("flow_id"), "rows": row["independent_scales"]}
            for row in bank.questions if row.get("independent_scales")
        ]
        pictures = [name for name, settings in bank.numeric_row_settings.items() if settings.get("prompt_content")]
        if scales:
            summary[prefix + "independent_scales"] = scales
        if pictures:
            summary[prefix + "numerical_pictures"] = pictures
        if scales or pictures:
            summary["constant_sum_guide"] = "ep skills show edsl-surveys --reference references/qualtrics-migration.md"
    form_messages = [r["qid"] for r in report.questions if r.get("form_without_fields")]
    if form_messages:
        summary["forms_without_fields"] = form_messages
        summary["passage_guide"] = "ep skills show edsl-surveys --reference references/qualtrics-migration.md"
    for key, bank in (("passage_fields", report), ("archived_passage_fields", report.archived_questions)):
        if bank is None:
            continue
        recaps = {
            name: row["budget_recap"] for row in bank.questions
            if row.get("budget_recap") for name in row["edsl_names"]
        }
        if recaps:
            summary["budget_recaps" if bank is report else "archived_budget_recaps"] = recaps
            summary["passage_guide"] = "ep skills show edsl-surveys --reference references/qualtrics-migration.md"
        columns = {
            name: row["passage_fields"] for row in bank.questions
            if row.get("passage_fields") for name in row["edsl_names"]
        }
        if columns:
            summary[key] = columns
            summary["passage_guide"] = "ep skills show edsl-surveys --reference references/qualtrics-migration.md"
    if report.archived_questions:
        deleted = {
            row["qid"]: row["deleted_rating"] for row in report.archived_questions.questions
            if row.get("deleted_rating")
        }
        if deleted:
            summary["deleted_ratings"] = deleted
    for key, bank in (("slider_value_labels", report), ("archived_slider_value_labels", report.archived_questions)):
        if bank is None:
            continue
        codes = {
            name: {str(code): label for code, label in enumerate(fmt["labels"], int(fmt["min"]))}
            for name, control in bank.slider_settings.items()
            if (fmt := control["format"]).get("use_value_labels")
        }
        if codes:
            summary[key] = codes
            summary["slider_value_guide"] = "ep skills show edsl-human-survey --reference references/slider-values.md"
    for key, bank in (("inline_maps", report), ("archived_inline_maps", report.archived_questions)):
        if bank is None:
            continue
        maps = [name for row in bank.questions if row.get("image_text_position") == "inline"
                for name in row["edsl_names"]]
        if maps:
            summary[key] = maps
            summary["image_region_guide"] = "ep skills show edsl-surveys --reference references/image-regions.md"
    for key, bank in (("vertical_ratings", report), ("archived_vertical_ratings", report.archived_questions)):
        if bank is None:
            continue
        bars = {
            name: {field: control["format"][field] for field in ("appearance", "min", "max")}
            for name, control in bank.slider_settings.items()
            if control["format"].get("appearance") in ("vertical_bar", "stacked_bar")
        }
        if bars:
            summary[key] = bars
            summary["vertical_rating_guide"] = "ep skills show edsl-human-survey --reference references/vertical-ratings.md"
    for key, bank in (("slider_ticks", report), ("archived_slider_ticks", report.archived_questions)):
        if bank is None:
            continue
        captions = {}
        for name, control in bank.slider_settings.items():
            labels = control["format"].get("labels", [])
            files = {
                str(i): label[0]["field"] for i, label in enumerate(labels, start=1)
                if isinstance(label, list) and len(label) == 1 and isinstance(label[0], dict)
                and label[0].get("tag") == "img"
            }
            question = bank.survey[name]
            if files or getattr(question, "scale_labels", None):
                captions[name] = {
                    "positions": len(labels), "pictures": files,
                    "inputs": sorted(question.detailed_parameters),
                }
        if captions:
            summary[key.replace("_ticks", "_captions")] = captions
        ticks = {
            name: control["format"]["tick_values"]
            for name, control in bank.slider_settings.items()
            if control["format"].get("tick_values")
        }
        if ticks:
            summary[key] = ticks
            summary["slider_tick_guide"] = "ep skills show edsl-human-survey --reference references/slider-ticks.md"
    stars = {
        name: int(control["format"]["max"])
        for name, control in report.slider_settings.items()
        if control["format"].get("appearance") == "stars"
    }
    if stars:
        summary["star_ratings"] = stars
        summary["star_rating_guide"] = "ep skills show edsl-human-survey --reference references/star-ratings.md"
    for key, bank in (("reading_passages", report), ("archived_reading_passages", report.archived_questions)):
        if bank is None:
            continue
        passages = {}
        for name, nodes in bank.message_prompts.items():
            if bank.survey[name].question_type != "survey_message":
                continue
            pending = list(nodes)
            counts = {"links": 0, "pictures": 0}
            while pending:
                part = pending.pop()
                if isinstance(part, dict):
                    if part["tag"] in ("img", "a"):
                        counts["pictures" if part["tag"] == "img" else "links"] += 1
                    pending.extend(part.get("children", []))
            if any(counts.values()):
                passages[name] = counts
        if passages:
            summary[key] = passages
            summary["passage_guide"] = "ep skills show edsl-surveys --reference references/qualtrics-migration.md"
    starts = [
        {key: record[key] for key in ("qid", "flow_id", "midpoint_keyboard_starts")}
        for record in report.questions if record.get("midpoint_keyboard_starts")
    ]
    if starts:
        summary["midpoint_keyboard_starts"] = starts
        summary["slider_start_guide"] = "ep skills show edsl-human-survey --reference references/slider-starts.md"
    budgets = [
        {key: record[key] for key in ("qid", "flow_id", "budget_cells")}
        for record in report.questions if record.get("budget_cells")
    ]
    if budgets:
        summary["budget_guide"] = "ep skills show edsl-surveys --reference references/matrix-budgets.md"
        summary["budget_cells"] = budgets
    instructions = [a for a in report.assignments if a.get("kind") == "navigation_message"]
    if instructions:
        summary["navigation_messages"] = instructions
    unused = [a for a in report.assignments if a.get("kind") == "hot_spot_labels"]
    if unused:
        summary["hot_spot_labels"] = unused
    endpoints = [a for a in report.assignments if a.get("kind") == "best_worst"]
    if endpoints:
        summary["best_worst"] = endpoints
    grids = [a for a in report.assignments if a.get("kind") == "rank_grid"]
    if grids:
        summary["rank_grids"] = grids
        summary["rank_grid_guide"] = "ep skills show edsl-surveys --reference references/qualtrics-migration.md"
    form_references = [
        {"qid": r["qid"], **r["recovered_form_reference"]}
        for r in report.questions if r.get("recovered_form_reference")
    ]
    if form_references:
        summary["recovered_form_references"] = form_references
    piped = [name for name, columns in report.rankings.items() if getattr(columns, "expressions", None)]
    if piped:
        summary["piped_rankings"] = piped
    calculations = [a for a in report.assignments if a.get("kind") == "budget_calculation"]
    if calculations:
        summary["budget_calculations"] = calculations
        summary["budget_calculation_guide"] = "ep skills show edsl-surveys --reference references/budget-labels.md"
    page_writes = [a for a in report.assignments if a.get("kind") == "shuffled_page_writes"]
    if page_writes:
        summary["shuffled_page_writes"] = page_writes
    positions = [a for a in report.assignments if a.get("kind") == "block_precedence"]
    if positions:
        summary["block_precedence"] = positions
    counts = [a for a in report.assignments if a.get("kind") == "numeric_row_count"]
    if counts:
        summary["numeric_row_counts"] = counts
        summary["numeric_row_count_guide"] = _guide_command("numeric-row-counts")
    references = {r["qid"]: r["graphic_file_reference"] for r in report.questions
                  if "graphic_file_reference" in r}
    if references:
        summary["graphic_file_references"] = references
    for prefix, bank in (("", report), ("archived_", report.archived_questions)):
        if bank:
            documents = {r["qid"]: r["library_document"] for r in bank.questions if "library_document" in r}
            if documents:
                summary[prefix + "library_documents"] = documents
    for key, bank in (("form_images", report), ("archived_form_images", report.archived_questions)):
        images = [{"qid": r["qid"], "rows": r["form_images"]} for r in bank.questions
                  if r.get("form_images")] if bank else []
        if images:
            summary[key] = images
    form_bounds = [
        {key: record[key] for key in ("qid", "flow_id", "form_bounds")}
        for record in report.questions if record.get("form_bounds")
    ]
    if form_bounds:
        summary["form_bounds"] = form_bounds
    searches = [a for a in report.assignments if a.get("kind") == "numeric_entry_search"]
    if searches:
        summary["numeric_entry_searches"] = searches
    rank_boxes = [
        dict(qid=r["qid"], selector=r["rank_text_boxes"], rows=r["numeric_rows"], archived=archived)
        for archived, package in ((False, report), (True, report.archived_questions))
        if package for r in package.questions if r.get("rank_text_boxes")
    ]
    if rank_boxes:
        summary["rank_text_boxes"] = rank_boxes
    pairs = report.archived_questions.carry_forward_blocks if report.archived_questions else {}
    region_counts = [
        dict(qid=row["qid"], archive_block=key, **row["hot_spot_count"])
        for key, package in [(None, report), *pairs.items()]
        for row in package.questions if row.get("hot_spot_count")
    ]
    if region_counts:
        summary["hot_spot_counts"] = region_counts
    extremes = [
        dict(qid=r["qid"], archive_block=key, **r["rank_extreme"])
        for key, package in [(None, report), *pairs.items()]
        for r in package.questions if r.get("rank_extreme")
    ]
    if extremes:
        summary["rank_extremes"] = extremes
    thresholds = [
        dict(qid=r["qid"], **r["rank_threshold"])
        for r in report.questions if r.get("rank_threshold")
    ]
    if thresholds:
        summary["rank_thresholds"] = thresholds
    selected_entries = [
        dict(qid=r["qid"], source_question=r["selected_choice_source"], archive_block=key,
             rows=r["selected_rank_entries"])
        for key, package in [(None, report), *pairs.items()]
        for r in package.questions if r.get("selected_rank_entries")
    ]
    if selected_entries:
        summary["selected_rank_entries"] = selected_entries
        summary["selected_rank_guide"] = "ep skills show edsl-surveys --reference references/sampled-options.md"
    for package, key in ((report, "numeric_rows"), (report.archived_questions, "archived_numeric_rows")):
        if not package:
            continue
        for record in package.questions:
            rows = record.get("numeric_rows")
            if not rows:
                continue
            row = {"qid": record["qid"], "numeric_rows": rows}
            if "flow_id" in record:
                row["flow_id"] = record["flow_id"]
            settings = package.numeric_row_settings
            minimum = settings[next(iter(rows.values()))]["format"].get("at_least_one_min")
            if minimum is not None:
                row["at_least_one_min"] = minimum
            row["required_choice_ids"] = [cid for cid, name in rows.items() if not settings[name]["optional"]]
            summary.setdefault(key, []).append(row)
    limits = [
        {key: record[key] for key in ("qid", "flow_id", "edsl_names", "budget_limits")}
        for record in report.questions if record.get("budget_limits")
    ]
    if limits:
        summary["budget_limits"] = limits
        summary["budget_limit_guide"] = "ep skills show edsl-surveys --reference references/budget-labels.md"
    sliders = [
        {key: record[key] for key in ("qid", "flow_id", "edsl_names", "budget_sliders")}
        for record in report.questions if record.get("budget_sliders")
    ]
    if sliders:
        summary["budget_sliders"] = sliders
        summary["budget_guide"] = "ep skills show edsl-surveys --reference references/matrix-budgets.md"
    numeric_cells = [
        {key: record[key] for key in ("qid", "flow_id", "numeric_cells")}
        for record in report.questions if record.get("numeric_cells")
    ]
    if numeric_cells:
        summary["numeric_cells"] = numeric_cells
    if "numeric_rows" in summary or "archived_numeric_rows" in summary or numeric_cells:
        summary["numeric_row_guide"] = _guide_command("numeric-rows")
    entries = [
        {key: record[key] for key in ("qid", "flow_id", "edsl_names", "row_text_questions")}
        for record in report.questions if record.get("row_text_questions")
    ]
    for kind in ("budget", "matrix"):
        matches = [
            row for row in entries
            if (report.survey[row["edsl_names"][0]].question_type == "budget") == (kind == "budget")
        ]
        if matches:
            summary[f"{kind}_row_inputs"] = matches
            summary[f"{kind}_row_guide"] = "ep skills show edsl-surveys --reference references/matrix-write-ins.md"
    loops = [a for a in report.assignments if a.get("kind") == "loop_rows"]
    if loops:
        summary["loop_rows"] = [
            {
                "flow_id": plan["flow_id"], "block_id": plan["block_id"],
                "policy": plan["policy"], "row_ids": list(plan["rows"]),
                **({"retry": plan["retry"]} if "retry" in plan else {}),
                **({"first_visit_ranges": plan["first_visit_ranges"]} if "first_visit_ranges" in plan else {}),
                **({"recovered_loop_tests": plan["recovered_loop_tests"]}
                   if "recovered_loop_tests" in plan else {}),
                "live_follow_ups": [
                    name for row in plan["rows"].values() for name in row["questions"]
                    if name in report.in_page_conditions
                ],
            }
            for plan in loops
        ]

        for kind in ("loop_feedback", "loop_prompt_fields"):
            records = [a for a in report.assignments if a.get("kind") == kind]
            if records:
                summary[kind] = records

    if report.elapsed_seconds_field:
        summary["elapsed_seconds_field"] = report.elapsed_seconds_field

    if report.quotas:
        policy = ((report.humanize_schema or {}).get("survey") or {}).get("entry_quota")
        if policy:
            summary["entry_quota"] = {
                "question": policy["question"],
                "has_closed_text": bool(policy.get("closed_text")),
                **({"all_of": policy["all_of"]} if policy.get("all_of") else {}),
            }
        summary["completion_quotas"] = [
            {key: plan[key] for key in (
                "quota_id", "subquota_id", "cell_id", "source_occurrences",
                "action", "machine", "limit", "initial_count", "checks",
                "source_public_dashboard", "contact_inputs", "recipient_versions", "hidden_qid", "counted_qid",
                "segment_versions", "terminal_matches",
                "nonmatching_endings", "record_only", "review_redirect", "question_exit_record",
                "display_only_selections", "all_of", "block_id", "alternative", "displayed_qid", "entry_qid",
                "exit_records", "moving_check", "exit_question", "question", "excluded_endings",
            ) if key in plan}
            for plan in report.quotas
        ]
        summary["quota_guide"] = QUOTA_GUIDE
        if any(p.get("terminal_matches") or "exit_question" in check or "display_page" in check
               for p in report.quotas for check in p.get("checks", [])):
            summary["multi_page_quota_guide"] = (
                "ep skills show edsl-shared-state --reference references/multi-page-quotas.md"
            )
        if summary["recipient_inputs"] or any(p.get("contact_inputs") for p in report.quotas):
            summary["recipient_quota_guide"] = (
                "ep skills show edsl-shared-state --reference references/recipient-quotas.md"
            )
        if any(p.get("moving_check") for p in report.quotas):
            summary["moving_quota_guide"] = _guide_command("moving-quotas")
        actions = {p.get("action") for p in report.quotas}
        if ("ForBranching" in actions and actions.intersection({"EndCurrentSurvey", "DontDisplaySurvey"})) or (
            report.inactive_quotas or any(p.get("record_only") for p in report.quotas)
        ):
            summary["mixed_quota_guide"] = (
                "ep skills show edsl-shared-state --reference references/mixed-quotas.md"
            )

    exposures = [
        p for p in report.assignments if p.get("kind") == "first_eligible_display"
    ]
    if exposures:
        summary["first_eligible_displays"] = exposures
    guides = _randomization_guides(
        report.survey, summary["allocations"], field_shuffles=summary["field_shuffles"]
    )
    if summary["uniform_eligible_subsets"]:
        guides.insert(0, _guide_command("numeric-draws"))
    if counts:
        guides.insert(0, summary["numeric_row_count_guide"])
    if memberships:
        command = _guide_command("nested-randomizers")
        if command not in guides:
            guides.append(command)
    moving_checks = []
    for order in report.assignments:
        if order.get("kind") != "block_order":
            continue
        owner = {name: label for label, names in order["blocks"].items() for name in names}
        for assignment in report.assignments:
            if assignment.get("kind") not in ("conditional_literal_write", "exit_literal_write"):
                continue
            blocks = {owner.get(name) for name in assignment["fields"].values()}
            if len(blocks) == 1 and None not in blocks:
                moving_checks.append(dict(assignment, order=order["name"], block=next(iter(blocks))))
    if moving_checks:
        summary["shuffled_checks"] = moving_checks
    fields_guide = _guide_command("shuffled-page-fields")
    if summary["shuffled_literal_writes"]:
        guides.insert(0, fields_guide)
    elif moving_checks and fields_guide not in guides:
        guides.append(fields_guide)
    if any(p["live_follow_ups"] for p in summary.get("loop_rows", [])):
        command = _guide_command("live-loop-rows")
        if command not in guides:
            guides.append(command)
    if (
        summary["uniform_block_assignments"] or summary["numeric_recipient_inputs"]
        or any("fields_after_blocks" in allocation for allocation in summary["allocations"])
    ):
        command = _guide_command("assigned-block-fields")
        if command not in guides:
            guides.append(command)
    slots = "ep skills show edsl-surveys --reference references/page-slots.md"
    split_sample = any(a.get("kind") == "balanced_slot_sample" for a in summary["allocations"])
    if (summary["placement_shuffles"] or split_sample) and slots not in guides:
        guides.append(slots)
    if report.start_date:
        summary["start_date_guide"] = "ep skills show edsl-human-survey --reference references/start-date.md"
    if summary["shuffled_treatments"]:
        guide = "ep skills show edsl-shared-state --reference references/independent-samples.md"
        if guide not in guides:
            guides.append(guide)
    if summary["recovered_question_orders"] or summary["dependent_shuffles"]:
        guides.append("ep skills show edsl-surveys --reference references/qualtrics-migration.md")
    if guides:
        summary["randomization_guides"] = guides
    if report.scenario_list is not None:
        summary["scenario_attachment"] = {
            "rows": len(report.scenario_list),
            "method": report.scenario_list_method,
            "source": "scenario_list in the import report",
        }
        for assignment in report.assignments:
            if assignment.get("kind") == "scenario_list" and assignment.get("randomizer"):
                summary["scenario_attachment"]["randomizer_flow_id"] = assignment["flow_id"]
                break
    # Embed URLs can contain signed credentials. Leave them in the input QSF only.
    source = report.source.to_dict()
    private_frames = set(summary["unresolved_video_players"]) | report.video_bindings.keys()
    for question in source["questions"]:
        if question["id"] in private_frames:
            question["raw_text"] = "[External video player]"
    document = {
        "format": "edsl-qsf-import-report-v1",
        "source": source,
        "choice_scoring": report.choice_scoring,
        "survey": report.survey.to_dict(),
        **_scenario_attachment(report),
        "humanize_schema": report.humanize_schema,
        "page_timers": report.page_timers,
        "flow_endings": report.flow_endings,
        "paired_branch_operands": [
            a for a in report.assignments if a.get("kind") == "paired_branch_operand"
        ],
        "inactive_branch_sources": report.inactive_branch_sources,
        "quotas": report.quotas,
        "library_blocks": report.library_blocks,
        "choice_layouts": report.choice_layouts,
        "order_evidence": report.order_evidence,
        "applied_order_evidence": report.applied_order_evidence,
        "proposed_choice_layouts": report.proposed_choice_layouts,
        "inferred_card_shuffles": report.inferred_card_shuffles,
        "inferred_option_orders": report.inferred_option_orders,
        "inferred_scale_shuffles": report.inferred_scale_shuffles,
        "inferred_matrix_orders": report.inferred_matrix_orders,
        "inferred_slider_shuffles": report.inferred_slider_shuffles,
        "scale_totals": report.scale_totals,
        "scale_total_evidence": report.scale_total_evidence,
        "applied_scale_total_evidence": report.applied_scale_total_evidence,
        "video_bindings": report.video_bindings,
        "slider_sources": report.slider_sources,
        "country_code_replacements": report.country_code_replacements,
        "admission_displays": report.admission_displays,
        "arm_formula_repairs": report.arm_formula_repairs,
        "restored_screens": report.restored_screens,
        "empty_branch_conditions": report.empty_branch_conditions,
        "repeated_choice_ids": report.repeated_choice_ids,
        "inferred_duration_screens": summary["inferred_duration_screens"],
        "inferred_country_screens": summary["inferred_country_screens"],
        "repeated_followups": summary["repeated_followups"],
        "branch_followups": summary["branch_followups"],
        "grouped_integers": summary["grouped_integers"],
        "rotation_scores": summary["rotation_scores"],
        "sequential_writes": summary["sequential_writes"],
        "renumbered_radios": summary["renumbered_radios"],
        "empty_branches": summary["empty_branches"],
        "browser_metadata": report.browser_metadata,
        "questions": report.questions,
        "side_by_side": report.side_by_side,
        "diagnostics": [asdict(item) for item in report.diagnostics],
        "group_ranks": {name: asdict(item) for name, item in report.group_ranks.items()},
        "rankings": {name: asdict(item) for name, item in report.rankings.items()},
        "checkboxes": {name: asdict(item) for name, item in report.checkboxes.items()},
        "assignments": report.assignments,
        "skips": report.skips,
        "requires_review": review_required,
        "inactive_field_draws": report.inactive_field_draws,
        "inactive_display_sources": report.inactive_display_sources,
        "inactive_quotas": report.inactive_quotas,
        "quota_references": report.quota_references,
        "inferred_quota_references": report.inferred_quota_references,
        "quota_membership": report.quota_membership,
        "inferred_quota_membership": report.inferred_quota_membership,
        "quota_exit_conflicts": report.quota_exit_conflicts,
        "excluded_question_placements": report.excluded_question_placements,
        "inactive_choices": report.inactive_choices,
        "inactive_regions": report.inactive_regions,
        "slider_alternatives": report.slider_alternatives,
        "entry_selection_fields": report.entry_selection_fields,
        "response_quality_fields": report.response_quality_fields,
        "response_quality_options": summary["response_quality_options"],
        "profile_checkboxes": summary["profile_checkboxes"],
        "matrix_column_keys": summary["matrix_column_keys"],
        "matrix_column_limits": summary["matrix_column_limits"],
        "exclusive_matrix_options": summary["exclusive_matrix_options"],
        "unselected_matrix_rows": summary["unselected_matrix_rows"],
        "matrix_entry_forms": summary["matrix_entry_forms"],
        "form_choices": summary["form_choices"],
        "selected_checkbox_rows": summary["selected_checkbox_rows"],
        "entered_form_rows": summary["entered_form_rows"],
        "required_form_fields": summary["required_form_fields"],
        "choice_group_reversals": summary["choice_group_reversals"],
        "displayed_choice_loops": summary["displayed_choice_loops"],
        "cell_followups": summary["cell_followups"],
        "carried_matrix_rows": summary["carried_matrix_rows"],
        "after_end_flow_ids": report.after_end_flow_ids,
        "country_code_field": report.country_code_field,
        "device_types_field": report.device_types_field,
        "location_maps": report.location_maps,
        "country_name_checks": report.country_name_checks,
        "start_date": report.start_date,
        "country_branch_fields": report.country_branch_fields,
    }
    for bank, key in ((report, "graphic_caption_languages"), (report.archived_questions, "archived_graphic_caption_languages")):
        if bank:
            captions = [
                dict(qid=row["qid"], question=row["edsl_names"][0], primary=info["primary"],
                     languages=sorted(info["texts"]), field=info["field"])
                for row in bank.questions if (info := row.get("graphic_caption_languages"))
            ]
            if captions:
                summary[key] = captions
    if report.archived_questions is not None:
        archive = report.archived_questions
        if archive.interaction_templates:
            summary["interaction_restoration"] = {
                qid: "restore_hot_spot" if template["QuestionType"] == "HotSpot" else "restore_group_rank"
                for qid, template in archive.interaction_templates.items()
            }
            summary["interaction_restoration_guide"] = (
                "ep skills show edsl-surveys --reference references/qualtrics-migration.md"
            )
        if archive.input_templates:
            summary["input_templates"] = sorted(archive.input_templates)
        if archive.drill_down_templates:
            summary["drill_down_templates"] = sorted(archive.drill_down_templates)
            summary["input_restoration_guide"] = (
                "ep skills show edsl-surveys --reference references/qualtrics-migration.md"
            )
        if archive.choice_copy_templates:
            from edsl.interop.qsf.choice_copy_templates import copy_inputs

            summary["choice_copy_restoration"] = {
                qid: dict(required=copy_inputs(t["followup"]), helper="restore_choice_copy")
                for qid, t in archive.choice_copy_templates.items()
            }
        if archive.rank_threshold_templates:
            summary["rank_threshold_restoration"] = {
                qid: dict(source_id=t["source"]["QuestionID"], minimum=0,
                          maximum=len(t["source"]["Choices"]),
                          locator=t["followup"]["DynamicChoices"]["Locator"],
                          helper="restore_rank_threshold")
                for qid, t in archive.rank_threshold_templates.items()
            }
        if archive.matrix_carry_templates:
            from edsl.interop.qsf.matrix_carry_templates import carry_inputs

            summary["matrix_carry_restoration"] = {
                qid: dict(carry_inputs(t), helper="restore_matrix_carry")
                for qid, t in archive.matrix_carry_templates.items()
            }
        if archive.total_confirmation_templates:
            from edsl.interop.qsf.total_confirmations import confirmation_inputs

            summary["total_confirmation_restoration"] = {
                qid: dict(confirmation_inputs(t), confirmation_id=t["confirmation"]["QuestionID"],
                          helper="restore_total_confirmation")
                for qid, t in archive.total_confirmation_templates.items()
            }
        if archive.matrix_followup_templates:
            from edsl.interop.qsf.matrix_followups import row_changes

            summary["matrix_followup_restoration"] = {
                qid: dict(row_changes(t), source_id=t["source"]["QuestionID"],
                          helper="restore_matrix_followup")
                for qid, t in archive.matrix_followup_templates.items()
            }
        if archive.matrix_slider_templates:
            summary["matrix_slider_restoration"] = {
                qid: dict(locator=t["followup"]["DynamicChoices"]["Locator"],
                          answer_ids=list(map(str, t["source"]["AnswerOrder"])),
                          helper="restore_matrix_sliders")
                for qid, t in archive.matrix_slider_templates.items()
            }
            summary["scale_restoration_guide"] = (
                "ep skills show edsl-surveys --reference references/qualtrics-migration.md"
            )
        if archive.scale_templates:
            from edsl.interop.qsf.scale_templates import shuffled_scale_inputs

            shuffled = {
                qid: fields for qid, template in archive.scale_templates.items()
                if (fields := shuffled_scale_inputs(template))
            }
            if shuffled:
                summary["shuffled_scale_rows"] = shuffled
            summary["scale_restoration"] = {
                qid: ("restore_profile_columns" if template.get("Selector") == "Profile"
                      else "restore_scale_columns" if template.get("Choices") else "restore_scale_rows")
                for qid, template in archive.scale_templates.items()
            }
            bipolar = sorted(qid for qid, template in archive.scale_templates.items()
                             if template.get("Selector") == "Bipolar")
            if bipolar:
                summary["bipolar_row_templates"] = bipolar
            summary["scale_restoration_guide"] = (
                "ep skills show edsl-surveys --reference references/qualtrics-migration.md"
            )
        if (archive.timer_templates or archive.unplaced_timer_templates
                or summary.get("archived_timer_inputs") or summary.get("archived_timer_inactive_choices")):
            summary["timer_restoration_guide"] = (
                "ep skills show edsl-human-survey --reference references/archived-timers.md"
            )
        document["archived_questions"] = {
            "survey": archive.survey.to_dict(),
            **_scenario_attachment(archive),
            "group_ranks": {k: asdict(v) for k, v in archive.group_ranks.items()},
            "timer_templates": archive.timer_templates,
            "unplaced_timer_templates": archive.unplaced_timer_templates,
            "metadata_templates": archive.metadata_templates,
            "scale_templates": archive.scale_templates,
            "matrix_slider_templates": archive.matrix_slider_templates,
            "matrix_carry_templates": archive.matrix_carry_templates,
            "total_confirmation_templates": archive.total_confirmation_templates,
            "matrix_followup_templates": archive.matrix_followup_templates,
            "rank_threshold_templates": archive.rank_threshold_templates,
            "choice_copy_templates": archive.choice_copy_templates,
            "interaction_templates": archive.interaction_templates,
            "input_templates": archive.input_templates,
            "drill_down_templates": archive.drill_down_templates,
            **{
                field: {
                    block_id: {
                        "survey": block.survey.to_dict(),
                        **_scenario_attachment(block),
                        "humanize_schema": block.humanize_schema,
                        "questions": block.questions,
                        "assignments": block.assignments,
                        **_answer_piping_guidance(block.survey),
                        "side_by_side": block.side_by_side,
                        "page_timers": block.page_timers,
                        "inactive_choices": block.inactive_choices,
                        "browser_metadata": block.browser_metadata,
                        "group_ranks": {k: asdict(v) for k, v in block.group_ranks.items()},
                        "rankings": {k: asdict(v) for k, v in block.rankings.items()},
                        "checkboxes": {
                            k: asdict(v) for k, v in block.checkboxes.items()
                        },
                        "diagnostics": [asdict(item) for item in block.diagnostics],
                    }
                    for block_id, block in packages.items()
                }
                for field, packages in (
                    ("timed_blocks", archive.timed_blocks),
                    ("metadata_blocks", archive.metadata_blocks),
                    ("carry_forward_blocks", archive.carry_forward_blocks),
                )
            },
            "humanize_schema": archive.humanize_schema,
            "questions": archive.questions,
            "side_by_side": archive.side_by_side,
            "diagnostics": [asdict(item) for item in archive.diagnostics],
            "rankings": {k: asdict(v) for k, v in archive.rankings.items()},
            "checkboxes": {k: asdict(v) for k, v in archive.checkboxes.items()},
        }
    try:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=report_path.parent) as directory:
            temporary = prepare_private_file(Path(directory) / "report.json")
            temporary.write_text(
                json.dumps(document, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            # Publish only after a complete write, without replacing a competing writer.
            os.link(temporary, report_path)
    except (OSError, TypeError, ValueError) as exc:
        error("QSF_REPORT_WRITE_ERROR", str(exc), exit_code=EXIT_ERROR)

    if report.captcha_ids:
        error(
            "QSF_HUMAN_VERIFICATION_REQUIRED",
            f"CAPTCHA requires human verification at {', '.join(report.captcha_ids)}.",
            suggestion="Inspect the saved report's question locations, verification_prompt and Turnstile settings.",
            details=[summary],
            exit_code=EXIT_VALIDATION,
        )
    if strict and review_required:
        error(
            "QSF_REVIEW_REQUIRED",
            "The QSF has review findings; no Survey file was written.",
            suggestion="Inspect the saved report. Omit --strict to save a draft for revision.",
            details=[summary],
            exit_code=EXIT_VALIDATION,
        )
    if not report.survey.questions:
        error(
            "QSF_NO_QUESTIONS",
            "No supported questions were imported; no Survey file was written.",
            suggestion="Inspect the saved report for unsupported source features.",
            details=[summary],
            exit_code=EXIT_VALIDATION,
        )
    try:
        saved = save_new_edsl_object(report.survey, str(output_path))
    except Exception as exc:
        error("QSF_WRITE_ERROR", str(exc), details=[summary], exit_code=EXIT_ERROR)
    warnings = []
    if summary["inferred_option_orders"]:
        warnings.append({
            "code": "QSF_INFERRED_OPTION_ORDER",
            "message": "The draft infers answer order from related questions. "
                       "Review inferred_option_orders and confirm the option order before launch.",
        })
    if summary["applied_scale_total_evidence"]:
        warnings.append({
            "code": "QSF_APPLIED_SCALE_TOTAL_EVIDENCE",
            "message": "The draft uses independent controls based on recorded sums. "
                       "Check applied_scale_total_evidence and confirm validation before launch.",
        })
    if summary["applied_order_evidence"]:
        warnings.append({
            "code": "QSF_APPLIED_ORDER_EVIDENCE",
            "message": "The draft uses recorded display orders. Review applied_order_evidence "
                       "and confirm the study version and layout before launch.",
        })
    if summary["inferred_scale_shuffles"]:
        warnings.append({
            "code": "QSF_INFERRED_SCALE_SHUFFLE",
            "message": "Only the sibling scales specify item order. Review inferred_scale_shuffles "
                       "and confirm the missing grid layout before launch.",
        })
    if summary["inferred_matrix_orders"]:
        warnings.append({
            "code": "QSF_INFERRED_MATRIX_ORDER",
            "message": "The draft infers matrix order from related grids or legacy settings. "
                       "Review inferred_matrix_orders and confirm the row order and any pins before launch.",
        })
    if summary["inferred_slider_shuffles"]:
        warnings.append({
            "code": "QSF_INFERRED_SLIDER_SHUFFLE",
            "message": "The draft shuffles both slider rows like the other balanced arms. "
                       "Check inferred_slider_shuffles and confirm the follow-up order separately.",
        })
    if summary["inferred_card_shuffles"]:
        warnings.append({
            "code": "QSF_INFERRED_CARD_SHUFFLE",
            "message": "A picture task follows the full shuffle of the other balanced arms. "
                       "Check inferred_card_shuffles and confirm all positions before launch.",
        })
    if summary["inferred_country_screens"]:
        warnings.append({
            "code": "QSF_INFERRED_COUNTRY_SCREEN",
            "message": "An entry screen applies the country test across a blank inner branch. "
                       "Check inferred_country_screens and confirm eligibility before fielding.",
        })
    if summary["inferred_quota_membership"]:
        warnings.append({
            "code": "QSF_INFERRED_QUOTA_MEMBERSHIP",
            "message": "A duplicate quota outside the panel group is excluded from the draft. "
                       "Check inferred_quota_membership and confirm the limits and counting policy.",
        })
    if summary["inferred_quota_references"]:
        warnings.append({
            "code": "QSF_INFERRED_OVERALL_QUOTA",
            "message": "Confirm the inferred completion counter and limit in "
                       "inferred_quota_references before opening the panel.",
        })
    if summary["inferred_duration_screens"]:
        warnings.append({
            "code": "QSF_INFERRED_DURATION_SCREEN",
            "message": "Confirm the inferred clock and threshold before launch. "
                       "Matching responses will be discarded and will not count toward quotas.",
        })
    if summary.get("response_reviews"):
        warnings.append({
            "code": "QSF_RESPONSE_REVIEW",
            "message": "Check pre-submit review pages and restore any missing confirmation text.",
        })
    if summary.get("show_response_summary"):
        warnings.append({
            "code": "QSF_RESPONSE_SUMMARY",
            "message": "The completing browser can print the submitted answers. Check both early and normal exits.",
        })
    if summary.get("inactive_thank_you_emails"):
        warnings.append({
            "code": "QSF_INACTIVE_THANK_YOU_EMAIL",
            "message": "Survey-wide anonymization disables respondent thank-you email. "
                       "Check the on-screen message at each listed exit.",
        })
    if summary.get("anonymous_link_only"):
        warnings.append({
            "code": "QSF_ANONYMOUS_LINK_ONLY",
            "message": "Use the Humanize companion on a public browser link. Review embedded fields, metadata and answers for identifiers before fielding.",
        })
    if discard:
        warnings.append({
            "code": "QSF_DISCARD_ON_EXIT",
            "message": "These exits remove the entire human response. Check the companion and rehearse each path.",
            "questions": discard,
        })
    if review_required:
        warnings.append(
            {
                "code": "QSF_REVIEW_REQUIRED",
                "message": f"Draft saved with {diagnostic_count} review findings. Read the report before using it.",
                "report_path": str(report_path),
            }
        )
    output({"object_type": "Survey", **summary, "saved": saved}, warnings=warnings)
