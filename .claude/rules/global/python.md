---
paths:
  - "**/*.py"
---
<!-- Copied from global/rules/python.md in solantis-engineering-playbook. Change it there, not here. -->

# Python

- Every module starts with a one-line docstring saying what the file holds, not who uses it.
- Functions use Google docstrings: a short description of what it does, plus `Args:` and
  `Returns:`. `Returns:` explains what the value holds and doesn't restate the type. Use no
  internal or constant names in docstrings.
- Annotate types on every function. The project's mypy settings are the bar.
- Use the project's package manager and run tools through it. Never mix in another one.
- Formatting and lint come from the project's ruff config. The format-on-edit hook runs it after
  each edit, so fix whatever it reports before moving on.
- Prefer typed models (Pydantic or dataclasses) to dictionaries for structured data.
