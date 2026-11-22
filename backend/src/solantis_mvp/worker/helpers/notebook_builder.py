"""Build and execute the Jupyter notebook for each recovery step."""

import logging
import pprint
from typing import Optional

import nbformat
import polars as pl
from nbclient import NotebookClient

from solantis_mvp.helpers.file_storage import generate_run_tmp_path
from solantis_mvp.worker.constants import (
    PUBLIC_WEB_HANDLE,
    SOURCELESS_HANDLES,
)
from solantis_mvp.worker.helpers.operators import find_operator
from solantis_mvp.worker.schemas.dataset_profile import DatasetProfile
from solantis_mvp.worker.schemas.plan import EnrichedStep
from solantis_mvp.worker.schemas.source_metadata import SourceMetadata

log = logging.getLogger('solantis.graph')

# rows each preview in an operator notebook shows, e.g. the first 8
# requests; Polars displays at most 8 rows of a frame by default
PREVIEW_ROWS = 8

# name of the hidden copy of df_input in a step notebook, which df_input
# is restored from right before the validation cell; the engineer's code
# can never contain it
INPUT_COPY_NAME = '_df_input_copy'

# body of the validation cell, run after the step's code on `df_input`
# (the step's input) and `df` (its output); TARGET_COLUMNS is set above it.
# Lazy: each check reads only the row id, target columns and source, and
# only counts are collected
BASELINE_CHECKS_CODE = """
# the checks read only these columns of the input and the output
output_names = df.lazy().collect_schema().names()
has_source = 'source' in output_names
missing_columns = [
    column
    for column in ['solantis_idx', *TARGET_COLUMNS]
    if column not in output_names
]
assert not missing_columns, f'df is missing the columns {missing_columns}'
input_lf = df_input.lazy().select('solantis_idx', *TARGET_COLUMNS)
output_lf = df.lazy().select(
    'solantis_idx', *TARGET_COLUMNS, *(['source'] if has_source else [])
)

# 1. row identity: every input row is still there, exactly once
duplicate_rows, dropped_rows, added_rows = (
    counted.item()
    for counted in pl.collect_all([
        output_lf.select(pl.len() - pl.col('solantis_idx').n_unique()),
        input_lf.join(output_lf, on='solantis_idx', how='anti').select(
            pl.len()
        ),
        output_lf.join(input_lf, on='solantis_idx', how='anti').select(
            pl.len()
        ),
    ])
)
assert duplicate_rows == 0, f'{duplicate_rows} rows appear more than once'
assert dropped_rows == 0, f'{dropped_rows} input rows are missing from df'
assert added_rows == 0, f'{added_rows} rows in df are not in the input'

# 2. dtypes unchanged; an all-null input column of dtype Null may take
# any dtype, since no value fits Null
input_schema = input_lf.collect_schema()
output_schema = output_lf.collect_schema()
for column in TARGET_COLUMNS:
    dtype_in, dtype_out = input_schema[column], output_schema[column]
    assert dtype_in in (dtype_out, pl.Null), (
        f'{column}: dtype changed from {dtype_in} to {dtype_out}, '
        f'cast the filled values to {dtype_in}'
    )

# 3.-5. count the problem cells of every target column in one pass,
# with the input and output lined up by row id
count_exprs = []
for column in TARGET_COLUMNS:
    before, after = pl.col(column), pl.col(f'{column}__out')
    filled = before.is_null() & after.is_not_null()
    # the cells empty when the step started, and those it filled
    count_exprs.append(before.is_null().sum().alias(f'{column} empty'))
    count_exprs.append(filled.sum().alias(f'{column} filled'))
    # 3. an existing value changed, also to null
    count_exprs.append(
        (before.is_not_null() & after.ne_missing(before))
        .sum()
        .alias(f'{column} changed')
    )
    # 4. a filled cell holds blank text instead of staying null
    if output_schema[column] == pl.String:
        count_exprs.append(
            (filled & (after.str.strip_chars() == ''))
            .sum()
            .alias(f'{column} blank')
        )
    # 5. a filled cell lacks exactly one source entry for this column
    # with a non-empty provenance
    if has_source:
        provenances = pl.col('source').list.eval(
            pl.element()
            .filter(pl.element().struct.field('column') == column)
            .struct.field('provenance')
        )
        lacks_source = (provenances.list.len().fill_null(0) != 1) | (
            provenances.list.first().fill_null('').str.strip_chars() == ''
        )
    else:
        lacks_source = pl.lit(True)
    count_exprs.append(
        (filled & lacks_source).sum().alias(f'{column} without source')
    )
counts = (
    input_lf.join(output_lf, on='solantis_idx', suffix='__out')
    .select(count_exprs)
    .collect()
    .row(0, named=True)
)

for column in TARGET_COLUMNS:
    print(
        f'{column}: {counts[f"{column} empty"]} empty, '
        f'{counts[f"{column} filled"]} filled'
    )

for column in TARGET_COLUMNS:
    assert counts[f'{column} changed'] == 0, (
        f'{column}: {counts[f"{column} changed"]} existing values '
        'changed, fill only the empty cells'
    )
    assert counts.get(f'{column} blank', 0) == 0, (
        f'{column}: {counts[f"{column} blank"]} cells filled with blank '
        'text, leave a cell null when no value was found'
    )
    assert counts[f'{column} without source'] == 0, (
        f'{column}: {counts[f"{column} without source"]} filled cells '
        'lack exactly one source entry with a provenance'
        + ('' if has_source else ', df has no source column')
    )

# 6. the step filled at least one of the target cells that were empty when
# it started; a step that started with no empty target cells passes
empty_cells = sum(counts[f'{column} empty'] for column in TARGET_COLUMNS)
filled_cells = sum(counts[f'{column} filled'] for column in TARGET_COLUMNS)
assert empty_cells == 0 or filled_cells > 0, (
    f'the step filled none of the {empty_cells} empty cells in its target '
    f'columns {TARGET_COLUMNS}'
)
"""


