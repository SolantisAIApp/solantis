"""Writes the planner agent's replies and tool calls to Redis as run events."""

import re
from typing import Any

from langchain_core.messages import AIMessage, AIMessageChunk

from solantis_mvp.redis.run_events import add_run_event
from solantis_mvp.worker.schemas.source_metadata import SourceMetadata

NODE_NAME = 'planner'

# the line saved for a tool call that always reads the same
FIXED_ACTIVITY_LINES = {
    'list_sources': 'Looking at your source files',
    'find_web_sources': 'Searching the web',
    'open_url': 'Reading a web page',
}
# tools that read the user's dataset
TARGET_READING_TOOLS = {
    'explore_target_schema',
    'explore_target_rows',
    'explore_target_columns',
}
# tools that read one source file, shown with that file's name
SOURCE_READING_TOOLS = {'explore_source_rows', 'explore_source_columns'}

# the label of each strategy of a plan step, except source_join, whose
# label names its source file
STRATEGY_LABELS = {
    'target_lookup': 'Copy from other rows',
    'web_lookup': 'Look up on the web',
    'target_compute': 'Calculate',
}
UNKNOWN_SOURCE_FILE = 'your source file'


def read_reply_text(reply: AIMessage | AIMessageChunk) -> str:
    """Read the thinking text of an LLM reply, leaving out its tool calls.

    Args:
        reply: A finished reply or the reply so far.

    Returns:
        The text, e.g. 'The source has 13 rows.'; '' when it has none.
    """
    if isinstance(reply.content, list):
        return ' '.join(
            block['text']
            for block in reply.content
            if isinstance(block, dict) and block.get('type') == 'text'
        )
    return reply.content


def _name_columns(columns: list[str]) -> str:
    """Name a step's columns in a short form that fits one line.

    Args:
        columns: The column names, e.g. ['city', 'zip', 'state'].

    Returns:
        The first column and how many more, e.g. '`city` and 2 more'.
    """
    if not columns:
        return 'your columns'
    if len(columns) == 1:
        return f'`{columns[0]}`'
    return f'`{columns[0]}` and {len(columns) - 1} more'


def _read_finished_columns(step: dict[str, Any]) -> list[str]:
    """Read a half-written step's columns once they are completely written.

    The planner writes the fields of a step one after the other, so when
    target_columns is not the step's last field so far, it is complete.

    Args:
        step: The step as far as it is written, e.g. {'step_id': 'step_1',
            'target_columns': ['unit_p']}.

    Returns:
        The column names, [] while they are still being written.
    """
    field_names = list(step)
    if 'target_columns' not in field_names:
        return []
    if field_names[-1] == 'target_columns':
        return []
    return step['target_columns']


