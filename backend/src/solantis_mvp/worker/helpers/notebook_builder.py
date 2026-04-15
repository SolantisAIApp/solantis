"""Build and execute per-step Jupyter notebooks for the templating engineer."""

import logging
import pprint
from typing import Optional

import nbformat
from nbclient import NotebookClient

from solantis_mvp.worker.schemas.dataset_profile import DatasetProfile
from solantis_mvp.worker.schemas.imputation_plan import ImputationStep

log = logging.getLogger('horizon.graph')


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
    """
    return (
        'import polars as pl\n\n'
        f'df_input = pl.read_parquet({input_dataset_uri!r})\n'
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
    return f'df.write_parquet({output_dataset_uri!r})'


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
) -> str:
    """Create, execute, and persist a per-step Jupyter notebook.

    Builds five tagged code cells (input, dataset profile, null report,
    empty validation, output) each preceded by a context markdown cell.
    Executes input and context code cells via nbclient so their outputs
    are frozen into the .ipynb file; validation and output cells are not
    executed. Overwrites any existing file at the target path.

    Args:
        step: the dispatched imputation step, providing input/output
            dataset URIs, description, target columns, strategy,
            validation criteria, source context, and expected confidence.
        dataset_profile: sample dataset profile propagated from parent
            state. If None, the profile cell renders a placeholder.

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

    # add the cells to the notebook
    notebook.cells = [
        _context_md_cell(_input_markdown()),
        _code_cell(_input_code(step.input_dataset_uri), 'input'),
        _context_md_cell(_profile_markdown()),
        _code_cell(_profile_code(dataset_profile), 'context'),
        _context_md_cell(_null_report_markdown()),
        _code_cell(_null_report_code(), 'context'),
        _context_md_cell(_validation_markdown(step)),
        _code_cell('', 'validation'),
        _context_md_cell(_output_markdown()),
        _code_cell(_output_code(step.output_dataset_uri), 'output'),
    ]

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
