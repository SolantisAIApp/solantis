---
paths:
  - "**/*.py"
  - "**/*.ts"
  - "**/*.tsx"
  - "**/*.js"
  - "**/*.jsx"
  - "**/*.go"
  - "**/*.rs"
  - "**/*.java"
  - "**/*.kt"
  - "**/*.rb"
  - "**/*.sql"
  - "**/*.sh"
---
<!-- Copied from global/rules/code-style.md in solantis-engineering-playbook. Change it there, not here. -->

# Code style, any language

- Names have at least 3 characters and say what the thing is. Functions start with a verb. Use
  one term per concept across the code base. Approved exception: `nb` for a notebook.
- Lines follow the project's limit, 80 characters unless the linter config says otherwise.
- Imports go at the top of the file, never inside functions.
- No functions defined inside functions. Decorators are the exception.
- Build a value, then return the variable. No logic inside return statements.
- No helpers used once and no modules with a single function. Remove real duplication.
- No backslash line continuations.
- Each constant is defined once, in the module it belongs to.
- No silent defaults or fallbacks that hide errors. Handle cases that can really happen, not
  cases that only satisfy the type checker.
- Use strong types and typed models instead of loose dictionaries.
- Delete dead code when you find it.
- Avoid regex where plain code reads better. Every regex gets a one-line comment saying what it
  matches.
- Comments follow `~/.claude/CLAUDE.md`. They name precise things, and a general module never
  names its callers.
- Temporary dev, mock or debug code carries `TODO:` with why it's there and when it goes, and it
  never reaches `main`. Use `NOTE:` for planned extensions. Comment out dev wiring instead of
  deleting it.
- Code must work at realistic production scale, not only on small samples.