class PlannerProgress:
    """Writes what one planner run is doing to Redis as run events.

    Holds what was already written, so an event is only written once.
    """

    def __init__(
        self,
        run_id: str,
        sources_metadata: list[SourceMetadata],
        plan_tool_name: str,
        dataset_columns: list[str],
    ) -> None:
        """Set up the progress of one planner run.

        Args:
            run_id: The run's id.
            sources_metadata: The run's files, for their real names.
            plan_tool_name: The name of the tool call that submits the
                plan, e.g. 'Plan'.
            dataset_columns: The columns of the user's dataset, to name
                the ones a SQL query uses.

        Returns:
            None.
        """
        self.run_id = run_id
        self.plan_tool_name = plan_tool_name
        self.dataset_columns = dataset_columns
        # the name the user gave each file, by every handle the planner
        # agent could call it, e.g. {'transactions': 'transactions.csv'}
        self.file_name_by_handle: dict[str, str] = {}
        for source in sources_metadata:
            self.file_name_by_handle[source.source_handle] = (
                source.original_filename
            )
            if source.semantic_handle:
                self.file_name_by_handle[source.semantic_handle] = (
                    source.original_filename
                )
        # True once this reply's thinking text was checked and saved
        self.thinking_handled = False
        # True once this reply was seen to be writing a plan
        self.plan_seen_in_reply = False
        # how many times the planner agent started writing a plan
        self.plan_attempt = 0
        # the plan summary saved last, to save only one that differs
        self.last_saved_draft: dict[str, Any] | None = None

    def start_turn(self) -> None:
        """Prepare for the next reply of the planner agent.

        Returns:
            None.
        """
        self.thinking_handled = False
        self.plan_seen_in_reply = False

    def save_updates_from_partial_reply(self, reply: AIMessageChunk) -> None:
        """Save what is new in a reply that is still being written.

        Called after every piece of the reply that arrives. The thinking
        text comes before the tool calls, so it is complete once a tool
        call has started.

        Args:
            reply: The reply as far as it has arrived.

        Returns:
            None.
        """
        if not reply.tool_calls:
            return
        if not self.thinking_handled:
            self.thinking_handled = True
            thinking_text = read_reply_text(reply)
            if thinking_text:
                add_run_event(
                    self.run_id,
                    'planner_reasoning',
                    NODE_NAME,
                    {'text': thinking_text},
                )
        plan_tool_call = next(
            (
                tool_call
                for tool_call in reply.tool_calls
                if tool_call['name'] == self.plan_tool_name
            ),
            None,
        )
        if plan_tool_call is not None:
            self._save_plan_draft_if_changed(plan_tool_call['args'])

    def save_tool_call_activity(self, tool_call: dict[str, Any]) -> None:
        """Save the line saying what a tool call is doing.

        Args:
            tool_call: The tool call with its name and args, e.g.
                {'name': 'list_sources', 'args': {}}.

        Returns:
            None.
        """
        activity_line = self._describe_tool_call(tool_call)
        if activity_line is not None:
            add_run_event(
                self.run_id,
                'planner_activity',
                NODE_NAME,
                {'text': activity_line},
            )

    def _find_columns_in_sql(self, sql: str) -> list[str]:
        """Find which of the dataset's columns a SQL query mentions.

        Args:
            sql: The query, e.g. 'SELECT sku FROM target'.

        Returns:
            The columns it mentions, in the dataset's order, e.g. ['sku'].
        """
        # matches the column name as a whole word, so 'cost' does not match
        # inside 'cost_basis'
        return [
            column
            for column in self.dataset_columns
            if re.search(rf'\b{re.escape(column)}\b', sql)
        ]

    def _name_source_file(self, source_handle: str | None) -> str:
        """Name a source file for showing to the user.

        Args:
            source_handle: The handle the planner agent used, or None.

        Returns:
            The file name in backticks, e.g. '`transactions.csv`', or a
            general name when the handle is not one of the run's files.
        """
        file_name = self.file_name_by_handle.get(source_handle or '')
        return f'`{file_name}`' if file_name else UNKNOWN_SOURCE_FILE

    def _describe_tool_call(self, tool_call: dict[str, Any]) -> str | None:
        """Turn a tool call into a line saying what it is doing.

        Args:
            tool_call: The tool call with its name and args.

        Returns:
            The line, e.g. 'Reading `transactions.csv`'; None for a tool
            with no line, such as the plan submission.
        """
        tool_name = tool_call['name']
        args = tool_call['args']
        if tool_name in FIXED_ACTIVITY_LINES:
            return FIXED_ACTIVITY_LINES[tool_name]
        if tool_name in TARGET_READING_TOOLS:
            return 'Reading your dataset'
        if tool_name == 'explore_missing_cells':
            columns_read = args.get('columns')
            if not columns_read:
                return 'Looking at the missing cells'
            named_columns = _name_columns(columns_read)
            return f'Looking at the missing cells in {named_columns}'
        if tool_name == 'query_with_sql':
            columns_queried = self._find_columns_in_sql(args.get('sql', ''))
            if not columns_queried:
                return 'Querying your data'
            return f'Querying {_name_columns(columns_queried)}'
        if tool_name in SOURCE_READING_TOOLS:
            source_file = self._name_source_file(args.get('source_handle'))
            return f'Reading {source_file}'
        if tool_name == 'check_source_join_step':
            source_file = self._name_source_file(args.get('source_handle'))
            return f'Testing the match with {source_file}'
        columns = _name_columns(args.get('target_columns', []))
        if tool_name == 'check_target_lookup_step':
            return f'Testing copying {columns} from other rows'
        if tool_name == 'check_target_compute_step':
            return f'Testing the calculation of {columns}'
        if tool_name == 'check_web_lookup_step':
            return f'Testing the web lookup for {columns}'
        return None

    def _label_strategy(self, step: dict[str, Any]) -> str | None:
        """Give a half-written step the label of its strategy.

        Args:
            step: The step as far as it is written.

        Returns:
            The label, e.g. 'Copy from other rows'; None while the strategy
            is missing or still being written, e.g. 'target_lo'.
        """
        strategy = step.get('strategy')
        if strategy == 'source_join':
            source_file = self._name_source_file(step.get('source_handle'))
            return f'Match with {source_file}'
        return STRATEGY_LABELS.get(strategy)

    def _build_plan_draft(self, plan_args: dict[str, Any]) -> dict[str, Any]:
        """Summarize a half-written plan to what the page shows of it.

        Args:
            plan_args: The plan as far as it is written.

        Returns:
            The summary, e.g. {'attempt': 1, 'summary_field': None, 'steps':
            [{'columns': ['unit_price'], 'label': 'Copy from other rows'}]}.
            While no step is ready, summary_field names the summary field
            of the plan being written.
        """
        steps = [
            {
                'columns': _read_finished_columns(step),
                'label': self._label_strategy(step),
            }
            for step in plan_args.get('steps') or []
            if _read_finished_columns(step)
        ]
        summary_field = None
        if not steps:
            summary_field = (
                'Summing up what is missing'
                if 'missing_value_summary' in plan_args
                else 'Describing your data'
            )
        return {
            'attempt': self.plan_attempt,
            'summary_field': summary_field,
            'steps': steps,
        }

    def _save_plan_draft_if_changed(self, plan_args: dict[str, Any]) -> None:
        """Save the summary of a half-written plan when it has changed.

        Args:
            plan_args: The plan as far as it is written.

        Returns:
            None.
        """
        if not self.plan_seen_in_reply:
            self.plan_seen_in_reply = True
            self.plan_attempt += 1
        plan_draft = self._build_plan_draft(plan_args)
        if plan_draft != self.last_saved_draft:
            self.last_saved_draft = plan_draft
            add_run_event(self.run_id, 'plan_draft', NODE_NAME, plan_draft)
