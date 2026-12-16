---
paths:
  - "**/prompts/**"
  - "**/*.prompt.md"
  - "**/*prompt*.md"
---
<!-- Copied from global/rules/prompts.md in solantis-engineering-playbook. Change it there, not here. -->

# LLM prompts and agent-facing text

- A tested prompt is never edited in place. Copy it into a new version file, edit the copy, and
  ask before creating a new version. Old versions are never deleted.
- Fix wrong LLM behavior with a prompt rule first. Add a validator only if the next test round
  shows the rule isn't enough.
- Add rules only for failures actually observed, and keep each fix minimal.
- Say what something is, not what it isn't. Define every term before using it. An agent knows
  only what it's told.
- Never leak internals: node names, storage, vendors, tools the agent can't see, the words
  "user prompt" or "system prompt".
- Use the imperative voice, one concept per sentence, backticks for field names, and the same
  term for the same thing everywhere. Phrase hard rules firmly, and write limits as "at most".
- Examples vary and never come from the test datasets, since that would bias the evaluation.
- Dynamic inputs go in the user message, never in the system prompt.
- Tool docstrings and structured-output field descriptions are prompts too. Each field says what
  it holds, where the information comes from, and how to write it.