def _parameters_code(
    step: EnrichedStep,
    dataset_profile: Optional[DatasetProfile],
) -> str:
    """Returns source code for the parameters cell.

    Args:
        step: Recovery step with input/output dataset URIs.
        dataset_profile: Dataset profile, or None if unavailable.

    Returns:
        Python source code assigning input_path, output_path, and
        dataset_profile.
    """
    if dataset_profile is None:
        profile_literal = 'None'
    else:
        profile_literal = pprint.pformat(
            dataset_profile.model_dump(), width=88, sort_dicts=False
        )
    return (
        '# Parameters\n'
        f'input_path = {step.input_dataset_uri!r}\n'
        f'output_path = {step.output_dataset_uri!r}\n'
        f'dataset_profile = {profile_literal}'
    )


def _input_markdown() -> str:
    return (
        '## Input dataset\n'
        '\n'
        '- `df_input` — the input dataset for this step (read-only, '
        'do not modify).\n'
        "- `df` — working copy to be modified by this step's code.\n"
        '\n'
        'The validation cell below checks `df` against `df_input`, so '
        "keep `df_input` unchanged and put this step's result in `df`."
    )


def _input_code() -> str:
    """Returns source code for the input cell.

    Reads the step's input dataset into `df_input` (read-only reference)
    and creates `df` as a working copy for the coding agent.
    Displays `df_input`. Reads from the `input_path` variable declared
    in the parameters cell.
    """
    return (
        'df_input = pl.read_parquet(input_path)\n'
        'df = df_input.clone()\n'
        'df_input'
    )


def _imports_code(step: EnrichedStep) -> str:
    """Returns source code for the imports cell.

    Args:
        step: The step the notebook is for.

    Returns:
        The imports of the step's notebook. Every notebook imports polars;
        an operator notebook also imports its operator functions, e.g.
            import polars as pl  # polars 1.32.3; write code for this version
            from solantis_operators.shared import build_fill_mask, fill
            from solantis_operators.web_lookup import extract, fetch
        and a novel notebook the shared functions that write found values
        into the empty cells, e.g.
            import polars as pl  # polars 1.32.3; write code for this version
            from solantis_operators.shared import build_fill_mask, fill
    """
    # every notebook: polars, with the installed version for the agent
    lines = [
        f'import polars as pl  # polars {pl.__version__}; write code for '
        'this version'
    ]
    operator = find_operator(step)
    # a novel notebook: the shared functions that write found values into
    # the empty cells, for the engineer to use where they fit
    if operator is None:
        lines.append(
            'from solantis_operators.shared import build_fill_mask, fill'
        )
    # an operator notebook: the shared functions every operator uses to
    # write its values, and use_local_fix for the engineer's local fixes
    if operator is not None:
        lines.append(
            'from solantis_operators.shared import build_fill_mask, fill, '
            'use_local_fix'
        )
    # a web lookup notebook: the web lookup functions that find the values
    if operator == 'web_lookup':
        lines.append('from solantis_operators.web_lookup import extract, fetch')
    return '\n'.join(lines)


