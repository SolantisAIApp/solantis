# Solantis

Solantis fills the missing values in a dataset with real values. A multi-agent system recovers them from your other datasets, from related rows and columns of the same dataset, or from the web. It does not estimate — a cell it cannot back with a source stays empty and it gives the reason why. Every filled value comes with a confidence score and annotation where it came from.

Live at [solantis.app](https://www.solantis.app/). See it work in the [demo video](https://www.youtube.com/watch?v=jcfmPSpqkKI).

## Why Solantis?

A mean, a median or a model's prediction is a fine stand-in for a missing value when the dataset feeds an average or trains a model. It is the wrong thing when the row itself gets used: an email goes to that contact, an invoice to that address, or an agent reads that record and acts on it. There an estimate is a made-up fact, and names, identifiers and dates can't be estimated at all. Often the actual value exists, in another file of yours, in related rows of the same dataset or on the web. Solantis finds it there, and leaves the cell empty when it can't.

- **Fills only what it can back.** A value found in a source or computed from known values, never an estimate. What cannot be backed stays empty, and the plan says why.
- **Most reliable and cheapest sources first.** The planner agent prefers your own source files, which it joins to your dataset on a shared column. You trust them, and they hold values that aren't public. Next it uses what your dataset already knows. It copies a value from a related row or calculates it from other columns. The web fills only what is left. It is the slowest and most expensive source because every request takes time and costs money, and the least reliable because a page can be outdated or wrong.
- **Web search that works on large tables.** The planner agent looks first for one page that lists many of the missing values, because a single request can then fill them all. When 500 airports miss their city, one page that lists airports with their cities can fill every one of them, while a search per airport would take 500 requests. Without such a page, Solantis sends one request per distinct value, not per row. It reads the short search results first and opens the full page only if the value isn't there. Requests run in parallel. Their number is limited to keep the cost low, and gaps beyond the limit stay empty.
- **Agents build and run the pipeline.** A planner agent picks a strategy for each column (match to a source dataset, copy from related rows, compute with a formula, look up on the web) and tests each step on your data before it goes into the plan. Engineer agents then write, run and check the code for each step in a sandboxed notebook. You write no joins and no code.
- **Every fill can be checked before you download.** Each value carries a confidence score and its source, whatever strategy produced it. The result page shows how many missing values were filled and how many stay empty, the average confidence and its range, and how many fills each source gave. A summary says what each step did and why values stayed empty. A sample of up to 200 rows shows each fill with its score, and its source on a click. If the result is wrong, you reject it and say why, which helps improve Solantis.
- **A person approves before anything runs.** The plan is reviewed first, and the code that ran is kept as reusable notebooks.

## How It Works

1. **Upload** a dataset (CSV or Parquet) with blank cells, and optionally source datasets to fill from.
2. **Plan.** A planner agent profiles and explores the data, then writes a fill plan: which strategy fills which column (match to a source dataset, copy from related rows, compute with a formula, look up on the web), and which cells stay empty and why.
3. **Review.** You approve the plan. Nothing is filled before that.
4. **Fill.** Engineer agents carry out the plan's steps, in parallel where the plan allows. Each one writes and runs code in a sandboxed notebook and checks its own result.
5. **Score.** The results merge into one dataset, and every filled value gets a confidence score.
6. **Download.** You review the result, filter it by confidence threshold, and download the filled dataset as CSV or Parquet.

## Evaluation

A release that changes the agent graph or backend code that the graph uses is checked before its pull request opens, and a script finds out whether it does. Each dataset of the release set runs 3 times through [solantis-evals](https://github.com/SolantisAIApp/solantis-evals), which compares a filled table with checked ground truth cell by cell. The release check then says GO or NO-GO from fixed thresholds, in every column of every run. Metrics being checked before release are no invented values, no original value changed, at least 85% of fills correct and at least 70% of fillable cells filled correctly and run costs at most $2. In the middle one of the 3 runs, cost and time may be at most 25% above the previous version's worst run, because they vary a lot even when the code is the same. The agents decide in each run how many tools they call, and the LLM doesn't always answer at the same speed.

- **Configure:** the test datasets, the runs per dataset and the score thresholds live in `backend/evals/config.yaml`, and the release check's own thresholds in `backend/evals/release_thresholds.yaml`.
- **Run:** from `backend/`, `poetry run python evals/run_evaluation.py`, with `--release` for the GO or NO-GO. See [Running the evals](./backend/README.md#running-the-evals).

You can see the latest results on the [landing page](https://www.solantis.app/#results).

## Status

Solantis is live in production as an MVP, free to use, and in active development. It is also a research project for self-improving agents: agents that learn from human feedback and from how their past work scored.

If you find Solantis adds value to your work, or would like to request a change or new features, please get in touch. It’s my key priority to make Solantis a tool that makes getting clean data for AI and analytics faster and easier!

## Architecture

- **Frontend:** Next.js (React, TypeScript, Tailwind), deployed on Vercel
- **API:** FastAPI. Takes the uploads, queues each run and streams live progress.
- **Workers:** two Celery services. One runs the agent graph, the other executes the generated notebooks in a sandbox.
- **Agents:** LangGraph, with Redis checkpointing so a run pauses for plan review and resumes
- **Data processing:** Polars, with datasets and notebooks stored in S3
- **Infrastructure:** Docker services on AWS ECS, in staging and production, deployed with GitHub Actions
- **Observability:** LangSmith tracing, plus cost and run time for every run

## Repository

- **[backend/](./backend)**: the API, the workers and the agent graph (Python)
- **[frontend/](./frontend)**: the web app (Next.js)
- **[frontend/design/](./frontend/design)**: the design system and motion references
- **[.github/workflows/](./.github/workflows)**: CI and deployment

## Running Locally

See [backend/README.md](./backend/README.md) for the API and workers, and [frontend/README.md](./frontend/README.md) for the web app.

## License

[FSL-1.1-ALv2](./LICENSE.md): any use is allowed except a competing product, and each release becomes Apache 2.0 two years after it is published.

## Author

Built and maintained by [Alexandra Hepburn](https://www.linkedin.com/in/alexandra-hepburn).
