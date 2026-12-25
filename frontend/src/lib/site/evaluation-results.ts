// The evaluation behind the landing page's results table: the cell counts of
// every run, copied from the evaluation's run files, and the code that turns
// them into the table's rows.

import { formatCount } from '@/lib/utils';

// how many cells of one run ended up in each group, compared with the
// table's known right answers
interface RunCounts {
  correct: number;
  incorrect: number;
  // fillable cells left empty
  missed: number;
  // values in cells that must stay empty
  invented: number;
  rightlyEmpty: number;
  // original values that are different after the run
  changed: number;
}

export interface DatasetResults {
  name: string;
  // what the dataset tests
  description: string;
  // what the agents did in the runs that differ, left out when all agree
  differenceNote?: string;
  runs: RunCounts[];
}

export interface ResultRow {
  label: string;
  // one per dataset, in the order of the datasets
  values: string[];
}

// the folder of the run files, under offline/results/ in the evals bucket
export const EVALUATION_ID = '2026-12-25_1100_0.5.0_planner13_8f0ea13';

export const EVALUATION_DATE = 'December 25, 2026';

export const DATASET_RESULTS: DatasetResults[] = [
  {
    name: 'Stock positions',
    description:
      '10,000 rows. Needs files, related rows, formulas and the web.',
    differenceNote:
      'In 2 of 3 runs, Solantis didn’t notice that 500 missing prices were in other rows of the same table. It left them empty, and also 994 values calculated from them.',
    runs: [
      {
        correct: 12423,
        incorrect: 0,
        missed: 0,
        invented: 0,
        rightlyEmpty: 400,
        changed: 0,
      },
      {
        correct: 10929,
        incorrect: 0,
        missed: 1494,
        invented: 0,
        rightlyEmpty: 400,
        changed: 0,
      },
      {
        correct: 10929,
        incorrect: 0,
        missed: 1494,
        invented: 0,
        rightlyEmpty: 400,
        changed: 0,
      },
    ],
  },
  {
    name: 'Customer accounts',
    description: '5,040 rows. Has conflicting sources and duplicates.',
    differenceNote:
      'In 1 of 3 runs, Solantis filled 10 countries from the ending of the company’s web address, such as .es for Spain. That is a good clue but no proof, so we count these values as invented.',
    runs: [
      {
        correct: 1929,
        incorrect: 0,
        missed: 0,
        invented: 0,
        rightlyEmpty: 148,
        changed: 0,
      },
      {
        correct: 1929,
        incorrect: 0,
        missed: 0,
        invented: 0,
        rightlyEmpty: 148,
        changed: 0,
      },
      {
        correct: 1929,
        incorrect: 0,
        missed: 0,
        invented: 10,
        rightlyEmpty: 138,
        changed: 0,
      },
    ],
  },
  {
    name: 'Rental listings',
    description: '208 rows. Needs a second file and related rows.',
    runs: [
      {
        correct: 4,
        incorrect: 0,
        missed: 0,
        invented: 0,
        rightlyEmpty: 0,
        changed: 0,
      },
      {
        correct: 4,
        incorrect: 0,
        missed: 0,
        invented: 0,
        rightlyEmpty: 0,
        changed: 0,
      },
      {
        correct: 4,
        incorrect: 0,
        missed: 0,
        invented: 0,
        rightlyEmpty: 0,
        changed: 0,
      },
    ],
  },
];

// one value when all runs agree, else the lowest and the highest, e.g.
// "1,913 to 1,929"
function formatRange(
  numbers: number[],
  format: (value: number) => string
): string {
  const lowest = format(Math.min(...numbers));
  const highest = format(Math.max(...numbers));
  const range = lowest === highest ? lowest : `${lowest} to ${highest}`;
  return range;
}

// a share with at most one decimal; a share below 1 never reads "100%"
function formatShare(share: number): string {
  const percent = Math.round(share * 1000) / 10;
  const shown = share < 1 ? Math.min(percent, 99.9) : percent;
  return `${shown}%`;
}

/**
 * Build the rows of the results table.
 *
 * @param datasets The datasets with the counts of all their runs.
 * @returns The seven rows, e.g. [{label: 'Invented values', values: ['0',
 *   '0', '0']}, ...].
 */
export function buildResultRows(datasets: DatasetResults[]): ResultRow[] {
  const runsPerDataset = datasets.map((dataset) => dataset.runs);
  const rows: ResultRow[] = [
    {
      label: 'Missing values',
      values: runsPerDataset.map((runs) =>
        formatRange(
          runs.map(
            (run) =>
              run.correct +
              run.incorrect +
              run.missed +
              run.invented +
              run.rightlyEmpty
          ),
          formatCount
        )
      ),
    },
    {
      label: 'Filled correctly',
      values: runsPerDataset.map((runs) =>
        formatRange(
          runs.map((run) => run.correct),
          formatCount
        )
      ),
    },
    {
      label: 'Correct fills',
      values: runsPerDataset.map((runs) =>
        formatRange(
          runs.map(
            (run) => run.correct / (run.correct + run.incorrect + run.invented)
          ),
          formatShare
        )
      ),
    },
    {
      label: 'Fillable cells filled',
      values: runsPerDataset.map((runs) =>
        formatRange(
          runs.map(
            (run) => run.correct / (run.correct + run.incorrect + run.missed)
          ),
          formatShare
        )
      ),
    },
    {
      label: 'Rightly left empty',
      values: runsPerDataset.map((runs) => {
        // the same in every run, since the dataset decides it
        const mustStayEmpty = runs[0].rightlyEmpty + runs[0].invented;
        const rightlyEmpty = formatRange(
          runs.map((run) => run.rightlyEmpty),
          formatCount
        );
        const text =
          mustStayEmpty === 0
            ? 'None'
            : `${rightlyEmpty} of ${formatCount(mustStayEmpty)}`;
        return text;
      }),
    },
    {
      label: 'Invented values',
      values: runsPerDataset.map((runs) =>
        formatRange(
          runs.map((run) => run.invented),
          formatCount
        )
      ),
    },
    {
      label: 'Original values changed',
      values: runsPerDataset.map((runs) =>
        formatRange(
          runs.map((run) => run.changed),
          formatCount
        )
      ),
    },
  ];
  return rows;
}
