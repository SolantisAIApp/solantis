"""Generic SQL execution against an S3-hosted parquet and its sources.

Runs on the sandbox queue so heavy Polars work is isolated from the
graph worker. Reusable across any pipeline stage that needs to query
a parquet by URI.
"""

import logging

import polars as pl
from celery.exceptions import SoftTimeLimitExceeded

from solantis_mvp.worker.celery_app import app as celery_app
from solantis_mvp.worker.helpers.source_profiling import scan_source_file

log = logging.getLogger('solantis.run_sql_query')

SQL_ROW_CAP = 50
# the most characters of a text value printed, so names, codes and URLs
# show whole and only long free text is cut
SQL_TEXT_CHARS = 200
SQL_HARD_TIMEOUT_S = 35
SQL_SOFT_TIMEOUT_S = SQL_HARD_TIMEOUT_S - 3


@celery_app.task(
    name='run_sql_query',
    queue='sandbox',
    soft_time_limit=SQL_SOFT_TIMEOUT_S,
    time_limit=SQL_HARD_TIMEOUT_S,
)
def run_sql_query(
    dataset_s3_uri: str, sql: str, sources: dict[str, str] | None = None
) -> str:
    """Run a SELECT against a parquet dataset on S3 and its source files.

    The dataset is registered as table `target` in the Polars SQL
    context, and each source under its handle. Output is capped at 50
    rows; truncation is noted in the returned string. Errors and
    timeouts are returned as strings starting with `Query failed:` so
    the caller never has to handle exceptions from this task.

    Args:
        dataset_s3_uri: S3 URI to a parquet file.
        sql: A single SELECT statement. Reference the dataset as
            `target` and a source by its handle.
        sources: Per source handle the S3 URI of its CSV or parquet
            file, e.g. {"company_directory": "s3://.../directory.csv"}.
            None or empty registers only the target.

    Returns:
        Formatted result string, or a string prefixed `Query failed:`
        on error.
    """
    try:
        scan = pl.scan_parquet(dataset_s3_uri)
        ctx = pl.SQLContext(target=scan)
        for handle, source_uri in (sources or {}).items():
            ctx.register(handle, scan_source_file(source_uri))
        result = ctx.execute(sql).limit(SQL_ROW_CAP).collect()
        # Polars prints 10 rows, 8 columns and 30 characters per text value
        # by default; this prints every row up to the cap and every column,
        # wide enough that no value wraps, for this print only
        with pl.Config(
            tbl_rows=SQL_ROW_CAP,
            tbl_cols=-1,
            fmt_str_lengths=SQL_TEXT_CHARS,
            tbl_width_chars=2000,
        ):
            formatted = str(result)
        if result.height == SQL_ROW_CAP:
            formatted += (
                '\n\n(Result capped at 50 rows. Aggregate or filter '
                'further if you need a complete answer.)'
            )
        return formatted
    except SoftTimeLimitExceeded:
        return f'Query failed: exceeded {SQL_SOFT_TIMEOUT_S}s soft time limit'
    except Exception as exc:
        return f'Query failed: {exc}'
