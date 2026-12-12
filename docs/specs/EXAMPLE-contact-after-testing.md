# EXAMPLE SPEC: r1-09 Someone who tested the app can get in touch

This is an example of a spec in the agreed format, written for a real open item. It isn't
approved, and no code exists for it yet.

- Status: draft
- Source: `docs/mvp-release-plan.md`, MVP release 1, step 9. No GitHub story yet.
- Branch: `feat/r1-09-contact-after-testing`

## Objective

- **Problem:** people who try Solantis on their own data have no direct way to tell you how it
  went, and you have no way to reply to them.
- **Value:** testers can send you a message, and optionally their email address, from the result
  page or from the menu. You hear from real users and can follow up.

## Inputs

- **Message text:** the text the user types to say how it went. The user enters it in the
  contact form, which is the existing feedback dialog (`FeedbackRejectModal`) in a new contact
  mode. The dialog opens from the result page or from the menu. Required, 2,000 characters at
  most, the same limit as today.
- **Email address:** the user's email, so you can reply. The user enters it in a new field in the
  same dialog. Optional. It must look like an email address.
- **Where the message came from:** set by the app, not the user. "download" when the dialog
  opened from the download dialog, "menu" when it opened from the menu.
- **Run id:** set by the app when the dialog opens from the download dialog, so you can see which
  run the message is about. Missing when it opens from the menu.

## Outputs

### What the user receives

- **The invitation line:** in the download dialog (`DownloadModal`), once the download has
  started, one line reads "Tried Solantis on your data? Tell me how it went." Clicking it opens
  the contact dialog.
- **The menu entry:** the menu (`header-menu.tsx`) has a "Contact" entry next to LinkedIn and X.
  Clicking it opens the contact dialog on any page.
- **The contact dialog:** a title, the message field, the optional email field and a send
  button. No reject options.
- **After sending:** the dialog shows the same thank-you state as reject feedback does today.
- **On an invalid email:** the dialog shows "Enter a valid email address or leave it empty" under
  the email field and doesn't send.

### What the system stores or sends

- **The contact record:** one JSON line appended to `{user_id}.jsonl` in the feedback bucket
  (setting `aws_feedback_bucket`), the same file reject feedback goes to. Its fields:
  - `type: "contact"`
  - `text`
  - `email` (only when given)
  - `source` (`"download"` or `"menu"`)
  - `run_id` (only when sent from the download dialog)
  - `timestamp` (from the browser)
  - `user_id` and `persisted_at` (added by the API)
- **The API log line:** after a successful save, the API logs "Contact message stored for
  run_id=…" at info level. It logs the run id and the source, never the message or the email.
- **Nothing is emailed.** You read the messages in the feedback bucket.

## Changes

### Backend

- `FeedbackPayload` in `api/routes/persist_feedback.py` accepts `type: "contact"` next to `"reject"`, as a separate contact model so
  each type keeps its own required fields.
- For contact messages, `run_id` and `task_id` are optional, the reject options and confidence
  threshold aren't used, and a new optional `email` field is validated as an email address.
- A new `source` field records where the message came from.
- The route logs one info line after a successful contact save, without the message text or
  the email.
- Saving, the user check (`resolve_known_user`) and the S3 append stay as they are.

### Frontend

- `components/feedback-reject-modal.tsx` gets a contact mode: no option chips, the message field
  and an optional email field with format checking. The titles and texts come from the mode, so
  there's no second dialog.
- `components/download-modal.tsx` shows the invitation line once the download has started. It
  opens the dialog in contact mode with the run id and source "download".
- `components/header-menu.tsx` gets a "Contact" entry next to LinkedIn and X. It opens the
  dialog in contact mode with source "menu".
- `lib/api/post-feedback.ts` mirrors the new payload type.

### Docs and policy

- `app/privacy-policy/page.tsx` says an email address, when given, is stored so you can reply,
  and how long it's kept.