def _profile_markdown() -> str:
    return (
        '## Dataset profile\n'
        'Per-column characteristics of the target dataset (dtype, kind, '
        'and kind-specific summary stats).'
    )


def _profile_code() -> str:
    """Returns source code for the profile cell.

    Displays the `dataset_profile` variable declared in the parameters
    cell. Trailing bare expression — Jupyter renders the dict as the
    cell output.
    """
    return 'dataset_profile'


def _null_report_markdown() -> str:
    """Returns the heading cell above the missing value summary cell.

    Returns:
        Markdown starting with "## Missing value summary".
    """
    return (
        '## Missing value summary\n'
        "Missing values in this step's target columns."
    )


def _null_report_code(target_columns: list[str]) -> str:
    """Returns source code for the missing value summary cell.

    The cell builds the missing value report of the step's input dataset,
    summarizes it for the step's target columns and prints the summary as
    a markdown table, so the engineer reads it as plain text.

    Args:
        target_columns: The columns the step fills, e.g. ["unit_price"].

    Returns:
        Python source for the cell, starting like
            from solantis_mvp.worker.helpers.missing_value_report import (
    """
    return (
        'from solantis_mvp.worker.helpers.missing_value_report import (\n'
        '    build_null_report,\n'
        '    format_missing_value_summary,\n'
        ')\n\n'
        'print(\n'
        '    format_missing_value_summary(\n'
        '        build_null_report(df_input.lazy()),\n'
        f'        target_columns={target_columns!r},\n'
        '    )\n'
        ')'
    )


def _source_markdown(source: SourceMetadata) -> str:
    handle = source.semantic_handle or source.source_handle
    desc = source.description or 'No description available.'
    return (
        '## Source dataset\n'
        '\n'
        f'**Source handle:** `{handle}`\n'
        '\n'
        f'{desc}\n'
        '\n'
        '`source_df` — the source dataset for this step (read-only, '
        'do not modify).'
    )


def _source_code(source_uri: str) -> str:
    """Returns source code for the source dataset cell.

    Reads the source file directly from its S3 URI via polars + fsspec.
    Source URIs are stable per step (known at notebook-build time) and
    don't vary between runs, so they're baked into the cell source
    rather than declared as parameters.

    Args:
        source_uri: S3 URI for the source file (e.g.
            's3://bucket/sources/geo.parquet'). Used verbatim as the
            path argument to polars' read_parquet / read_csv.

    Returns:
        Python source code for the cell: loads `source_df` from the
        S3 URI and displays it.
    """
    if source_uri.endswith('.csv'):
        return f'source_df = pl.read_csv({source_uri!r})\nsource_df'
    return f'source_df = pl.read_parquet({source_uri!r})\nsource_df'


def _source_metadata_markdown() -> str:
    return '## Source metadata\nColumn names, dtypes, and shape.'


def _source_metadata_code(source: SourceMetadata) -> str:
    if source.schema_info is None:
        return (
            '# source schema not available\nsource_schema = None\nsource_schema'
        )
    schema_literal = pprint.pformat(
        source.schema_info, width=88, sort_dicts=False
    )
    return f'source_schema = {schema_literal}\nsource_schema'


def _find_source_for_step(
    step: EnrichedStep,
    sources_metadata: list[SourceMetadata],
) -> SourceMetadata | None:
    """Match step.source_handle to a SourceMetadata entry.

    Returns None for the target_internal and public_web handles, or if
    no matching source is found.
    """
    if step.source_handle in SOURCELESS_HANDLES:
        return None
    for src in sources_metadata:
        # match on either handle: semantic_handle is assigned by the
        # profiler LLM and can be missing for an individual source
        if step.source_handle in (src.semantic_handle, src.source_handle):
            return src
    return None


