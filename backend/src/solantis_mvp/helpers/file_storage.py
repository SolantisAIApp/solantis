import logging
import time
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import urlparse

import boto3  # type: ignore[import-untyped]
import polars as pl
from fastapi import UploadFile

from solantis_mvp.worker.exceptions import DataWriteError
from solantis_mvp.worker.helpers.tmp_storage_utils import generate_tmp_path

# initialize S3 client
s3 = boto3.client('s3')

# define modulelogger
logger = logging.getLogger(__name__)


# define custom exception for file storage errors
class StorageError(Exception):
    """
    Exception raised when there is an error with file storage.
    """

    pass


def _sanitize_name(name: str) -> str:
    """
    Sanitize a filename stem for safe and readable S3 keys.

    Args:
        name (str): The raw filename, user submitted (without extension).

    Returns:
        str: A cleaned filename stem containing only letters,
             digits, '-' and '_'.
    """
    allowed = set(
        'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_'
    )
    # replace all unsafe characters with '_'
    return ''.join(ch if ch in allowed else '_' for ch in name)


def _build_s3_key(
    kind: Literal['target', 'source'],
    original_filename: str,
    run_id: str,
    timestamp: str,
    user_id: str,
) -> str:
    """
    Construct the full S3 object key for a file upload.

    Folder layout:
        {user_id}/{run_id}/raw/targets/...    (for target datasets)
        {user_id}/{run_id}/raw/sources/...    (for source datasets)

    Filename pattern:
        {sanitized_raw_name}_{timestamp}_{run_id}{ext}

    Args:
        kind (str): Either 'target' or 'source'.
                    Controls whether the file goes into 'targets'
                    or 'sources'.
        original_filename (str): The original uploaded file name.
        run_id (str): Unique ID for the imputation run.
        timestamp (str): UTC timestamp in ISO-like compact format.
        user_id (str): The user's ID.

    Returns:
        str: The full S3 key (key inside the bucket), e.g.:
             '<user_uuid>/<run_id>/raw/targets/dataset_20251128T193000Z_abcd1234.csv'
    """
    path = Path(original_filename)
    stem = _sanitize_name(path.stem)
    ext = path.suffix or ''  # if file has no extension, use empty string

    # determine the folder to upload the file to, based on kind param
    folder = 'targets' if kind == 'target' else 'sources'

    # build the full S3 key and return as string
    return f'{user_id}/{run_id}/raw/{folder}/{stem}_{timestamp}_{run_id}{ext}'


def upload_raw_to_s3(
    upload_file: UploadFile,
    bucket: str,
    kind: Literal['target', 'source'],
    run_id: str,
    timestamp: str,
    user_id: str,
) -> str:
    """
    Upload raw file from FastAPI to S3 in raw/ folder.

    Takes a file object from FastAPI (UploadFile) and stores the file
    in S3 under a predictable, structured, user-scoped location.
    Returns a S3 URI for the uploaded file.

    Args:
        upload_file: A file-like object (the uploaded dataset from FastAPI).
                     Must provide `.filename` and `.file`.
        bucket (str): The name of the S3 bucket to upload to.
        kind (str): 'target' or 'source'. Determines folder placement.
        run_id (str): The unique run identifier used for output grouping.
        timestamp (str): UTC timestamp used for file naming.
        user_id (str): User ID (currently using a placeholder)).

    Returns:
        str: A canonical S3 URI of the uploaded file, e.g.:
             's3://horizonapp-dev-data-879753557329/<user_uuid>/<run_id>/raw/targets/...'

    Raises:
        StorageError: If S3 upload fails due to any underlying issue.
    """
    # return standardized S3 key for the uploaded file
    key = _build_s3_key(
        kind=kind,
        original_filename=upload_file.filename or 'dataset',
        run_id=run_id,
        timestamp=timestamp,
        user_id=user_id,
    )

    try:
        s3.upload_fileobj(upload_file.file, bucket, key)
        logger.info(f'Successfully uploaded to s3://{bucket}/{key}')
    except Exception as exc:
        logger.exception('Failed to upload file to S3')
        raise StorageError('Storage unavailable') from exc

    return f's3://{bucket}/{key}'


