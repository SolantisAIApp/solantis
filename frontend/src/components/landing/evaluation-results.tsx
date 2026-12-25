/*
  EvaluationResults — what each test dataset tests, and how the runs on it
  scored. Every number comes from the evaluation's run files.
*/

import { Section } from '@/components/landing/section';
import { GlowCard } from '@/components/ui/glow-card';
import { InfoTip } from '@/components/ui/info-tip';
import {
  buildResultRows,
  DATASET_RESULTS,
  EVALUATION_DATE,
} from '@/lib/site/evaluation-results';
import { cn } from '@/lib/utils';

const RUNS_NOTE = `Each dataset ran 3 times on ${EVALUATION_DATE}.`;
const RANGE_NOTE = 'A range shows the lowest and the highest.';

const TIP_ICON =
  'size-4 cursor-pointer rounded-full text-brand-accent outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50';

const CELL =
  'border-b border-border px-1 py-2 text-left align-top sm:px-2 sm:py-1.5';

function isRange(value: string): boolean {
  return value.includes(' to ');
}

export function EvaluationResults() {
  const rows = buildResultRows(DATASET_RESULTS);
  const hasRange = rows.some((row) => row.values.some(isRange));
  const note = hasRange ? `${RUNS_NOTE} ${RANGE_NOTE}` : RUNS_NOTE;

  return (
    <Section
      id='results'
      title={
        <span className='inline-flex items-center gap-2'>
          Evaluation results
          <InfoTip
            text={note}
            label='About these results'
            className={TIP_ICON}
          />
        </span>
      }
      description='Three test datasets where the right answer for every cell is known.'
    >
      {/* the tooltip's text for screen readers and crawlers, which don't
          open it */}
      <p className='sr-only'>{note}</p>
      <div className='my-8 grid gap-x-6 gap-y-4 md:grid-cols-3'>
        {DATASET_RESULTS.map(({ name, description, differenceNote }) => (
          <div key={name}>
            <h3 className='font-semibold'>{name}</h3>
            <p className='text-[13.5px]'>{description}</p>
            {differenceNote && <p className='sr-only'>{differenceNote}</p>}
          </div>
        ))}
      </div>
      <GlowCard tone='plain' className='px-4 pt-2 pb-4 sm:px-4 sm:pt-2 sm:pb-4'>
        <table className='w-full border-collapse text-[13.5px] tabular-nums'>
          <thead>
            <tr>
              <td className={CELL} />
              {DATASET_RESULTS.map(({ name }) => (
                <th key={name} scope='col' className={`${CELL} font-semibold`}>
                  {name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map(({ label, values }) => (
              <tr key={label}>
                <th scope='row' className={`${CELL} font-normal`}>
                  {label}
                </th>
                {values.map((value, index) => {
                  const { name, differenceNote } = DATASET_RESULTS[index];
                  return (
                    <td key={name} className={`${CELL} font-semibold`}>
                      {value}
                      {differenceNote && isRange(value) && (
                        <InfoTip
                          text={differenceNote}
                          label={`Why ${label} differs for ${name}`}
                          className={cn(
                            TIP_ICON,
                            'ml-1.5 inline-block size-3.5 align-[-2px]'
                          )}
                        />
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </GlowCard>
    </Section>
  );
}
