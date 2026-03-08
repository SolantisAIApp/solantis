"""Utilities for profiling and characterising source datasets."""

from pathlib import Path

import polars as pl

from horizon_mvp.worker.schemas.state import SourceMetadata


def _build_content_sample(source_path: Path) -> str:
    """Dispatch sample generation by file type.

    Returns a string representation of a spread sample of the source.
    Add new branches here to support additional file types.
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


def build_source_preview_xml(sources: list[SourceMetadata]) -> str:
    """Build an XML preview of source datasets for LLM consumption.

    Dispatches sample generation per file type so non-tabular sources
    can be supported by extending _build_content_sample.

    Args:
        sources: non-target SourceMetadata entries to preview

    Returns:
        XML string with one <source> block per source.
    """
    parts = []
    for src in sources:
        source_path = Path(src.uri)
        content_sample = _build_content_sample(source_path)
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
