import logging
import math
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Optional

import polars as pl
from celery.exceptions import SoftTimeLimitExceeded

from solantis_mvp.worker.config import settings
from solantis_mvp.worker.constants import (
    MIN_RECOVERY_CONFIDENCE,
    TARGET_INTERNAL_HANDLE,
    TEMPORAL_TYPES,
)
from solantis_mvp.worker.helpers.cost_and_runtime import record_llm_call
from solantis_mvp.worker.helpers.llm_config import get_summary_llm
from solantis_mvp.worker.helpers.prompt_builder import (
    build_prompt_messages,
)
from solantis_mvp.worker.helpers.sanitize import (
    cast_polars_scalar_to_float,
    json_safe_nested_primitives,
)
from solantis_mvp.worker.helpers.text_formatting import find_error_line
from solantis_mvp.worker.schemas.plan import EnrichedPlan, EnrichedStep
from solantis_mvp.worker.schemas.source_metadata import SourceMetadata
from solantis_mvp.worker.schemas.state import UncommittedFills
from solantis_mvp.worker.schemas.step_execution import StepStatus
from solantis_mvp.worker.tools.step_checks.check_web_lookup import (
    WEB_LIMIT_TEXTS,
)

log = logging.getLogger('solantis.graph')


# columns added by the graph during processing (not part of the
# original user dataset). removed from the preview data rows but
# kept in the preview metadata so the frontend can use them for
# formatting (e.g. confidence badges, fill highlights)
SOLANTIS_COLS = {
    'solantis_idx',
    'source',
    'confidence_evidence',
    'planner_confidence',
}
PREVIEW_SAMPLE_SIZE = 200  # sample size in rows
PREVIEW_FIRST_N = 10
PREVIEW_FILLED_ROWS_CAP = 120
PREVIEW_RANDOM_ROWS_CAP = 70


# TODO: V0 limitation — cell_meta only tracks filled cells. Add a
# "missing but not filled" status by comparing null-state before and after
# recovery in the output handler.


def _build_cell_meta(
    sample_df: pl.DataFrame,
    data_columns: list[str],
) -> dict[str, dict]:
    """Build sparse per-cell fill metadata keyed by row index.

    Only rows with filled cells get an entry. Each entry maps
    column name → {confidence_score, provenance}. Rows without
    fills are omitted entirely.
    """
    cell_meta: dict[str, dict] = {}
    for row_idx, row in enumerate(sample_df.iter_rows(named=True)):
        # extract confidence scores per filled column from the
        # confidence_evidence column (List[Struct{column, score}])
        confidence_evidence = row.get('confidence_evidence') or []
        if not confidence_evidence:
            continue

        confidence_by_column = {
            entry['column']: entry['score'] for entry in confidence_evidence
        }

        # extract provenance per filled column from the source
        # column — a List(Struct) with column and provenance
        # written by the engineer
        source_annotations = row.get('source')
        provenance_by_column: dict[str, str | None] = {}
        if source_annotations:
            try:
                provenance_by_column = {
                    entry['column']: entry.get('provenance')
                    for entry in source_annotations
                }
            except (TypeError, KeyError):
                pass

        # build metadata object for this row — only filled columns
        # get an entry, unfilled columns are omitted
        row_metadata: dict = {}
        for col in data_columns:
            if col in confidence_by_column:
                row_metadata[col] = {
                    'confidence_score': confidence_by_column[col],
                    'provenance': provenance_by_column.get(col),
                }

        if row_metadata:
            cell_meta[str(row_idx)] = row_metadata

    return cell_meta


