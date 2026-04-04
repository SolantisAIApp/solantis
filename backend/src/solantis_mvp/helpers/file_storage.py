import logging
import time
from pathlib import Path
from typing import Literal

import boto3  # type: ignore[import-untyped]
from fastapi import UploadFile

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
    max_retries: int = 3,
) -> str | None:
    """Upload tmp file to S3 in specified folder with retry logic.

    Supports multiple upload destinations: 'raw', 'intermediary', 'outputs'.

    Path structure:
    - Tmp: /tmp/solantis_mvp/{user_id}/{run_id}/{file_type}/{filename}
    - S3:  s3://{bucket}/{user_id}/{run_id}/{folder}/{filename}

    Args:
        local_path: Path to local tmp file
        bucket: S3 data bucket
        region: AWS region for bucket creation if needed
        folder: S3 folder ('raw', 'intermediary', 'outputs', etc.)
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

        # Build S3 key with specified folder
        key = f'{user_id}/{run_id}/{folder}/{filename}'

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


# TODO: DEV ONLY - Remove before production.
# This function is a temporary hack to avoid LLM calls during development
# by reusing the most recent planner output from S3. Bypasses the actual
# planner node execution.
def get_latest_planner_output_from_s3(
    bucket: str,
    user_id: str,
) -> tuple[str | None, str | None]:
    """Download the latest planner dataset and text summary from S3.

    Args:
        bucket: S3 data bucket
        user_id: User ID

    Returns:
        Tuple of (dataset_path, text_summary_md) where
        dataset_path is a local tmp path and text_summary_md
        is the markdown string content. Either may be None.
    """
    try:
        prefix = f'{user_id}/'
        response = s3.list_objects_v2(Bucket=bucket, Prefix=prefix)

        if 'Contents' not in response:
            return None, None

        local_dir = Path('/tmp/horizon_dev_reuse')
        local_dir.mkdir(parents=True, exist_ok=True)

        # --- dataset: latest intermediary planner file ---
        dataset_path = None
        planner_files = [
            obj
            for obj in response['Contents']
            if '/intermediary/' in obj['Key']
            and 'planner' in obj['Key']
            and obj['Key'].endswith(('.parquet', '.csv'))
        ]
        if planner_files:
            latest = max(planner_files, key=lambda x: x['LastModified'])
            filename = latest['Key'].split('/')[-1]
            local_path = local_dir / filename
            s3.download_file(bucket, latest['Key'], str(local_path))
            dataset_path = str(local_path)
            logger.info(f'📥 Downloaded planner output: {filename}')

        # --- text summary: latest text_summary.md ---
        text_summary_md = None
        summary_files = [
            obj
            for obj in response['Contents']
            if '/outputs/' in obj['Key']
            and 'text_summary' in obj['Key']
            and obj['Key'].endswith('.md')
        ]
        if summary_files:
            latest_summary = max(summary_files, key=lambda x: x['LastModified'])
            summary_path = local_dir / 'text_summary.md'
            s3.download_file(
                bucket,
                latest_summary['Key'],
                str(summary_path),
            )
            text_summary_md = summary_path.read_text()
            logger.info('📥 Downloaded text_summary.md')

        return dataset_path, text_summary_md

    except Exception as exc:
        logger.warning(f'❌ Failed to fetch planner output: {exc}')
        return None, None


# TODO: DEBUG ONLY - REMOVE BEFORE PROD start
def _download_s3_to_local(uri: str, local_dir: Path) -> str:
    """Download a single S3 object to local_dir and return the local path."""
    without_scheme = uri[len('s3://') :]
    bucket, _, key = without_scheme.partition('/')
    dest = str(local_dir / key.split('/')[-1])
    s3.download_file(bucket, key, dest)
    return dest


def load_reuse_artifacts(reuse: dict[str, str]) -> tuple[str, str]:
    """Download parquet + text from a reuse config dict.

    Returns (local_parquet_path, text_content).
    """
    local_dir = Path('/tmp/horizon_dev_reuse')
    local_dir.mkdir(parents=True, exist_ok=True)
    parquet_path = _download_s3_to_local(reuse['parquet'], local_dir)
    text_output = ''
    if reuse.get('text'):
        text_path = _download_s3_to_local(reuse['text'], local_dir)
        text_output = Path(text_path).read_text()
    return parquet_path, text_output


# TODO: DEBUG ONLY - REMOVE BEFORE PROD end
