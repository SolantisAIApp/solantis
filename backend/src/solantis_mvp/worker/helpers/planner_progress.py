"""Writes the planner agent's replies and tool calls to Redis as run events."""

import re
from typing import Any
from urllib.parse import urlparse

from langchain_core.messages import AIMessage, AIMessageChunk, ToolCall

from solantis_mvp.redis.run_events import add_run_event
from solantis_mvp.worker.schemas.source_metadata import SourceMetadata

NODE_NAME = 'planner'

# the line saved for a tool call that always reads the same
FIXED_ACTIVITY_LINES = {
    'list_sources': 'Looking at your source files',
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
# the longest web search query a line shows
MAX_SEARCH_QUERY_CHARS = 50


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


def _shorten_search_query(query: str) -> str:
    """Shorten a web search query to fit one line, cutting at a word.

    Args:
        query: The query, e.g. 'site:example.com list of every supplier
            head office city with address'.

    Returns:
        The query, or its words within MAX_SEARCH_QUERY_CHARS followed by
        '…', e.g. 'site:example.com list of every supplier head…'.
    """
    if len(query) <= MAX_SEARCH_QUERY_CHARS:
        return query
    first_words = query[:MAX_SEARCH_QUERY_CHARS].rsplit(' ', 1)[0]
    return f'{first_words}…'


def _name_web_site(url: str) -> str:
    """Name the site of a web page for showing to the user.

    Args:
        url: The page, e.g. 'https://www.sec.gov/cgi-bin/browse-edgar'.

    Returns:
        The site in backticks, e.g. '`sec.gov`'; '' when the url has none.
    """
    site = urlparse(url).netloc.removeprefix('www.')
    return f'`{site}`' if site else ''


def _is_field_complete(step: dict[str, Any], field_name: str) -> bool:
    """Tell whether a field of a half-written step is completely written.

    The planner writes the fields of a step one after the other, so a field
    is complete once it is not the step's last field so far.

    Args:
        step: The step as far as it is written, e.g. {'target_columns':
            ['a'], 'source_handle': 'tran'}.
        field_name: The field, e.g. 'target_columns'.

    Returns:
        True when the field is there and a later field has started.
    """
    field_names = list(step)
    return field_name in field_names and field_names[-1] != field_name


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

    def add_run_events_from_partial_reply(self, reply: AIMessageChunk) -> None:
        """Add run events for what is new in a reply still being written.

        The events go to the end of the run's Redis list, through
        add_run_event: the thinking text as planner_reasoning, and the
        plan as far as it is written as plan_draft.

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

    def save_tool_call_activity(self, tool_call: ToolCall) -> None:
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

    def _find_source_files_in_sql(self, sql: str) -> list[str]:
        """Find which of the run's files a SQL query reads.

        Args:
            sql: The query, e.g. 'SELECT * FROM transactions LIMIT 5'.

        Returns:
            The files' names in backticks, e.g. ['`transactions.csv`'].
        """
        file_names = [
            f'`{file_name}`'
            for handle, file_name in self.file_name_by_handle.items()
            if re.search(rf'\b{re.escape(handle)}\b', sql)
        ]
        # a file the query names by two of its handles counts once
        return list(dict.fromkeys(file_names))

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

    def _describe_tool_call(self, tool_call: ToolCall) -> str | None:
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
        if tool_name == 'explore_target_schema':
            return 'Reading the columns of your dataset'
        if tool_name in {'explore_target_rows', 'explore_target_columns'}:
            if not args.get('columns'):
                return 'Reading rows of your dataset'
            return f'Reading {_name_columns(args["columns"])}'
        if tool_name == 'find_web_sources':
            if not args.get('query'):
                return 'Searching the web'
            query = _shorten_search_query(args['query'])
            return f'Searching the web for "{query}"'
        if tool_name == 'open_url':
            site = _name_web_site(args.get('url', ''))
            return f'Reading a page on {site}' if site else 'Reading a web page'
        if tool_name == 'explore_missing_cells':
            columns_read = args.get('columns')
            if not columns_read:
                return 'Looking at the missing cells'
            named_columns = _name_columns(columns_read)
            return f'Looking at the missing cells in {named_columns}'
        if tool_name == 'query_with_sql':
            sql = args.get('sql', '')
            columns_queried = self._find_columns_in_sql(sql)
            if columns_queried:
                return f'Querying {_name_columns(columns_queried)}'
            files_queried = self._find_source_files_in_sql(sql)
            if files_queried:
                return f'Querying {files_queried[0]}'
            return 'Querying your data'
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
            is missing or still being written, e.g. 'target_lo', and for a
            source_join step while its source_handle is not fully written.
        """
        strategy = step.get('strategy')
        if not isinstance(strategy, str):
            return None
        if strategy == 'source_join':
            if not _is_field_complete(step, 'source_handle'):
                return None
            source_file = self._name_source_file(step['source_handle'])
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
        # a step only shows once its target columns are fully written
        steps = [
            {
                'columns': step['target_columns'],
                'label': self._label_strategy(step),
            }
            for step in plan_args.get('steps') or []
            if _is_field_complete(step, 'target_columns')
            and step['target_columns']
        ]
        # the summary fields named like the plan review sections they
        # become, Data understanding and Left empty
        summary_field = None
        if not steps:
            summary_field = (
                'Writing what stays empty'
                if 'missing_value_summary' in plan_args
                else 'Writing the data understanding'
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