def build_preview_data(
    df: pl.DataFrame,
) -> tuple[pl.DataFrame, dict[str, dict]]:
    """Build a representative sample with fill metadata."""
    df = df.with_columns(
        pl.col('confidence_evidence').list.len().alias('_n_fills'),
    )

    first_n = df.head(PREVIEW_FIRST_N)
    # get rows starting after the first n
    after_first_n = df.slice(PREVIEW_FIRST_N)

    # get first 10 rows out of all rows, filled and not filled, these will
    # not be used in filled rows or random rows
    if df.height <= PREVIEW_SAMPLE_SIZE:
        filled_rows = after_first_n.filter(pl.col('_n_fills') > 0).sort(
            '_n_fills', descending=True
        )
        # these are all rows where there is no confidence evidence annotation
        # that means rows that were unchanged between raw and recovered
        unfilled_rows = after_first_n.filter(
            pl.col('_n_fills') == 0,
        )
        sample = pl.concat([first_n, filled_rows, unfilled_rows])
    # in case of 200 or more rows get the first 10 rows, add filled rows in
    # descending order by number of fills, then add a random sample of
    # 70 remaining rows to make the sample size 200
    else:
        filled_rows = (
            after_first_n.filter(pl.col('_n_fills') > 0)
            .sort('_n_fills', descending=True)
            .head(PREVIEW_FILLED_ROWS_CAP)
        )
        used_ids = pl.concat(
            [
                first_n.select('solantis_idx'),
                filled_rows.select('solantis_idx'),
            ]
        )['solantis_idx']
        remaining = after_first_n.filter(
            ~pl.col('solantis_idx').is_in(used_ids),
        )
        # fill remaining budget with random rows — if fewer than 120
        # filled rows exist, take more random rows to still reach 200
        budget = PREVIEW_SAMPLE_SIZE - first_n.height - filled_rows.height
        n_random = min(budget, remaining.height)
        # sample random rows from the remaining rows using df.shuffle() from
        # polars
        random_rows = remaining.sample(n=n_random, shuffle=True, seed=42)
        # concat the first 10 rows, the filled rows in descending order
        # by number of fills, and the random rows
        sample = pl.concat([first_n, filled_rows, random_rows])
    # drop all Solantis metadata columns
    # TODO: Before the dropping create the metadata JSON used by frontend
    drop = SOLANTIS_COLS | {'_n_fills'}
    # compute clean column list and build all preview metadata BEFORE
    # dropping Solantis cols (confidence_evidence + source are needed)
    data_columns = [c for c in sample.columns if c not in drop]
    cell_meta = _build_cell_meta(sample, data_columns)
    clean_sample = sample.drop(
        [c for c in drop if c in sample.columns],
    )
    return (clean_sample, cell_meta)


# text shown for a non-finite float, which JSON cannot hold as a number
NON_FINITE_TEXT = {'nan': 'NaN', 'inf': 'inf', '-inf': '-inf'}


def nan_to_json_string(rows: list[tuple]) -> list[list]:
    """Render NaN and infinity as the text to display for them.

    JSON has no literal for either, so an encoder emits null and the user
    reads a value they supplied as a missing cell. Only these cells change;
    finite numbers stay JSON numbers.

    Args:
        rows: Preview rows as plain Python tuples.

    Returns:
        The same rows as lists, with non-finite floats replaced by strings.
    """
    return [
        [
            NON_FINITE_TEXT[str(value)]
            if isinstance(value, float) and not math.isfinite(value)
            else value
            for value in row
        ]
        for row in rows
    ]


def sample_to_preview(
    sample_df: pl.DataFrame,
    cell_meta: dict[str, dict],
) -> dict:
    """Convert sample DataFrame to preview JSON structure."""
    # capture original dtypes before casting temporals
    original_dtypes = [str(d) for d in sample_df.dtypes]

    # cast temporal columns to ISO strings for JSON
    temporal_cols = [
        col
        for col, dtype in zip(sample_df.columns, sample_df.dtypes)
        if isinstance(dtype, TEMPORAL_TYPES)
    ]
    if temporal_cols:
        sample_df = sample_df.with_columns(
            pl.col(col).cast(pl.Utf8) for col in temporal_cols
        )
    # return preview json structure: data (renderable table) + meta
    # (metadata for frontend formatting and display)
    return json_safe_nested_primitives(
        {
            'preview_row_count': sample_df.height,
            'data': {
                'columns': sample_df.columns,
                'rows': nan_to_json_string(sample_df.rows()),
            },
            'meta': {
                # persist original datatypes to show them in the frontend
                'dtypes': dict(
                    zip(sample_df.columns, original_dtypes),
                ),
                # sparse dict keyed by row index — only rows with filled
                # cells have entries. each entry maps column name to
                # {confidence_score, provenance} for UI highlighting
                'cell_meta': cell_meta,
            },
        }
    )


