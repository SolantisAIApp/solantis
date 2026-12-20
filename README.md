# Solantis

Solantis fills the missing values in a dataset with real values. A multi-agent system recovers them from your other datasets, from related rows and columns of the same dataset, or from the web. It does not estimate: a cell it cannot back with a source stays empty. Every filled value comes with a confidence score and where it came from.

Live at [solantis.app](https://www.solantis.app).

## Why It Matters

Agents and analytics act on single records, and a guessed value in a record is a wrong value. Most tools that fill missing values estimate them with a mean, a median or a trained model. Solantis recovers the value that is actually true, or leaves the cell empty.

- **Real values or nothing.** A fill is a value found in a source, never an estimate. What cannot be backed stays empty, and the plan says why.
- **Your own data first.** It recovers values that exist only in your other files, which a web lookup cannot find, and uses the web for the rest.
- **One agent chooses the strategy for each column.** It decides between matching to a source dataset, copying from related rows, a formula and a web lookup. Nobody has to build the joins by hand.
- **Every fill can be checked.** Each value carries a confidence score and its source, whatever strategy produced it, and you set the confidence a fill needs to be accepted.
- **A person approves before anything runs.** The plan is reviewed first, and the code that ran is kept as notebooks.

## How It Works

1. **Upload** a dataset (CSV or Parquet) with blank cells, and optionally source datasets to fill from.
2. **Plan.** A planner agent profiles and explores the data, then writes a fill plan: which strategy fills which column (match to a source dataset, copy from related rows, compute with a formula, look up on the web), and which cells stay empty and why.
3. **Review.** You approve the plan or request changes. Nothing is filled before that.
4. **Fill.** Engineer agents carry out the plan's steps, in parallel where the plan allows. Each one writes and runs code in a sandboxed notebook and checks its own result.
5. **Score.** The results merge into one dataset, and every filled value gets a confidence score.
6. **Download.** You review the result, choose a confidence threshold, and download the filled dataset as CSV or Parquet.

## Evaluation

Every release runs each test dataset 3 times through [solantis-evals](https://github.com/SolantisAIApp/solantis-evals), which compares the filled table with checked ground truth cell by cell. The release check then says GO or NO-GO from fixed thresholds, in every column of every run: no invented values, no original value changed, at least 85% of fills correct and at least 70% of fillable cells filled correctly. Each run costs at most $2.

- **Configure:** the test datasets, the runs per dataset and the score thresholds live in `backend/evals/config.yaml`, and the release check's own thresholds in `backend/evals/release_thresholds.yaml`.
- **Run:** from `backend/`, `poetry run python evals/run_evaluation.py`, with `--release` for the GO or NO-GO. See [Running the evals](./backend/README.md#running-the-evals).

The scores go here once more datasets are in the release set.

## Status

Solantis is live in production as an MVP, free to use, and in active development. It is also a research project for self-improving agents: agents that learn from human feedback and from how their past work scored.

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
