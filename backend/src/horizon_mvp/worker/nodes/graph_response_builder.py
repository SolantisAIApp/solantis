import json
from pathlib import Path

import polars as pl

from horizon_mvp.config import settings as app_settings
from horizon_mvp.helpers.file_storage import upload_to_s3
from horizon_mvp.worker.constants import TEMPORAL_TYPES
from horizon_mvp.worker.helpers.text_formatting import (
    format_text_summary_md,
)
from horizon_mvp.worker.helpers.tmp_storage_utils import (
    generate_tmp_path,
    write_dataframe_to_tmp,
)
from horizon_mvp.worker.schemas.state import GraphState

# TODO: DEV ONLY — Set to False before production.
# When True, falls back to text_summary_md from a previous run
# if the current run has no text_output (planner was skipped).
REUSE_PLANNER_OUTPUT = True

# columns added by the graph during processing (not part of the
# original user dataset). removed from the preview data rows but
# kept in the preview metadata so the frontend can use them for
# formatting (e.g. confidence badges, imputation highlights)
HORIZON_COLS = {
    'horizon_id',
    'source',
    'confidence_evidence',
    'planner_confidence',
}
SAMPLE_SIZE = 200  # sample size in rows
FIRST_N = 10
IMPUTED_CAP = 120
RANDOM_CAP = 70


def _build_imputed_cell_mask(
    sample_df: pl.DataFrame,
    data_columns: list[str],
) -> list[list[bool]]:
    """Build 2D boolean mask aligned to data.rows × data.columns.

    True means the cell was imputed. Derived from confidence_evidence
    which carries per-row [{column, score}] structs from the
    confidence scorer.
    """
    mask = []
    for row in sample_df.iter_rows(named=True):
        confidence_evidence = row.get('confidence_evidence') or []
        imputed_cols = {entry['column'] for entry in confidence_evidence}
        mask.append([col in imputed_cols for col in data_columns])
    return mask


def _build_not_imputed_cell_mask(
    sample_df: pl.DataFrame,
    data_columns: list[str],
) -> list[list[bool]]:
    """Build 2D boolean mask: True for missing-but-not-imputed cells.

    A cell is missing-but-not-imputed when its value is still null
    after the planner ran and it has no confidence_evidence entry
    (meaning it was never imputed).
    """
    mask = []
    for row in sample_df.iter_rows(named=True):
        confidence_evidence = row.get('confidence_evidence') or []
        imputed_cols = {entry['column'] for entry in confidence_evidence}
        # true when the cell is null AND was not imputed
        mask.append(
            [
                row.get(col) is None and col not in imputed_cols
                for col in data_columns
            ]
        )
    return mask


def _build_imputed_cells(
    sample_df: pl.DataFrame,
    data_columns: list[str],
) -> list[dict]:
    """Build per-cell imputation metadata for imputed cells only.

    For each row, produces an object keyed by column name with
    confidence_score and provenance. Only columns that were actually
    imputed get an entry. Rows without imputations get empty {}.
    """
    imputed_cells = []
    for row in sample_df.iter_rows(named=True):
        # extract confidence scores per imputed column from the
        # confidence_evidence column (List[Struct{column, score}])
        confidence_evidence = row.get('confidence_evidence') or []
        confidence_by_column = {
            entry['column']: entry['score'] for entry in confidence_evidence
        }

        # extract provenance per imputed column from the source
        # column — a JSON string written by the planner like:
        # [{"column": "price", "provenance": "sales_data"}]
        source_json = row.get('source')
        provenance_by_column: dict[str, str | None] = {}
        if source_json:
            try:
                source_annotations = json.loads(source_json)
                provenance_by_column = {
                    entry['column']: entry.get('provenance')
                    for entry in source_annotations
                }
            except (json.JSONDecodeError, TypeError):
                pass

        # build metadata object for this row — only imputed columns
        # get an entry, non-imputed columns are omitted
        row_metadata: dict = {}
        for col in data_columns:
            if col in confidence_by_column:
                row_metadata[col] = {
                    'confidence_score': (confidence_by_column[col]),
                    'provenance': (provenance_by_column.get(col)),
                }
        imputed_cells.append(row_metadata)
    return imputed_cells


