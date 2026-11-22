# MVP release plan (written 2026-11-18, revised 2026-11-19)

## Context

The 0.3.0 demo release (`~/.claude/plans/hashed-meandering-neumann.md`) built plan review,
the worker wake-up on the input page, the Amplitude events for the new flow, and a first
version of the live progress page. It did not get the product demo-ready, because the progress
page still confuses, and the planner is slow and unreliable on the demo dataset (349 seconds
of planning, $1.53 for the run).

The MVP is reached when Solantis meets its targets on the demo dataset
`backend/test_data/positions/us_equities/`, so Alex can present and sell it. The baseline is
run on every test dataset we have; until release only the demo dataset has to reach the
targets. The other datasets are worked on after release, while Alex shows the product and
collects feedback, and what users submit then informs new test datasets.

This plan replaces the order of older stories where they conflict. It is the commitment: no
separate feature or stories are created for it. Each step gets its own brief and is built
only when Alex says start.

Where things stand in the code today:

- The live progress page is uncommitted on `feat/532-plan-review-page-ui` and Alex has not
  reviewed it: 14 changed files and 6 new ones (`git status`).
- Web requests are capped at 100 per fetch call (`DEFAULT_MAX_WEB_REQUESTS` in
  `backend/src/solantis_operators/web_lookup/fetch.py:35`). Requests over the cap are skipped
  with a log line, and the user is told nothing. The cause `'over web request limit'` in
  `backend/src/solantis_mvp/worker/schemas/plan.py:345` exists but no check emits it.
- The worker wake-up (`POST /tasks/wake-workers`, `ecs_scaler.py`) is committed and on
  `origin/main`. Whether production runs it is not confirmed.
- There is no LangSmith or OpenTelemetry in the backend. Cost is priced in dev only
  (`backend/src/solantis_mvp/worker/helpers/cost_and_runtime.py`).
- CI runs `ruff` and `mypy` only, and nothing checks quality before a deploy.
- Amplitude tracks `Plan Reached` and `Plan Approved` with session replay on. No user id is set.
- Ground truth exists for `us_equities`, `crm` and `us_listed_companies`. The other test
  datasets have only their `_fill_sources.md`.

## Stage 0. Alex's research

Alex reads up on evals, tracing, datasets, online evals and the experiment toolkit, from the
link list given in the conversation. LangSmith is decided. Nothing is built.

## Stage 1. Review of the unreviewed code, then UX fixes

All of stage 1 comes before any eval work.

1. **Alex knows what every uncommitted file does.** A walkthrough of the uncommitted work in
   the order it was added, with a short reason why each piece was added: the Redis list of
   updates, reading the planner's reply while it is written, the planner's activity lines and
   thinking, step statuses and the dataset preview, the API returning events, the page, the
   mobile changes. Alex reviews each piece, and fixes found on the way are made then. The
   code is committed by Alex once reviewed.
2. **The planning and step execution pages follow one mapped design.** Write down what each
   agent does at each moment and what the user wants to know then, and update the mockup
   `claude_scratchpad/mockups/processing_stream.html` from it. Steps 3 to 6 build on this.
3. **The user understands every progress line.** Event lines are reworded so each says what
   Solantis is doing to the user's data in plain words.
4. **Lines no longer vanish without reason.** One rule decides what is on screen at each
   moment of planning.
5. **A plan that needs another attempt does not look like a failure.** The "Solantis is
   improving your plan" state is replaced by a message that says what is being checked. The
   real fix, fewer failed attempts, comes in stage 3.
6. **Running steps show numbers.** Each step shows how many cells it is filling and has
   filled.
7. **The submit button responds at once.** First diagnose what makes it slow, then fix that.
8. **The user is told when the web request limit cuts a fill short.** The planner's web lookup
   check reports the cells over the limit, plan review shows them before Approve, and the
   summary states them after the run. No silent partial fill.

The worker wake-up can only be confirmed once its code runs in production, so that check
sits in the release stage.

## Stage 2. Evals and baseline

One step each. The scorer and the results format are built as a standalone package from the
first step, so the open source repo is the same code Solantis runs.

1. **The MVP targets are fixed before anything runs.** Revise the existing objectives
   (accuracy at least 85%, recall at least 70%, fabrication at most 3%, non-destructiveness
   100%, reliability across repeated runs, planning and execution time, cost per run) and
   set the numbers the demo dataset must reach, plus targets for the plan, the trajectory,
   the pipeline and the text reply. Alex decides the numbers.
2. **Every run can be read step by step.** LangSmith tracing on both workers with the
   OpenTelemetry switch on, the run id on every trace, and our own cost and time numbers
   attached. Existing custom tracing is fed in, not rebuilt.
