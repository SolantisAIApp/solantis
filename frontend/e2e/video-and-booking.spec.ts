// The demo video loads only after a click, and "Book a call" opens the
// booking page. YouTube and the booking page are faked, so the test sends
// nothing to Google.
import { expect, test } from '@playwright/test';

const YOUTUBE_HOSTS = /youtube|youtu\.be|ytimg|googlevideo/;
const BOOKING_URL = 'https://calendar.app.google/hLjMFEVkAjyiw1cj6';

test('the video loads only after a click, and "Book a call" opens the booking page', async ({
  page,
  context,
}) => {
  const youtubeRequests: string[] = [];
  await context.route(
    (url) => YOUTUBE_HOSTS.test(url.hostname),
    async (route) => {
      youtubeRequests.push(route.request().url());
      await route.fulfill({ contentType: 'text/html', body: 'player' });
    }
  );
  await context.route('https://calendar.app.google/**', (route) =>
    route.fulfill({ contentType: 'text/html', body: 'booking page' })
  );

  await page.goto('/');
  await page.getByRole('contentinfo').scrollIntoViewIfNeeded();
  await page.waitForLoadState('networkidle');
  expect(youtubeRequests).toEqual([]);

  await page.getByRole('link', { name: 'Watch the demo' }).click();
  await expect(page.locator('iframe')).toHaveAttribute(
    'src',
    /^https:\/\/www\.youtube-nocookie\.com\/embed\/jcfmPSpqkKI/
  );
  await expect
    .poll(() => youtubeRequests)
    .toEqual([
      expect.stringMatching(
        /^https:\/\/www\.youtube-nocookie\.com\/embed\/jcfmPSpqkKI/
      ),
    ]);

  const bookingLinks = page.getByRole('link', { name: 'Book a call' });
  await expect(bookingLinks).toHaveCount(2);
  for (const link of await bookingLinks.all()) {
    await expect(link).toHaveAttribute('href', BOOKING_URL);
    const [bookingPage] = await Promise.all([
      context.waitForEvent('page'),
      link.click(),
    ]);
    await expect(bookingPage).toHaveURL(BOOKING_URL);
    await bookingPage.close();
  }
  await expect(page).toHaveURL('/');
});
