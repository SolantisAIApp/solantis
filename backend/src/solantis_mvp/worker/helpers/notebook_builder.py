"""Build and execute per-step Jupyter notebooks for the templating engineer."""

import logging
import pprint
from pathlib import Path
from typing import Optional

import nbformat
from nbclient import NotebookClient

from solantis_mvp.worker.schemas.dataset_profile import DatasetProfile
from solantis_mvp.worker.schemas.imputation_plan import ImputationStep
from solantis_mvp.worker.schemas.source_metadata import SourceMetadata

log = logging.getLogger('horizon.graph')


def _ensure_symlink(source_path: str, link_path: str) -> None:
    """Create a symlink at link_path pointing to source_path.

    No-op if source_path and link_path are the same, or if
    link_path already exists. Allows cell code using
    /tmp/{filename} to resolve on the graph worker where files
    live at deeper paths.

    Args:
        source_path: Actual file location on the graph worker.
        link_path: Flat /tmp/{filename} path used in cell code.
    """
    if Path(source_path).resolve() == Path(link_path).resolve():
        return
    link = Path(link_path)
    if link.exists() or link.is_symlink():
        link.unlink()
    link.symlink_to(Path(source_path).resolve())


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


def _input_code(input_dataset_uri: str) -> str:
    """Returns source code for the input cell.

    Reads the step's input dataset into `df_input` (read-only reference)
    and creates `df` as a working copy for the coding agent.
    Displays `df_input`.

    Uses /tmp/{filename} so the path resolves on the notebook
    executor where download_s3_to_tmp writes files.
    """
    path = f'/tmp/{Path(input_dataset_uri).name}'
    return (
        'import polars as pl\n\n'
        f'df_input = pl.read_parquet({path!r})\n'
        'df = df_input.clone()\n'
        'df_input'
    )


def _profile_markdown() -> str:
    return (
        '## Dataset profile\n'
        'Per-column characteristics of the target dataset (dtype, kind, '
        'and kind-specific summary stats).'
    )