def _ensure_bucket_exists(bucket: str, region: str) -> None:
    """Ensure S3 bucket exists, create if it doesn't.

    Args:
        bucket: Bucket name
        region: AWS region

    Note: Logs warnings but doesn't raise on failure.
    """
    try:
        s3.head_bucket(Bucket=bucket)
        logger.debug(f'Bucket {bucket} exists')
    except s3.exceptions.ClientError as e:
        error_code = e.response['Error']['Code']
        if error_code == '404':
            # Bucket doesn't exist, create it
            try:
                if region == 'us-east-1':
                    # us-east-1 doesn't accept LocationConstraint
                    s3.create_bucket(Bucket=bucket)
                else:
                    s3.create_bucket(
                        Bucket=bucket,
                        CreateBucketConfiguration={
                            'LocationConstraint': region
                        },
                    )
                logger.info(f'Created S3 bucket: {bucket}')
            except Exception as create_err:
                logger.warning(
                    f'Failed to create bucket {bucket}: {create_err}'
                )
        else:
            logger.warning(f'Error checking bucket {bucket}: {e}')


def upload_to_s3(
    local_path: str,
    bucket: str,
    region: str,
    folder: str,
    graph_mode: Literal['sample', 'full'],
    max_retries: int = 3,
) -> str | None:
    """Upload tmp file to S3 in specified folder with retry logic.

    Supports multiple upload destinations: 'intermediary', 'outputs'.
    Graph-written keys are namespaced by graph_mode so sample and full
    runs sharing a run_id don't overwrite each other.

    Path structure:
    - Tmp: /tmp/solantis_mvp/{user_id}/{run_id}/{file_type}/{filename}
    - S3:  s3://{bucket}/{user_id}/{run_id}/{graph_mode}/{folder}/{filename}

    Args:
        local_path: Path to local tmp file
        bucket: S3 data bucket
        region: AWS region for bucket creation if needed
        folder: S3 folder ('intermediary' or 'outputs').
        graph_mode: 'sample' or 'full' — partitions artifacts by the
            graph that produced them.
        max_retries: Maximum number of upload attempts (default: 3)

    Returns:
        S3 URI on success, None on failure (logs warning, no raise).
    """
    try:
        path = Path(local_path)
        if not path.exists():
            return None

        # Parse path components
        parts = path.parts
        if len(parts) < 7 or parts[1:3] != ('tmp', 'solantis_mvp'):
            return None

        user_id = parts[3]
        run_id = parts[4]
        # parts[5] is file_type - skipped for S3 key
        filename = parts[6]

        # Build S3 key with graph_mode + specified folder
        key = f'{user_id}/{run_id}/{graph_mode}/{folder}/{filename}'

        # Ensure bucket exists
        _ensure_bucket_exists(bucket, region)

        # Upload with retry logic
        for attempt in range(1, max_retries + 1):
            try:
                s3.upload_file(str(path), bucket, key)
                s3_uri = f's3://{bucket}/{key}'
                logger.info(f'☁️  Uploaded {filename} to {s3_uri}')
                return s3_uri
            except Exception as exc:
                if attempt < max_retries:
                    wait_time = 2 ** (attempt - 1)  # 1s, 2s, 4s
                    logger.warning(
                        f'Upload attempt {attempt}/{max_retries} failed, '
                        f'retrying in {wait_time}s: {exc}'
                    )
                    time.sleep(wait_time)
                else:
                    logger.warning(
                        f'❌ Failed to upload to {folder} after '
                        f'{max_retries} attempts: {exc}'
                    )

        return None

    except Exception as exc:
        logger.warning(f'❌ Failed to upload to {folder}: {exc}')
        return None


