import contextlib
import logging
import shutil
import time
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

import boto3  # type: ignore[import-untyped]
import polars as pl
from botocore.exceptions import BotoCoreError  # type: ignore[import-untyped]
from fastapi import UploadFile

from solantis_mvp.worker.exceptions import DataWriteError

# initialize S3 client
s3 = boto3.client('s3')

# define modulelogger
logger = logging.getLogger(__name__)


# the folder every run keeps its local files in, one subfolder per run
RUN_TMP_ROOT = Path('/tmp/solantis_mvp')


def generate_run_tmp_path(
    user_id: str,
    run_id: str,
    folder: Literal['source', 'target', 'steps', 'outputs', 'sandbox/steps'],
    file_name: str,
) -> str:
    """Build the path of a file a run keeps in /tmp and create its folder.

    Every file a run writes or reads locally lives in the run's folder,
    which is deleted when the run ends.

    Args:
        user_id: The user the run belongs to.
        run_id: The run's id.
        folder: The run's subfolder for this kind of file, e.g. 'target'
            for the target dataset at each stage, 'steps' for the step
            notebooks, 'sandbox/steps' for the sandbox worker's notebook
            copies when it shares /tmp with the graph worker (locally).
        file_name: The file's name, e.g. 'prepared_target.parquet'.

    Returns:
        The absolute path, e.g.
        '/tmp/solantis_mvp/{user_id}/{run_id}/target/prepared_target.parquet'.
    """
    path = RUN_TMP_ROOT / user_id / run_id / folder / file_name
    path.parent.mkdir(parents=True, exist_ok=True)
    return str(path)


def delete_run_tmp_folder(user_id: str, run_id: str) -> None:
    """Delete a run's folder in /tmp, and its user's folder once empty.

    Args:
        user_id: The user the run belongs to.
        run_id: The run's id.
    """
    # a folder that was never created, e.g. after an early failure, is fine
    shutil.rmtree(RUN_TMP_ROOT / user_id / run_id, ignore_errors=True)
    # rmdir removes only an empty folder, so the user's folder stays while
    # another of their runs still has files in it
    with contextlib.suppress(OSError):
        (RUN_TMP_ROOT / user_id).rmdir()


def delete_expired_run_tmp_folders(max_age_seconds: float) -> None:
    """Delete the run folders nobody touched for longer than max_age_seconds.

    A run paused at a gate keeps its folder until it ends. If the user never
    replies, its saved state expires after the checkpoint TTL and the run
    can't go on, so its folder is deleted here.

    Args:
        max_age_seconds: How old a run folder's newest file must be for the
            folder to be deleted, e.g. 86400 for the 24 h checkpoint TTL.
    """
    if not RUN_TMP_ROOT.is_dir():
        return
    now = time.time()
    for user_folder in RUN_TMP_ROOT.iterdir():
        if not user_folder.is_dir():
            continue
        for run_folder in user_folder.iterdir():
            if not run_folder.is_dir():
                continue
            # the newest file decides, since a folder's own time doesn't
            # change when files deeper inside it change; a file another
            # task deletes meanwhile skips the folder this time
            try:
                # the largest modification time (st_mtime, seconds since
                # 1970) of every file and subfolder rglob finds in the run
                # folder, or the folder's own when it is empty
                newest = max(
                    (path.stat().st_mtime for path in run_folder.rglob('*')),
                    default=run_folder.stat().st_mtime,
                )
            except OSError:
                continue
            # nothing in the folder changed for longer than max_age_seconds
            if now - newest > max_age_seconds:
                logger.info('🗑️ deleting expired run folder %s', run_folder)
                delete_run_tmp_folder(
                    user_id=user_folder.name,
                    run_id=run_folder.name,
                )


def delete_run_tmp_file(path: str) -> None:
    """Delete a file in a run's folder, then its folders while empty.

    Walks up from the file's folder towards /tmp/solantis_mvp/ and removes
    each folder that is now empty, stopping at the first one that still
    holds files, e.g. another step's notebook or another run.

    Args:
        path: The file, e.g.
            '/tmp/solantis_mvp/{user_id}/{run_id}/steps/step_1_notebook.ipynb'.
    """
    file_path = Path(path)
    # delete the file first; no error if it is not there, e.g. when the
    # download failed before writing it
    file_path.unlink(missing_ok=True)
    for folder in file_path.parents:
        # never remove the root every run's folder lives in
        if folder == RUN_TMP_ROOT:
            break
        # the file is gone, so the folder is empty unless it holds other
        # files, e.g. another step's notebook. rmdir removes only an empty
        # folder; a folder with files stops the walk, and keeps all above it
        try:
            folder.rmdir()
        except OSError:
            break