def _write_baseline_validation_code(target_columns: list[str]) -> str:
    """Return the validation cell's code: the fixed baseline checks.

    Args:
        target_columns: The columns the step fills.

    Returns:
        Python source for the validation cell, an instruction for whoever
        edits the notebook, the step's target columns and the checks on
        the step's output. Starts like:
            # Checks on this step's output. Keep this cell as it is: when a
            # check fails, its message says what to change in the code above.
            TARGET_COLUMNS = ['wind_speed_kmh']
    """
    header = (
        "# Checks on this step's output. Keep this cell as it is: when a\n"
        '# check fails, its message says what to change in the code above.\n'
        f'TARGET_COLUMNS = {target_columns!r}\n'
    )
    return header + BASELINE_CHECKS_CODE


def _output_markdown() -> str:
    return '## Output\nWrites the filled dataset to the step output path.'


def _output_code() -> str:
    """Returns source code for the output cell.

    Writes `df` to the `output_path` variable declared in the parameters
    cell.
    """
    return 'df.write_parquet(output_path)'


def _create_markdown_cell(
    source: str, tag: str = 'context'
) -> nbformat.NotebookNode:
    """Returns a markdown cell with the given source and tag."""
    cell = nbformat.v4.new_markdown_cell(source=source)
    cell.metadata['tags'] = [tag]
    return cell


def _create_code_cell(source: str, tag: str) -> nbformat.NotebookNode:
    """Returns a code cell with the given source and tag."""
    cell = nbformat.v4.new_code_cell(source=source)
    cell.metadata['tags'] = [tag]
    return cell


def _create_input_copy_cells() -> tuple[
    nbformat.NotebookNode, nbformat.NotebookNode
]:
    """Returns the hidden cells that keep df_input as uploaded for the
    validation cell.

    The copy cell goes right below the input cell and the restore cell
    right above the validation cell, so the checks compare df against
    the input as uploaded, whatever the code in between did to df_input.
    Both are hidden from the engineer and locked by their tags.

    Returns:
        The copy cell and the restore cell, e.g.
            _df_input_copy = df_input.clone()
            df_input = _df_input_copy
    """
    copy_cell = _create_code_cell(
        source=(
            '# a copy of df_input as uploaded, for the validation cell\n'
            f'{INPUT_COPY_NAME} = df_input.clone()'
        ),
        tag='input',
    )
    restore_cell = _create_code_cell(
        source=(
            '# the validation cell checks df against df_input as uploaded\n'
            f'df_input = {INPUT_COPY_NAME}'
        ),
        tag='validation',
    )
    # Jupyter's flag for a collapsed cell; the engineer's read tools show
    # a cell with this flag only as a comment, e.g. "# hidden cell"
    for cell in (copy_cell, restore_cell):
        cell.metadata['jupyter'] = {'source_hidden': True}
    return copy_cell, restore_cell


def _execute_setup_cells(notebook: nbformat.NotebookNode) -> None:
    """Execute parameters/input/context cells via nbclient so their
    outputs are frozen into the notebook for the agent to read later.
    Validation and output cells are left unexecuted.
    """
    executable_tags = {'parameters', 'input', 'context'}
    executable_indices = [
        i
        for i, cell in enumerate(notebook.cells)
        if cell.cell_type == 'code'
        and set(cell.metadata.get('tags', [])) & executable_tags
    ]
    client = NotebookClient(
        notebook,
        timeout=60,
        allow_errors=False,
        record_timing=False,
    )
    with client.setup_kernel():
        for cell_index in executable_indices:
            client.execute_cell(
                cell=notebook.cells[cell_index],
                cell_index=cell_index,
            )


