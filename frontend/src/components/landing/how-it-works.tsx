/*
  HowItWorks — the four steps of a run, each with a part of the app's real
  screen.
*/

import {
  AppScreen,
  type AppScreenProps,
} from '@/components/landing/app-screen';
import { Section } from '@/components/landing/section';

interface Step {
  title: string;
  text: string;
  color: string;
  screen: Pick<
    AppScreenProps,
    'name' | 'alt' | 'desktopHeight' | 'phoneHeight'
  >;
}

const STEPS: Step[] = [
  {
    title: 'Upload your table',
    text: 'Add other files that may hold the missing values.',
    color: 'var(--brand-1-strong)',
    screen: {
      name: 'upload',
      alt: 'The upload form with positions.csv as the target dataset and transactions.csv as the source dataset',
      desktopHeight: 426,
      phoneHeight: 385,
    },
  },
  {
    title: 'Approve the plan',
    text: 'See what can be filled, from where, and what stays empty. The most trustworthy and cheapest source comes first.',
    color: 'var(--brand-2-strong)',
    screen: {
      name: 'plan',
      alt: 'The plan, which says how each missing value will be filled and that 400 values stay empty',
      desktopHeight: 468,
      phoneHeight: 332,
    },
  },
  {
    title: 'Watch it fill',
    text: 'Agents write, run and check the code for you.',
    color: 'var(--brand-3-strong)',
    screen: {
      name: 'filling',
      alt: 'The table while it fills, with 3 of 5 steps finished',
      desktopHeight: 802,
      phoneHeight: 448,
    },
  },
  {
    title: 'Check and download',
    text: 'Each filled value shows its source and confidence.',
    color: 'var(--brand-4-strong)',
    screen: {
      name: 'result',
      alt: 'The result, with 12,423 of 12,823 missing values filled',
      desktopHeight: 657,
      phoneHeight: 776,
    },
  },
];

export function HowItWorks() {
  return (
    <Section
      id='how'
      title='How it works'
      description='Nothing is filled until you approve.'
    >
      <ol className='mt-10'>
        {STEPS.map(({ title, text, color, screen }, index) => (
          <li
            key={title}
            className='grid grid-cols-[28px_1fr] items-start gap-4 py-6 md:grid-cols-[28px_260px_1fr]'
          >
            <span
              aria-hidden
              className='grid size-7 place-items-center rounded-full border-[1.5px] text-[13.5px] font-bold'
              style={{
                borderColor: color,
                background: `color-mix(in srgb, ${color} 22%, transparent)`,
              }}
            >
              {index + 1}
            </span>
            <div>
              <h3 className='mb-1 font-semibold'>{title}</h3>
              <p>{text}</p>
            </div>
            <AppScreen
              {...screen}
              desktopSize='576px'
              className='max-md:col-span-full'
              imageClassName='h-auto rounded-xl border border-border'
            />
          </li>
        ))}
      </ol>
    </Section>
  );
}