def write_dataframe_to_tmp(
    lazy_frame: pl.LazyFrame,
    path: str,
    format: Literal['parquet', 'csv'],
) -> None:
    """Write a LazyFrame to temporary storage location.

    Creates parent directories if needed and streams the frame to the
    specified path in the requested format.

    Important: This function expects a path generated by
    generate_run_tmp_path() to ensure consistent temporary storage structure.

    Args:
        lazy_frame: Polars LazyFrame to write
        path: Full file path (use generate_run_tmp_path() to create this)
        format: Output format ('parquet' or 'csv')

    Raises:
        DataWriteError: If write operation fails
    """
    # create parent directory if needed (all directories before file name)
    Path(path).parent.mkdir(parents=True, exist_ok=True)

    # write based on format, driven by the input parameter format
    try:
        if format == 'parquet':
            lazy_frame.sink_parquet(path)
        elif format == 'csv':
            lazy_frame.sink_csv(path)
        else:
            raise ValueError(f'Unsupported format: {format}')
    except Exception as e:
        raise DataWriteError(f'Failed to write {format} to {path}: {e}') from e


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
        run_id (str): Unique ID for the run.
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

    Supports multiple upload destinations: 'intermediary', 'outputs'.

    Path structure:
    - Tmp: /tmp/solantis_mvp/{user_id}/{run_id}/{local_folder}/{filename}
    - S3:  s3://{bucket}/{user_id}/{run_id}/{folder}/{filename}

    Args:
        local_path: Path to local tmp file
        bucket: S3 data bucket
        region: AWS region for bucket creation if needed
        folder: S3 folder ('intermediary' or 'outputs').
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

        # Build S3 key with the specified folder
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


def download_s3_to_tmp(s3_key: str, bucket: str, local_path: str) -> str:
    """Download an S3 object to a local path and return the path.

    Args:
        s3_key: Full S3 object key.
        bucket: S3 bucket name.
        local_path: Where to write the file, a path in the run's folder
            built with generate_run_tmp_path, e.g.
            '/tmp/solantis_mvp/{user_id}/{run_id}/target/merged_step_2.parquet'.

    Returns:
        Local filesystem path where the file was written.
    """
    s3.download_file(bucket, s3_key, local_path)
    logger.info('⬇️  Downloaded s3://%s/%s → %s', bucket, s3_key, local_path)
    return local_path


def download_s3_uri_to_tmp(s3_uri: str, local_path: str) -> str:
    """Download an s3:// URI to a local path, creating its folder.

    Args:
        s3_uri: The file in S3, e.g. 's3://{bucket}/{user_id}/{run_id}/
            intermediary/prepared_target.parquet'.
        local_path: Where to write the file, a path in the run's folder,
            e.g. '/tmp/solantis_mvp/{user_id}/{run_id}/target/
            prepared_target.parquet'.

    Returns:
        Local filesystem path where the file was written.
    """
    parsed = urlparse(s3_uri)
    Path(local_path).parent.mkdir(parents=True, exist_ok=True)
    return download_s3_to_tmp(
        s3_key=parsed.path.lstrip('/'),
        bucket=parsed.netloc,
        local_path=local_path,
    )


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
) -> str:
    """Build a namespaced S3 key for a notebook or data file.

    Places the file under {user_id}/{run_id}/intermediary/{filename} so
    notebooks and their data files are grouped with other run artifacts.

    Args:
        local_path: Local filesystem path to extract the filename from.
        user_id: User identifier for S3 namespacing.
        run_id: Run identifier for S3 namespacing.

    Returns:
        S3 key string.
    """
    filename = Path(local_path).name
    return f'{user_id}/{run_id}/intermediary/{filename}'


