// A visitor or crawler without JavaScript reads the whole landing page and
// reaches the upload form.
import { expect, test } from '@playwright/test';
import {
  buildResultRows,
  DATASET_RESULTS,
} from '../src/lib/site/evaluation-results';

test.use({ javaScriptEnabled: false });

const ANSWERS = [
  [
    'What does Solantis do?',
    'It fills the missing values in your dataset with actual values, and shows the source and confidence of each one.',
  ],
  [
    'Who is it for?',
    'You, if you’ve ever spent an afternoon copying missing values from one file into another. Or if you want an agent to work with your data, but can’t let it trade on an estimated price or write to a made-up contact. You know the actual values exist, in your other files, in the same table or on the web. You just don’t want to look up every single one.',
  ],
  [
    'How is this different from imputation?',
    'It doesn’t estimate. Solantis looks for the value that exists, and leaves the cell empty when it can’t find it.',
  ],
  [
    'Where do the values come from?',
    'Your own files first, then related rows and formulas in the same table. The web fills only what is left.',
  ],
  [
    'How do I fill empty cells with values from another file?',
    'Upload the table with the gaps and up to three files that may hold the values. Solantis matches the rows, shows you its plan and fills the gaps once you approve.',
  ],
  [
    'What if one missing value depends on another?',
    'Solantis plans the order. For example, in a table of stock positions, it fills the missing prices and quantities first, then calculates the value of each position, then its profit or loss. For each gap it picks the most trustworthy and cheapest source that has the value.',
  ],
  [
    'Does Solantis change values that are already there?',
    'No. It only fills empty cells.',
  ],
  [
    'What happens to cells it can’t fill?',
    'They stay empty, and Solantis tells you why.',
  ],
  [
    'How do I check a fill?',
    'Click a filled value to see its source. You can keep only the values above a confidence you choose.',
  ],
  ['What does it cost?', 'It is free to use. Runs per day are limited.'],
  [
    'What happens to the data I upload?',
    'It is sent to Anthropic’s AI models, and parts of it can go into web searches. Files and results are kept for up to 2 years to improve Solantis, and never sold. You can ask for them to be deleted at any time.',
  ],
  [
    'Which files does it take?',
    'CSV and Parquet, up to 200 MB each. One table to fill and up to three source files.',
  ],
  ['Who builds it?', 'Alexandra Hepburn. The code is public on GitHub.'],
];

test('a visitor without JavaScript reads the whole page and reaches the upload form', async ({
  page,
}) => {
  await page.goto('/');
  await expect(
    page.getByRole('heading', {
      level: 1,
      name: 'Fill the gaps in your data without guessing',
    })
  ).toBeVisible();

  // the results table equals the data file, dataset by dataset
  const table = page.getByRole('table');
  await expect(table.locator('thead th')).toHaveText([
    'Stock positions',
    'Customer accounts',
    'Rental listings',
  ]);
  const rows = buildResultRows(DATASET_RESULTS);
  expect(rows).toHaveLength(7);
  await expect(table.locator('tbody tr')).toHaveCount(7);
  for (const [index, row] of rows.entries()) {
    const cells = table.locator('tbody tr').nth(index).locator('th, td');
    await expect(cells).toHaveText([row.label, ...row.values]);
  }

  // every answer is in the HTML, although it is folded
  const questions = page.locator('#faq details');
  await expect(questions).toHaveCount(ANSWERS.length);
  for (const [index, [question, answer]] of ANSWERS.entries()) {
    await expect(questions.nth(index).locator('summary')).toHaveText(question);
    await expect(questions.nth(index)).toContainText(answer);
  }
  await expect(
    page.locator('details', { hasText: 'Read the transcript' })
  ).toContainText('Upload your dataset and see how many gaps it can fill.');

  await page.getByRole('link', { name: 'Fill my dataset' }).first().click();
  await expect(page).toHaveURL('/app');
  await expect(
    page.getByRole('heading', {
      level: 1,
      name: 'Fill the missing values in your dataset',
    })
  ).toBeVisible();
});