def build_step_notebook(
    step: EnrichedStep,
    dataset_profile: Optional[DatasetProfile],
    sources_metadata: Optional[list[SourceMetadata]] = None,
    run_setup_cells: bool = True,
    *,
    user_id: str,
    run_id: str,
) -> str:
    """Create, execute, and persist a per-step Jupyter notebook.

    Builds tagged code cells (input, dataset profile, null report,
    optionally source load + source metadata, baseline validation checks,
    output), the context and output cells preceded by a context markdown
    cell. With run_setup_cells, executes input and context code cells via
    nbclient so their outputs are frozen into the .ipynb file; validation
    and output cells are left unexecuted.

    Source cells are only added when the step uses a source-based
    strategy (step.source_handle matches a semantic_handle in
    sources_metadata). Skipped for target_internal and web_lookup.

    Args:
        step: the dispatched recovery step, providing input/output
            dataset URIs, description, target columns, strategy,
            validation criteria, source context, and expected confidence.
        dataset_profile: dataset profile propagated from parent
            state. If None, the profile cell renders a placeholder.
        sources_metadata: source dataset metadata from parent state.
            Used to find and load the source dataset for source-based
            strategies.
        run_setup_cells: Whether to execute the setup cells now, so an
            agent can read their outputs. Operator notebooks skip it.
        user_id: The user the run belongs to, for the run's folder.
        run_id: The run's id, for the run's folder.

    Returns:
        Absolute filesystem path to the written notebook, e.g.
        '/tmp/solantis_mvp/{user_id}/{run_id}/steps/step_1_notebook.ipynb'.
    """
    if step.input_dataset_uri is None:
        raise ValueError(
            f'step {step.step_id}: input_dataset_uri is not set — '
            'step_dispatcher must resolve it before notebook scaffolding'
        )
    if step.output_dataset_uri is None:
        raise ValueError(
            f'step {step.step_id}: output_dataset_uri is not set — '
            'step_dispatcher must resolve it before notebook scaffolding'
        )

    # e.g. step_id "step_1" -> <run folder>/steps/step_1_notebook.ipynb
    notebook_path = generate_run_tmp_path(
        user_id=user_id,
        run_id=run_id,
        folder='steps',
        file_name=f'{step.step_id}_notebook.ipynb',
    )

    # create a new notebook object
    notebook = nbformat.v4.new_notebook()
    # Papermill requires kernelspec + language_info to infer the kernel.
    notebook.metadata['kernelspec'] = {
        'display_name': 'Python 3',
        'language': 'python',
        'name': 'python3',
    }
    notebook.metadata['language_info'] = {'name': 'python'}

    # the hidden cells keeping df_input as uploaded for the validation cell
    copy_cell, restore_cell = _create_input_copy_cells()

    # build cell list — parameters cell comes first (Papermill
    # convention), then input + context, then validation + output.
    # Source cells are conditional on strategy.
    cells = [
        _create_code_cell(
            source=_parameters_code(step, dataset_profile), tag='parameters'
        ),
        _create_code_cell(source=_imports_code(step), tag='input'),
        _create_markdown_cell(source=_input_markdown()),
        _create_code_cell(source=_input_code(), tag='input'),
        copy_cell,
        _create_markdown_cell(source=_profile_markdown()),
        _create_code_cell(source=_profile_code(), tag='context'),
        _create_markdown_cell(source=_null_report_markdown()),
        _create_code_cell(
            source=_null_report_code(step.target_columns), tag='context'
        ),
    ]

    # add source cells for source-based strategies
    source = _find_source_for_step(step, sources_metadata or [])
    if source is not None:
        if source.s3_uri is None:
            raise ValueError(
                f'source {source.source_handle!r} has no s3_uri — '
                'load_null_profiler must set it for the notebook '
                'worker to read the source at execution time'
            )
        cells.extend(
            [
                _create_markdown_cell(source=_source_markdown(source)),
                _create_code_cell(
                    source=_source_code(source.s3_uri), tag='context'
                ),
                _create_markdown_cell(source=_source_metadata_markdown()),
                _create_code_cell(
                    source=_source_metadata_code(source), tag='context'
                ),
            ]
        )

    cells.extend(
        [
            restore_cell,
            _create_code_cell(
                source=_write_baseline_validation_code(step.target_columns),
                tag='validation',
            ),
            _create_markdown_cell(source=_output_markdown()),
            _create_code_cell(source=_output_code(), tag='output'),
        ]
    )

    notebook.cells = cells

    # the setup cells' outputs are only read by the engineer agent
    if run_setup_cells:
        _execute_setup_cells(notebook)

    # write the notebook to the file system path
    nbformat.write(notebook, notebook_path)
    log.info(
        '📓 [notebook_builder] wrote step notebook %r (cells=%d)',
        notebook_path,
        len(notebook.cells),
    )
    # return the path to the notebook
    return notebook_path


