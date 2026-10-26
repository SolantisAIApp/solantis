"""Utilities for reading, profiling and characterising source datasets."""

from pathlib import Path
from typing import Any

import polars as pl

from solantis_mvp.worker.schemas.source_metadata import SourceMetadata


def scan_source_file(uri: str) -> pl.LazyFrame:
    """Open a source file lazily.

    Args:
        uri: Local path or S3 URI of a CSV or Parquet source file.

    Returns:
        A LazyFrame over the file; nothing is read until a query runs.

    Raises:
        ValueError: For a file type other than CSV or Parquet.
    """
    ext = Path(uri).suffix.lower()
    if ext == '.parquet':
        return pl.scan_parquet(uri)
    if ext == '.csv':
        return pl.scan_csv(uri, infer_schema_length=10_000)
    raise ValueError(f'Unsupported source file type: {ext}')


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
