import hashlib
import uuid
from pathlib import PurePath

from fastapi import HTTPException, UploadFile

from solantis_mvp.constants import PARQUET_MAGIC_BYTE
from solantis_mvp.helpers.file_storage import _sanitize_name


def validate_uploaded_file(
    upload_file: UploadFile,
    allowed_exts: frozenset[str],
    max_size: int | None = None,
) -> None:
    """
    Validates an uploaded file's extension, emptiness, and optional size limit.

    This checks that:
      - the file extension is in `allowed_exts` set
      - the file is not empty
      - if `max_size` is provided, the file size does not exceed it (in bytes)
      - a .parquet file really is Parquet

    Args:
        upload_file: FastAPI UploadFile instance to validate.
        allowed_exts: Set of allowed file extensions (eg. {'.csv', ...}).
        max_size: Optional maximum allowed file size in bytes.

    Returns:
        None. Raises HTTPException if validation fails.
    """
    filename = upload_file.filename or ''
    dot_index = filename.rfind('.')  # index of the last dot in the filename
    ext = filename[dot_index:].lower() if dot_index != -1 else ''

    # raise error if file extension is not in allowed extensions
    if ext not in allowed_exts:
        raise HTTPException(
            status_code=400,  # bad request
            detail=(
                f"Invalid file extension for '{upload_file.filename}'. "
                f'Please convert your file to one of the allowed formats '
                f'and try again. Allowed: {sorted(allowed_exts)}'
            ),
        )

    # move to end of file and get size
    upload_file.file.seek(0, 2)  # move to end of file and return byte position
    size = upload_file.file.tell()

    # raise error if file is empty
    if size == 0:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Uploaded file '{upload_file.filename}' is empty. "
                f'Please ensure the file contains data and try again.'
            ),
        )
    # raise error if file size exceeds max allowed size, if max_size is provided
    if max_size is not None and size > max_size:
        # convert bytes to MB for user-friendly message
        max_size_mb = max_size / (1024 * 1024)
        raise HTTPException(
            status_code=400,  # bad request
            detail=(
                f"Target file '{upload_file.filename}' exceeds max allowed "
                f'size of {max_size_mb:.1f} MB. Please reduce the file size '
                f'and try again.'
            ),
        )

    # a Parquet file starts and ends with the 4 bytes 'PAR1'; a file that
    # doesn't, e.g. a renamed CSV, would fail later in the worker
    if ext == '.parquet':
        upload_file.file.seek(0)
        head = upload_file.file.read(4)
        # a file under 8 bytes can't hold both, so it keeps an empty tail
        tail = b''
        if size >= 8:
            upload_file.file.seek(-4, 2)
            tail = upload_file.file.read(4)
        if head != PARQUET_MAGIC_BYTE or tail != PARQUET_MAGIC_BYTE:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"'{upload_file.filename}' is not a valid Parquet file. "
                    f'Please export it as Parquet again or upload a CSV.'
                ),
            )

    # reset to start so later upload reads from the beginning
    upload_file.file.seek(0)


def reject_duplicate_sources(source_files: list[UploadFile]) -> None:
    """Reject two source files with the same name or the same data.

    Two sources with one name would share one S3 key, so the second would
    overwrite the first, and the user could not tell which source a fill
    came from. Two sources with the same data add nothing.

    Args:
        source_files: The uploaded source files.

    Returns:
        None. Raises HTTPException (400) for the first pair that matches,
        e.g. 'The source files "prices.csv" and "prices.csv" have the same
        name. Rename one and upload again.'
    """
    # the first file seen per name and per content fingerprint
    files_by_name: dict[str, str] = {}
    files_by_hash: dict[str, str] = {}
    for source_file in source_files:
        filename = source_file.filename or ''
        # compare names the way the S3 key spells them, e.g. 'a b.csv' and
        # 'a_b.csv' both become 'a_b.csv'
        path = PurePath(filename)
        key_name = _sanitize_name(path.stem) + path.suffix
        if key_name in files_by_name:
            raise HTTPException(
                status_code=400,
                detail=(
                    f'The source files "{files_by_name[key_name]}" and '
                    f'"{filename}" have the same name. Rename one and upload '
                    f'again.'
                ),
            )
        # remember this name, so a later file with the same name is caught
        files_by_name[key_name] = filename

        # fingerprint the file's bytes with SHA-256: two files with the
        # same bytes get the same 64-character hex digest. The file is read
        # 1 MB at a time, so a large file is never held in memory at once
        content_hash = hashlib.sha256()
        for chunk in iter(lambda: source_file.file.read(1024 * 1024), b''):
            content_hash.update(chunk)
        # reading moved the file's position to its end; the S3 upload reads
        # from the current position, so move it back to the start or the
        # upload would send an empty file
        source_file.file.seek(0)
        digest = content_hash.hexdigest()
        if digest in files_by_hash:
            raise HTTPException(
                status_code=400,
                detail=(
                    f'The source files "{files_by_hash[digest]}" and '
                    f'"{filename}" hold the same data. Upload each source '
                    f'once.'
                ),
            )
        # remember this file's fingerprint, so a later file with the same
        # bytes is caught
        files_by_hash[digest] = filename


def valid_uuid(value: str | None) -> str | None:
    """Return the canonical UUID string if value is a valid UUID, else None."""
    if not value:
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None