def drop_solantis_cols(df: pl.DataFrame) -> pl.DataFrame:
    """Drop Solantis metadata columns from the filled dataset."""
    return df.drop(
        [col for col in SOLANTIS_COLS if col in df.columns],
    )


def _compute_source_stats(src: SourceMetadata) -> dict:
    """Compute stats for a single source file."""
    # the target is converted to parquet on download, so the file on disk
    # is not always the type the user uploaded. read by what it is, report
    # what they gave us.
    disk_suffix = Path(src.uri).suffix.lstrip('.').lower()

    if disk_suffix == 'csv':
        df = pl.read_csv(src.uri)
    elif disk_suffix == 'parquet':
        df = pl.read_parquet(src.uri)
    else:
        return {
            'name': src.source_handle,
            'type': src.file_type,
        }

    total_cells = df.height * df.width
    # null_count() produces a 1×N DF where each column holds its null count,
    # sum_horizontal() adds them into one Series, .item() extracts the int
    null_count = df.null_count().sum_horizontal().item()
    missing_pct = (null_count / total_cells * 100) if total_cells > 0 else 0.0

    return {
        'name': src.source_handle,
        'type': src.file_type,
        'total_rows': df.height,
        'total_columns': df.width,
        'missing_pct': round(missing_pct, 2),
    }


def build_run_stats(
    full_df: pl.DataFrame,
    sources_metadata: list[SourceMetadata],
) -> dict:
    """Compute deterministic run statistics from graph state.

    Args:
        full_df: Filled dataset with Solantis metadata columns
            (confidence_evidence, source, solantis_idx, planner_confidence).
        sources_metadata: List of source file metadata from load_null_profiler,
            each with a local /tmp URI, source handle name, and file_type.
            The entry with source_handle == 'target_internal' carries the
            target's file_type for reporting.
    """
    target_entry = next(
        (
            s
            for s in sources_metadata
            if s.source_handle == TARGET_INTERNAL_HANDLE
        ),
        None,
    )
    target_file_type = target_entry.file_type if target_entry else None
    data_cols = [c for c in full_df.columns if c not in SOLANTIS_COLS]

    # -- Construct recovery stats JSON section --

    # confidence_evidence is List[Struct{column, score}] per row.
    # list.len() gives the number of filled cells per row,
    # .sum() totals across all rows into a single scalar
    recovered_cells_count = full_df.select(
        pl.col('confidence_evidence').list.len().sum()
    ).item()

    # count remaining nulls in data columns only (exclude Solantis metadata).
    # null_count() produces a 1×N DF where each column holds its null count,
    # sum_horizontal() adds them into one Series, .item() extracts the int
    missing_cells_after = (
        full_df.select(data_cols).null_count().sum_horizontal().item()
    )

    # total missing before recovery = cells that were filled + cells
    # that are still null after recovery
    missing_cells_before = recovered_cells_count + missing_cells_after

    recovered_cells_pct = (
        (recovered_cells_count / missing_cells_before * 100)
        if missing_cells_before > 0
        else 0.0
    )

    # explode the per-row lists into individual rows, then extract
    # the 'score' field from each struct to get a flat Series of
    # all confidence scores across the entire dataset
    scores = full_df.select(
        pl.col('confidence_evidence')
        .explode()
        .struct.field('score')
        .alias('score')
    )['score']
    if recovered_cells_count > 0:
        average_confidence = cast_polars_scalar_to_float(
            scores.mean(),
            default=0.0,
        )
    else:
        average_confidence = 0.0

    # --- target stats ---
    n_rows = full_df.height
    n_cols = len(data_cols)
    total_target_cells = n_rows * n_cols
    target_missing_pct = (
        (missing_cells_before / total_target_cells * 100)
        if total_target_cells > 0
        else 0.0
    )

    # count rows that had any missing values: either filled (non-empty
    # confidence_evidence) or still null in any data column
    has_fill = pl.col('confidence_evidence').list.len() > 0
    has_remaining_null = pl.any_horizontal(
        pl.col(col).is_null() for col in data_cols
    )
    rows_with_missing = full_df.filter(has_fill | has_remaining_null).height

    return json_safe_nested_primitives(
        {
            'recovery_stats': {
                'missing_cells_before': missing_cells_before,
                'missing_cells_after': missing_cells_after,
                'recovered_cells_count': recovered_cells_count,
                'recovered_cells_pct': round(recovered_cells_pct, 2),
                'average_confidence': round(average_confidence, 2),
            },
            'target_stats': {
                'type': target_file_type,
                'total_rows': n_rows,
                'total_columns': n_cols,
                'rows_with_missing': rows_with_missing,
                'missing_pct': round(target_missing_pct, 2),
            },
            'source_stats': [
                _compute_source_stats(src) for src in sources_metadata
            ],
        }
    )