def _profile_code(dataset_profile: Optional[DatasetProfile]) -> str:
    """Returns source code for the profile cell.

    Embeds the dataset profile as a Python dict literal — pprint handles
    string escaping (quotes, unicode) so the cell parses regardless of
    profile contents.
    """
    # should never happen, but keep the check for safety
    if dataset_profile is None:
        return (
            '# dataset profile not available for this run\n'
            'dataset_profile = None\n'
            'dataset_profile'
        )
    profile_literal = pprint.pformat(
        dataset_profile.model_dump(), width=88, sort_dicts=False
    )
    return f'dataset_profile = {profile_literal}\ndataset_profile'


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
        '    build_workflow_null_report,\n'
        ')\n\n'
        'null_report = build_workflow_null_report(df_input)\n'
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

    Uses /tmp/{filename} so the path resolves on the notebook
    executor where download_s3_to_tmp writes files.
    """
    path = f'/tmp/{Path(source_uri).name}'
    if source_uri.endswith('.csv'):
        return f'source_df = pl.read_csv({path!r})\nsource_df'
    return f'source_df = pl.read_parquet({path!r})\nsource_df'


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
    step: ImputationStep,
    sources_metadata: list[SourceMetadata],
) -> SourceMetadata | None:
    """Match step.source_handle to a SourceMetadata entry.

    Returns None for target_internal and web_lookup strategies, or if
    no matching source is found.
    """
    if step.source_handle in ('target_internal', 'web_lookup'):
        return None
    for src in sources_metadata:
        if src.semantic_handle == step.source_handle:
            return src
    return None


def _validation_markdown(step: ImputationStep) -> str:
    """Returns markdown for the validation cell.

    Displays the step objective, validation criteria, target columns,
    strategy, and expected confidence. Validation code should be written
    in the cell below.
    """
    target_columns = ', '.join(step.target_columns)
    return (
        '## Validation\n'
        '\n'
        f'**Step objective:** {step.description}\n'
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


def _output_code(output_dataset_uri: str) -> str:
    """Returns source code for the output cell.

    Uses /tmp/{filename} so the path resolves on the notebook
    executor where download_s3_to_tmp writes files.
    """
    path = f'/tmp/{Path(output_dataset_uri).name}'
    return f'df.write_parquet({path!r})'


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


def build_step_notebook(
    step: ImputationStep,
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

    # Cell code references /tmp/{filename} so it resolves on
    # both the graph worker and the notebook executor. On the
    # graph worker the actual files may live at deeper paths
    # (e.g. /tmp/solantis_mvp/{user_id}/{run_id}/...) so we
    # create symlinks at /tmp/{filename} before executing the
    # input and context cells during scaffolding.
    _ensure_symlink(
        step.input_dataset_uri,
        f'/tmp/{Path(step.input_dataset_uri).name}',
    )

    # create a new notebook object
    notebook = nbformat.v4.new_notebook()

    # build cell list — source cells are conditional on strategy
    cells = [
        _context_md_cell(_input_markdown()),
        _code_cell(_input_code(step.input_dataset_uri), 'input'),
        _context_md_cell(_profile_markdown()),
        _code_cell(_profile_code(dataset_profile), 'context'),
        _context_md_cell(_null_report_markdown()),
        _code_cell(_null_report_code(), 'context'),
    ]

    # add source cells for source-based strategies
    source = _find_source_for_step(step, sources_metadata or [])
    if source is not None:
        # symlink source file for graph worker execution
        _ensure_symlink(
            source.uri,
            f'/tmp/{Path(source.uri).name}',
        )
        cells.extend(
            [
                _context_md_cell(_source_markdown(source)),
                _code_cell(_source_code(source.uri), 'context'),
                _context_md_cell(_source_metadata_markdown()),
                _code_cell(_source_metadata_code(source), 'context'),
            ]
        )

    cells.extend(
        [
            _context_md_cell(_validation_markdown(step)),
            _code_cell('', 'validation'),
            _context_md_cell(_output_markdown()),
            _code_cell(_output_code(step.output_dataset_uri), 'output'),
        ]
    )

    notebook.cells = cells

    # Execute input and context code cells so their outputs are frozen
    # into the notebook for the agent to read later. The validation and
    # output cells are left unexecuted.
    executable_tags = {'input', 'context'}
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
    # execute cells of type 'code' with the 'input' and 'context' tags
    with client.setup_kernel():
        for cell_index in executable_indices:
            client.execute_cell(
                cell=notebook.cells[cell_index],
                cell_index=cell_index,
            )

    # write the notebook to the file system path
    nbformat.write(notebook, notebook_path)
    log.info(
        '📓 [notebook_builder] wrote step notebook %r (cells=%d)',
        notebook_path,
        len(notebook.cells),
    )
    # return the path to the notebook
    return notebook_path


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


def insert_task_cell(
    notebook_path: str,
    step: ImputationStep,
) -> None:
    """Insert a task instruction markdown cell into the notebook.

    Creates a markdown cell tagged "task" describing the step's
    objective, target columns, strategy, source context, and source
    handle. Inserts it before the validation markdown cell.

    Args:
        notebook_path: Path to the .ipynb file.
        step: The imputation step with task details.
    """
    nb = nbformat.read(notebook_path, as_version=4)

    target_columns = ', '.join(step.target_columns)

    content = (
        '## Task\n'
        '\n'
        f'{step.description}\n'
        '\n'
        '### Target columns\n'
        '\n'
        f'{target_columns}\n'
        '\n'
        '### Strategy\n'
        '\n'
        f'{step.strategy}\n'
        '\n'
        '### Source context\n'
        '\n'
        f'{step.source_context}\n'
        '\n'
        '### Source handle\n'
        '\n'
        f'`{step.source_handle}`'
    )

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
