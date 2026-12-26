# Solantis Backend ⚡️

Backend service for Solantis - Python/FastAPI + Celery + LangGraph

## Architecture

- **FastAPI**: REST API for task submission and result polling
- **Celery**: Distributed task queue for async graph execution
- **LangGraph**: Agentic workflow orchestration with checkpointing
- **Redis**: Message broker and state persistence

## Local Setup

### Prerequisites

- Python 3.11+
- Docker (for Redis)
- Poetry

### Installation

1. Navigate to backend directory

```bash
cd backend
```

2. Start Redis Stack and Redis

```bash
docker compose up -d redis-broker redis-checkpointer
```

3. Install dependencies

```bash
poetry install
```

4. Set environment variables

Set up your .env file (from root directory):

```bash
cp .env.example .env
```

Fill the file with your environment variables:

```bash
REDIS_BROKER_URL=redis://localhost:6379/0
REDIS_RESULT_BACKEND_URL=redis://localhost:6379/1
REDIS_CHECKPOINT_URL=redis://localhost:6380/0
AWS_REGION=us-east-1
AWS_DATA_BUCKET=your-bucket-name
ANTHROPIC_API_KEY=sk-ant-...
APP_VERSION=0.4.2
```

The above Redis values are aligned with the instances created by `docker compose up`.
S3 is used even when running locally: raw uploads, intermediary files and step
notebooks are read from and written to `AWS_DATA_BUCKET`, so valid AWS
credentials are needed too.

### Running the Application

A full run needs four processes. Each command is run from `backend/` in its
own terminal.

5. Run the API

```bash
make dev
```

6. Run the graph worker (consumes the `celery` queue)

```bash
make start_celery_worker
```

7. Run the sandbox worker (consumes the `sandbox` queue)

```bash
make start_sandbox_worker
```

The sandbox worker executes the step notebooks and SQL queries, which are
routed to their own queue. Without it a run reaches its first step and waits
there indefinitely with no error.

The `start_api_*` and `stop_api_*` targets, which create and remove the cloud
API's load balancer, read the target group ARNs, subnets and security groups
from `backend/.env.infra`. Copy it from `backend/.env.infra.example`.

### Testing the API

8. Send a POST request to kick off a job

The endpoint takes multipart form data, not JSON. `source_files` is optional
and may be repeated.

```bash
curl -X POST http://127.0.0.1:8000/tasks/enqueue \
  -F "target_file=@test_data/your_target.csv" \
  -F "source_files=@test_data/your_source.csv"
```

You'll get back a JSON with a task_id.

9. Send a GET request to poll for the result

```bash
curl http://127.0.0.1:8000/tasks/result/<task_id>
```

Replace `<task_id>` with the ID from the POST request. This returns the
run's result: a preview of the filled dataset, a summary and download
links.

### Health check

```bash
curl http://127.0.0.1:8000/ping
```

There is no route at `/`, so a bare host request returns 404.

### Recording runs for the evals

Set `EVAL_STORAGE_URI` to an S3 folder, such as
`s3://your-evals-bucket/offline/runs`, and the graph worker saves four files
per run in `{EVAL_STORAGE_URI}/{user_id}/{run_id}/`. All runs of one user sit
in one folder, so a user's data can be deleted in one go.

- `plan.json`: the plan the planner returned
- `plan_shown.json`: the same plan in the words the user read on the plan
  review page, written by the `plan_translator`
- `tool_calls.json`: every tool call of the planner in order, including the
  calls that were blocked, rejected or unreadable
- `run_usage.json`: the run's cost, time and tokens, in total and per graph
  node, with the app version, the prompt versions and the LangSmith trace ids.
  Its `complexity` holds what the dataset needs (columns to fill, missing
  cells, uploaded sources, whether it is above the sampling threshold) and
  what the accepted plan uses (fill strategies, web lookup, steps that depend
  on another step, web requests)

If the setting is empty, nothing is saved. A failed save is logged and never
fails the run.

With `LANGSMITH_TRACING=true`, the worker also sends the cost and time to the
run's LangSmith traces as scores. The files in S3 are the truth. This script
compares both and prints a warning with the two values for everything that
differs. A trace that differs also gets the score `matches_s3` = 0 in LangSmith,
with the differences as its comment. If everything matches, it prints nothing:

```bash
PYTHONPATH=src poetry run python evals/compare_langsmith_with_s3.py <user_id> <run_id>
```

It saves the comparison as `langsmith_check.json` next to the four files,
which it never changes.

### Alerts for runs

Set `SLACK_ALERT_WEBHOOK_URL` to a Slack incoming webhook, and the graph worker
posts one message when a part of a run (planning or filling) ends and:

- the run failed
- the run cost more than $2 so far
- planning or filling took longer than 6 minutes
- the run was stopped, which happens after 15 minutes of planning or filling

The message holds the environment, the run id, the reasons, the cost, the times
and the links to the run's LangSmith traces. It never holds user data. If the
setting is empty, no message is sent. A failed post is logged and never fails
the run. The stop after 15 minutes needs Celery's default process pool, which
the worker's Docker image uses. It does not work with `--pool=solo`, which
`make start_celery_worker` uses locally.

### Running the evals

`evals/run_evaluation.py` runs Solantis on the test datasets in
`evals/config.yaml` and scores the filled tables with
[solantis-evals](https://github.com/SolantisAIApp/solantis-evals). Every run
makes paid LLM calls.

1. Set `EVAL_STORAGE_URI`, `EVAL_API_URL`, `EVAL_USER_ID` and the `LANGSMITH_*`
   variables in `.env`, with `LANGSMITH_TRACING=true`.
2. Commit all changes in `backend/`, then restart the API and both workers. The
   script doesn't start with uncommitted changes, because the results are
   labeled with the commit. It can't see which code the workers run.
3. Start the evaluation with AWS credentials for the evals bucket:

```bash
poetry run python evals/run_evaluation.py --dataset rental_listings --runs 1
```

| Option | What it does |
| --- | --- |
| `--dataset` | Runs only this dataset. Without it, all datasets in `evals/config.yaml` run. |
| `--runs` | The number of runs per dataset. Without it, `runs_per_test_case` in `evals/config.yaml` counts. |
| `--resume` | Continues an interrupted evaluation. Takes its results folder, with the same `--dataset`, `--runs` and commit it was started with. The judge scores every run of the evaluation again, and `spending.json` holds only the cost of that last judging. |
| `--release` | Checks a release: runs every dataset 3 times and ends with GO or NO-GO, see "The release check". Allows `--resume`, refuses `--dataset` and `--runs`. |

For each run, `evals/solantis_adapter.py` uploads the dataset to the API,
approves the plan and downloads the filled table. A run fails if Solantis
reports an error, asks anything but the plan approval, or isn't done after 30
minutes. The next run still starts. Solantis itself goes on with a run that
took too long, and the next one waits for it.

After all runs, the script scores the planner's tool calls of each run:

- `rejected_plans`: the plans the planner submitted that broke a rule, counted
  by code from `tool_calls.json`.
- The tool call judge, one LLM call per run, compares the run's tool calls
  with the dataset's `gold_tool_calls.yaml`. It answers per call whether it
  finds out something a gold sequence needs and no earlier call found out, and
  whether the run covers a gold or an acceptable sequence. Code turns its
  answers into `tool_call_sequence_match` (`gold`, `acceptable` or
  `no_match`), `no_match_tool_calls` and `judge_cant_tell_answers`.

A gold file lists the best known sequences of tool calls for one dataset, and
the acceptable ones, each call with its arguments and what it has to find out.
It lives in the dataset's folder in S3, with a copy in
`evals/gold/{dataset}/v{n}/`. The script doesn't start when the two differ. A
dataset without a gold file gets `rejected_plans` only, with a warning. A
failed judge call leaves the run's other scores as they are. The judge's
prompt is `evals/prompts/tool_call_judge_v{n}.md`, chosen with
`EVAL_JUDGE_PROMPT_VERSION`.

The script prints where LangSmith and S3 differ, the scores, the cost and time
per run, the tool call scores with every "no" and "cant_tell" of the judge and
its reason, and the total cost, judge included, as the last line. It saves in
`{results_dir}/{evaluation_id}/`:

- `evaluation.yaml`: the settings and the result
- `test_cases.parquet`: the average scores per dataset
- `runs/`: per run, its scores, the cells that failed, the filled table and
  `judge_v{prompt version}.json` with the judge's answers, reasons, scores,
  tokens and cost
- `spending.json`: the cost per run, its judge's cost and the total, failed
  runs included

For every dataset that ran 3 times or more, with or without `--release`, the
script also prints how far
its runs are apart: the lowest, the middle and the highest run for planning
cost, filling cost, planning time, filling time, and each run's lowest
accuracy and recall among its columns.

The same scores go to LangSmith as one experiment in the dataset
`solantis-evals`, rounded to 4 decimals, with the judge's reasons as comments
and each run's planning and execution trace links in its outputs. Its metadata
holds the app version, the commit, the version of every prompt, the model of the
planner, the engineer, the profiler, the summary, the translator and the web
value extraction, and the judge's model and prompt version.

To score the tool calls of an evaluation that already ran, for example after a
change to the judge's prompt, run the judge alone. It costs only the judge's
LLM calls, writes a new judge file per run and uploads a new experiment:

```bash
PYTHONPATH=src poetry run python evals/score_saved_runs.py <evaluation_id>
```

### The release check

A release is checked when it changes a node of the agent graph or anything a
node uses. In files, that is `src/` without `src/solantis_mvp/api/`, and
`poetry.lock`. Any other change, such as one to the frontend, the API, the docs
or the tests, is checked by tests alone. A release PR is one that changes the
version, and no other PR is asked for the evals.

`evals/check_evals_needed.py` lists the changed files since the last production
release, which is the newest `backend-v{version}` tag. After a GO, it compares
with the tested commit instead. A GO counts only when LangSmith holds the
evaluation of exactly this commit, with the verdict GO and at least 3 finished
runs per dataset. The script runs in two places:

- **Before the release PR opens,** a Claude Code hook in `.claude/settings.json`
  blocks `gh pr create` until the check below said GO for this code.
- **On every commit of an open release PR,** the job `evals-check` of the
  workflow `ci-release-evals.yml` turns red when such a file changed without a
  GO, and shows the changed lines. The owner merges anyway, or has the check
  below run again.

The workflow needs the GitHub secret `LANGSMITH_API_KEY`, and rules for `main`
that require the job `evals-check` and let the owner bypass them for pull
requests. When LangSmith doesn't answer or the key is missing, a release PR
stays blocked.

The check is one command, run on a pushed commit. It needs the owner's yes on
its cost, about $1.35 with `rental_listings` alone:

```bash
poetry run python evals/run_evaluation.py --release
```

It runs every dataset in `evals/config.yaml` 3 times, as any evaluation does.
Then `evals/check_release.py` reads the new runs' results back from S3 and
compares them with the thresholds. It prints one line per threshold, with
the metric's name in parentheses, and under a threshold that was missed each
result that missed it. A failed run shows its error. A comparison that was
missed shows the values of the new runs and of the last GO, lowest first,
with "failed" for a run that has none. Then come the spread of the runs and
🟢 GO or 🔴 NO-GO. The output calls the last GO "the last release" and names
it by its evaluation id, which is also the name of its LangSmith experiment
and its results folder. The check saves its result as `release_check.json`
in the evaluation's folder. The exit code is 0 for GO, 1 for NO-GO and 2 when
the check could not start.

The evaluation is then uploaded to LangSmith. Its metadata also holds
`release_verdict`, `release_commit` and `release_datasets`, which prove that the
evals ran. If the upload fails, the verdict doesn't count, and the output shows
the `--resume` command that uploads it again without new Solantis runs.

After the upload, `evals/release_status.py` attaches the verdict to the tested
commit on GitHub through the `gh` command, as the commit status `release-check`
with the link to the LangSmith experiment. The status is a label for people, and
no check reads it. When a PR with this commit is open, the script also restarts
the PR's check, because the evals add no commit that would start it. When GitHub
doesn't answer, it prints the command to run by hand.

There are two kinds of thresholds:

- **Fixed thresholds,** checked on every run. The four score thresholds are
  `thresholds` in `evals/config.yaml`, which `solantis-evals` also uses, and
  are checked on every column of every run. The cost per run, without the
  judges, is `max_run_cost_usd` in `evals/release_thresholds.yaml`. A run that
  failed, or whose full cost is not known, is a NO-GO.
- **Thresholds from the last GO,** the newest earlier evaluation whose
  `release_check.json` says GO and has the same `schema_version`. Per dataset,
  the middle run of the new runs is compared with the last GO's worst run.
  Accuracy and recall, per column, must not be lower. Planning and filling
  cost and time, per dataset, may be at most 25% higher, which is
  `cost_and_time_tolerance` in `evals/release_thresholds.yaml`.
  `compared_with_last_go` in the same file says whether a worse middle run is
  a NO-GO or only a warning; all six are NO-GO by default. Without a last GO,
  or for a dataset it doesn't hold, only the fixed thresholds are checked.

A score with nothing to measure, such as accuracy in a column where no cell
was filled, meets its threshold, as in `solantis-evals`. `schema_version`
goes up when a number two evaluations compare changes its meaning, such as a
score's formula or what a run's cost includes.

#### Why the middle run is compared with the last GO's worst run

The middle run is one run's exact value per metric, the one between the best
and the worst, never an average. One expensive or slow run then doesn't
decide; it takes two of three.

LLM runs vary, so a release that changed nothing still gets different
numbers. Take one metric of one dataset and assume nothing changed: the 3 old
and the 3 new runs are then six draws from the same pot.

- Compared with the last GO's middle run, the new middle run is worse in 1 of
  2 checks, by chance alone.
- Compared with the last GO's worst run, it is worse only when the two worst
  of the six runs are both new: 3/6 × 2/5, so 1 in 5.

For example, the last GO's recall in a column is 0.94, 0.97 and 0.99. New runs
of 0.95, 0.96 and 0.99 changed nothing, and the middle, 0.96, is not below
0.94, so they pass. New runs of 0.88, 0.90 and 0.98 got worse, and the middle,
0.90, is below 0.94, so they fail. A small real drop that stays inside the old
runs' range passes, because 3 runs can't tell it from chance. The spread
table shows the last GO's middle run next to the new one, so such a drift is
still visible.

Costs and times may be 25% above the last GO's worst run, because they vary a
lot even when the code is the same. The agents decide in each run how many
tools they call and how much they write, and the LLM API doesn't always answer
at the same speed.

## Development

### Type Checking

```bash
poetry run mypy src
```

### Linting

```bash
poetry run ruff check src
```

### Code Formatting

```bash
poetry run ruff format src
```

## Project Structure

```
backend/
├── src/solantis_mvp/
│   ├── api/          # FastAPI routes and endpoints
│   ├── app/          # Celery app + LangGraph nodes
│   ├── helpers/      # Shared utilities
│   └── redis/        # Redis client utilities
├── compose.yml       # Docker Compose (Redis)
├── Makefile          # Development commands
└── pyproject.toml    # Python dependencies
```

## Key Components

### Graph Nodes

Fill graph:

- **load_null_profiler**: Downloads target and sources, builds the missing
  value report that defines which cells may be filled
- **profiler**: Builds the dataset profile and names the user's sources
- **sampler**: Aligns dtypes and samples the dataset for the planner
- **pipeline_builder**: The subgraph below
- **confidence_scorer**: Scores each filled value and adds provenance. The
  score depends on whether the value fits its column's data type. A web
  value scores a little lower, because an LLM reads it from a page.
- **result_translator**: Writes the result summary. Code counts what each
  step filled and why values stay empty, from the scored dataset and the
  run's state, and writes the whole summary. The summary LLM is called only
  when a step failed or a column has no step, to put the error and the
  planner's reason in everyday words; when the call fails, code's text stays
- **graph_output_handler**: Builds the user-facing result and output files

Pipeline builder subgraph:

- **planner**: Plans the recovery steps
- **plan_translator**: Writes the plan the user reviews
- **human_gate_handler**: Pauses the run until the user approves the plan
- **step_dispatcher**: Dispatches ready steps and folds their output back
  into the running dataset
- **notebook_scaffolder**: Scaffolds a notebook for a step
- **engineer**: Writes and corrects the step's code
- **operator_executor**: Runs an operator step's notebook on the sandbox worker

### Storage

- **S3**: File storage for raw uploads, intermediary files, and outputs
- **Redis**: Message broker (Celery) and graph checkpointing (LangGraph)
- **User feedback**: one file per user, `{user_id}.jsonl` in the feedback
  bucket, with one JSON line per plan approval (`gate_reply`), download
  (`download`), rejection (`reject`) and message (`message`). Every line holds
  `type`, `run_id`, `task_id`, `user_id` and `persisted_at`.