# NOTE: not used for a retry yet — graph_output_handler only logs the
# rationale, and no planner prompt reads it
def _build_retry_rationale(
    run_stats: dict,
    postprocess: Optional[dict[str, Any]],
) -> str:
    """Compose retry rationale from detected quality issues.

    Output is structured for insertion into a planner retry
    prompt — lists each issue with actionable detail.

    Issues considered in this version are datatype mismatches
    """
    lines: list[str] = [
        'The previous recovery attempt had the following data quality issues:',
        '',
    ]
    issue_no = 0

    # dtype incompatibilities
    incompat = postprocess.get('dtype_incompat', []) if postprocess else []
    if incompat:
        issue_no += 1
        n = len(incompat)
        lines.append(
            f'{issue_no}. {n} column(s) have values with'
            ' incompatible data types that cannot be'
            ' cast to the expected type:'
        )
        for entry in incompat:
            col = entry['column']
            target = entry['target_dtype']
            actual = entry.get('recovered_dtype', 'unknown')
            lines.append(
                f"   - Column '{col}': expected {target}, received {actual}"
            )
        lines.append('')

    # low average confidence
    avg = run_stats.get('recovery_stats', {}).get('average_confidence', 0.0)
    if avg <= MIN_RECOVERY_CONFIDENCE:
        issue_no += 1
        lines.append(
            f'{issue_no}. Average recovery confidence'
            f' is {avg}'
            f' (minimum: >{MIN_RECOVERY_CONFIDENCE}).'
            ' Filled values are not well-supported by'
            ' source data and column constraints.'
        )
        lines.append('')

    lines.append(
        "Don't guess or approximate. Only fill when"
        ' the value is explicitly stated in a source'
        ' that plausibly refers to the correct'
        ' real-world item; fuzzy matches are fine,'
        ' but require multiple consistent signals'
        ' and no competing candidates. If it is not'
        ' clear, leave missing.\n'
        '\n'
        'Pick the right source for the field: prefer'
        ' primary/closest-to-origin sources and the'
        ' most specific record/page/endpoint over'
        ' secondary summaries or loosely related'
        ' pages.\n'
        '\n'
        'Enforce schema: every filled value must'
        " match the column's dtype and constraints"
        " and cast cleanly, or don't fill."
    )
    return '\n'.join(lines)


def validate_recovery_output_quality(
    run_stats: dict,
    postprocess: Optional[dict[str, Any]],
) -> Optional[dict[str, Any]]:
    """Check recovered dataset against core quality requirements.

    Returns None if all checks pass, or a dict with a
    'rationale' string if any check fails.
    """
    has_dtype_incompat = bool(postprocess and postprocess.get('dtype_incompat'))
    avg_confidence = run_stats.get('recovery_stats', {}).get(
        'average_confidence', 0.0
    )
    has_low_confidence = avg_confidence <= MIN_RECOVERY_CONFIDENCE

    if not has_dtype_incompat and not has_low_confidence:
        return None

    return {
        'rationale': _build_retry_rationale(run_stats, postprocess),
    }


