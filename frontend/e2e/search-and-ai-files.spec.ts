// Search engines, AI engines and link previews get what they need, from the
// production build and without JavaScript.
import { expect, test } from '@playwright/test';

test.use({ javaScriptEnabled: false });

const SITE_URL = 'https://www.solantis.app';
const DESCRIPTION =
  'Solantis fills the gaps in your data with actual values from your other files, the table itself or the web. What it can’t find stays empty. Free to use.';

const TITLES = {
  '/': 'Solantis | Fill Missing Values With Real Data',
  '/app': 'Upload your dataset | Solantis',
  '/privacy-policy': 'Privacy policy | Solantis',
  '/cookie-policy': 'Cookie policy | Solantis',
};

const ROBOTS_TXT = `User-Agent: *
Allow: /
Disallow: /results/

Sitemap: https://www.solantis.app/sitemap.xml`;

const LLMS_TXT = `# Solantis

> Solantis fills the missing values in a dataset with actual values from the user's other files, from
> the same table or from the web. It does not estimate. A cell it can't fill stays empty.

- Input: one CSV or Parquet table with missing values, and up to three source files, up to 200 MB
  each.
- Process: AI agents write a plan and show it to the user. Nothing is filled until the user approves
  the plan.
- Output: the filled table, with a source and a confidence for every filled value. It can be
  downloaded as CSV or Parquet.

## Where the values come from

Solantis uses the most reliable and cheapest source that has the value, in this order:

1. The user's other files: it joins them to the table on a shared column, such as a customer id, and
   copies the value.
2. The same table, in two ways:
   - Copy from a related row. If a customer's country is missing in one row, and other rows of the
     same customer have it, Solantis copies it. If those rows disagree, the cell stays empty.
   - Calculate from other columns. A missing market value is the unit price times the quantity.
3. The web, for public facts such as the city of a company's headquarters. It searches the web, opens
   a page or calls a public API, and a small, fast AI model reads the value from the result. The
   source shown is the page that states it. To work on large tables:
   - It sends one request per distinct value, not per row. If 500 rows name the same company, that is
     one search.
   - One page that lists many values, such as all airports, is fetched once for all of them.
   - Requests run in parallel.
   - It reads the short search results first, and opens the full page only if the value isn't there.
   - The number of requests is limited to keep the cost low. Gaps beyond the limit stay empty.

## Key features

- Existing values are never changed. Only empty cells are filled.
- When one missing value depends on another, they are filled in the right order.
- The plan says how many gaps can be filled, from where, and what will stay empty and why.
- The user watches the table fill in live.
- Every filled value has a confidence, and a click on it shows its source.
- The user can keep only the values above a confidence they choose.
- No code or formulas to write. AI agents write, run and check the code.
- Free to use, with a limit on runs per day.

## Pages

- [Landing page](https://www.solantis.app/): how it works, a demo video with transcript, evaluation
  results, and questions and answers
- [Upload a dataset](https://www.solantis.app/app): the app

## More

- [Source code](https://github.com/SolantisAIApp/solantis): the code and its README
- [Demo video](https://www.youtube.com/watch?v=jcfmPSpqkKI): 79 seconds
- Built by Alexandra Hepburn`;

// an address inside a sitemap's <loc> tag
const SITEMAP_ADDRESS = /<loc>([^<]*)<\/loc>/g;

// the width and the height in a PNG file's header
function readPngSize(image: Buffer): [number, number] {
  expect(image.subarray(1, 4).toString()).toBe('PNG');
  return [image.readUInt32BE(16), image.readUInt32BE(20)];
}

// each page's official address, as a browser writes it
function buildAddress(path: string): string {
  return new URL(path, SITE_URL).href;
}

