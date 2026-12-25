// An upload from /app reaches its run page, and the other addresses of the
// app still work. The API replies are made up, since CI has no backend and
// a real run costs money.
import path from 'node:path';
import { expect, test } from '@playwright/test';
import { FAKE_API_URL } from '../playwright.config';

const DATASET = path.join(
  __dirname,
  '../../backend/tests/data/rental_listings_typed_nulls.parquet'
);
const TASK_ID = '11111111-1111-4111-8111-111111111111';

test('an upload from /app reaches its run page, and the old addresses still work', async ({
  page,
  baseURL,
}) => {
  const uploads: string[] = [];
  await page.route(`${FAKE_API_URL}/**`, async (route) => {
    const { pathname } = new URL(route.request().url());
    let body: unknown = {};
    if (pathname === '/tasks/enqueue') {
      uploads.push(route.request().method());
      body = { task_id: TASK_ID };
    } else if (pathname === `/tasks/result/${TASK_ID}`) {
      body = {
        state: 'FAILURE',
        result: null,
        error: 'The plan could not be carried out.',
      };
    }
    await route.fulfill({
      json: body,
      headers: {
        'access-control-allow-origin': baseURL!,
        'access-control-allow-credentials': 'true',
        'access-control-allow-headers': 'content-type, x-solantis-device',
      },
    });
  });

  await page.goto('/app');
  await page.getByLabel('Target dataset').setInputFiles(DATASET);
  await page.getByRole('button', { name: 'Start' }).click();
  await expect(page).toHaveURL(`/results/${TASK_ID}?stage=planning`);
  await expect(
    page.getByRole('heading', { name: 'This run stopped' })
  ).toBeVisible();
  expect(uploads).toContain('POST');

  await page.getByRole('link', { name: 'Fill another dataset' }).click();
  await expect(page).toHaveURL('/app');
  await expect(page.getByLabel('Target dataset')).toBeAttached();

  await page.goto(`/results/${TASK_ID}`);
  await page.getByRole('link', { name: 'Solantis home' }).click();
  await expect(page).toHaveURL('/');
  await expect(
    page.getByRole('heading', { level: 1, name: 'Fill the gaps' })
  ).toBeVisible();

  for (const [address, title] of [
    ['/privacy-policy', 'Privacy policy'],
    ['/cookie-policy', 'Cookie policy'],
    ['/no-such-page', 'This page is just out of reach'],
  ]) {
    await page.goto(address);
    await expect(
      page.getByRole('heading', { level: 1, name: title })
    ).toBeVisible();
  }
});
