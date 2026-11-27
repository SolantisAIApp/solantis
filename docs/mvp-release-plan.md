# MVP release plan (written 2026-11-18, revised 2026-11-26)

## Context

The 0.3.0 demo release (`~/.claude/plans/hashed-meandering-neumann.md`) built plan review,
the worker wake-up on the input page, the Amplitude events for the new flow, and a first
version of the live progress page. It did not get the product demo-ready, because the progress
page still confuses, and the planner is slow and unreliable on the demo dataset (349 seconds
of planning, $1.53 for the run).

The MVP is reached when Solantis meets its targets on the demo dataset
`positions_us_equities` (in S3 under `offline/test_cases/`), so Alex can present and sell it. The baseline is
run on every test dataset we have; until release only the demo dataset has to reach the
targets. The other datasets are worked on after release, while Alex shows the product and
collects feedback, and what users submit then informs new test datasets.

This plan replaces the order of older stories where they conflict. It is the commitment, and
it is linked to GitHub: a step that an existing story covers names that story, and the pull
request of each stage closes the stories it finishes. Steps without a story are tracked here
only; no extra stories are created for them. Each step gets its own brief and is built only
when Alex says start.

On 2026-11-26 a demo recording became the first priority, due 2026-11-26 or 27: five minutes
of Solantis running, for a role Alex is applying to. The plan is ordered as four demo
releases. Release 1 is what the first recording needs, and each later release builds on the
one before. Alex's research on evals and tracing (LangSmith is decided) runs alongside.

Where things stand in the code today:

- The live progress page is on `feat/live-progress-ui`: planning view, execution view with
  the dataset preview, run events sent only to the run's owner. Reviewed with Alex.
- Web requests are capped at 100 per fetch call (`DEFAULT_MAX_WEB_REQUESTS` in
  `backend/src/solantis_operators/web_lookup/fetch.py:35`). Requests over the cap are skipped
  with a log line, and the user is told nothing. The cause `'over web request limit'` in
  `backend/src/solantis_mvp/worker/schemas/plan.py:345` exists but no check emits it.
- The worker wake-up (`POST /tasks/wake-workers`, `ecs_scaler.py`) is committed and on
  `origin/main`. Whether production runs it is not confirmed.
