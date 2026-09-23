"""Build and execute per-step Jupyter notebooks for the templating engineer."""

import inspect
import logging
import pprint
from typing import Optional

import nbformat
from nbclient import NotebookClient

from solantis_mvp.helpers.file_storage import (
    download_s3_to_tmp,
    s3_uri_to_key,
)
from solantis_mvp.worker.config import settings as app_settings
from solantis_mvp.worker.schemas.dataset_profile import DatasetProfile
from solantis_mvp.worker.schemas.imputation_plan import StepUnion
from solantis_mvp.worker.schemas.source_metadata import SourceMetadata
from solantis_operators.web_lookup import extract, fetch

log = logging.getLogger('solantis.graph')


def _parameters_code(
    step: StepUnion,
    dataset_profile: Optional[DatasetProfile],
) -> str:
    """Returns source code for the parameters cell.

    Args:
        step: Imputation step with input/output dataset URIs.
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
        '- `df` — working copy to be modified by the imputation code.\n'
        '\n'
        'The validation cell should compare `df` against `df_input` '
        'to verify correctness.'
    )


def _input_code() -> str:
    """Returns source code for the input cell.

    Reads the step's input dataset into `df_input` (read-only reference)
    and creates `df` as a working copy for the coding agent.
    Displays `df_input`. Reads from the `input_path` variable declared
    in the parameters cell.
    """
    return (
        'import polars as pl\n\n'
        'df_input = pl.read_parquet(input_path)\n'
        'df = df_input.clone()\n'
        'df_input'
    )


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
    return (
        '## Null report\n'
        'Missing value information for the step input dataset '
        '(dataset-level and per-column).'
    )


def _null_report_code() -> str:
    """Returns source code for the null report cell.

    Builds the null report for the current input dataset
    and displays the null report as a JSON string.
    """
    return (
        'from solantis_mvp.worker.helpers.missing_value_report import (\n'
        '    build_null_report,\n'
        ')\n\n'
        'null_report = build_null_report(df_input.lazy())\n'
        'null_report.model_dump()'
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
    step: StepUnion,
    sources_metadata: list[SourceMetadata],
) -> SourceMetadata | None:
    """Match step.source_handle to a SourceMetadata entry.

    Returns None for target_internal and web_lookup strategies, or if
    no matching source is found.
    """
    if step.source_handle in ('target_internal', 'web_lookup'):
        return None
    for src in sources_metadata:
        # match on either handle: semantic_handle is assigned by the
        # profiler LLM and can be missing for an individual source
        if step.source_handle in (src.semantic_handle, src.source_handle):
            return src
    return None


def render_validation_markdown(step: StepUnion) -> str:
    """Returns markdown for the validation cell.

    Displays the step objective, validation criteria, target columns,
    strategy, and expected confidence. Validation code should be written
    in the cell below.
    """
    target_columns = ', '.join(step.target_columns)
    return (
        '## Validation\n'
        '\n'
        f'**Step objective:** {step.rule}\n'
        '\n'
        f'**Validation criteria:** {step.validation_criteria}\n'
        '\n'
        f'**Target columns (to be imputed):** {target_columns}\n'
        '\n'
        f'**Strategy:** {step.strategy}\n'
        '\n'
        f'**Expected confidence:** {step.expected_confidence}\n'
        '\n'
        'Write assertion-based validation code in the cell below that '
        'verifies these criteria are met, along with the global baseline '
        'checks.'
    )


def _output_markdown() -> str:
    return '## Output\nWrites the imputed dataset to the step output path.'


def _output_code() -> str:
    """Returns source code for the output cell.

    Writes `df` to the `output_path` variable declared in the parameters
    cell.
    """
    return 'df.write_parquet(output_path)'


def _context_md_cell(source: str) -> nbformat.NotebookNode:
    """Returns a markdown cell with the given source and 'context' tag."""
    cell = nbformat.v4.new_markdown_cell(source=source)
    cell.metadata['tags'] = ['context']
    return cell


def _code_cell(source: str, tag: str) -> nbformat.NotebookNode:
    """Returns a code cell with the given source and tag."""
    cell = nbformat.v4.new_code_cell(source=source)
    cell.metadata['tags'] = [tag]
    return cell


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
    step: StepUnion,
    dataset_profile: Optional[DatasetProfile],
    sources_metadata: Optional[list[SourceMetadata]] = None,
) -> str:
    """Create, execute, and persist a per-step Jupyter notebook.

    Builds tagged code cells (input, dataset profile, null report,
    optionally source load + source metadata, empty validation, output)
    each preceded by a context markdown cell. Executes input and context
    code cells via nbclient so their outputs are frozen into the .ipynb
    file; validation and output cells are left unexecuted.

    Source cells are only added when the step uses a source-based
    strategy (step.source_handle matches a semantic_handle in
    sources_metadata). Skipped for target_internal and web_lookup.

    Args:
        step: the dispatched imputation step, providing input/output
            dataset URIs, description, target columns, strategy,
            validation criteria, source context, and expected confidence.
        dataset_profile: sample dataset profile propagated from parent
            state. If None, the profile cell renders a placeholder.
        sources_metadata: source dataset metadata from parent state.
            Used to find and load the source dataset for source-based
            strategies.

    Returns:
        Absolute filesystem path to the written notebook.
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

    # e.g. step_id "step_1" -> /tmp/step_1_notebook.ipynb
    notebook_path = f'/tmp/{step.step_id}_notebook.ipynb'

    # create a new notebook object
    notebook = nbformat.v4.new_notebook()
    # Papermill requires kernelspec + language_info to infer the kernel.
    notebook.metadata['kernelspec'] = {
        'display_name': 'Python 3',
        'language': 'python',
        'name': 'python3',
    }
    notebook.metadata['language_info'] = {'name': 'python'}

    # build cell list — parameters cell comes first (Papermill
    # convention), then input + context, then validation + output.
    # Source cells are conditional on strategy.
    cells = [
        _code_cell(_parameters_code(step, dataset_profile), 'parameters'),
        _context_md_cell(_input_markdown()),
        _code_cell(_input_code(), 'input'),
        _context_md_cell(_profile_markdown()),
        _code_cell(_profile_code(), 'context'),
        _context_md_cell(_null_report_markdown()),
        _code_cell(_null_report_code(), 'context'),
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
                _context_md_cell(_source_markdown(source)),
                _code_cell(_source_code(source.s3_uri), 'context'),
                _context_md_cell(_source_metadata_markdown()),
                _code_cell(_source_metadata_code(source), 'context'),
            ]
        )

    cells.extend(
        [
            _context_md_cell(render_validation_markdown(step)),
            _code_cell('', 'validation'),
            _context_md_cell(_output_markdown()),
            _code_cell(_output_code(), 'output'),
        ]
    )

    notebook.cells = cells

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


