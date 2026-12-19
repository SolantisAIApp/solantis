'use client';

import Image from 'next/image';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { motion } from 'framer-motion';
import { STEP_LABELS, useStep } from '@/components/providers/step-provider';
import HeaderMenu from '@/components/header-menu';
import { cn } from '@/lib/utils';

type StepStatus = 'done' | 'current' | 'upcoming';

// only the pages of a run show where the run is; the policy pages and the
// 404 have no step
function isRunPage(pathname: string): boolean {
  const runPage = pathname === '/' || pathname.startsWith('/results/');
  return runPage;
}

function readStepStatus(index: number, step: number): StepStatus {
  const status =
    index < step ? 'done' : index === step ? 'current' : 'upcoming';
  return status;
}

const DOT_CLASS: Record<StepStatus, string> = {
  done: 'border-brand-accent bg-primary/30 text-foreground',
  current: 'border-primary bg-primary text-primary-foreground',
  upcoming: 'border-line-strong text-muted-foreground',
};

const LABEL_CLASS: Record<StepStatus, string> = {
  done: 'text-foreground',
  current: 'font-semibold text-foreground',
  upcoming: 'text-muted-foreground',
};

// the stepper of the motion reference: numbered stages, the upcoming ones
// dimmed, and a bar that springs forward when the run reaches a new stage;
// a phone shows "Step 2 of 6" over the same bar
function RunStepper({ step }: { step: number }) {
  const progress = `${((step + 1) / STEP_LABELS.length) * 100}%`;
  return (
    <div
      data-slot='stepper'
      className='flex flex-col items-end lg:items-center'
    >
      <ol className='hidden items-center gap-1.5 text-xs lg:flex'>
        {STEP_LABELS.map((label, index) => {
          const status = readStepStatus(index, step);
          return (
            <li
              key={label}
              data-slot='stepper-step'
              data-status={status}
              aria-current={status === 'current' ? 'step' : undefined}
              className={cn(
                'flex items-center gap-1.5 transition-colors duration-300',
                LABEL_CLASS[status]
              )}
            >
              {index > 0 && (
                <span
                  aria-hidden
                  className={cn(
                    'mr-0.5 h-px w-4 transition-colors duration-300',
                    status === 'upcoming' ? 'bg-line-strong' : 'bg-brand-accent'
                  )}
                />
              )}
              <span
                aria-hidden
                className={cn(
                  'grid size-[18px] place-items-center rounded-full border-[1.5px] text-[10.5px] font-bold transition-colors duration-300',
                  DOT_CLASS[status]
                )}
              >
                {index + 1}
              </span>
              {label}
            </li>
          );
        })}
      </ol>
      <p className='text-xs font-medium text-foreground lg:hidden'>
        Step {step + 1} of {STEP_LABELS.length}
      </p>
      <div className='mt-1.5 h-1 w-[110px] overflow-hidden rounded-full bg-track lg:w-full'>
        <motion.div
          data-slot='stepper-bar'
          className='h-full rounded-full bg-primary'
          initial={false}
          animate={{ width: progress }}
          transition={{ type: 'spring', stiffness: 300, damping: 30 }}
        />
      </div>
    </div>
  );
}

const Navbar = () => {
  const { step } = useStep();
  const pathname = usePathname();

  return (
    <header
      data-slot='navbar'
      className='sticky top-0 z-50 border-b border-border bg-card'
    >
      <div className='flex items-center justify-between gap-4 px-4 py-3 sm:px-7 sm:py-3.5'>
        <Link
          href='/'
          aria-label='Solantis home'
          className='flex items-center gap-2.5 transition-opacity duration-(--duration-fast) hover:opacity-80'
        >
          <Image
            src='/icon.png'
            alt='Solantis'
            width={28}
            height={28}
            className='h-7 w-7 sm:h-8 sm:w-8'
          />
          <span className='font-heading text-base font-bold text-foreground sm:text-[17px]'>
            Solantis
          </span>
        </Link>

        <div className='ml-auto lg:mx-auto'>
          {isRunPage(pathname) && <RunStepper step={step} />}
        </div>

        <HeaderMenu />
      </div>
    </header>
  );
};

export default Navbar;
