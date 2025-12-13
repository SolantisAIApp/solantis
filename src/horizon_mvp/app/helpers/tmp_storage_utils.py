from datetime import datetime
from pathlib import Path
from typing import Literal

from horizon_mvp.config import settings


def generate_tmp_path(
    user_id: str,
    run_id: str,
    file_type: Literal['target', 'source'],
    node_name: str,
    step_name: str,
    ext: str,
) -> str:
    """Generate standardized temporary file path.

    Creates paths following the pattern:
    /tmp/horizon_mvp/{user_id}/{run_id}/{file_type}/v{version}_{node}_{step}_{timestamp}.{ext}

    Args:
        user_id: User identifier
        run_id: Unique run identifier
        file_type: Either 'target' or 'source'
        node_name: Name of the node creating the file
        step_name: Specific operation/step name
        ext: File extension without dot (e.g., 'parquet', 'csv')

    Returns:
        Absolute path string
    """
    # get app version from environment this is running in
    version = settings.app_version
    # remove dots from version for cleaner filenames (e.g., 0.0.0 -> 000)
    version_clean = version.replace('.', '')

    timestamp = datetime.now().strftime('%Y%m%d%H%M%S')

    # build filename dynamically
    filename = f'v{version_clean}_{node_name}_{step_name}_{timestamp}.{ext}'

    # build full path from base tmp directory and append filename
    path = Path('/tmp/horizon_mvp') / user_id / run_id / file_type / filename

    return str(path)
