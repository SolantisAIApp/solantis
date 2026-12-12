---
paths:
  - "**/test_*.py"
  - "**/*_test.py"
  - "**/tests/**"
  - "**/*.test.*"
  - "**/*.spec.*"
---

# Tests

- Name each test by the behavior it checks, such as `test_fill_never_changes_existing_values`,
  never by a number.
- Inputs come from the project's test or evaluation datasets. Use generated inputs only when the
  change can't be tested with them, and say why in a comment on the test.
- Assert on the real output, and print the raw output on failure so the report can show it.
- Cover the success path and realistic cases first, then the important failures.
- A test must be able to fail. Check that it fails without the change.
- Repo tests are few and high level, each tied to an acceptance criterion. Detailed unit checks
  stay in the scratch folder.
- Never weaken an approved test to make code pass. If the behavior changed on purpose, update the
  test in the same change and say so in the PR.
