# Solantis

**Solantis** is a project in the experimentation phase exploring intelligent, agent-driven workflows for data cleaning and preparation. The goal is to build the foundation for a future Python library and SaaS platform that autonomously assesses, repairs, and enhances tabular datasets using modular, learning-based strategies.

## 📁 Repository Structure

This is a monorepo containing:

- **[backend/](./backend)** - Python backend (FastAPI + Celery + LangGraph)
- **[frontend/](./frontend)** - Next.js frontend

## 🚀 Quick Start

For backend setup and development instructions, see [backend/README.md](./backend/README.md).

## 🚀 Project Overview

Horizon is structured around four core proof-of-concept (PoC) epics:
### 1. **True Missing Value Imputation with Confidence Score**

A system that imputes missing values using external data sources, offering confidence scores and source information to indicate the reliability of the imputations.
**This is the only PoC in the initial MVP.**

### 2. **Automated Dataset Quality Profiling & Fix Strategy Recommendation**

An agentic system that evaluates datasets, providing semantic summaries, quality scores, detected issues, and actionable improvement plans.


### 3. **Automated Join & Append Detection with Table Repair and Scripts**

A tool that identifies relationships between user-submitted tables, detects constraints preventing joins, resolves data quality issues, and provides prepared tables along with Python, SQL, and plain English instructions for joining.

### 4. **Agentic Data Cleaning with Multi-Step Decomposition and Feedback-Driven RL**

A multi-agent system featuring a core strategy agent and task-specific agents that collaboratively perform data cleaning tasks. The system learns from human feedback, using reinforcement learning to improve its strategies over time.

## 🧪 Status

Each epic is in the proof-of-concept phase, focusing on validating assumptions and exploring the capabilities of agentic systems in data preparation tasks.

## 🛣️ Next Steps

- All 4 PoC units will be combined into a user-facing PoC with UI (MVP).
- Create more PoCs and integrate them into the product.