# Sequence (read-only) — these helpers iterate steps but never mutate
# the list, so the covariant Sequence type accepts plan.steps directly
# without a cast.
def _format_step_descriptions(
    steps: Sequence[EnrichedStep],
    step_statuses: Sequence[StepStatus],
) -> str:
    """Format plan steps with their status as context for the summary LLM.

    Formats each step as a line with step_id, rule, step status, strategy
    and target columns; a failed step also gets the line of its error that
    states the problem.

    Args:
        steps: Steps of the executed plan, in plan order.
        step_statuses: Every step's status at the end of the run.

    Returns:
        One line per step, e.g.
            - Step step_1: Fill station_region from ... (step status:
              completed, strategy: source_join, target columns:
              station_region)
            - Step step_2: Fill elevation_m from ... (step status: failed,
              strategy: web_lookup, target columns: elevation_m, error:
              ColumnNotFoundError: unable to find column "station_id")
    """
    statuses = {status.step_id: status for status in step_statuses}
    step_lines = []
    for step in steps:
        step_status = statuses[step.step_id]
        details = (
            f'step status: {step_status.status}, '
            f'strategy: {step.strategy}, '
            f'target columns: {", ".join(step.target_columns)}'
        )
        # a failed step gets the one line of its error trace that states
        # the problem, e.g. ', error: KeyError: station_id' or, for a step
        # blocked by another, ', error: depends on step_2, which failed'
        if step_status.status == 'failed':
            error_line = find_error_line(step_status.error_details)
            details += f', error: {error_line or "no error details"}'
        step_lines.append(f'- Step {step.step_id}: {step.rule} ({details})')
    return '\n'.join(step_lines)


def _build_step_summary_fallback(
    steps: Sequence[EnrichedStep],
    step_statuses: Sequence[StepStatus],
) -> str:
    """Deterministic fallback for step summary when LLM fails.

    Lists every step with its rule trimmed to a single line of at most
    120 characters, and every failed step's error line in a Steps not
    completed section.

    Args:
        steps: Steps of the executed plan, in plan order.
        step_statuses: Every step's status at the end of the run.

    Returns:
        The Fill Steps section, plus the Steps not completed section when
        a step failed, e.g.
            ## Fill Steps

            - step_1: Fill station_region from stations_2024.csv
            - step_2: Fill elevation_m from weather pages Failed.

            ## Steps not completed

            - step_2: ColumnNotFoundError: unable to find column ...
    """
    statuses = {status.step_id: status for status in step_statuses}
    fill_lines = []
    failed_lines = []
    for step in steps:
        rule = step.rule
        # trim to one line
        if '\n' in rule:
            rule = rule.split('\n')[0]
        if len(rule) > 120:
            rule = rule[:117] + '...'
        step_status = statuses[step.step_id]
        if step_status.status == 'failed':
            fill_lines.append(f'- {step.step_id}: {rule} Failed.')
            # the one line of its error trace that states the problem, e.g.
            # '- step_2: KeyError: station_id'
            error_line = find_error_line(step_status.error_details)
            failed_lines.append(
                f'- {step.step_id}: {error_line or "no error details"}'
            )
        else:
            fill_lines.append(f'- {step.step_id}: {rule}')
    summary = '## Fill Steps\n\n' + '\n'.join(fill_lines)
    if failed_lines:
        summary += '\n\n## Steps not completed\n\n' + '\n'.join(failed_lines)
    return summary


def _generate_plan_summary(
    sections: list[tuple[str, str]],
    char_cap: int = 600,
) -> Optional[str]:
    """Summarize labeled plan sections via the summary LLM.

    Args:
        sections: ordered (label, content) pairs to summarize.
        char_cap: total character cap for the output.

    Returns:
        LLM-generated summary string, or None on failure.
    """
    # blob shape passed into the LLM, e.g.:
    #   Data Understanding:\n<content>\n\n
    #   Missing Value Summary:\n<content>
    blob = '\n\n'.join(f'{label}:\n{content}' for label, content in sections)
    # prompt names from the version settings, e.g. 'v0_plan_summary_system'
    system_prompt = (
        f'v{settings.plan_summary_system_prompt_version}_plan_summary_system'
    )
    user_prompt = (
        f'v{settings.plan_summary_user_prompt_version}_plan_summary_user'
    )
    try:
        llm = get_summary_llm()
        messages = build_prompt_messages(
            [system_prompt, user_prompt],
            {
                system_prompt: {'char_cap': char_cap},
                user_prompt: {
                    'sections': blob,
                    'char_cap': char_cap,
                },
            },
        )
        response = llm.invoke(messages)
        # add the call to the run's cost table
        record_llm_call(
            'summary',
            response.response_metadata.get('model_name', ''),
            response.usage_metadata or {},
        )
        content = response.content
        if isinstance(content, str):
            return content.strip()
        return None
    # the graph task's time limit ends the run
    except SoftTimeLimitExceeded:
        raise
    except Exception as plan_summary_error:
        log.warning(
            '[graph_output_handler] LLM plan summary failed: %s',
            plan_summary_error,
        )
        return None