def download_s3_to_tmp(s3_key: str, bucket: str) -> str:
    """Download an S3 object to /tmp/ and return the local path.

    Uses the S3 key's filename component as the local filename so that
    paths hardcoded in notebooks (e.g. /tmp/step_1_input.parquet)
    resolve correctly.

    Args:
        s3_key: Full S3 object key.
        bucket: S3 bucket name.

    Returns:
        Local filesystem path where the file was written.
    """
    local_path = f'/tmp/{Path(s3_key).name}'
    s3.download_file(bucket, s3_key, local_path)
    logger.info('⬇️  Downloaded s3://%s/%s → %s', bucket, s3_key, local_path)
    return local_path


def s3_uri_to_key(s3_uri: str) -> str:
    """Returns the key portion of an ``s3://bucket/key/path`` URI.

    Args:
        s3_uri: An s3:// URI.

    Returns:
        Key portion (everything after the bucket name).

    Raises:
        ValueError: If the input does not start with ``s3://``.
    """
    if not s3_uri.startswith('s3://'):
        raise ValueError(f'not an s3:// URI: {s3_uri}')
    _, _, key = s3_uri[len('s3://') :].partition('/')
    return key


def build_notebook_s3_key(
    local_path: str,
    user_id: str,
    run_id: str,
    graph_mode: Literal['sample', 'full'],
) -> str:
    """Build a namespaced S3 key for a notebook or data file.

    Places the file under
    {user_id}/{run_id}/{graph_mode}/intermediary/{filename} so
    notebooks and their data files are grouped with other run artifacts
    and partitioned by the graph that produced them.

    Args:
        local_path: Local filesystem path to extract the filename from.
        user_id: User identifier for S3 namespacing.
        run_id: Run identifier for S3 namespacing.
        graph_mode: 'sample' or 'full' — partitions artifacts by graph.

    Returns:
        S3 key string.
    """
    filename = Path(local_path).name
    return f'{user_id}/{run_id}/{graph_mode}/intermediary/{filename}'


def upload_file_to_s3(local_path: str, s3_key: str, bucket: str) -> None:
    """Upload a local file to S3 at the given key.

    Unlike upload_to_s3() which derives the S3 key from the local path
    structure, this function takes an explicit key — suitable for files
    outside the /tmp/solantis_mvp/ convention.

    Args:
        local_path: Path to the local file.
        s3_key: Full S3 object key to upload to.
        bucket: S3 bucket name.
    """
    s3.upload_file(local_path, bucket, s3_key)
    logger.info('⬆️  Uploaded %s → s3://%s/%s', local_path, bucket, s3_key)


# ============================================================================
# DEV / DEBUG ONLY — Remove everything below this line before production.
#
# Bypasses the planner LLM by downloading fixed S3 artifacts so we can test
# preprocessing and postprocessing nodes without running the planner.
#
# Usage:
#   1. Set REUSE_PLANNER_OUTPUT = True in planner.py
#   2. Point REUSE_PLANNER_OUTPUT_URI at one of the dataset dicts below.
# ============================================================================

_REUSE_LOCAL_DIR = Path('/tmp/horizon_dev_reuse')

