// The landing page's questions and the demo video's transcript.

import { GITHUB_URL } from '@/lib/site/site-config';

export interface Question {
  question: string;
  answer: string;
  // a part of the answer that is a link
  link?: { text: string; href: string };
}

export const QUESTIONS: Question[] = [
  {
    question: 'What does Solantis do?',
    answer:
      'It fills the missing values in your dataset with actual values, and shows the source and confidence of each one.',
  },
  {
    question: 'Who is it for?',
    answer:
      'You, if you’ve ever spent an afternoon copying missing values from one file into another. Or if you want an agent to work with your data, but can’t let it trade on an estimated price or write to a made-up contact. You know the actual values exist, in your other files, in the same table or on the web. You just don’t want to look up every single one.',
  },
  {
    question: 'How is this different from imputation?',
    answer:
      'It doesn’t estimate. Solantis looks for the value that exists, and leaves the cell empty when it can’t find it.',
  },
  {
    question: 'Where do the values come from?',
    answer:
      'Your own files first, then related rows and formulas in the same table. The web fills only what is left.',
  },
  {
    question: 'How do I fill empty cells with values from another file?',
    answer:
      'Upload the table with the gaps and up to three files that may hold the values. Solantis matches the rows, shows you its plan and fills the gaps once you approve.',
  },
  {
    question: 'What if one missing value depends on another?',
    answer:
      'Solantis plans the order. For example, in a table of stock positions, it fills the missing prices and quantities first, then calculates the value of each position, then its profit or loss. For each gap it picks the most trustworthy and cheapest source that has the value.',
  },
  {
    question: 'Does Solantis change values that are already there?',
    answer: 'No. It only fills empty cells.',
  },
  {
    question: 'What happens to cells it can’t fill?',
    answer: 'They stay empty, and Solantis tells you why.',
  },
  {
    question: 'How do I check a fill?',
    answer:
      'Click a filled value to see its source. You can keep only the values above a confidence you choose.',
  },
  {
    question: 'What does it cost?',
    answer: 'It is free to use. Runs per day are limited.',
  },
  {
    question: 'What happens to the data I upload?',
    answer:
      'It is sent to Anthropic’s AI models, and parts of it can go into web searches. Files and results are kept for up to 2 years to improve Solantis, and never sold. You can ask for them to be deleted at any time.',
  },
  {
    question: 'Which files does it take?',
    answer:
      'CSV and Parquet, up to 200 MB each. One table to fill and up to three source files.',
  },
  {
    question: 'Who builds it?',
    answer: 'Alexandra Hepburn. The code is public on GitHub.',
    link: { text: 'GitHub', href: GITHUB_URL },
  },
];

// one entry per paragraph
export const TRANSCRIPT = [
  'You or your agent are about to make a decision and the number you need is missing in your data? Leave a price empty and you don’t know what you own. Guess it and you trade on a made-up number. Solantis finds the actual value for you in your other files, in the table itself, or on the web.',
  'Upload your table. If the missing values might be found in another file of yours, add that too. This portfolio has about thirteen thousand missing values. Nobody wants to look those up by hand, and estimating position prices is not an option.',
  'Before anything changes, you see the plan. It shows you how many gaps can be filled, where the values come from, and what will stay empty. You stay in control of how your data is filled. Nothing is filled until you approve.',
  'Then Solantis executes the plan, and you watch your table fill in.',
  'Now 12,423 gaps are filled. What can’t be filled stays empty, and all filled values are annotated with where they came from and the confidence of them being correct.',
  'Download your table and put it to work. Solantis is free to use. Upload your dataset and see how many gaps it can fill.',
];