- The backend README section on feedback mentions the contact type.

## Acceptance criteria

- Once a download has started, the download dialog shows the invitation line, and clicking it
  opens the contact dialog.
- The menu has a "Contact" entry that opens the same dialog from any page.
- Sending a message with or without an email stores one contact record and shows the thank-you
  state.
- An invalid email is stopped in the dialog and rejected by the API, and nothing is stored.
- Reject feedback works exactly as before.
- The privacy policy mentions the optional email.

## Test cases

The run behind these tests is a real local run on the `crm_accounts` v0 test case. The message
and email texts are typed by hand, since no dataset holds them.

### T1 A message with an email from the download dialog is stored

- **Input:** message "Worked on my CRM export, two columns stayed empty", email
  "tester@example.com", the run id of a local `crm_accounts` run.
- **Steps:** call `POST /persist-feedback` with a contact payload, source "download", and a
  known user cookie.
- **Expected in the API response:** HTTP 204, empty body.
- **Expected in storage:** the last line of `{user_id}.jsonl` in the local feedback bucket holds
  exactly the payload fields plus `user_id` and `persisted_at`.
- **Expected in the logs:** the API log shows "Contact message stored for run_id=<run id>" with
  source "download", and no message text.
- **Checked by:** an API test in `claude_scratchpad/feat-r1-09-contact-after-testing/`.

### T2 An invalid email is rejected

- **Input:** the same payload as T1 with email "not-an-email".
- **Expected in the API response:** HTTP 422, with a body that names the `email` field.
- **Expected in storage:** no new line in `{user_id}.jsonl`.
- **Expected in the logs:** no "Contact message stored" line.
- **Checked by:** an API test.

### T3 A message from the menu without an email is stored

- **Input:** message "How do I fill a column from my own files?", no email, no run id.
- **Expected in the API response:** HTTP 204.
- **Expected in storage:** a new line with `source: "menu"`, and no `email` or `run_id` fields.
- **Checked by:** an API test.

### T4 Reject feedback is unchanged

- **Input:** a reject payload exactly as the app sends it today, for the same run.
- **Expected in the API response:** HTTP 204.
- **Expected in storage:** a line identical in fields to what reject feedback stores today.
- **Checked by:** an API test (regression).

### T5 The full flow in the browser

- **Input:** a local run on `crm_accounts` v0, the T1 message and email.
- **Steps:** download the result, click the invitation line, send. Then open the menu, click
  "Contact" and send the T3 message. Do this at desktop and phone width.
- **Expected in the UI:** the invitation line in the download dialog, the contact dialog with
  both fields, and the thank-you state after each send. With "not-an-email", the error under the
  email field, and the send is stopped.
- **Expected in storage:** two new lines matching T1 and T3.
- **Expected in the logs:** two "Contact message stored" lines in the API log.
- **Checked by:** an e2e run in Chrome.

Approved test files (protected once approved): to be named when the tests are written.

## Out of scope

- Sending you an email, or replying from the app.
- A separate contact page.
- Spam protection beyond the existing per-IP limits.

## What to show after tests

The default test report. Plus, for this story:

- **The stored records for T1, T3 and T4,** copied raw from `{user_id}.jsonl` in the local
  feedback bucket. They prove exactly what gets saved, including that the email appears only
  when given.
- **The API log lines from T1 and T5,** raw. They prove the success line is logged without the
  message text or the email.
- **Screenshots from T5** of the invitation line, the contact dialog and the email error, at
  desktop and phone width. They show what the user sees.

## Decisions and open questions

1. The wording of the invitation line. Recommended: "Tried Solantis on your data? Tell me how it
   went."
2. Same file or a separate file for contact messages? Recommended: the same per-user file,
   separated by `type`.
3. Is the email format check in the dialog enough, or should there be a confirmation step?
   Recommended: the format check only.
4. How long is the email kept? Recommended: the same retention as reject feedback, stated in the
   privacy policy.