3. **User data in traces is handled on purpose.** Decide and build what trace content is
   masked before it leaves our infrastructure.
4. **A filled dataset gets a score.** The scorer compares output and ground truth cell by cell
   and returns accuracy, recall, fabrication and non-destructiveness.
5. **The demo dataset is a complete eval example.** Ground truth (exists), expected plan and
   steps, expected text reply, taken from `positions_fill_sources.md`.
6. **One command runs a dataset several times and stores the results.** The harness submits,
   approves the gate, collects the outputs, calls the evaluators, and writes results in a
   format that can be compared across versions and over time.
7. **The plan is scored.** Are the right fill strategies chosen for the right columns, and are
   the steps defined right.
8. **The pipeline is scored.** Solantis builds a data pipeline for every run (the notebooks
   that fill the data). This dimension is measured from the start, on the one pipeline task
   Solantis does today: does the pipeline run, does it produce the right table, are its steps
   the right ones, and does it avoid typing values into code. It widens as Solantis learns to
   build other pipelines.
9. **The agents' paths are scored.** Trajectory evaluators for the planner and the engineer:
   tool calls, order, repeats, where they got stuck.
10. **The text reply is checked against what really happened.** The summary and the plan text
    are compared with the actual fills.
11. **The other test datasets are complete eval examples.** Ground truth is added where
    missing.
12. **The baseline exists for every test dataset.** Several runs each, results stored,
    failures grouped by type.
13. **We know how to run each public benchmark.** I have read only summaries, so this is a
    research step first: per benchmark, what the task and its own score are, whether the
    licence allows publishing results, and how it plugs into the harness. Candidates:
    WideSearch (web fill of tables), the Mangussi et al. datasets (statistical fills),
    `fm_data_tasks` (fills from context), ELT-Bench and KramaBench (building pipelines;
    KramaBench also scores planned and built steps). Each benchmark is scored with its own
    metric first, so results are comparable with published ones, and our custom dimensions
    are added next to it. The ideal is to run a benchmark as it is. Where one does not fully
    apply to Solantis, it still serves as inspiration: we take from it how to evaluate that
    kind of task and build our own version.
14. **Solantis has results on the benchmarks that fit.** Run them through the harness as
    defined in step 13. ELT-Bench and KramaBench may need pipeline abilities Solantis does not
    have yet; step 13 says which tasks are in reach now.

## Stage 3. Improvements chosen from results

No experiment is defined before the baseline. Each one is a single change, run before and
after on the same dataset. The toolkit to pick from: prompt changes, tool design and tool
order, context reduction and summarization, orchestration, planner subagents, skills, model
choice. Work continues on the demo dataset until it meets the targets of stage 2 step 1. The
harness is improved along the way whenever a result cannot be explained with what it measures.

## Stage 4. Release

1. **Live runs are scored.** Online evaluators on production runs, without ground truth.
2. **Alex is alerted when something goes wrong.** Alerts on failed runs, cost and time over
   the targets, and online eval scores dropping.
3. **A deploy shows its eval result.** The harness runs on the demo dataset before a
   production deploy, as a manual check first. It becomes a hard block once the baseline shows
   how much runs vary.
4. **Analytics match the new flow.** Add the user id, check every event and chart.
5. **The product is clean.** Remove leftovers in code, infrastructure and the app.
6. **Released.** Staging deploy, mobile test, production deploy, at least 3 production runs on
   mobile, and the check that the worker wake-up removes the upload delay. Release steps and
   rollback follow the 0.3.0 plan.

## Stage 5. Post release

1. User feedback first, then Alex revises the roadmap. User submissions inform new test
   datasets.
2. The other test datasets are brought up to the targets.
3. Publish the eval repo and the benchmark results.
4. Reuse of solved work: retrieval over stored plans, pipelines and results, for the same
   dataset and for similar problem patterns.
5. The agent that proposes fixes from eval results, and the agent that observes and
   summarizes a run.
6. The web lookup strategy, then the remaining roadmap features.

## How each stage is verified

- Stage 1: one local run on the demo dataset watched in the browser on desktop and phone
  width; a run that goes over the web request limit shows the message at plan review and in
  the summary; time from click to response on submit is measured before and after.
- Stage 2: the scorer is tested on hand-made tables with known counts; the harness reproduces
  the same scores when rerun on stored outputs; every baseline run has a full trace.
- Stage 3: each experiment is compared with the baseline in the stored results.
- Stage 4: an alert fires on a forced failed run in staging; the release steps of the 0.3.0
  plan pass.

## First action after approval

Copy this plan into the repo as `docs/mvp-release-plan.md` (the repo has no `docs/` folder
yet; Alex commits it), and update the memory note with the revisions. The first working step
after Alex's research is the code walkthrough of stage 1 step 1.
