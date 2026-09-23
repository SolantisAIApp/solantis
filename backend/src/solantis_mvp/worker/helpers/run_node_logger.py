import datetime
import json
import logging
import tempfile
from pathlib import Path
from typing import Any, Callable, Literal, Optional

import boto3  # type: ignore[import-untyped]

from solantis_mvp.worker.constants import NODE_TYPES


# TODO: add logging for all other nodes
# define log extractor for first node
def _extract_load_null_profiler(outputs: dict[str, Any]) -> dict[str, Any]:
    """
    Input: values stream output - updated state dictionary
    Output: dictionary with relevant fields for logging
    """
    raw_state = outputs.get('raw_state')
    if raw_state is None:
        return {}

    # Convert Pydantic model to dict if needed
    if hasattr(raw_state, 'model_dump'):
        raw_state = raw_state.model_dump()

    report = raw_state.get('missing_value_report') or {}

    # Convert report to dict if it's a Pydantic model
    if hasattr(report, 'model_dump'):
        report = report.model_dump()

    typed = report.get('typed_null_report') or {}
    marker = report.get('marker_null_report') or {}

    return {
        'n_rows': report.get('n_rows'),
        'n_cols': report.get('n_cols'),
        'typed_null_count': typed.get('null_count'),
        'typed_null_pct': typed.get('null_pct'),
        'marker_null_count': marker.get('null_count'),
        'marker_null_pct': marker.get('null_pct'),
    }


# per-node extra fields to attach on node_end
NODE_EXTRA_LOG: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    'load_null_profiler': _extract_load_null_profiler,
}


def _truncate_field(val: Any, limit: int = 8000) -> Any:
    """Truncate values larger than limit from log fields."""
    # if the value is a Pydantic model, use model_dump() to get a dict
    if hasattr(val, 'model_dump'):
        val = val.model_dump()
    # JSON-encode with a default fallback for non-serializable types
    s = json.dumps(val, default=str)
    if len(s) <= limit:
        return val
    # Truncate with ellipsis indicator
    return s[: limit - 3] + '...'


