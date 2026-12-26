// The landing page holds up on a phone and on desktop, in light and dark.
import { expect, test } from '@playwright/test';

test('the page fits the screen, and its folded parts and logo work', async ({
  page,
}) => {
  await page.goto('/');
  const viewport = page.viewportSize()!;

  // the headline and both buttons show without scrolling
  const title = page.getByRole('heading', { level: 1 });
  const fillButton = page.getByRole('link', { name: 'Fill my dataset' });
  const callButton = page.getByRole('link', { name: 'Book a call' });
  for (const element of [title, fillButton.first(), callButton.first()]) {
    await expect(element).toBeInViewport({ ratio: 1 });
  }

  await page.getByText('Read the transcript').click();
  await expect(
    page.getByText('You or your agent are about to make a decision')
  ).toBeVisible();
  await page.getByText('What does it cost?').click();
  await expect(
    page.getByText('It is free to use. Runs per day are limited.')
  ).toBeVisible();

  // with everything open, nothing is wider than the screen
  const pageWidth = await page.evaluate(
    () => document.documentElement.scrollWidth
  );
  expect(pageWidth).toBeLessThanOrEqual(viewport.width);

  await page.getByRole('contentinfo').scrollIntoViewIfNeeded();
  await expect.poll(() => page.evaluate(() => window.scrollY)).not.toBe(0);
  await page.getByRole('link', { name: 'Back to the top' }).click();
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0);
  await expect(title).toBeInViewport();
});