def _build_preview_data(
    df: pl.DataFrame,
) -> tuple[pl.DataFrame, list[list[bool]], list[list[bool]], list[dict]]:
    """Build a representative sample with imputation metadata."""
    df = df.with_columns(
        pl.col('confidence_evidence').list.len().alias('_n_imputations'),
    )

    first_n = df.head(FIRST_N)
    after_first_n = df.slice(FIRST_N)  # get rows starting after the first n

    # get frist 10 rows out of all rows, imputed and not imputed, these will
    # not be used in imputed rows or random rows
    if df.height <= SAMPLE_SIZE:
        imputed = after_first_n.filter(pl.col('_n_imputations') > 0).sort(
            '_n_imputations', descending=True
        )
        # these are all rows where there is no confidence evidence annotation
        # that means rows that were unchanged between raw and imputed
        non_imputed = after_first_n.filter(
            pl.col('_n_imputations') == 0,
        )
        sample = pl.concat([first_n, imputed, non_imputed])
    # in case of 200 or more rows get the first 10 rows, add imputed rows in
    # descending order by number of imputations, then add a random sample of
    # 70 remaining rows to make the sample size 200
    else:
        imputed = (
            after_first_n.filter(pl.col('_n_imputations') > 0)
            .sort('_n_imputations', descending=True)
            .head(IMPUTED_CAP)
        )
        used_ids = pl.concat(
            [
                first_n.select('horizon_id'),
                imputed.select('horizon_id'),
            ]
        )['horizon_id']
        remaining = after_first_n.filter(
            ~pl.col('horizon_id').is_in(used_ids),
        )
        # fill remaining budget with random rows — if fewer than 120
        # imputed rows exist, take more random rows to still reach 200
        budget = SAMPLE_SIZE - first_n.height - imputed.height
        n_random = min(budget, remaining.height)
        # sample random rows from the remaining rows using df.shuffle() from
        # polars
        random_rows = remaining.sample(n=n_random, shuffle=True, seed=42)
        # concat the first 10 rows, the imputed rows in descending order
        # by number of imputations, and the random rows
        sample = pl.concat([first_n, imputed, random_rows])
    # drop all Horizon metadata columns
    # TODO: Before the dropping create the metadata JSON used by frontend
    drop = HORIZON_COLS | {'_n_imputations'}
    # compute clean column list and build all preview metadata BEFORE
    # dropping horizon cols (confidence_evidence + source are needed)
    data_columns = [c for c in sample.columns if c not in drop]
    imputed_cell_mask = _build_imputed_cell_mask(
        sample,
        data_columns,
    )
    not_imputed_cell_mask = _build_not_imputed_cell_mask(
        sample,
        data_columns,
    )
    imputed_cells = _build_imputed_cells(
        sample,
        data_columns,
    )
    clean_sample = sample.drop(
        [c for c in drop if c in sample.columns],
    )
    return (
        clean_sample,
        imputed_cell_mask,
        not_imputed_cell_mask,
        imputed_cells,
    )


