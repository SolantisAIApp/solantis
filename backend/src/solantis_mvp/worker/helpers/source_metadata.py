"""Read, preview and look up the metadata describing a run's sources."""

from pathlib import Path
from typing import Any, Optional

import polars as pl

from solantis_mvp.worker.schemas.source_metadata import SourceMetadata


def _build_tabular_content_sample(source_path: Path) -> str:
    """Dispatch sample generation by tabular file type (CSV or Parquet).

    Returns a string representation of a spread sample of the source.
    Add new branches here to support additional tabular file types.
    """
    suffix = source_path.suffix.lower()
    if suffix == '.parquet':
        source_df = pl.read_parquet(source_path)
    elif suffix == '.csv':
        source_df = pl.read_csv(source_path)
    else:
        raise ValueError(f'Unsupported source file type: {suffix}')
    # spread across the full dataset rather than clustering at the start;
    # cap at 10 rows to keep the preview concise
    step = max(1, source_df.height // 10)
    return source_df[::step].head(10).write_csv()


def read_source_file_metadata(src: SourceMetadata) -> dict[str, Any]:
    """Read a tabular source file and return its schema metadata.

    Returns a dict suitable for storing in SourceMetadata.schema_info.
    For tabular sources (CSV/Parquet):
        {'n_rows': int, 'n_cols': int,
         'column_names': list[str], 'column_dtypes': dict[str, str]}

    As new file types are added (JSON, documents etc.), extend this
    function with new branches returning an appropriately shaped dict.
    """
    suffix = Path(src.uri).suffix.lower()
    if suffix == '.parquet':
        df = pl.read_parquet(src.uri)
    elif suffix == '.csv':
        df = pl.read_csv(src.uri)
    else:
        raise ValueError(f'Unsupported source file type: {suffix}')
    return {
        'n_rows': df.height,
        'n_cols': df.width,
        'column_names': df.columns,
        'column_dtypes': {
            col: str(dtype) for col, dtype in zip(df.columns, df.dtypes)
        },
    }


def build_source_preview_xml(sources: list[SourceMetadata]) -> str:
    """Build an XML preview of source datasets for LLM consumption.

    Dispatches sample generation per file type so non-tabular sources
    can be supported by extending _build_tabular_content_sample.

    Args:
        sources: non-target SourceMetadata entries to preview

    Returns:
        XML string with one <source> block per source.
    """
    parts = []
    for src in sources:
        source_path = Path(src.uri)
        content_sample = _build_tabular_content_sample(source_path)
        parts.append(
            f'  <source>\n'
            f'    <source_handle>{src.source_handle}</source_handle>\n'
            f'    <preview>\n'
            f'      <content_sample>{content_sample}</content_sample>\n'
            f'      <file_type>{source_path.suffix}</file_type>\n'
            f'    </preview>\n'
            f'  </source>'
        )
    return '<sources>\n' + '\n'.join(parts) + '\n</sources>'


def resolve_source_handle(
    handle: str,
    sources_metadata: list[SourceMetadata],
) -> Optional[SourceMetadata]:
    """Find the source a handle names.

    Args:
        handle: Either handle a source answers to, its semantic_handle
            or its file-stem source_handle.
        sources_metadata: Sources registered for this run.

    Returns:
        The SourceMetadata entry of that source, holding its local and
        s3 URIs, description and schema info, or None when no source
        carries the handle.
    """
    for source in sources_metadata:
        if handle in (source.semantic_handle, source.source_handle):
            return source
    return None


def available_handles(sources_metadata: list[SourceMetadata]) -> list[str]:
    """List the LLM-friendly names of this run's sources.

    Args:
        sources_metadata: Sources registered for this run.

    Returns:
        One handle per source, referred to by its semantic_handle or if not
        present its source_handle otherwise.
    """
    return [
        source.semantic_handle or source.source_handle
        for source in sources_metadata
    ]
