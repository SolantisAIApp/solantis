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

```
REDIS_BROKER_URL=redis://localhost:6379/0
REDIS_RESULT_BACKEND_URL=redis://localhost:6379/1
REDIS_CHECKPOINT_URL=redis://localhost:6380/0
AWS_REGION=us-east-1
AWS_DATA_BUCKET=your-bucket-name
```

The above Redis values are aligned with the instances created by `docker compose up`.

### Running the Application

5. Run the API

```bash
make dev
```

6. In a second terminal, run the Celery worker

```bash
cd backend
make start_celery_worker
```

### Testing the API

7. Send a POST request to kick off a job

```bash
curl -X POST http://127.0.0.1:8000/tasks/enqueue \
  -H 'Content-Type: application/json' \
  -d '{"source_uri":"s3://your-bucket/path/to/file.csv"}'
```

You'll get back a JSON with a task_id.

8. Send a GET request to poll for the result

```bash
curl http://127.0.0.1:8000/tasks/result/<task_id>
```

Replace `<task_id>` with the ID from the POST request.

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

- **load_null_profiler**: Profiles dataset for missing values
- **profiler**: Generates comprehensive dataset profile
- **prompt_builder**: Constructs prompts for LLM planner
- **planner**: Agentic planning with tool use (Python REPL)
- **executor**: Executes tool calls from planner
- **confidence_scorer**: Adds confidence scores to imputed values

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