test('search and AI engines get the titles, the files, the link preview and the JSON-LD', async ({
  page,
  request,
}) => {
  await test.step('every page has its own title and official address', async () => {
    for (const [path, title] of Object.entries(TITLES)) {
      await page.goto(path);
      await expect(page).toHaveTitle(title);
      const canonical = page.locator('link[rel="canonical"]');
      await expect(canonical).toHaveCount(1);
      const address = (await canonical.getAttribute('href')) ?? '';
      expect(new URL(address).href).toBe(buildAddress(path));
    }
    await page.goto('/results/any-task-id');
    await expect(page).toHaveTitle('Your run | Solantis');
  });

  await test.step('crawlers get the rules, the pages and the summary', async () => {
    const robots = await request.get('/robots.txt');
    expect(robots.status()).toBe(200);
    expect((await robots.text()).trim()).toBe(ROBOTS_TXT);

    const sitemap = await request.get('/sitemap.xml');
    expect(sitemap.status()).toBe(200);
    const sitemapText = await sitemap.text();
    const listed = [...sitemapText.matchAll(SITEMAP_ADDRESS)].map(
      ([, address]) => new URL(address).href
    );
    expect(listed.sort()).toEqual(Object.keys(TITLES).map(buildAddress).sort());

    const llms = await request.get('/llms.txt');
    expect(llms.status()).toBe(200);
    expect((await llms.text()).trim()).toBe(LLMS_TXT);
  });

  await page.goto('/');
  await test.step('a shared link shows the title, the description and the image', async () => {
    const expectedTags = {
      'meta[name="description"]': DESCRIPTION,
      'meta[property="og:title"]': TITLES['/'],
      'meta[property="og:description"]': DESCRIPTION,
      'meta[property="og:image:width"]': '1200',
      'meta[property="og:image:height"]': '630',
      // any text
      'meta[property="og:image:alt"]': /\S/,
      'meta[name="twitter:card"]': 'summary_large_image',
    };
    for (const [selector, content] of Object.entries(expectedTags)) {
      await expect(page.locator(selector)).toHaveAttribute('content', content);
    }
    const imageTag = page.locator('meta[property="og:image"]');
    const imageAddress = new URL(
      (await imageTag.getAttribute('content')) ?? ''
    );
    expect(imageAddress.origin).toBe(SITE_URL);
    const image = await request.get(
      imageAddress.pathname + imageAddress.search
    );
    expect(image.status()).toBe(200);
    expect(readPngSize(await image.body())).toEqual([1200, 630]);
  });

  await test.step('the JSON-LD states the app, the video and the visible questions', async () => {
    const block = page.locator('script[type="application/ld+json"]');
    await expect(block).toHaveCount(1);
    const data = JSON.parse((await block.textContent()) ?? '');
    expect(data['@context']).toBe('https://schema.org');
    const things = Object.fromEntries(
      data['@graph'].map((thing: { '@type': string }) => [
        thing['@type'],
        thing,
      ])
    );

    expect(things.SoftwareApplication).toMatchObject({
      name: 'Solantis',
      description: DESCRIPTION,
      applicationCategory: 'BusinessApplication',
      operatingSystem: 'Web',
      offers: { '@type': 'Offer', price: 0, priceCurrency: 'USD' },
    });
    expect(things.WebSite).toMatchObject({ name: 'Solantis', url: SITE_URL });
    expect(things.Person).toMatchObject({
      name: 'Alexandra Hepburn',
      sameAs: [
        'https://www.linkedin.com/in/alexandra-hepburn',
        'https://github.com/SolantisAIApp',
      ],
    });

    const transcript = await page
      .locator('details', { hasText: 'Read the transcript' })
      .locator('p')
      .allTextContents();
    expect(transcript.length).toBeGreaterThan(0);
    expect(things.VideoObject).toMatchObject({
      name: 'Solantis: fill the gaps in your data without guessing',
      uploadDate: '2026-12-25T01:20:59-08:00',
      duration: 'PT1M19S',
      embedUrl: 'https://www.youtube-nocookie.com/embed/jcfmPSpqkKI',
      transcript: transcript.join('\n\n'),
    });

    const visibleQuestions = await page
      .locator('#faq details')
      .evaluateAll((folds) =>
        folds.map((fold) => ({
          question: fold.querySelector('summary')?.textContent,
          answer: fold.querySelector('p')?.textContent,
        }))
      );
    expect(visibleQuestions).toHaveLength(13);
    const statedQuestions = things.FAQPage.mainEntity.map(
      (item: { name: string; acceptedAnswer: { text: string } }) => ({
        question: item.name,
        answer: item.acceptedAnswer.text,
      })
    );
    expect(statedQuestions).toEqual(visibleQuestions);
  });
});