- LangSmith tracing is in the backend and merged to `main` (#661). Cost and run time are
  logged per run in dev only (`backend/src/solantis_mvp/worker/helpers/cost_and_runtime.py`):
  not in production, and not in LangSmith.
- No eval exists yet. Nothing scores a filled dataset against its ground truth.
- CI runs `ruff` and `mypy` only, and nothing checks quality before a deploy.
- Amplitude tracks `Plan Reached` and `Plan Approved` with session replay on. No user id is set.
- Ground truth exists for `positions_us_equities`, `crm_accounts` and `us_listed_companies`. The other test
  datasets have only their `_fill_sources.md`.

## Demo release 1. Processing UX done, offline eval MVP

The recording shows the app and LangSmith side by side on one production run of the demo
dataset. It has to back what Alex's CV says: every filled value scored against ground truth
and re-run on every change, cost and run time tracked per run, agent paths logged, human
review of the plan and of the result, and the system running on ECS.

GitHub: feature #523 Processing UX, stories #550 to #553, on the branch
`feat/live-progress-ui`; its pull request says `Closes #550, #551, #552, #553`. The other
steps have no story.

1. **The user watches rows fill in that the plan really fills.** (#551, #553) The preview
   shows the rows the plan's step checks expect to fill. Columns no step fills are striped as
   staying empty from the start, and the table takes the full width with the steps under it;
   the steps can be hidden. Still to do: the step being planned says "Planning step for …"
   instead of "Working out …", the table appears smoothly instead of popping in, and the user
   can see that the table scrolls sideways.
2. **A filled dataset gets a score against its ground truth.** The offline eval the CV claims,
   built as the public package `solantis-evals` (its own repo, `SolantisAIApp/solantis-evals`,
   Apache 2.0) and run on Solantis through a small private harness in this repo.
   - **Ground truth is checked first.** No dataset counts as truth until its ground truth is
     verified: every missing cell has a value or is meant to stay empty, the values make
     sense, and web lookup values match the real world. `positions_us_equities`, the demo dataset, and
     `crm_accounts` were checked on 2026-11-26 by two independent reviews: no errors.
   - **What a user brings:** test cases, one folder each with the input, the ground truth and a
     `test_case.yaml` naming the files (local paths or storage addresses such as `s3://`),
     optional sources and optional accepted answers (other correct values for specific cells);
     and their system, connected in the config as a terminal command or one Python function
     that returns the filled table's path, CSV or Parquet, exactly what the system returns
     anyway. Nothing else is asked of the system.
   - **What it does:** runs the system on each chosen test case `runs_per_test_case` times (3 by
     default; rerun inconclusive test cases with more), measures each run's time, and scores each
     output cell by cell against the ground truth. All settings sit in a default YAML config a
     user overrides in part: what counts as missing, the targets, runs, pass rate, which test
     cases, results folder and system version.
   - **Scores per run:** accuracy, recall, fabrication and non-destructiveness, overall and per
     column, plus time, each against its target (fabrication 0 by default). Cost is not part
     of the package: Solantis tracks it in LangSmith (step 4). Accuracy of high-confidence fills
     waits for real confidence (release 4). The right sequence of plan steps comes after the
     baseline.
   - **Scores across runs:** a test case passes when at least `min_pass_rate` (0.9) of its runs
     meet every target; generalization is the share of test cases that pass (target 1.0).
   - **Results for analysis:** each evaluation writes a folder of Parquet tables (runs, scores
     per column, wrong cells, test cases) plus the config and version used, so evaluations can
     be read together to see trends over versions and where the system fails most.
   - **Build steps, each reviewed before the next.** In `solantis-evals`: the config, reading a
     test case, loading the tables, comparing values, scoring a run, running a system (command
     or function), the pass rate and generalization, writing the results, the terminal
     command, then the examples, README usage, minimal tests and CI, and the first release.
     In this repo: the test cases of `positions_us_equities` and `crm_accounts` with their accepted answers; the
     Solantis function (submit, approve the plan, wait, fetch the output, read cost and time);
     sending each run's scores and the evaluation to LangSmith.
   - **Only the end result is evaluated for now.** The Solantis function carries a TODO to also
     save the plan, the translated plan, the summary text and every intermediate output, and
     to evaluate them, the agents' trajectories included. LangSmith reporting lives in the
     private harness; the package's README explains how users can integrate it with
     LangSmith or another framework themselves, and when to connect by command or by a
     wrapper function.
   - **The baseline.** `positions_us_equities` and `crm_accounts`, 3 runs each, locally; Alex approves the paid
     runs first.
   - **Next feature after this release:** a test data generator that turns a complete table
     into a test case by removing values in realistic patterns and keeping them as the truth.
3. **Every run writes to an evals bucket laid out for evals.** Run folders are the material
   evals score, so they move out of the data bucket into a new bucket per environment, next
   to the data, logs and feedback buckets: `solantis-{env}-evals-{account}`. The graph writes
   there:

   ```text
   solantis-{env}-evals-{account}/
       offline/
           test_cases/{test_case}/v0/…      test case folders: tables, test_case.yaml, md and the dataset's md
           results/…                        one results folder per evaluation
           runs/{run_id}/…                  run folders of eval runs
       online/
           runs/{user_id}/{run_id}/…        run folders of real users' runs
           results/…                        online scores, from release 2
   ```

   A run folder holds what it holds today; what it needs is trimmed in release 3. Each
   bucket deletes everything after 2 years for now, and the privacy policy says so. The API
   and both workers get read and write access. The dev bucket is created first, since the
   harness is tested on it while it is built; the staging and production buckets are
   created before the release, with the same settings. Alex approves each infrastructure
   change before it is applied. Past data in the data bucket is
   deleted only after the new layout is confirmed working in production, from a list Alex
   approves.
4. **LangSmith shows each run's stats: what it filled, what it cost and how long it took.** At
   the end of each run, Solantis attaches its run stats to the run's trace, and keeps them in
   `run_stats.json`, which the result page reads. The file gets `run_cost` (total, LLM, web
   search) and `run_time` (total, planning, execution, without the wait at plan review), and
   `recovery_stats` is renamed `fill_stats`, its fields too (the frontend follows). Cost per
   LLM call is on the trace as well, and all of it is on in production, with the cost limits
   next to it: the target per run and the web request limit. The online evals of release 2
   read these stats from the trace.
5. **One e2e test round shows the eval and the cost in LangSmith.** A local run on a test
   dataset, with its eval scores and its cost and run time on the run's trace.
6. **The translator node does what it is told, and writes the result summary.** Its hard
   rules, in a new translator prompt version: `rows_filled`
   right on the first draft, and a column left empty for several reasons in one group naming
   all of them. As a second task it writes the result summary, from the user-facing plan plus
   what the run really did: which steps ran in what order, what each filled, what stayed
   empty and why. This replaces today's summary, which rewords the planner agent's notes from
   before the run and so states guesses, judges the data and uses the future tense. The
   average confidence shows as a percentage.
7. **The result view holds up on camera.** A correct copy, join or formula fill no longer
   shows 60% confidence.
8. **The user is told when the web request limit cuts a fill short.** The guardrail the
   recording can point at. The planner's web lookup check reports the cells over the limit,
   plan review shows them before Approve, and the summary states them after the run.
9. **The submit button responds at once and cannot start a second run.** It stays on
   "Uploading" until the next page shows. The slow upload request is measured, and fixed if
   the cause is simple.
10. **The download view fits the rest.** A minimal alignment only: no red countdown, no
    automatic redirect, the spinner only on long downloads, and modals that look current and
    use the brand gradient more. The proper redesign is in release 2.
11. **Nothing sensitive leaves in the traces.** Look at what a production trace of the demo
    run contains. If anything is a red flag, a minimal masking is added here and improved in
    release 2. Until then, tracing in production is on for test data only.
12. **Production runs all of it.** Staging deploy, production deploy, and one production run
    of the demo dataset from start to download, with its trace in LangSmith.
13. **Recorded, version 0.** App and LangSmith in a split screen, following
    `claude_scratchpad/demo_recording_structure.md`.

## Demo release 2. Online evals, full MVP UX

Online evals come first, the UX work after them.

1. **A live run is scored in LangSmith.** Four checks in plain code, no LLM as a judge. They
   run at the end of every run and are attached to the run's trace as feedback scores, so they
   show in the trace and as columns in the runs list: no original value was changed, the
   cells filled against what the plan promised, cost within its limit, and time within its
   target.
2. **The agents' paths are evaluated.** Trajectory evals for the planner agent and the
   engineering agents: which tool calls, in what order, repeats, where an agent got stuck.
   Agent trajectories are a field of their own, so this starts with research.
3. **Every page of the run follows one design system.** Upload, planning, plan review,
   execution, result and download, on phone and desktop: the title at the same place on every
   page, one column width, one type scale, one spacing scale. The draft spec is
   `claude_scratchpad/mockups/design_spec.md`; Alex reviews it before anything is built.
   Everything the frontend reuses lives in shared modules, motion included: the
   collapsibles in `ui/collapsible-section.tsx` and `gate/plan-view.tsx` use the shared
   `slideOpen`, the navbar's spring uses `scaleSpring`, animation speeds come from one scale
   instead of five, and the four spinners become one. Beyond these, everything that can be
   standardized is, so Solantis has one solid design and motion language and a clear brand.
4. **The final summary reads like the plan.** Its shape and language match the plan review:
   short sections with counts, and what stayed empty and why.
5. **The download view is redesigned properly.**
6. **The processing pages improve further.** The planner agent's reasoning shows sentence by
   sentence while it thinks, with a shorter wait than 8 seconds. The elapsed time counts from
   the run's start, and a step being written no longer says "Working out".
7. **Trace masking is improved** where release 1 only added the minimum.
8. **A visitor understands Solantis before they see the upload form.** A landing page for
   people who open the link cold, non-technical ones included: what Solantis does, the use
   cases, and one easy way into the product. Decided first: what the page contains, when it
   is shown, and how a visitor gets to the product.
9. **Released**, and the recording is updated.

## Demo release 3. Full eval setup

One step each. The scorer of release 1 and the results format stay a standalone package, so
the open source repo is the same code Solantis runs.

GitHub: the features and stories for this release are created under #463 Agentic pipeline
tracing & evaluation, and each step here names its story once it exists.

1. **Alex's eval research is turned into the eval plan.**
2. **The MVP targets are fixed before anything runs.** Revise the existing objectives
   (accuracy at least 85%, recall at least 70%, fabrication at most 3%, non-destructiveness
   100%, reliability across repeated runs, planning and execution time, cost per run) and
   set the numbers the demo dataset must reach, plus targets for the plan, the trajectory,
   the pipeline and the text reply. Alex decides the numbers.
3. **Every run can be read step by step.** LangSmith tracing is on both workers (#661) and
   release 1 attaches our cost and time numbers. Left for here: the OpenTelemetry switch, the
   run id on every trace, and the rest of the custom tracing fed in, not rebuilt.
4. **The scorer covers every target.** It is extended where the targets of step 2 need more
   than the four numbers of release 1.
5. **The demo dataset is a complete eval example.** Ground truth (exists), expected plan and
   steps, expected text reply, taken from `positions_fill_sources.md`.
6. **We keep the run data we need, and nothing else.** Done once we know what we want to
   evaluate and which data that needs. Today every run's uploads, step outputs and results
   stay in the prod S3 bucket forever, and debug logs keep dataset rows in CloudWatch for 14
   days, while the privacy policy says uploaded data is deleted after the task. A proper
   assessment comes first, not a quick expiry rule: what we want to analyze about runs, what
   the evals need, and what the reuse of solved work needs (stored plans, pipelines and
   datasets as a retrieval source); where each lives (S3, LangSmith or both); what privacy
   allows; and which writes we can drop to save cost. What we know reuse needs is never
   deleted, and more can be kept later. Expiry rules and the privacy policy follow from it.
   The data in Redis is part of this assessment: what each key holds, for how long, and
   whether it should. For example, the run events keep a few of the user's rows (the dataset
   preview of the UX release) for 24 hours after the run's last event.
7. **One command runs a dataset several times and stores the results.** The harness submits,
   approves the gate, collects the outputs, calls the evaluators, and writes results in a
   format that can be compared across versions and over time.
8. **The plan is scored.** Are the right fill strategies chosen for the right columns, and are
   the steps defined right.
9. **The pipeline is scored.** Solantis builds a data pipeline for every run (the notebooks
   that fill the data). This dimension is measured from the start, on the one pipeline task
   Solantis does today: does the pipeline run, does it produce the right table, are its steps
   the right ones, and does it avoid typing values into code. It widens as Solantis learns to
   build other pipelines.
10. **The agents' paths are scored.** Trajectory evaluators for the planner and the engineer:
    tool calls, order, repeats, where they got stuck.
11. **The text reply is checked against what really happened.** The summary and the plan text
    are compared with the actual fills.
12. **The other test datasets are complete eval examples.** Ground truth is added where
    missing. `crm_accounts` gets a v1 that looks like a real CRM export: realistic ids,
    company and people names, missingness that clusters instead of an even 10% per column, and
    minor data quality issues such as spelling and format inconsistencies, without making the
    data bad overall. Its md and expected results are updated to match.
13. **The baseline exists for every test dataset.** Several runs each, results stored,
    failures grouped by type.
14. **We know how to run each public benchmark.** I have read only summaries, so this is a
    research step first: per benchmark, what the task and its own score are, whether the
    licence allows publishing results, and how it plugs into the harness. Candidates:
    WideSearch (web fill of tables), the Mangussi et al. datasets (statistical fills),
    `fm_data_tasks` (fills from context), ELT-Bench and KramaBench (building pipelines;
    KramaBench also scores planned and built steps). Each benchmark is scored with its own
    metric first, so results are comparable with published ones, and our custom dimensions
    are added next to it. The ideal is to run a benchmark as it is. Where one does not fully
    apply to Solantis, it still serves as inspiration: we take from it how to evaluate that
    kind of task and build our own version.
15. **Solantis has results on the benchmarks that fit.** Run them through the harness as
    defined in step 14. ELT-Bench and KramaBench may need pipeline abilities Solantis does not
    have yet; step 14 says which tasks are in reach now.

Known inputs for the baseline: the wasted tool calls, the missed `unit_price` step, the
avoidable plan rejection and the wrong summary numbers seen in the runs of 2026-11-24.

## Demo release 4. Reliable on the demo dataset, ready for users

1. **The offline targets are reached on the demo dataset, and the online scores confirm
   it.** No experiment is defined before the baseline. Each one is a single change, run before
   and after on the same dataset. The toolkit to pick from: prompt changes, tool design and
   tool order, context reduction and summarization, orchestration, planner subagents, skills,
   model choice. The harness is improved along the way whenever a result cannot be explained
   with what it measures. The confidence scoring rules beyond the first fix of release 1 are
   worked out here.
2. **Alex is alerted when something goes wrong.** Alerts on failed runs, cost and time over
   the targets, and online eval scores dropping.
3. **A deploy shows its eval result.** The harness runs on the demo dataset before a
   production deploy, as a manual check first. It becomes a hard block once the baseline shows
   how much runs vary.
4. **Analytics match the new flow.** Add the Amplitude user id, check every event and chart.
5. **Solantis can be offered to users.** Privacy and security updates, user login and billing
   setup. The run data assessment of release 3 decides what is kept and for how long.
6. **The product is clean.** Remove leftovers in code, infrastructure and the app.

## After the demo releases

1. User feedback first, then Alex revises the roadmap. User submissions inform new test
   datasets.
2. The other test datasets are brought up to the targets.
3. Publish the eval repo and the benchmark results.
4. Reuse of solved work: retrieval over stored plans, pipelines and results, for the same
   dataset and for similar problem patterns.
5. The agent that proposes fixes from eval results, and the agent that observes and
   summarizes a run.
6. The web lookup strategy, then the remaining roadmap features.

## How each release is verified

- Release 1: the scorer is tested on hand-made tables with known counts, then run on a real
  output of the demo dataset; a run that goes over the web request limit shows the message at
  plan review and in the summary; time from click to response on submit is measured before and
  after; one production run of the demo dataset has its cost and time on its LangSmith trace.
- Release 2: a production run shows its four scores on its trace; one run is watched in the
  browser on desktop and on a phone.
- Release 3: the harness reproduces the same scores when rerun on stored outputs; every
  baseline run has a full trace.
- Release 4: each experiment is compared with the baseline in the stored results; an alert
  fires on a forced failed run in staging.

## Next action

Release 1 step 1, what is still to do: "Planning step for …", the table appearing smoothly,
and the scroll hint.
