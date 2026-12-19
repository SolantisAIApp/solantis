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

You can start editing the page by modifying `app/page.tsx`. The page auto-updates as you edit the file.

This project uses [`next/font`](https://nextjs.org/docs/app/building-your-application/optimizing/fonts) to automatically optimize and load [Geist](https://vercel.com/font), a new font family for Vercel.

## Browser tests

Playwright runs browser tests on the production build, in desktop Chromium and in iPhone 16
Pro WebKit, each in the dark and the light theme. The tests fake every API call, so they need
no backend and cost nothing. The app is built against `http://api.solantis.test`, an address
that never answers, so a call a test forgot to fake fails.

Install the browsers once, from `frontend/`:

```bash
pnpm exec playwright install chromium webkit
```

Run the tests of a folder with `PLAYWRIGHT_TEST_DIR`. Without it, Playwright runs `e2e/`, which
holds no tests yet. A test run rebuilds `.next` against the fake API address, so run `pnpm build`
again before a local `pnpm start`.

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
