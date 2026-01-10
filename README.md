# Horizon

**Horizon** is a project in the experimentation phase exploring intelligent, agent-driven workflows for data cleaning and preparation. The goal is to build the foundation for a future Python library and SaaS platform that autonomously assesses, repairs, and enhances tabular datasets using modular, learning-based strategies.

## 🦖 Local Setup

1. Clone and enter the repo
2. Start Redis Stack and Redis

```
docker compose up -d redis-broker redis-checkpointer
```

3. Install dependencies

```
poetry install
```

4. Set environment variables
   Set up your .env file

```
cp .env.example .env
```

Fill the file with your environment variables

```
REDIS_BROKER_URL=redis://localhost:6379/0
REDIS_RESULT_BACKEND_URL=redis://localhost:6379/1
REDIS_CHECKPOINT_URL=redis://localhost:6380/0
GOOGLE_APPLICATION_CREDENTIALS=path-to/key-sa.json
```

The above values are aligned with the Redis instances created by the `docker-compose.yml`, you define your own. 5. Run the API

```
make dev
```

6. In a second terminal, run the Celery worker

```
make start_celery_worker
```

7. Send a POST request to kick off a job

```
curl -X POST http://127.0.0.1:8000/tasks/enqueue \
  -H 'Content-Type: application/json' \
  -d '{"source_uri":"gs://your-bucket/path/to/file.csv"}'
```

You’ll get back a JSON with a task_id.

8. Send a GET request to poll for the result

```
curl http://127.0.0.1:8000/tasks/result/<task_id>
```

You'll need to enter the task_id the post request returned.

## 🚀 Project Overview

Horizon is structured around four core proof-of-concept (PoC) epics:

### 1. **Automated Dataset Quality Profiling & Fix Strategy Recommendation**

An agentic system that evaluates datasets, providing semantic summaries, quality scores, detected issues, and actionable improvement plans.

### 2. **True Missing Value Imputation with Confidence Score**

A system that imputes missing values using external data sources, offering confidence scores and source information to indicate the reliability of the imputations.

### 3. **Automated Join & Append Detection with Table Repair and Scripts**

A tool that identifies relationships between user-submitted tables, detects constraints preventing joins, resolves data quality issues, and provides prepared tables along with Python, SQL, and plain English instructions for joining.

### 4. **Agentic Data Cleaning with Multi-Step Decomposition and Feedback-Driven RL**

A multi-agent system featuring a core strategy agent and task-specific agents that collaboratively perform data cleaning tasks. The system learns from human feedback, using reinforcement learning to improve its strategies over time.

## 🧪 Status

Each epic is in the proof-of-concept phase, focusing on validating assumptions and exploring the capabilities of agentic systems in data preparation tasks.

## 🛣️ Next Steps

- All 4 PoC units will be combined into a user-facing PoC with UI (MVP).
- Create more PoCs and integrate them into the product.