def prepare_adapt_notebook(
    sample_notebook_s3_uri: str,
    step: StepUnion,
    dataset_profile: Optional[DatasetProfile],
) -> tuple[str, str]:
    """Download a step's sample-run notebook to adapt, update its
    parameters and validation markdown cells for the full dataset, and
    re-execute setup cells so frozen outputs reflect full-dataset data.

    Args:
        sample_notebook_s3_uri: s3://bucket/key URI of the step's
            sample-run notebook to adapt.
        step: Full-mode imputation step. Its input_dataset_uri,
            output_dataset_uri, and the fields rendered into the
            validation markdown (rule, validation_criteria,
            target_columns, strategy, expected_confidence) drive the
            cell updates.
        dataset_profile: Full-mode dataset profile, or None.

    Returns:
        (local_path, existing_validation_code) — the notebook to adapt
        on the local filesystem and the existing validation code cell
        source for the templating-engineer prompt.
    """
    # download notebook to adapt from S3
    bucket = app_settings.aws_data_bucket
    s3_key = s3_uri_to_key(sample_notebook_s3_uri)
    local_path = download_s3_to_tmp(s3_key, bucket)

    nb = nbformat.read(local_path, as_version=4)

    # update parameters cell + validation markdown cell; capture
    # existing validation code source for prompt construction
    existing_validation_code = ''
    for cell in nb.cells:
        tags = set(cell.metadata.get('tags') or [])
        if 'parameters' in tags:
            cell.source = _parameters_code(step, dataset_profile)
        elif 'validation' in tags and cell.cell_type == 'markdown':
            cell.source = render_validation_markdown(step)
        elif 'validation' in tags and cell.cell_type == 'code':
            existing_validation_code = cell.source

    # re-execute parameters/input/context cells against full-dataset data
    _execute_setup_cells(nb)
    # persist the updated notebook back to the local path
    nbformat.write(nb, local_path)
    log.info(
        '📓 [notebook_builder] prepared notebook to adapt %r (cells=%d)',
        local_path,
        len(nb.cells),
    )
    return local_path, existing_validation_code


def _find_validation_markdown_index(nb: nbformat.NotebookNode) -> int:
    """Find the index of the validation markdown cell.

    This is the markdown cell immediately before the first code cell
    tagged "validation".
    """
    for i, cell in enumerate(nb.cells):
        if cell.cell_type == 'code' and 'validation' in (
            cell.metadata.get('tags') or []
        ):
            if i > 0 and nb.cells[i - 1].cell_type == 'markdown':
                return i - 1
            return i
    raise ValueError('No validation code cell found in notebook')