REUSE_DATASETS = {
    'properties': {
        'imputed': 's3://horizonapp-dev-data-879753557329/7f29b953-6af9-4f08-b7ac-c90ccf0670aa/6ec8894a-f4a6-440e-be22-ca32e468bb64/intermediary/v000_planner_imputed_output_20260403080038.parquet',
        'sample': 's3://horizonapp-dev-data-879753557329/7f29b953-6af9-4f08-b7ac-c90ccf0670aa/6ec8894a-f4a6-440e-be22-ca32e468bb64/intermediary/v000_sampler_prepare_planner_input_20260403080037.parquet',
        'text': 's3://horizonapp-dev-data-879753557329/7f29b953-6af9-4f08-b7ac-c90ccf0670aa/6ec8894a-f4a6-440e-be22-ca32e468bb64/outputs/v000_graph_output_handler_text_summary_20260403080314.md',
    },
    'positions': {
        'imputed': 's3://horizonapp-dev-data-879753557329/7f29b953-6af9-4f08-b7ac-c90ccf0670aa/8f0a2873-1942-4e50-9af0-75854873da0c/intermediary/v000_planner_imputed_output_20260403114453.parquet',
        'sample': 's3://horizonapp-dev-data-879753557329/7f29b953-6af9-4f08-b7ac-c90ccf0670aa/8f0a2873-1942-4e50-9af0-75854873da0c/intermediary/v000_sampler_prepare_planner_input_20260403114451.parquet',
        'text': 's3://horizonapp-dev-data-879753557329/7f29b953-6af9-4f08-b7ac-c90ccf0670aa/8f0a2873-1942-4e50-9af0-75854873da0c/outputs/v000_graph_output_handler_text_summary_20260403115536.md',
    },
    'ml_metadata': {
        'imputed': 's3://horizonapp-dev-data-879753557329/7f29b953-6af9-4f08-b7ac-c90ccf0670aa/15c732b7-9043-4dd2-b8f7-0872f57db8fb/intermediary/v000_planner_imputed_output_20260403132022.parquet',
        'sample': 's3://horizonapp-dev-data-879753557329/7f29b953-6af9-4f08-b7ac-c90ccf0670aa/15c732b7-9043-4dd2-b8f7-0872f57db8fb/intermediary/v000_sampler_prepare_planner_input_20260403132020.parquet',
        'text': 's3://horizonapp-dev-data-879753557329/7f29b953-6af9-4f08-b7ac-c90ccf0670aa/15c732b7-9043-4dd2-b8f7-0872f57db8fb/outputs/v000_graph_output_handler_text_summary_20260403132227.md',
    },
}


def download_target_dataset_to_tmp_parquet(
    user_id: str,
    run_id: str,
    s3_uri: str,
    *,
    node_name: Optional[str] = None,
    step_name: Optional[str] = None,
) -> str:
    """Download an S3 target dataset to /tmp as parquet, converting
    from CSV if needed.

    Args:
        user_id: User ID used for /tmp path namespacing.
        run_id: Run ID used for /tmp path namespacing.
        s3_uri: S3 URI of the target dataset (.parquet or .csv).
        node_name: Optional caller label used in the /tmp filename.
            Defaults to 'download' for non-node callers (e.g. Celery).
        step_name: Optional caller step label used in the /tmp filename.
            Defaults to 'raw_target'.

    Returns:
        Absolute local path to the downloaded parquet file under /tmp.
        Example (using settings.app_version, dots stripped):
            /tmp/solantis_mvp/{user_id}/{run_id}/target/
                v{app_version}_{node_name}_{step_name}_{ts}.parquet

    Raises:
        DataWriteError: If download or CSV → parquet conversion fails.
    """
    parsed = urlparse(s3_uri)
    bucket = parsed.netloc
    key = parsed.path.lstrip('/')
    ext = Path(key).suffix.lower()

    tmp_path = generate_tmp_path(
        user_id=user_id,
        run_id=run_id,
        file_type='target',
        node_name=node_name or 'download',
        step_name=step_name or 'raw_target',
        ext='parquet',
    )
    Path(tmp_path).parent.mkdir(parents=True, exist_ok=True)

    tmp_dir = Path('/tmp/solantis_mvp')

    try:
        if ext == '.parquet':
            s3.download_file(bucket, key, str(tmp_path))
        else:
            # download CSV, convert to parquet, clean up
            tmp_dir.mkdir(parents=True, exist_ok=True)
            csv_tmp = tmp_dir / f'{run_id}_temp.csv'
            s3.download_file(bucket, key, str(csv_tmp))
            pl.read_csv(csv_tmp).write_parquet(tmp_path)
            csv_tmp.unlink()
    except Exception as e:
        raise DataWriteError(f'Error writing target file to /tmp: {e}') from e

    return str(tmp_path)


def dev_fetch_reuse_artifact(
    uri: str,
    local_dir: Path = _REUSE_LOCAL_DIR,
) -> str:
    """Download a single reuse artifact from S3 to *local_dir* and return
    the local path.
    """
    local_dir.mkdir(parents=True, exist_ok=True)
    without_scheme = uri[len('s3://') :]
    bucket_name, _, key = without_scheme.partition('/')
    dest = str(local_dir / key.split('/')[-1])
    s3.download_file(bucket_name, key, dest)
    return dest