def _revert_handles(
    text: str,
    sources_metadata: list[SourceMetadata],
) -> str:
    """Replace source handle tokens in text with original_filename.

    Args:
        text: String that may contain source handles.
        sources_metadata: Metadata entries with handle/filename pairs.

    Returns:
        Text with each known handle replaced by its original_filename.
    """
    # each filename maps to itself too, so text that already names the
    # file stays as is, e.g. 'supplier_catalog.csv' never becomes
    # 'supplier_catalog.csv.csv' through the 'supplier_catalog' handle
    handle_revert_map = {
        handle: src.original_filename
        for src in sources_metadata
        if src.source_handle != TARGET_INTERNAL_HANDLE
        for handle in (
            src.semantic_handle,
            src.source_handle,
            src.original_filename,
            # a handle written with the file's extension, e.g.
            # 'inventory_stock_levels.csv', is replaced as a whole too
            (
                f'{src.semantic_handle}{Path(src.original_filename).suffix}'
                if src.semantic_handle
                else None
            ),
            f'{src.source_handle}{Path(src.original_filename).suffix}',
        )
        if handle is not None
    }
    if not handle_revert_map:
        return text
    # one pass over the text, longest handle first, so a filename put in
    # for one handle is never matched again by a shorter handle
    handles_pattern = re.compile(
        '|'.join(
            re.escape(handle)
            for handle in sorted(handle_revert_map, key=len, reverse=True)
        )
    )
    return handles_pattern.sub(
        lambda match: handle_revert_map[match.group(0)], text
    )


