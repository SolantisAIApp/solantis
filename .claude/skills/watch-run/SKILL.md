---
name: watch-run
description: Watch a Solantis run the owner just submitted, locally or in staging. Give the log-watch command first, then follow the workers and the UI and report what matters.
argument-hint: "[local | staging] [what was submitted]"
---

Watch the run: $ARGUMENTS

1. **Give the owner the watch command first,** on one line:
   - local: a `tail -f` on the graph worker and sandbox worker logs
   - staging: `aws logs tail <log group> --follow --profile staging`
2. **Make sure both workers are running.** Start them yourself locally if they're not.
3. **Follow the logs and the UI in Chrome** at desktop width. Report each stage briefly: planning,
   plan review, execution, result. Flag errors, regressions, repeated tool calls, slow phases and
   UI bugs right away.
4. **At the end, report:**
   - the eval-relevant numbers: filled, left empty, confidence, the run cost and time from the
     `RUN USAGE` line
   - anything that differed from the expected outcome
   - the raw log lines that show it
5. **Never print secrets** from logs or task definitions.