def _find_validation_cell_index(nb: nbformat.NotebookNode) -> int:
    """Find the index of the validation code cell.

    Args:
        nb: The step notebook.

    Returns:
        The index of the first code cell tagged "validation"; cells
        inserted at this index land right before the checks.
    """
    for index, cell in enumerate(nb.cells):
        if cell.cell_type == 'code' and 'validation' in (
            cell.metadata.get('tags') or []
        ):
            return index
    raise ValueError('No validation code cell found in notebook')


# the operator function calls, each written once as a pair of (markdown
# with heading and description, code that calls the function and shows a
# preview); an operator lists the calls it runs, in order

# web lookup: fetch the pages that may hold the missing values
FETCH_WEB_PAGES = (
    '## Fetch web pages\n'
    '\n'
    '- One request per distinct key value, built from REQUEST_TEMPLATE\n'
    f'- The preview shows the first {PREVIEW_ROWS} requests only, each with '
    'how many pages it returned',
    'fetched = fetch(\n'
    '    df, TARGET_COLUMNS, KEY_COLUMNS, SOURCE_TYPE, REQUEST_TEMPLATE\n'
    ')\n'
    "fetched.select('request', pl.col('pages').list.len().alias('pages'))"
    f'.head({PREVIEW_ROWS}).collect()',
)
# web lookup: the same fetch for a step that looks up only the rows its
# source holds, the rows matching ROWS_COVERED
FETCH_WEB_PAGES_WITH_ROWS_COVERED = (
    '## Fetch web pages\n'
    '\n'
    '- One request per distinct key value, built from REQUEST_TEMPLATE\n'
    '- Only the rows matching ROWS_COVERED are looked up\n'
    f'- The preview shows the first {PREVIEW_ROWS} requests only, each with '
    'how many pages it returned',
    'fetched = fetch(\n'
    '    df,\n'
    '    TARGET_COLUMNS,\n'
    '    KEY_COLUMNS,\n'
    '    SOURCE_TYPE,\n'
    '    REQUEST_TEMPLATE,\n'
    '    ROWS_COVERED,\n'
    ')\n'
    "fetched.select('request', pl.col('pages').list.len().alias('pages'))"
    f'.head({PREVIEW_ROWS}).collect()',
)
# web lookup: extract the missing values from the fetched pages
EXTRACT_VALUES_FROM_WEB_PAGES = (
    '## Extract missing values from web pages\n'
    '\n'
    "- An LLM reads each target column's value from the pages, following "
    'EXTRACT_INSTRUCTIONS\n'
    f'- The preview shows the first {PREVIEW_ROWS} key values only, each '
    'with the value found and the page that states it',
    'found = extract(fetched, EXTRACT_INSTRUCTIONS)\n'
    f'found.head({PREVIEW_ROWS}).collect()',
)
# shared by every lookup-style operator: turn the values found per key
# value into the fill mask, one row per target row
MATCH_VALUES_TO_ROWS = (
    '## Match found values to target rows\n'
    '\n'
    '- Each found value is assigned to every target row with the same key '
    'value\n'
    f'- The preview shows the first {PREVIEW_ROWS} target rows only, each '
    'with the value it will be filled with',
    'fill_mask = build_fill_mask(df, found, KEY_COLUMNS, TARGET_COLUMNS)\n'
    f'fill_mask.head({PREVIEW_ROWS}).collect()',
)
# shared by every operator: write the fill mask into the empty cells
FILL_EMPTY_CELLS = (
    '## Fill empty target cells\n'
    '\n'
    '- Empty target cells are filled with the matched values; existing '
    'values stay\n'
    '- Each filled cell gets a source entry saying where its value came '
    'from\n'
    f'- The preview shows the first {PREVIEW_ROWS} filled rows only, with '
    'their target columns and source',
    'df = fill(df, fill_mask, TARGET_COLUMNS, SOURCE_HANDLE).collect()\n'
    '# the filled rows: those whose row id is in the fill mask\n'
    'filled_rows = df.lazy().join(\n'
    "    fill_mask.select('solantis_idx'), on='solantis_idx', how='semi'\n"
    ')\n'
    "filled_rows.select('solantis_idx', *TARGET_COLUMNS, 'source')"
    f'.head({PREVIEW_ROWS}).collect()',
)


