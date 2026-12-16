<!-- Copied from global/shared/llm-apps.md in solantis-engineering-playbook. Change it there, not here. -->
# LLM applications

For projects that build on LLMs. The project copies this file into `.claude/shared/` and imports
it from its CLAUDE.md with `@.claude/shared/llm-apps.md`.

- Agent runs vary. Run each test case several times (3 by default) before trusting a result, and
  judge reliability across the runs.
- Evaluate every output the system produces:
  - correctness against ground truth
  - the trajectory: tool calls, order, repeats
  - whether the text reply matches what really happened
  - cost and time per phase
- Ground truth is verified, and cross-checked by a second independent agent, before a dataset is
  used for evals.
- Deterministic work goes to code, not the LLM. Metrics are computed, never generated.
- Providers and models are configuration. Code never hardcodes a vendor.
- Every run records its cost and time. Paths that spend money are rate-limited and capped.
- Model changes ship only when an eval shows they hold up.
- Never let user data leak into logs, shared examples or prompts.
- Agent loops have caps on turns, tool calls and retries.