def build_executed_notebook_key(notebook_s3_key: str) -> str:
    """Build the S3 key of a notebook's executed copy.

    A notebook run saves its executed copy, with every cell's output,
    next to the notebook it ran.

    Args:
        notebook_s3_key: S3 key of the notebook that runs, e.g.
            user_id/run_id/intermediary/step_1_notebook.ipynb.

    Returns:
        The S3 key of its executed copy, e.g.
        user_id/run_id/intermediary/step_1_notebook_executed.ipynb.
    """
    return notebook_s3_key[: -len('.ipynb')] + '_executed.ipynb'


def upload_file_to_s3(local_path: str, s3_key: str, bucket: str) -> None:
    """Upload a local file to S3 at the given key.

    Args:
        local_path: Path to the local file.
        s3_key: Full S3 object key to upload to.
        bucket: S3 bucket name.
    """
    s3.upload_file(local_path, bucket, s3_key)
    logger.info('⬆️  Uploaded %s → s3://%s/%s', local_path, bucket, s3_key)


# Used by FastAPI for feedback persistence
def append_jsonl_to_s3(
    bucket: str,
    key: str,
    line: str,
    max_retries: int = 3,
) -> str:
    """Add one JSON line to an S3 object.

    S3 has no native append, so this downloads the current file into
    memory, appends a line, and uploads the file back to the same
    key. A conditional ETag check on the upload causes concurrent
    writers to fail with 412 instead of overwriting each other; the
    function retries from a fresh download on 412.

    Args:
        bucket: S3 bucket name.
        key: S3 object key (the JSONL file to append to).
        line: One JSON-serialized record, no trailing newline. The
            function appends '\\n' so the output is valid JSONL.
        max_retries: Max conditional-PUT retries before raising.

    Returns:
        Canonical s3:// URI of the appended-to object.

    Raises:
        StorageError: 412 retries exhausted, or any other S3 error.
    """
    new_line = (line + '\n').encode('utf-8')

    for attempt in range(1, max_retries + 1):
        # try to get current JSONL file contents at path for key
        try:
            head = s3.get_object(Bucket=bucket, Key=key)
            existing_body = head['Body'].read()
            # if Etag header exists this is not the first write
            etag = head['ETag']
            is_first_write = False
        # if the key does not exist, this is a first file write
        except s3.exceptions.NoSuchKey:
            existing_body = b''
            etag = None
            is_first_write = True
        # ClientError: S3 refused; BotoCoreError: S3 can't be reached
        except (s3.exceptions.ClientError, BotoCoreError) as exc:
            raise StorageError(
                f'Failed to read s3://{bucket}/{key}: {exc}'
            ) from exc

        put_kwargs: dict = {
            'Bucket': bucket,
            'Key': key,
            # add new line to existing body
            'Body': existing_body + new_line,
        }
        if is_first_write:
            # create this key only if it does not exist
            put_kwargs['IfNoneMatch'] = '*'
        else:
            # PUT only if the object's ETag matches the etag read
            # this fails if there has been another concurrent writer
            # between getting etag and this try to upload
            put_kwargs['IfMatch'] = etag

        try:
            s3.put_object(**put_kwargs)
        except s3.exceptions.ClientError as exc:
            err_code = exc.response.get('Error', {}).get('Code', '')
            # 412 PreconditionFailed: another writer changed the
            # object since our GET. Retry by re-reading their state
            # and re-appending our line on top.
            if err_code in (
                'PreconditionFailed',
                'ConditionalRequestConflict',
            ):
                if attempt < max_retries:
                    logger.warning(
                        'Concurrent writer detected on s3://%s/%s, '
                        'retrying (%d/%d)',
                        bucket,
                        key,
                        attempt,
                        max_retries,
                    )
                    # stop this attemt, starts a new one if still within
                    # max retries
                    continue
                raise StorageError(
                    f'Concurrent writes still conflicting after '
                    f'{max_retries} attempts on s3://{bucket}/{key}'
                ) from exc
            raise StorageError(
                f'Failed to write s3://{bucket}/{key}: {exc}'
            ) from exc
        except BotoCoreError as exc:
            raise StorageError(
                f'Failed to write s3://{bucket}/{key}: {exc}'
            ) from exc

        s3_uri = f's3://{bucket}/{key}'
        logger.info('💬  Saved feedback to %s', s3_uri)
        # return the s3 uri of the appended to file
        return s3_uri

    raise StorageError(
        f'JSONL append failed unexpectedly on s3://{bucket}/{key}'
    )