def _find_operator_parameters(
    operator: str, step: EnrichedStep
) -> dict[str, object]:
    """Find the values an operator's functions run with.

    Args:
        operator: The operator the step runs, e.g. 'web_lookup'.
        step: The operator step, holding the operator's spec.

    Returns:
        The operator parameters by name, in notebook order, e.g.
            {'TARGET_COLUMNS': ['publisher'], 'KEY_COLUMNS': ['isbn'],
             ..., 'SOURCE_HANDLE': 'public_web'}
    """
    if operator == 'web_lookup':
        web_lookup_spec = step.web_lookup_spec
        assert web_lookup_spec is not None, f'step {step.step_id} has no spec'
        parameters: dict[str, object] = {
            'TARGET_COLUMNS': step.target_columns,
            'KEY_COLUMNS': web_lookup_spec.key_columns,
            'SOURCE_TYPE': web_lookup_spec.source_type,
            'REQUEST_TEMPLATE': web_lookup_spec.request_template,
        }
        # the filter shows only when the step limits its rows, so a step
        # that looks up every row reads as before
        if web_lookup_spec.rows_covered:
            parameters['ROWS_COVERED'] = web_lookup_spec.rows_covered
        parameters['EXTRACT_INSTRUCTIONS'] = (
            web_lookup_spec.extract_instructions
        )
        parameters['SOURCE_HANDLE'] = PUBLIC_WEB_HANDLE
        return parameters
    raise ValueError(f'unknown operator {operator!r}')


def _write_operator_parameters_code(parameters: dict[str, object]) -> str:
    """Write the Operator parameters cell's code.

    Args:
        parameters: The operator parameters by name, e.g.
            {'KEY_COLUMNS': ['isbn'], 'SOURCE_TYPE': 'search'}.

    Returns:
        One assignment per parameter; a dict is spread over several lines
        when long, e.g.
            KEY_COLUMNS = ['isbn']
            SOURCE_TYPE = 'search'
    """
    return '\n'.join(
        f'{name} = {pprint.pformat(value, width=79, sort_dicts=False)}'
        for name, value in parameters.items()
    )


def _write_operator_call_cells(
    operator: str, parameters: dict[str, object]
) -> list[nbformat.NotebookNode]:
    """Write the operator function calls: the steps that run the operator.

    Args:
        operator: The operator the step runs, e.g. 'web_lookup'.
        parameters: The operator parameters by name, e.g.
            {'TARGET_COLUMNS': ['publisher'], 'KEY_COLUMNS': ['isbn'],
             ..., 'SOURCE_HANDLE': 'public_web'}.

    Returns:
        Per call, in order, a markdown cell with a heading and a short
        description, then a code cell calling one operator function with
        the operator parameters and showing a preview of its result, e.g.
            [markdown]  ## Fetch web pages
                        - One request per distinct key value, built from
                          REQUEST_TEMPLATE
            [code]      fetched = fetch(df, TARGET_COLUMNS, ...)
    """
    # the calls the operator runs, in order
    if operator == 'web_lookup':
        # a step that limits the rows its source covers has ROWS_COVERED as a
        # parameter, and only then does the engineer see the fetch cell that
        # passes it on
        fetch_web_pages = (
            FETCH_WEB_PAGES_WITH_ROWS_COVERED
            if 'ROWS_COVERED' in parameters
            else FETCH_WEB_PAGES
        )
        calls = [
            fetch_web_pages,
            EXTRACT_VALUES_FROM_WEB_PAGES,
            MATCH_VALUES_TO_ROWS,
            FILL_EMPTY_CELLS,
        ]
    else:
        raise ValueError(f'unknown operator {operator!r}')

    cells = []
    for markdown, code in calls:
        # the tag 'operator_call' locks the cell against the engineer's edit
        # tools and marks where the engineer's new cells go: above the calls
        cells.append(
            _create_markdown_cell(source=markdown, tag='operator_call')
        )
        cells.append(_create_code_cell(source=code, tag='operator_call'))
    return cells


