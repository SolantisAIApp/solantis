# Horizon Backend ⚡️

Backend service for Horizon - Python/FastAPI + Celery + LangGraph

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
APP_VERSION=0.1.0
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
sample run: a plan and a preview built from a sample of the dataset.

10. Approve the sample to run the full dataset

```bash
curl -X POST http://127.0.0.1:8000/tasks/approve-sample \
  -H 'Content-Type: application/json' \
  -d '{"task_id":"<task_id>"}'
```

This returns a new task_id for the full run, polled at the same
`/tasks/result/{task_id}` endpoint.

### Health check

```bash
curl http://127.0.0.1:8000/ping
```

There is no route at `/`, so a bare host request returns 404.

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
├── notebooks/        # Jupyter notebooks for exploration
├── compose.yml       # Docker Compose (Redis)
├── Makefile          # Development commands
└── pyproject.toml    # Python dependencies
```

## Key Components

### Graph Nodes

A run has two stages. The sample graph plans and executes against a sample of
the dataset; approving that result runs the full-dataset graph, which reuses
the plan and the step notebooks.

Sample graph:

- **load_null_profiler**: Downloads target and sources, builds the missing
  value report that defines which cells may be filled
- **profiler**: Builds the dataset profile and names the user's sources
- **sampler**: Aligns dtypes and samples the dataset for the planner
- **pipeline_builder**: The subgraph below
- **confidence_scorer**: Scores each filled value and adds provenance
- **graph_output_handler**: Builds the user-facing result and output files

Full-dataset graph: **full_run_bootstrapper** replaces the first three nodes,
preparing the full dataset; the rest is identical.

Pipeline builder subgraph:

- **planner**: Plans the recovery steps
- **plan_reviewer**: Approves the plan or returns feedback
- **step_dispatcher**: Dispatches ready steps and folds their output back
  into the running dataset
- **templating_engineer**: Scaffolds a notebook for a step
- **coding_engineer**: Writes and corrects the step's code
- **executor**: Runs the notebook on the sandbox worker

### Storage

- **S3**: File storage for raw uploads, intermediary files, and outputs
- **Redis**: Message broker (Celery) and graph checkpointing (LangGraph)

## Logging

Graph execution logs are written to JSONL format and uploaded to S3:

```
s3://{bucket}/logs/{user_id}/runs/{run_id}/lg_{run_id}_{timestamp}.jsonl
```

Each log entry contains:
- `timestamp`: ISO format timestamp
- `run_id`: Unique run identifier
- `step_no`: Sequential step number
- `node_id`: Node name
- `node_type`: preprocessing, core, or postprocessing
- `event`: on_node_start or on_node_end
- `duration_seconds`: Node execution time (on_node_end only)
- `status`: success or error