def _write_web_lookup_section(step: StepUnion) -> str:
    """Write the task cell part that tells the engineer how to run a web
    lookup step.

    Args:
        step: The step the task cell is for.

    Returns:
        For a web lookup step, its specification as ready-to-copy Python
        values and the signature and docstring of `fetch` and `extract`,
        read from the code. An empty string for any other step. Example:
            ### Web lookup specification

            ```python
            TARGET_COLUMNS = ['city']
            KEY_COLUMNS = ['museum_name']
            SOURCE_TYPE = 'search'
            REQUEST_TEMPLATE = '{museum_name} museum city'
            EXTRACT_INSTRUCTIONS = {'city': 'City the museum is in'}
            ```

            ### Documentation of fetch and extract

            ```
            fetch(target, target_columns, key_columns, ...)

            Fetch the web pages that hold the missing target column
            values. ...
            ```
    """
    web_lookup = step.web_lookup
    if web_lookup is None:
        return ''

    # the specification as Python values the engineer copies into its code
    spec_lines = [
        f'TARGET_COLUMNS = {step.target_columns!r}',
        f'KEY_COLUMNS = {web_lookup.key_columns!r}',
        f'SOURCE_TYPE = {web_lookup.source_type!r}',
        f'REQUEST_TEMPLATE = {web_lookup.request_template!r}',
        f'EXTRACT_INSTRUCTIONS = {web_lookup.extract_instructions!r}',
    ]
    # each function's signature and docstring, read from the code itself;
    # polars types are shortened, e.g. polars.lazyframe.frame.LazyFrame
    # becomes pl.LazyFrame
    function_docs = [
        f'{function.__name__}'
        + str(inspect.signature(function))
        .replace('polars.dataframe.frame.', 'pl.')
        .replace('polars.lazyframe.frame.', 'pl.')
        + f'\n\n{inspect.getdoc(function)}'
        for function in (fetch, extract)
    ]
    return (
        '\n\n### Web lookup specification\n\n'
        '```python\n' + '\n'.join(spec_lines) + '\n```\n\n'
        '### Documentation of fetch and extract\n\n'
        '```\n' + '\n\n'.join(function_docs) + '\n```'
    )


def insert_task_cell(
    notebook_path: str,
    step: StepUnion,
) -> None:
    """Insert a task instruction markdown cell into the notebook.

    Creates a markdown cell tagged "task" describing the step's
    objective, target columns, strategy, source context, and source
    handle, plus for a web lookup step its web lookup specification and
    the docs of `fetch` and `extract`. Inserts it before the validation
    markdown cell.

    Args:
        notebook_path: Path to the .ipynb file.
        step: The imputation step with task details.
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
    # web lookup steps also get their specification and the function docs
    content += _write_web_lookup_section(step)

    cell = nbformat.v4.new_markdown_cell(source=content)
    cell.metadata['tags'] = ['task']

    insert_idx = _find_validation_markdown_index(nb)

    # insert the task cell before the validation markdown cell
    nb.cells.insert(insert_idx, cell)

    nbformat.write(nb, notebook_path)
    log.info(
        '📋 [notebook_builder] inserted task cell at index %d in %r',
        insert_idx,
        notebook_path,
    )


def insert_seed_code_cell(notebook_path: str) -> None:
    """Insert an empty seed code cell tagged "code" into the notebook.

    Inserts immediately after the last cell tagged "task", before the
    validation markdown. This is the first cell in the agent's working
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

    cell = nbformat.v4.new_code_cell(source='# your code goes here')
    cell.metadata['tags'] = ['code']

    # insert the seed code cell after the task cell and above
    # the validation markdown cell
    nb.cells.insert(task_idx + 1, cell)

    nbformat.write(nb, notebook_path)
    log.info(
        '🌱 [notebook_builder] inserted seed code cell at index %d in %r',
        task_idx + 1,
        notebook_path,
    )


def strip_code_and_task_cells(notebook_uri: str) -> None:
    """Remove cells tagged 'code' or 'task' (the coding-engineer
    working space).

    Called by templating_engineer when an adapt decision is
    adapted=True and the next stop is engineer for fresh
    imputation code — engineer's first-entry scaffolding
    block re-inserts a fresh task cell + seed cell.

    Args:
        notebook_uri: Path to the .ipynb file.
    """
    nb = nbformat.read(notebook_uri, as_version=4)
    # keep cells whose tags do not intersect with {'code', 'task'}
    nb.cells = [
        cell
        for cell in nb.cells
        if not (set(cell.metadata.get('tags') or []) & {'code', 'task'})
    ]
    nbformat.write(nb, notebook_uri)
    log.info(
        '🧹 [notebook_builder] stripped code/task cells from %r '
        '(remaining cells=%d)',
        notebook_uri,
        len(nb.cells),
    )


def replace_task_cell(notebook_uri: str, step: StepUnion) -> None:
    """Remove the existing 'task' cell and insert a fresh one for `step`.

    Used by engineer on first reuse-failure entry, where the
    sample-run notebook's task cell still reflects the sample step.

    Args:
        notebook_uri: Path to the .ipynb file.
        step: The full-mode imputation step whose details are rendered
            into the new task cell.
    """
    # strip the existing task cell, then reuse insert_task_cell to add
    # a fresh one positioned correctly relative to the validation cell
    nb = nbformat.read(notebook_uri, as_version=4)
    nb.cells = [
        cell
        for cell in nb.cells
        if 'task' not in (cell.metadata.get('tags') or [])
    ]
    nbformat.write(nb, notebook_uri)
    insert_task_cell(notebook_uri, step)