def insert_operator_cells(notebook_path: str, step: EnrichedStep) -> None:
    """Add the cells that run the step's operator to its notebook.

    Inserts, before the validation cell, a short task cell, the Operator
    parameters cell and the sections calling the operator functions.

    Args:
        notebook_path: Path to the .ipynb file.
        step: The operator step.
    """
    operator = find_operator(step)
    if operator is None:
        raise ValueError(f'step {step.step_id} runs no operator')

    # a short task cell, so a user sees what the step fills before the
    # operator runs: its rule and target columns
    target_columns = ', '.join(step.target_columns)
    task_cell = _create_markdown_cell(
        source=(
            f'## Task\n\n{step.rule}\n\n### Target columns\n\n{target_columns}'
        ),
        tag='task',
    )
    parameters_heading = _create_markdown_cell(
        source=(
            '## Operator parameters\n'
            '\n'
            '- The values the operator functions below run with'
        )
    )
    # create the code cell with the operator's parameters
    parameters = _find_operator_parameters(operator, step)
    parameters_cell = _create_code_cell(
        source=_write_operator_parameters_code(parameters),
        tag='operator_parameters',
    )
    # the operator cells in notebook order: the task cell, the Operator
    # parameters heading and cell, then the operator function calls
    operator_cells = [
        task_cell,
        parameters_heading,
        parameters_cell,
    ] + _write_operator_call_cells(operator, parameters)

    # insert the operator cells, in order, right before the validation cell
    nb = nbformat.read(notebook_path, as_version=4)
    insert_idx = _find_validation_cell_index(nb)
    nb.cells[insert_idx:insert_idx] = operator_cells
    nbformat.write(nb, notebook_path)
    log.info(
        '📓 [notebook_builder] inserted %d operator cells at index %d in %r',
        len(operator_cells),
        insert_idx,
        notebook_path,
    )


def insert_task_cell(
    notebook_path: str,
    step: EnrichedStep,
) -> None:
    """Insert a task instruction markdown cell into the notebook.

    Creates a markdown cell tagged "task" describing the step's
    rule, target columns, strategy, retrieval procedure and source
    handle. Inserts it before the validation cell.

    Args:
        notebook_path: Path to the .ipynb file.
        step: The recovery step with task details.
    """
    nb = nbformat.read(notebook_path, as_version=4)

    target_columns = ', '.join(step.target_columns)

    content = (
        '## Task\n'
        '\n'
        f'{step.rule}\n'
        '\n'
        '### Target columns\n'
        '\n'
        f'{target_columns}\n'
        '\n'
        '### Strategy\n'
        '\n'
        f'{step.strategy}\n'
        '\n'
        '### Retrieval procedure\n'
        '\n'
        f'{step.retrieval_procedure}\n'
        '\n'
        '### Source handle\n'
        '\n'
        f'`{step.source_handle}`'
    )

    cell = _create_markdown_cell(source=content, tag='task')

    insert_idx = _find_validation_cell_index(nb)

    # insert the task cell before the validation cell
    nb.cells.insert(insert_idx, cell)

    nbformat.write(nb, notebook_path)
    log.info(
        '📓 [notebook_builder] inserted task cell at index %d in %r',
        insert_idx,
        notebook_path,
    )


def insert_seed_code_cell(notebook_path: str) -> None:
    """Insert an empty seed code cell tagged "code" into the notebook.

    Inserts immediately after the last cell tagged "task", before the
    validation cell. This is the first cell in the agent's working
    space — write tools will fill or replace it on first use.

    Args:
        notebook_path: Path to the .ipynb file.
    """
    nb = nbformat.read(notebook_path, as_version=4)

    task_idx = None
    for i, cell in enumerate(nb.cells):
        if 'task' in (cell.metadata.get('tags') or []):
            task_idx = i
    if task_idx is None:
        raise ValueError(
            'No task cell found — insert_task_cell must be called first'
        )

    cell = _create_code_cell(source='# your code goes here', tag='code')

    # insert the seed code cell after the task cell and above
    # the validation cell
    nb.cells.insert(task_idx + 1, cell)

    nbformat.write(nb, notebook_path)
    log.info(
        '📓 [notebook_builder] inserted seed code cell at index %d in %r',
        task_idx + 1,
        notebook_path,
    )
