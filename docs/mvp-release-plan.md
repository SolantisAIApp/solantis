# MVP release plan (written 2026-11-18, revised 2026-11-23)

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

This plan replaces the order of older stories where they conflict. It is the commitment, and
it is linked to GitHub: a step that an existing story covers names that story, and the pull
request of each stage closes the stories it finishes. Steps without a story are tracked here
only; no extra stories are created for them. Each step gets its own brief and is built only
when Alex says start.

Where things stand in the code today:

- The live progress page is committed on `feat/live-progress-ui` (commit `459d617`) and Alex
  has not reviewed it yet.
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

## Stage 1. UX release: review of the unreviewed code, UX fixes

All of stage 1 comes before any eval work.

GitHub: feature #523 Processing UX, stories #550 Run event backbone, #551 Graph structured
event emission, #552 Human-phrased messages and #553 Dataset preview filling in. All code is
on the branch `feat/live-progress-ui`, and its pull request says `Closes #550, #551, #552,
#553`. Steps 7 to 13 have no story.

1. **Alex knows what every uncommitted file does.** (#550 to #553) A walkthrough of the uncommitted work in
   the order it was added, with a short reason why each piece was added: the Redis list of
   updates, reading the planner's reply while it is written, the planner's activity lines and
   thinking, step statuses and the dataset preview, the API returning events, the page, the
   mobile changes. Alex reviews each piece, and fixes found on the way are made then. The
   code is committed by Alex once reviewed.
2. **The planning and step execution pages follow one mapped design.** (#552, #553) Write down what each
   agent does at each moment and what the user wants to know then, and update the mockup
   `claude_scratchpad/mockups/processing_stream.html` from it. Steps 3 to 6 build on this.
3. **The user understands every progress line.** (#552) Event lines are reworded so each says what
   Solantis is doing to the user's data in plain words.
4. **Lines no longer vanish without reason.** (#552) One rule decides what is on screen at each
   moment of planning.
5. **A plan that needs another attempt does not look like a failure.** (#552) The "Solantis is
   improving your plan" title becomes "Refining your plan", with the line "A few quick
   corrections so it meets our quality standards." The real fix, fewer failed attempts, comes
   in stage 3.
6. **The user watches their own data fill in during execution.** (#551, #553) The execution
   view of #553 with the events it needs from #551, as in the mockup
   `claude_scratchpad/mockups/execution_view.html`: a preview of the user's rows that fills in
   as steps finish, a color per running step shared with the columns it fills, each step with
   how many cells it is filling and has filled, and a running total of finished steps. A step
   that fills nothing or only part shows only its counts; why is shown on the result page.
7. **The result page shows what stayed empty and why.** The reasons the progress page leaves
   out are shown with the result. What exactly improves is worked out with a mockup first.
8. **Every page of the run has a production-ready layout.** A proper design pass over the
   input, planning, plan review, execution and result pages on phone and desktop: where the
   title sits on the page (it sits too high today), spacing, alignment with the cards, and one
   consistent look across the pages.
9. **The submit button responds at once.** First diagnose what makes it slow, then fix that.
10. **The user is told when the web request limit cuts a fill short.** The planner's web lookup
   check reports the cells over the limit, plan review shows them before Approve, and the
   summary states them after the run. No silent partial fill.
11. **The translator's first draft passes its checks.** It failed in three of the demo dataset
   runs, so a prompt rule for `rows_filled` and `source_usage` fixes it now instead of after
   the baseline.
12. **A visitor understands Solantis before they see the upload form.** A landing page for
    people who open the link cold, non-technical ones included: what Solantis does, the use
    cases, and one easy way into the product. Done last in this stage. Decided first: what the
    page contains, when it is shown, and how a visitor gets to the product.
13. **The UX release is live.** Stage 1 ships as its own release, before any eval work:
    staging deploy, mobile test, production deploy, and the check that the worker wake-up
    removes the upload delay. Release steps and rollback follow the 0.3.0 plan.

## Stage 2. Evals and baseline

One step each. The scorer and the results format are built as a standalone package from the
first step, so the open source repo is the same code Solantis runs.

GitHub: the features and stories for this stage are created under #463 Agentic pipeline
tracing & evaluation, and each step here names its story once it exists.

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
    missing.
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

## Stage 3. Improvements chosen from results

No experiment is defined before the baseline. Each one is a single change, run before and
after on the same dataset. The toolkit to pick from: prompt changes, tool design and tool
order, context reduction and summarization, orchestration, planner subagents, skills, model
choice. Work continues on the demo dataset until it meets the targets of stage 2 step 1. The
harness is improved along the way whenever a result cannot be explained with what it measures.

Already known and fixed in this stage: **the confidence a user sees matches how sure Solantis
really is.** Today a correct copy, join or formula fill drops to 60% when it lies outside the
range of the column's other values. The rules for scoring each kind of fill are worked out
first; the starting idea is that being an outlier no longer marks down an exact fill.

## Stage 4. Eval release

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
