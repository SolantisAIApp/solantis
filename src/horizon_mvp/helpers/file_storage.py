import logging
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
        raw/{user_id}/primary/...      (for target datasets)
        raw/{user_id}/references/...   (for all source datasets)

    Filename pattern:
        {sanitized_raw_name}_{timestamp}_{run_id}{ext}

    Args:
        kind (str): Either 'target' or 'source'.
                    Controls whether the file goes into 'primary'
                    or 'references'.
        original_filename (str): The original uploaded file name.
        run_id (str): Unique ID for the imputation run.
        timestamp (str): UTC timestamp in ISO-like compact format.
        user_id (str): The user's ID.

    Returns:
        str: The full S3 key (key inside the bucket), e.g.:
             'raw/420/primary/dataset_20251128T193000Z_abcd1234.csv'
    """
    path = Path(original_filename)
    stem = _sanitize_name(path.stem)
    ext = path.suffix or ''  # if file has no extension, use empty string

    # determine the folder to upload the file to, based on kind param
    folder = 'primary' if kind == 'target' else 'references'

    # build the full S3 key and return as string
    return f'raw/{user_id}/{folder}/{stem}_{timestamp}_{run_id}{ext}'


def upload_file_to_s3(
    upload_file: UploadFile,
    bucket: str,
    kind: Literal['target', 'source'],
    run_id: str,
    timestamp: str,
    user_id: str,
) -> str:
    """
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
             's3://horizonapp-dev-data-us-east-1/raw/420/primary/...'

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
