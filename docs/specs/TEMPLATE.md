# {id} {title}

- Status: draft | approved on {date} | built in PR #{number}
- Plan: `docs/plans/{work-item}.md`, step "{step name}"
- Source: {link to the GitHub issue, Notion page or note}
- Branch: `{type}/{issue}-{slug}`

## Objective

- **Problem:** {what is wrong or missing today, and for whom}
- **Value:** {what changes for the user once this is built}

## Inputs

One bullet per input. Each says what the input is, who provides it, and where it enters the
system (page and component, API endpoint, file, job).

- **{name}:** {what it is}. Entered by {who} in {page and component, or endpoint}. {Required or
  optional, plus limits and validation.}

## Outputs

### What the user receives

- **{name}:** {what the user sees or gets}, shown in {page and component}, at {moment}.

### What the system stores or sends

- **{name}:** {what is written or sent}, to {system, bucket, table, queue or service}, under
  {key or path}, with these fields: {fields}.

## Changes

One section per system part that changes, with a plain heading such as Backend, Frontend or
Docs, never a file name. One bullet per key change, in full sentences, naming the real file,
component or function inside the bullet, so each one can be skimmed and questioned.

### Backend

- {change}

### Frontend

- {change}

### Docs and config

- {change}

## Acceptance criteria

- {One checkable fact per bullet, at most 3 lines.}

## Test cases

Written before the code. Inputs come from the project's test datasets unless noted. Each case
says where the result is checked: the UI, a log, storage, or an API response.

### T1 {what it checks}

- **Input:** {dataset or fixture, plus the exact values entered or sent}
- **Steps:** {what the test does}
- **Expected in the UI:** {exactly what the user must see, and where} (or "not a UI test")
- **Expected in the API response:** {status and body}
- **Expected in storage:** {the exact record and where it is}
- **Expected in the logs:** {the exact log line, and which service's log}
- **Checked by:** {test file path, e2e run, eval}

Generated inputs, if any, and why: {reason, or "none"}

Approved test files (protected once this spec is approved): {paths}

## Out of scope

- {What this step doesn't do. Ideas found while planning go here or into a new work item.}

## What to show after tests

The default test report (`~/.claude/templates/test-report.md`). Plus, for this step:

- {Each extra piece of evidence, what it proves, and where it comes from. For example: "the
  stored record for T1, copied raw from the feedback file in S3, to prove what was saved".}

## Decisions and open questions

1. {Question, with the recommended answer. Answered before approval, with the date.}