class RunLogger:
    """
    Minimal per-run JSONL logger that uploads to S3 at the end.

    Usage:
      logger = RunLogger(run_id, logs_bucket, user_id, graph_mode)
      logger.write({...})
      logger.upload_and_cleanup()
    """

    def __init__(
        self,
        run_id: str,
        logs_bucket: Optional[str],
        user_id: str,
        graph_mode: Literal['sample', 'full'],
    ) -> None:
        self.run_id = run_id
        self.logs_bucket = logs_bucket
        self.user_id = user_id
        self.graph_mode = graph_mode
        self.ts = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
        # construct filename from run_id and timestamp
        self.log_filename = f'lg_{run_id}_{self.ts}.jsonl'
        self.tmp_path = Path(tempfile.gettempdir()) / self.log_filename

        # initialize dictionaries to store node logs
        self.node_start_event: dict[tuple[str, str], dict[str, Any]] = {}
        self.node_end_event: dict[tuple[str, str], dict[str, Any]] = {}
        # initialize node counter
        self.last_superstep: int | None = None
        self.superstep_counter = 0

        # initialize console logger for debugging
        self._log = logging.getLogger('solantis.graph')

    def _write_log(self, record: dict[str, Any]) -> None:
        """Write log record to JSONL file."""
        with self.tmp_path.open('a', encoding='utf-8') as f:
            f.write(json.dumps(record, default=str) + '\n')

    # append node logs to log file per run
    def debug(self, event: dict[str, Any]) -> None:
        event_type = event.get('type')
        ts_str = event.get('timestamp')
        if not ts_str:
            return  # skip events without a timestamp
        ts = datetime.datetime.fromisoformat(ts_str)
        payload = event.get('payload') or {}

        run_id = self.run_id
        node_start_event = self.node_start_event
        node_end_event = self.node_end_event
        last_superstep = self.last_superstep
        superstep_counter = self.superstep_counter

        # start of node logging
        if event_type == 'task':
            raw_name = payload.get('name')
            node_name_task: str = (
                raw_name
                if isinstance(raw_name, str) and raw_name
                else '<unknown>'
            )
            # store node number
            step_val = event.get('step')
            superstep: int | None = (
                step_val if isinstance(step_val, int) else last_superstep
            )
            if superstep != last_superstep:
                superstep_counter += 1
                last_superstep = superstep

            # construct log output
            node_start_event[(run_id, node_name_task)] = {
                'timestamp': ts,
                'run_id': run_id,
                'step_no': superstep_counter,
                'node_id': node_name_task,
                'node_type': NODE_TYPES.get(node_name_task, node_name_task),
                'event': 'on_node_start',
                'log_source': 'debug',
                'input': _truncate_field(payload.get('input')) or {},
            }
            # write record to log file
            self._write_log(node_start_event[(run_id, node_name_task)])

            # console status: node started
            self._log.info(
                '⚡ [Step %d] %s started',
                superstep_counter,
                node_name_task,
            )

            # persist counters back to the instance
            self.last_superstep = last_superstep
            self.superstep_counter = superstep_counter

        # end of node logging
        elif event_type == 'task_result':
            raw_name = payload.get('name')
            node_name: str = (
                raw_name
                if isinstance(raw_name, str) and raw_name
                else '<unknown>'
            )
            start_rec = node_start_event.get((run_id, node_name))
            if not start_rec:
                return  # skip events without a start record
            duration = (ts - start_rec['timestamp']).total_seconds()
            error = payload.get('error')  # none or has a value in case of error
            status = 'error' if error else 'success'
            exception = _truncate_field(error) if error else None

            node_end_event[(run_id, node_name)] = {
                'timestamp': ts,
                'run_id': run_id,
                'step_no': start_rec[
                    'step_no'
                ],  # same node, so same step as start
                'node_id': node_name,
                'node_type': NODE_TYPES.get(node_name, node_name),
                'event': 'on_node_end',
                'log_source': 'debug',
                'duration_seconds': duration,
                'status': status,
                'exception': exception,
            }

    def values(self, outputs: dict[str, Any]) -> None:
        """Take the most recent end record and enrich with per-node extras"""
        node_end_event = self.node_end_event
        if not node_end_event:
            return  # skip if no end records
        # get the most recent end record
        (run_id, node_name), end_rec = node_end_event.popitem()

        # update log_source to 'values' since this is enriched
        end_rec['log_source'] = 'values'

        # attach per-node extras
        extractor = NODE_EXTRA_LOG.get(node_name)
        if extractor:
            try:
                end_rec.update(extractor(outputs))
            except Exception:
                # keep logging resilient — never break the run
                pass
        # write updated record to the log
        node_end_event[(run_id, node_name)] = end_rec
        self._write_log(end_rec)

        # console status: node completed
        duration = end_rec.get('duration_seconds', 0)
        step_no = end_rec.get('step_no', '?')
        self._log.info(
            '✅ [Step %s] %s completed in %.1fs',
            step_no,
            node_name,
            duration,
        )

    def upload_and_cleanup(self) -> Optional[str]:
        if not self.logs_bucket:
            self._log.info('[lg] ❌ skip upload: logs_bucket not set')
            return None
        if not self.tmp_path.exists():
            self._log.info(
                '[lg] ❌ skip upload: no local log file at %s',
                self.tmp_path,
            )
            return None

        # get logs bucket from S3
        bucket = self.logs_bucket.replace('s3://', '').rstrip('/')

        # s3://{logs_bucket}/{user_id}/{run_id}/{graph_mode}/logs/lg_{run_id}_{ts}.jsonl  # noqa: E501
        key = (
            f'{self.user_id}/{self.run_id}/{self.graph_mode}/logs/'
            f'{self.log_filename}'
        )

        try:
            s3 = boto3.client('s3')
            # upload file from tmp path to S3
            s3.upload_file(str(self.tmp_path), bucket, key)
            s3_uri = f's3://{bucket}/{key}'
            self._log.info('[lg] ☁️  uploaded log to %s', s3_uri)
            return s3_uri
        except Exception as e:
            self._log.error('[lg] ❌ upload failed: %s', e)
            return None
        finally:
            try:
                self.tmp_path.unlink(missing_ok=True)
                self._log.info('[lg] removed local log %s', self.tmp_path)
            except Exception as e:
                self._log.warning('[lg] failed to remove local log: %s', e)
