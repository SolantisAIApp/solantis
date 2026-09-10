import uuid

from fastapi import HTTPException, UploadFile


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

    # reset to start so later upload reads from the beginning
    upload_file.file.seek(0)


def valid_uuid(value: str | None) -> str | None:
    """Return the canonical UUID string if value is a valid UUID, else None."""
    if not value:
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None
