"""Utilities for loading, reading, profiling and characterising source
datasets."""

from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import polars as pl

from solantis_mvp.helpers.file_storage import (
    download_s3_uri_to_tmp,
    generate_run_tmp_path,
)
from solantis_mvp.helpers.sanitize import generate_handle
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


def download_source_file_to_tmp(
    source_uri: str, user_id: str, run_id: str, taken_handles: set[str]
) -> SourceMetadata:
    """Download one source file from S3 into the run's source folder in /tmp
    on the worker.

    Args:
        source_uri: The uploaded file in S3, e.g.
            "s3://{bucket}/{user_id}/{run_id}/raw/sources/
            catalog_20261031-120000_{run_id}.csv".
        user_id: The user the run belongs to.
        run_id: The run's id.
        taken_handles: The handles the run's sources already use; the new
            source's handle is added to it.

    Returns:
        The metadata of this one source, e.g. SourceMetadata(
        uri="/tmp/solantis_mvp/{user_id}/{run_id}/source/catalog.csv",
        s3_uri=source_uri, source_handle="catalog",
        original_filename="catalog.csv", file_type="csv").
    """
    s3_key = urlparse(source_uri).path.lstrip('/')
    extension = Path(s3_key).suffix.lower()

    # generate source_handle from original S3 key for LLM context
    file_stem = generate_handle(s3_key)
    # generate_handle drops the extension, so files sharing a stem
    # collide. append the extension to keep the handles distinct
    source_handle = file_stem
    if source_handle in taken_handles:
        source_handle = f'{file_stem}_{extension.lstrip(".")}'
    taken_handles.add(source_handle)

    # the source's file in the run folder, named by its handle, which is
    # unique within the run, e.g. source/companies.csv
    local_path = generate_run_tmp_path(
        user_id=user_id,
        run_id=run_id,
        folder='source',
        file_name=f'{source_handle}{extension}',
    )
    download_s3_uri_to_tmp(source_uri, local_path)
    return SourceMetadata(
        uri=local_path,
        s3_uri=source_uri,
        source_handle=source_handle,
        # recover original filename: handle already strips
        # timestamp and run_id suffix appended by upload_raw_to_s3
        original_filename=file_stem + extension,
        file_type=extension.lstrip('.'),
    )


def add_files_to_sources_metadata(
    source_uris: list[str],
    sources_metadata: list[SourceMetadata],
    user_id: str,
    run_id: str,
) -> list[SourceMetadata]:
    """Add the files a user uploads during plan review to the run's sources.

    Args:
        source_uris: The uploaded files in S3, e.g.
            ["s3://{bucket}/{user_id}/{run_id}/raw/sources/
            supplier_master_20261031-120000_{run_id}.csv"].
        sources_metadata: The run's sources, the target's own entry
            included.
        user_id: The user the run belongs to.
        run_id: The run's id.

    Returns:
        The run's sources with each file downloaded to /tmp and its columns,
        types and row count in schema_info. A file named like a source of
        the run replaces that source and keeps its handles, which the
        plan's steps use; any other file is added at the end.
    """
    updated_sources = list(sources_metadata)
    # every handle in use, so an added file never takes one
    taken_handles = {source.source_handle for source in sources_metadata} | {
        source.semantic_handle
        for source in sources_metadata
        if source.semantic_handle
    }
    for source_uri in source_uris:
        s3_key = urlparse(source_uri).path.lstrip('/')
        # the name the user uploaded the file under, e.g. "catalog.csv"
        file_name = generate_handle(s3_key) + Path(s3_key).suffix.lower()
        # the position of the run's source with the same file name, the
        # file the user is correcting, or None when no source has that name
        replaced_position = next(
            (
                position
                for position, source in enumerate(updated_sources)
                if source.original_filename == file_name
            ),
            None,
        )
        # a new file name, e.g. supplier_master.csv for missing supplier
        # codes, adds a source at the end of the list, with a handle no other
        # source uses
        if replaced_position is None:
            added = download_source_file_to_tmp(
                source_uri=source_uri,
                user_id=user_id,
                run_id=run_id,
                taken_handles=taken_handles,
            )
            updated_sources.append(
                added.model_copy(
                    update={'schema_info': read_source_file_metadata(added)}
                )
            )
            continue
        # a known file name, e.g. a corrected supplier_catalog.csv, replaces
        # that source in place; it keeps the old handles, so the plan's steps
        # that read the source now read the corrected file
        corrected = download_source_file_to_tmp(
            source_uri=source_uri,
            user_id=user_id,
            run_id=run_id,
            taken_handles=set(),
        )
        updated_sources[replaced_position] = updated_sources[
            replaced_position
        ].model_copy(
            update={
                'uri': corrected.uri,
                's3_uri': corrected.s3_uri,
                'file_type': corrected.file_type,
                'schema_info': read_source_file_metadata(corrected),
            }
        )
    return updated_sources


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