def generate_presigned_get_url(s3_uri: str, expires_in: int) -> str:
    """Return a presigned HTTPS GET URL for an s3:// URI.

    Args:
        s3_uri: Source URI in s3://bucket/key format.
        expires_in: Lifetime of the presigned URL in seconds.

    Returns:
        Presigned HTTPS URL fetchable without AWS credentials
        until expires_in seconds have elapsed.
    """
    # urlparse splits s3://bucket/key/path/file into components:
    # scheme='s3', netloc='bucket', path='/key/path/file'
    parsed = urlparse(s3_uri)
    return s3.generate_presigned_url(
        'get_object',
        Params={
            # bucket name parsed from the URI's netloc component
            'Bucket': parsed.netloc,
            # full S3 object key — strip leading slash from path
            'Key': parsed.path.lstrip('/'),
        },
        ExpiresIn=expires_in,
    )


def _blank_strings_to_null(lazy_frame: pl.LazyFrame) -> pl.LazyFrame:
    """Convert blank and whitespace-only string cells to typed null.

    Cells that render empty to the user count as missing; anything with
    visible characters stays untouched. strip_chars removes spaces, tabs,
    newlines and carriage returns.
    """
    schema = lazy_frame.collect_schema()
    string_cols = [name for name, dtype in schema.items() if dtype == pl.Utf8]
    if not string_cols:
        return lazy_frame

    return lazy_frame.with_columns(
        pl.when(pl.col(name).str.strip_chars() == '')
        .then(None)
        .otherwise(pl.col(name))
        .alias(name)
        for name in string_cols
    )


def download_target_dataset_to_tmp_parquet(
    user_id: str,
    run_id: str,
    s3_uri: str,
) -> str:
    """Download an S3 target dataset to /tmp as parquet, converting
    from CSV if needed.

    Blank and whitespace-only string cells become typed null here, so
    every later read of the raw parquet sees the same missingness.

    Args:
        user_id: User ID used for /tmp path namespacing.
        run_id: Run ID used for /tmp path namespacing.
        s3_uri: S3 URI of the target dataset (.parquet or .csv).

    Returns:
        Absolute local path to the downloaded parquet file, e.g.
        '/tmp/solantis_mvp/{user_id}/{run_id}/target/raw_target.parquet'.

    Raises:
        DataWriteError: If download or CSV → parquet conversion fails.
    """
    parsed = urlparse(s3_uri)
    bucket = parsed.netloc
    key = parsed.path.lstrip('/')
    ext = Path(key).suffix.lower()

    tmp_path = generate_run_tmp_path(
        user_id=user_id,
        run_id=run_id,
        folder='target',
        file_name='raw_target.parquet',
    )

    try:
        if ext == '.parquet':
            # stage the download so the scan and the sink use
            # different paths
            raw_tmp = Path(
                generate_run_tmp_path(
                    user_id=user_id,
                    run_id=run_id,
                    folder='target',
                    file_name='uploaded_target.parquet',
                )
            )
            s3.download_file(bucket, key, str(raw_tmp))
            _blank_strings_to_null(pl.scan_parquet(raw_tmp)).sink_parquet(
                tmp_path
            )
            raw_tmp.unlink()
        else:
            # download CSV, convert to parquet, clean up
            csv_tmp = Path(
                generate_run_tmp_path(
                    user_id=user_id,
                    run_id=run_id,
                    folder='target',
                    file_name='uploaded_target.csv',
                )
            )
            s3.download_file(bucket, key, str(csv_tmp))
            try:
                _blank_strings_to_null(pl.scan_csv(csv_tmp)).sink_parquet(
                    tmp_path
                )
            except pl.exceptions.ComputeError:
                # a value past the sniff window does not fit the inferred
                # dtype (e.g. 'N/A' in a numeric column) — infer from all
                # rows so the column reads as String instead of failing
                _blank_strings_to_null(
                    pl.scan_csv(csv_tmp, infer_schema_length=None)
                ).sink_parquet(tmp_path)
            csv_tmp.unlink()
    except Exception as e:
        raise DataWriteError(f'Error writing target file to /tmp: {e}') from e

    return str(tmp_path)