def _sample_to_preview(
    sample_df: pl.DataFrame,
    imputed_cell_mask: list[list[bool]],
    not_imputed_cell_mask: list[list[bool]],
    imputed_cells: list[dict],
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
    return {
        'preview_row_count': sample_df.height,
        'data': {
            'columns': sample_df.columns,
            'rows': sample_df.rows(),
        },
        'meta': {
            # persist original datatypes to show them in the frontend
            'dtypes': dict(
                zip(sample_df.columns, original_dtypes),
            ),
            # 2D boolean mask aligned to rows × columns,
            # true = cell was imputed by the planner
            'imputed_cell_mask': imputed_cell_mask,
            # 2D boolean mask aligned to rows × columns,
            # true = cell was missing and not imputed
            'not_imputed_cell_mask': not_imputed_cell_mask,
            # per-row objects keyed by column name, only for
            # imputed cells: {confidence_score, provenance}
            'imputed_cells': imputed_cells,
        },
    }


# define a function for dropping horizon metadata columns, these will
# be persisted in the preview metadata for the frontend to use them for display
def _drop_horizon_cols(df: pl.DataFrame) -> pl.DataFrame:
    """Drop horizon metadata columns from full dataset."""
    return df.drop(
        [col for col in HORIZON_COLS if col in df.columns],
    )


def graph_response_builder(state: GraphState) -> dict:
    """Build the final graph response for the API."""
    # type guard: workflow_state is Optional on GraphState but
    # guaranteed to exist by the time this node runs
    assert state.workflow_state is not None

    # planner sets working_target_uri to None when it encounters
    # an error upstream — no dataset to process, pass through
    # the error state unchanged so it reaches the API response
    if state.workflow_state.working_target_uri is None:
        return {'workflow_state': state.workflow_state}

    # get user_id and run_id to construct S3 paths
    user_id = state.input_state.user_id
    run_id = state.input_state.run_id

    # read the last node's output dataset from tmp
    full_df = pl.read_parquet(
        state.workflow_state.working_target_uri,
    )

    # DEBUG ONLY: remove this tag before production
    tag = '📦📦📦 [graph_response_builder]'

    # --- create and store clean full dataset (no horizon metadata) ---
    clean_df = _drop_horizon_cols(full_df)
    clean_result_path = generate_tmp_path(
        user_id=user_id,
        run_id=run_id,
        file_type='target',
        node_name='graph_response_builder',
        step_name='result_dataset',
        ext='parquet',
    )
    # write the cleaned result dataset to tmp, then upload to S3
    write_dataframe_to_tmp(
        clean_df,
        clean_result_path,
        format='parquet',
    )
    result_s3_uri = upload_to_s3(
        local_path=clean_result_path,
        bucket=app_settings.aws_data_bucket,
        region=app_settings.aws_region,
        folder='outputs',
    )
    print(f'{tag} clean result: {result_s3_uri}')

    # --- generate and store preview JSON from sampled data ---
    (sample_df, imputed_cell_mask, not_imputed_cell_mask, imputed_cells) = (
        _build_preview_data(full_df)
    )
    preview_dict = _sample_to_preview(
        sample_df,
        imputed_cell_mask,
        not_imputed_cell_mask,
        imputed_cells,
    )
    preview_json_path = generate_tmp_path(
        user_id=user_id,
        run_id=run_id,
        file_type='target',
        node_name='graph_response_builder',
        step_name='preview',
        ext='json',  # creates a json file in the tmp directory
    )
    Path(preview_json_path).parent.mkdir(
        parents=True,
        exist_ok=True,
    )
    Path(preview_json_path).write_text(
        json.dumps(preview_dict),
    )
    preview_s3_uri = upload_to_s3(
        local_path=preview_json_path,
        bucket=app_settings.aws_data_bucket,
        region=app_settings.aws_region,
        folder='outputs',  # upload to outputs folder in S3
    )
    print(f'{tag} preview: {preview_s3_uri}')

    # --- format and store text summary markdown ---
    raw_text = state.workflow_state.final_response.text_output
    text_summary_md = format_text_summary_md(raw_text)
    # TODO: DEV ONLY start — remove when REUSE_PLANNER_OUTPUT is removed
    if not text_summary_md and REUSE_PLANNER_OUTPUT:
        text_summary_md = state.workflow_state.final_response.text_summary_md
    # TODO: DEV ONLY end
    text_summary_uri = None

    if text_summary_md:
        summary_path = generate_tmp_path(
            user_id=user_id,
            run_id=run_id,
            file_type='target',
            node_name='graph_response_builder',
            step_name='text_summary',
            ext='md',
        )
        Path(summary_path).parent.mkdir(
            parents=True,
            exist_ok=True,
        )
        Path(summary_path).write_text(text_summary_md)
        text_summary_uri = upload_to_s3(
            local_path=summary_path,
            bucket=app_settings.aws_data_bucket,
            region=app_settings.aws_region,
            folder='outputs',
        )
        print(f'{tag} text summary: {text_summary_uri}')

    # update final_response with new URIs, preserving all
    # fields set by previous nodes (json_output, text_output,
    # postprocess)
    updated_final_response = state.workflow_state.final_response.model_copy(
        update={
            'result_dataset_uri': result_s3_uri,
            'preview_uri': preview_s3_uri,
            'text_summary_md': text_summary_md or None,
            'text_summary_uri': text_summary_uri,
        },
    )
    updated_workflow_state = state.workflow_state.model_copy(
        update={
            'final_response': updated_final_response,
        },
    )

    return {'workflow_state': updated_workflow_state}