def build_text_summary_md(
    plan: Optional[EnrichedPlan],
    run_stats: dict,
    uncommitted_fills: list[UncommittedFills],
    step_statuses: Sequence[StepStatus],
    sources_metadata: Optional[list[SourceMetadata]] = None,
) -> str:
    """Build the user-facing text summary as markdown.

    Assembles these sections:
    1. Dataset understanding — LLM-summarized from plan fields,
       with raw data_understanding as fallback on failure
    2. Fill steps — every step in order, plus steps not completed when
       a step failed; LLM-generated, with deterministic fallback on
       failure
    3. Results — deterministic sentences from run_stats
    4. Left empty — the columns holding cells the run attempted to
       recover but refused, only when there are any

    Args:
        plan: The executed Plan, or None if no plan
            was produced.
        run_stats: Aggregate run statistics from build_run_stats.
        uncommitted_fills: Per column and reason counts of the values
            step_dispatcher and confidence_scorer refused.
        step_statuses: Every step's status at the end of the run.
        sources_metadata: Source file metadata used to revert
            semantic handles in LLM output to original filenames.

    Returns:
        Markdown string with all sections joined.
    """
    sections = []

    # 1. dataset understanding — LLM-polished narrative built
    # from plan exploration fields, with raw data_understanding
    # as fallback if the LLM call fails
    if plan and plan.data_understanding:
        # the plan sections the summary LLM reads
        plan_sections = [
            ('Data Understanding', plan.data_understanding),
            ('Missing Value Summary', plan.missing_value_summary),
        ]

        # call summary LLM; on failure body stays user-relevant
        # by falling back to raw data_understanding
        body = _generate_plan_summary(plan_sections)
        if body is None:
            body = plan.data_understanding
        # swap internal semantic handles for the user's original
        # filenames so the summary references uploaded files
        if sources_metadata:
            body = _revert_handles(body, sources_metadata)

        sections.append(f'## Dataset Understanding\n\n{body}')

    # 2. step summary — try LLM, fall back to deterministic
    if plan and plan.steps:
        step_summary = None
        try:
            llm = get_summary_llm()
            step_descriptions = _format_step_descriptions(
                plan.steps, step_statuses
            )
            # prompt names from the version settings, e.g.
            # 'v1_step_summary_system'
            system_prompt = (
                f'v{settings.step_summary_system_prompt_version}'
                '_step_summary_system'
            )
            user_prompt = (
                f'v{settings.step_summary_user_prompt_version}'
                '_step_summary_user'
            )
            # use prompt templates registered in templates.py
            messages = build_prompt_messages(
                [system_prompt, user_prompt],
                {
                    user_prompt: {
                        'step_descriptions': step_descriptions,
                    }
                },
            )
            response = llm.invoke(messages)
            # add the call to the run's cost table
            record_llm_call(
                'summary',
                response.response_metadata.get('model_name', ''),
                response.usage_metadata or {},
            )
            content = response.content
            if isinstance(content, str):
                step_summary = content.strip()
        # the graph task's time limit ends the run
        except SoftTimeLimitExceeded:
            raise
        except Exception as e:
            log.warning(
                '[graph_output_handler] LLM step summary '
                'failed, using fallback: %s',
                e,
            )

        if not step_summary:
            step_summary = _build_step_summary_fallback(
                plan.steps, step_statuses
            )

        # the Steps not completed section belongs only to runs with a
        # failed step; when none failed, cut it and anything after it
        any_failed = any(status.status == 'failed' for status in step_statuses)
        if not any_failed:
            # keep the text before the heading; the whole text when the
            # heading is not there
            before_heading = step_summary.split('## Steps not completed')[0]
            step_summary = before_heading.rstrip()

        # swap internal semantic handles for the user's original
        # filenames so the step summary references uploaded files
        if sources_metadata:
            step_summary = _revert_handles(step_summary, sources_metadata)

        # the step summary holds its own Fill Steps and Steps not
        # completed headings
        sections.append(step_summary)

    # 3. deterministic results sentences from run_stats, how many of the
    # missing cells the run filled and how many it left empty
    recovery_stats = run_stats.get('recovery_stats', {})
    avg_confidence = recovery_stats.get('average_confidence', 0)
    missing_before = recovery_stats.get('missing_cells_before', 0)
    filled = recovery_stats.get('recovered_cells_count', 0)

    # a cell that was never missing holds the user's own value, so no
    # recovery was attempted for it
    left_empty = sum(
        entry.count
        for entry in uncommitted_fills
        if entry.reason != 'cell_not_missing'
    )
    filled_pct = round(filled / missing_before * 100) if missing_before else 0
    # when no cell was filled, e.g. with a plan of 0 steps, the Results say
    # that none could be filled
    if filled == 0:
        results = (
            f'None of your {missing_before} missing cells could be filled.'
        )
    else:
        results = (
            f'We filled {filled} of your {missing_before} missing cells '
            f'({filled_pct}%), with an average confidence of '
            f'{avg_confidence}.'
        )
    sections.append(f'## Results\n\n{results}')

    left_empty_paragraphs = []
    if left_empty:
        columns = ', '.join(
            sorted(
                {
                    entry.column
                    for entry in uncommitted_fills
                    if entry.reason != 'cell_not_missing'
                }
            )
        )
        left_empty_paragraphs.append(
            f'{round(left_empty / missing_before * 100)}% of your missing '
            f'cells were left empty, as we had no confidence in the values '
            f'found. These cells are still empty in your output dataset. '
            f'Columns affected: {columns}.'
        )
    # one sentence per step that reached a web limit, with the cells its
    # own code counted as skipped while it ran
    step_numbers = {
        step.step_id: number
        for number, step in enumerate(plan.steps if plan else [], start=1)
    }
    for status in step_statuses:
        if not status.cells_over_limit or status.limit is None:
            continue
        left_empty_paragraphs.append(
            f'Step {step_numbers.get(status.step_id, status.step_id)} left '
            f'{status.cells_over_limit:,} values empty because it reached '
            f'the limit of {WEB_LIMIT_TEXTS[status.limit]}, which keeps '
            'Solantis free.'
        )
    if left_empty_paragraphs:
        sections.append(
            '## Left empty\n\n' + '\n\n'.join(left_empty_paragraphs)
        )

    return '\n\n'.join(sections)
