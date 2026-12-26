# Solantis

Solantis fills missing values in a user's dataset with real values recovered from the user's
own source files, from calculations and from the web, with a confidence for every fill. It
never guesses a value, and never changes one that was already there.

Git mode: PR workflow

@.claude/shared/llm-apps.md
@.claude/shared/data.md
<!-- The global rules are copied into .claude/rules/global/ and .claude/shared/, so CI, cloud
sessions and the reviewer see them too. Refresh the copies with `update-project` from
solantis-engineering-playbook. -->


## Commands

Backend (run from `backend/`, Python with Poetry, never uv):
- Install: `poetry install --with dev`
- API: `make dev`
- Workers: `make start_celery_worker` (graph worker) and `make start_sandbox_worker` (notebook and
  SQL execution). Claude starts both itself, in the background, and gives the owner the log-watch
  command before any run.
- Lint and format: `poetry run ruff check .` and `poetry run ruff format src`
- Type check: `poetry run mypy src`
- One scratch test: `poetry run pytest ../claude_scratchpad/<branch>/test_<name>.py::test_<case>`

Frontend (run from `frontend/`, Next.js with pnpm; the owner runs installs):
- Dev server: `pnpm dev`
- Lint: `pnpm lint`. Type check: `pnpm exec tsc --noEmit`. Build: `pnpm build`.

Evals: `poetry run python evals/run_evaluation.py`, from `backend/`, runs Solantis on the test
cases in `backend/evals/config.yaml` through the `solantis-evals` package (separate public repo)
and scores them. The backend README explains its options. Every eval run costs money, so ask
first with the reason and the estimated cost.

## Architecture

- `frontend/`: the Next.js app on Vercel. Upload, plan review, live progress, result and
  download.
- `backend/src/solantis_mvp/api/`: FastAPI. Enqueues runs, answers gate replies, serves results.
  Every run-scoped route checks origin, user and run owner.
- `backend/src/solantis_mvp/worker/`: Celery. The graph worker runs the LangGraph pipeline. Its
  `planner` and `engineer` are tool-using agents, and the `translator` is a single LLM call that
  writes all user-facing text from checked facts. The sandbox worker executes generated
  notebooks and SQL queries. Redis is the broker and the checkpointer.
- `backend/src/solantis_operators/`: the deterministic fill operations that plan steps call.
- Run files live in S3 under `{user_id}/{run_id}/`. API and workers run on AWS ECS.

## Vocabulary

- Run: one job, from upload through plan review to the filled result.
- Target file: the user's dataset with missing values. Source files: the user's other files
  that may hold the values.
- Fill: write a recovered value into an empty cell. Say "fill", never "impute".
- Plan: the planner's steps. Each step names a strategy (an operator) and the columns it fills.
- Gate: a pause where the user reviews the plan or the result.
- Test case: a versioned eval dataset with ground truth, `{domain}_{qualifier}/v{n}`.

## Tests

- Test datasets live in S3, as the eval test cases in the evals bucket. Download them on demand
  into `backend/test_data/`, which is gitignored. The few small ones the repo tests need are
  committed next to those tests, so CI runs without AWS access. Use the test datasets by
  default. Never use them as examples in prompts.
- Plan-scope tests live in `backend/tests/`, built on the plan's acceptance criteria. The frontend
  has no tests yet.
- Spec-scope tests and dev tests run with `LANGSMITH_TRACING=false`, because `backend/.env` turns
  tracing on and a test would send its traces to LangSmith. A test that checks the traces
  themselves keeps tracing on.
- Add these to the default test report: for runs, the eval metrics per test case against the
  thresholds in `backend/evals/config.yaml`, plus the run cost and time from the `RUN USAGE`
  log line.

## Project rules

- Lazy Polars by default: scan and sink, only the needed columns, `_lf` for lazy frames and
  `_df` for eager ones, no `map_elements`, no Python loops over rows.
- Tested prompts live as version files in `backend/src/solantis_mvp/worker/prompts/`, are
  registered in the templates module, and are selected by the `*_prompt_version` constants in
  `backend/src/solantis_mvp/worker/config.py`. No environment variable can change them.
- Prompt and code names stay task-neutral (fill, step, operator), not tied to one dataset.
- Logs: one emoji per node, with a tick or cross for the outcome. Never log dataset rows.
- The review checks every new or renamed env var: it is in `.env.example` and in each CI job that
  needs it, and the PR lists it with what the owner must set on ECS in staging and in prod. A
  missing one blocks the PR. An optional variable whose default works needs no value in CI or ECS,
  and the PR says so.
- Before a PR with new or renamed env vars is marked ready, Claude asks the owner for permission to
  check the ECS task definitions in staging and prod. With a yes, it reads only the variable names,
  never the values, and writes in the PR which ones are missing. Only the owner sets them: staging
  before the merge, prod before the prod deploy.
- Paths use `{user_id}/{run_id}` placeholders. Everything stored has a retention.
- The frontend follows `frontend/design/design-system-reference.html`. See `.claude/rules/`.
- Product copy: Solantis speaks as "I". Future tense for actions, present tense for facts.
- Code produces everything that must be exact (counts, ids, confidences). The LLM writes only
  what needs language.

## Release

- When the PR of a plan's last step is ready for review, Claude ends its message with: "This was the
  last step. After you merge it, type `/clear`, then `/plan-work`, which runs the final check and
  prepares the release."
- Frontend and backend share one version (`backend/pyproject.toml` and
  `frontend/package.json`).
- A merge to `main` deploys the backend to staging only when it changes the version, which only
  the release PR does. The owner can start a staging deploy by hand. Prod deploys and the Vercel
  production promotion are run by the owner only. Claude may trigger a staging deploy only when
  the owner asks in chat.
- A release needs the evals when it changes a node of the agent graph or anything a node uses. In
  files, that is `backend/src/` without `solantis_mvp/api/`, and `backend/poetry.lock`.
  `backend/evals/check_evals_needed.py` decides it, never Claude.
- Release check: `poetry run python evals/run_evaluation.py --release`, from `backend/`. It
  runs every dataset of `backend/evals/config.yaml` 3 times, says GO or NO-GO and attaches the
  verdict to the tested commit on GitHub, as the status `release-check`. Claude runs it locally
  after the owner's yes on the cost, about $1.35. The verdict, the scores, the cost and the links to
  LangSmith and S3 go into the release PR.
- The evals run before the release PR opens: Claude changes the version on the release branch,
  pushes it, runs the release check, and opens the PR after a GO. A hook blocks `gh pr create`
  until then. It checks the commit that exists before the command runs, so `gh pr create` is always
  its own command, never chained after a commit or a push.
- A GO counts only when LangSmith holds the evaluation of the tested commit with all its runs. The
  status `release-check` is a label for people, and no check reads it.
- When a later commit on the open release PR changes such a file, the check `evals-check` turns red
  and shows the changed lines. The owner merges anyway, by bypassing the rules of `main`, or tells
  Claude to run the release check again, which also restarts `evals-check`.
- Claude never bypasses the rules of `main`, never sets the status by hand, and never opens a
  release PR in a way that avoids the hook.
- After a release, Claude checks whether the landing page needs an update and tells the owner. It does
  when the release's evaluation results differ from the ones on the page, or when the release makes a
  text or an app screen on the page wrong.
