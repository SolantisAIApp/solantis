"""
Isolated Python REPL tool with subprocess sandboxing.

Minimal PoC implementation: provides process isolation for code execution
while maintaining state persistence across multiple tool calls.
"""

import subprocess
import textwrap
from pathlib import Path
from typing import Optional

from langchain_core.tools import Tool


class IsolatedPythonREPL:
    """
    Long-running subprocess REPL with natural state persistence.

    Runs Python code in an isolated subprocess to protect the main
    application from crashes, while maintaining variables and state
    across multiple executions.
    """

    def __init__(self, work_dir: str):
        """
        Initialize isolated REPL with a long-running subprocess.

        Args:
            work_dir: Directory where code execution is scoped
        """
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.process: Optional[subprocess.Popen] = None
        # start a Python interpreter subprocess to execute code
        self._start_subprocess()

    def _start_subprocess(self) -> None:
        """Start a long-running Python subprocess."""
        # script that runs in the subprocess - stays alive
        subprocess_code = textwrap.dedent(f"""
        import sys
        import os
        from io import StringIO

        # Change to work directory for file system scoping
        os.chdir('{self.work_dir}')

        # read commands from stdin, execute, return results to stdout
        while True:
            try:
                # read one line from stdin
                length_line = sys.stdin.readline().strip()
                if not length_line:
                    break

                # convert input character length to integer
                length = int(length_line)

                # process one message string the LLM passed
                # in one repl.run() tool call
                code = sys.stdin.read(length)

                # capture every print() output from code execution in stdout
                # as a string, open the buffer here
                stdout_capture = StringIO()
                # save the original stdout
                original_stdout = sys.stdout
                # redirect stdout to the buffer
                sys.stdout = stdout_capture

                try:
                    # execute the code in the global scope to persist variables
                    # execute the input code and persist variables
                    exec(code, globals())
                    # get captured output or use default message
                    result = stdout_capture.getvalue()
                    if not result:
                        result = "Code executed successfully"
                    status = "SUCCESS"

                except Exception as e:
                    import traceback
                    error_name = type(e).__name__
                    error_trace = traceback.format_exc()
                    result = f"{{error_name}}: {{e}}\\n{{error_trace}}"
                    status = "ERROR"

                finally:
                    # Restore stdout
                    sys.stdout = original_stdout

                # Send response to parent via stdout (length-prefixed)
                sys.stdout.write(f"{{status}}:{{len(result)}}\\n")
                sys.stdout.write(result)
                sys.stdout.flush()

            except EOFError:
                # Parent closed stdin, exit gracefully
                break
            except Exception as e:
                # Fatal protocol error
                error_msg = f"FATAL: {{e}}"
                sys.stdout.write(f"{{len(error_msg)}}\\n")
                sys.stdout.write(error_msg)
                sys.stdout.flush()
                break
""")

        try:
            # create a handle to a Python inaterpreter process running as an
            # isolated subprocess for the LLM to execute code in
            self.process = subprocess.Popen(
                # calls the string above as a Python script in a new process
                ['python', '-c', subprocess_code],
                # create channels for parent process to communicate with the
                # subprocess
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                cwd=str(self.work_dir),
            )
        except Exception as e:
            raise RuntimeError(
                f'Failed to start isolated Python subprocess: {e}'
            )

    def run(self, code: str) -> str:
        """
        Execute Python code in the isolated subprocess. This method is called
        when LangChain submits a tool call to the tool.

        Args:
            code: Python code to execute

        Returns:
            String output from code execution (stdout) or error message
        """
        if self.process is None or self.process.poll() is not None:
            # capture stderr to see why subprocess crashed or is not running
            stderr_output = ''
            # read subprocess error if it exists
            if self.process and self.process.stderr:
                stderr_output = self.process.stderr.read()
            # return error message back to caller
            return f'Error: Subprocess crashed. Stderr: {stderr_output}'

        # Check if subprocess pipes are available
        if self.process.stdin is None or self.process.stdout is None:
            return 'Error: Subprocess pipes not available'

        try:
            # Send code with length prefix to subprocess stdin
            self.process.stdin.write(f'{len(code)}\n')
            self.process.stdin.write(code)
            self.process.stdin.flush()

            # Read response from subprocess stdout (length-prefixed)
            header = self.process.stdout.readline().strip()
            if not header or ':' not in header:
                return f'Error: Invalid response header: {header}'

            # Extract length from "STATUS:LENGTH" format
            _, length_str = header.split(':', 1)
            length = int(length_str)
            result = self.process.stdout.read(length)

            return result

        except BrokenPipeError:
            return 'Error: Subprocess pipe broken'
        except Exception as e:
            return f'Error: {e}'

    def cleanup(self) -> None:
        """Terminate the subprocess and clean up resources."""
        if self.process and self.process.poll() is None:
            try:
                if self.process.stdin is not None:
                    self.process.stdin.close()
                self.process.terminate()
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
            except Exception:
                pass

    def __del__(self) -> None:
        """Cleanup on garbage collection."""
        self.cleanup()


def create_isolated_repl_tool(
    user_id: str, run_id: str
) -> tuple[Tool, IsolatedPythonREPL]:
    """
    Create an isolated Python REPL tool for a specific graphrun.
    This needs to be called in order for the tool to be used in the graph.
    Starts the subprocess and returns the tool and the instance ready for the
    LLM to use.

    Args:
        user_id: User identifier
        run_id: Unique identifier for this run (used for work directory)

    Returns:
        Tuple of (Tool, IsolatedPythonREPL instance)
        - Tool: LangChain Tool that can be bound to an LLM
        - IsolatedPythonREPL: Instance for cleanup (call .cleanup() when done)

    Example:
        tool, repl_instance = create_isolated_repl_tool(
            user_id='<user_uuid>',
            run_id='abc-123'
        )

        try:
            # Use tool in LangGraph...
            result = tool.run('print(2+2)')
        finally:
            # Cleanup subprocess when done
            repl_instance.cleanup()
    """
    work_dir = f'/tmp/solantis_mvp/{user_id}/{run_id}'
    repl = IsolatedPythonREPL(work_dir=work_dir)

    # returns a callable tool that can be called by nodes in the graph
    python_repl_tool = Tool(
        name='python_repl',  # tool's .name attribute
        description=(
            'Python execution for data analysis. '
            'Prefer Polars or Pandas for CSV/Parquet: '
            'pl.read_csv/read_parquet, df.columns, df.head(), '
            'df.describe(), value_counts, joins. '
            'Print() what you want returned.'
        ),
        func=repl.run,
    )

    return python_repl_tool, repl
