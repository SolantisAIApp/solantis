# `_legacy/`

Reference-only copies of pre-imputation-core-subgraph nodes. **Do not import.**

These files reference symbols (`GraphState`, `ContextSchema.tools`,
`WorkflowState.json_sample`, `state.messages`, etc.) that no longer exist on
the active state and context schemas, so they will not parse if imported.
They are kept here for reference while the imputation core subgraph is built
out under epic #309. Delete this directory once the new subgraph is feature-
complete.

This directory is excluded from mypy and ruff via `pyproject.toml`.
