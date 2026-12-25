# Frontend 🧩

## Getting Started

First, run the development server:

```bash
npm run dev
# or
yarn dev
# or
pnpm dev
# or
bun dev
```

Open [http://localhost:3000](http://localhost:3000) with your browser to see the result.

The site has two parts, each with its own frame:

- **The landing page at `/`**, in `src/app/(site)/` and `src/components/landing/`.
- **The app**, in `src/app/(app)/`: the upload form at `/app`, the runs at `/results/{task_id}` and
  the policies.

This project uses [`next/font`](https://nextjs.org/docs/app/building-your-application/optimizing/fonts) to automatically optimize and load [Geist](https://vercel.com/font), a new font family for Vercel.

## Landing page content

- `src/lib/site/site-config.ts` holds the site's address and description, the booking, GitHub and
  LinkedIn links, and the facts about the demo video.
- `src/lib/site/content.ts` holds the questions with their answers, and the video's transcript.
- `src/lib/site/evaluation-results.ts` holds the id and date of the evaluation behind the results table and
  the cell counts of every run, copied from the evaluation's run files. Code builds the table's
  rows from the counts.
- `public/landing/` holds the app screens, each for desktop and phone in the light and the dark
  theme. The "Filling your dataset" screen is also the video's poster.

## Search and AI engines

- **Titles:** each page sets its own title and canonical address in its `page.tsx`, the cookie
  policy in its `layout.tsx`. `src/app/layout.tsx` holds the title pattern, the description and
  the link preview fields.
- **Link preview image:** `src/app/opengraph-image.png`, with its alt text in
  `opengraph-image.alt.txt`. Every page uses it.
- **JSON-LD:** `src/components/landing/structured-data.tsx` describes the app, its author, the
  video and the questions on `/` in the schema.org vocabulary.
- **`/robots.txt` and `/sitemap.xml`:** `src/app/robots.ts` and `src/app/sitemap.ts`. Add every new
  public page to the sitemap.
- **`/llms.txt`:** `public/llms.txt`, a summary of the site for LLMs. Update it when what the app
  takes or does changes.

## Amplitude events

`track()` in `src/lib/analytics/track.ts` sends an event only after the visitor accepted analytics
cookies. No event holds a file name, a column name or a value of a dataset. `AnalyticsMask` hides
the parts of a page that show them from the session replay and from the recorded clicks, so put it
around every new part that shows the user's data.

On the landing page:

| Event                                                    | Fields                                                 |
| -------------------------------------------------------- | ------------------------------------------------------ |
| `Landing Page Opened`                                    | `referrer`, `utm_source`, `utm_medium`, `utm_campaign` |
| `Section Viewed`                                         | `section`                                              |
| `Demo Video Played`                                      |                                                        |
| `Question Opened`                                        | `question`                                             |
| `GitHub Clicked`, `Try App Clicked`, `Book Call Clicked` | `placement`                                            |

In the app:

| Event                                  | Fields                                           |
| -------------------------------------- | ------------------------------------------------ |
| `App Loaded`, once per browser session |                                                  |
| `File Selected`                        | `field`                                          |
| `Dataset Uploaded`                     | `run_id`, `source_count`, `file_type`, `size_mb` |
| `Upload Failed`                        | `status`                                         |
| `Plan Reached`, `Plan Approved`        | `run_id`                                         |
| `Plan Approval Failed`                 | `run_id`, `kind`                                 |
| `Result Reached`                       | `run_id`, `filled_count`, `missing_count`        |
| `Fill Source Opened`, once per run     | `run_id`                                         |
| `Download Opened`, `Reject Opened`     | `run_id`                                         |
| `Dataset Downloaded`                   | `run_id`, `format`, `confidence_threshold`       |
| `Download Failed`                      | `run_id`, `format`                               |
| `Result Rejected`                      | `run_id`, `reasons`                              |
| `Run Failed`                           | `run_id`, `reason`, `stage`                      |
| `New Run Clicked`                      | `from`                                           |

`User Interacted` is sent on the first tap, key press or scroll of a browser session, with `page`
(`landing` or `app`).

## Browser tests

Playwright runs browser tests on the production build, in desktop Chromium and in iPhone 16
Pro WebKit, each in the dark and the light theme. The tests fake every API call, so they need
no backend and cost nothing. The app is built against `http://api.solantis.test`, an address
that never answers, so a call a test forgot to fake fails.

Install the browsers once, from `frontend/`:

```bash
pnpm exec playwright install chromium webkit
```

`pnpm exec playwright test` runs the tests in `e2e/`, and so does CI on every PR that changes the
frontend. A test run rebuilds `.next` against the fake API address, so run `pnpm build` again
before a local `pnpm start`. `PLAYWRIGHT_TEST_DIR` runs the tests of another folder:

```bash
PLAYWRIGHT_TEST_DIR=../claude_scratchpad/<branch>/spec_tests pnpm exec playwright test --project=phone-dark
```

## Learn More

To learn more about Next.js, take a look at the following resources:

- [Next.js Documentation](https://nextjs.org/docs) - learn about Next.js features and API.
- [Learn Next.js](https://nextjs.org/learn) - an interactive Next.js tutorial.

You can check out [the Next.js GitHub repository](https://github.com/vercel/next.js) - your feedback and contributions are welcome!

## Deploy on Vercel

The easiest way to deploy your Next.js app is to use the [Vercel Platform](https://vercel.com/new?utm_medium=default-template&filter=next.js&utm_source=create-next-app&utm_campaign=create-next-app-readme) from the creators of Next.js.

Check out our [Next.js deployment documentation](https://nextjs.org/docs/app/building-your-application/deploying) for more details.
