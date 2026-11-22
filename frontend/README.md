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

## Learn More

To learn more about Next.js, take a look at the following resources:

- [Next.js Documentation](https://nextjs.org/docs) - learn about Next.js features and API.
- [Learn Next.js](https://nextjs.org/learn) - an interactive Next.js tutorial.

You can check out [the Next.js GitHub repository](https://github.com/vercel/next.js) - your feedback and contributions are welcome!

## Deploy on Vercel

The frontend is the Vercel project `solantis`, with `frontend` as its root
directory.

- Preview deployments (any branch but `main`) call the staging API,
  `https://api-staging.solantis.app`, through `NEXT_PUBLIC_API_URL`.
- Production deployments (`main`) call the production API. A `main` build
  is promoted to production by hand.
- A push builds only when it changes something under `frontend/`; the
  project's Ignored Build Step skips the rest.
