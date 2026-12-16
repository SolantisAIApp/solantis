<!-- Copied from global/shared/data.md in solantis-engineering-playbook. Change it there, not here. -->
# Data projects

For projects that process datasets. The project copies this file into `.claude/shared/` and
imports it from its CLAUDE.md with `@.claude/shared/data.md`.

- Code must work on big datasets. No Python loops or dictionaries over rows. Use vectorized,
  columnar operations.
- Read lazily and read only the columns a step needs.
- Never change a value the user didn't ask to change. Data handling is non-destructive by
  default.
- Everything stored has a reason and a retention period. Nothing is kept forever.
- No user data in logs.
- Test datasets are versioned, with a short dataset card and the notebook or script that made
  them.
