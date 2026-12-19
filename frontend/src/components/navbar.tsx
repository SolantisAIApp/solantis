'use client';

import Image from 'next/image';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { motion } from 'framer-motion';
import { STEP_LABELS, useStep } from '@/components/providers/step-provider';
import HeaderMenu from '@/components/header-menu';
import { StatusDot } from '@/components/ui/status-dot';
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

const LABEL_CLASS: Record<StepStatus, string> = {
  done: 'text-foreground/75',
  current: 'font-semibold text-foreground',
  upcoming: 'text-muted-foreground',
};

// the line under the current step slides to the next one with the
// motion reference's smooth curve
const LINE_SLIDE = { duration: 0.45, ease: [0.25, 0.1, 0.25, 1] } as const;

// the planning view's markers on each stage: a check when done, the
// breathing dot when current, the number when still to come, and a glowing
// line under the current stage; a phone shows "Step 2 of 6" over a small
// bar
function RunStepper({ step }: { step: number }) {
  const progress = `${((step + 1) / STEP_LABELS.length) * 100}%`;
  return (
    <div
      data-slot='stepper'
      className='flex flex-col items-end lg:items-center'
    >
      <ol className='hidden items-center gap-1 lg:flex'>
        {STEP_LABELS.map((label, index) => {
          const status = readStepStatus(index, step);
          return (
            <li
              key={label}
              data-slot='stepper-step'
              data-status={status}
              aria-current={status === 'current' ? 'step' : undefined}
              className={cn(
                'relative flex items-center gap-2 px-3.5 py-1.5 text-[13.5px] transition-colors duration-300',
                LABEL_CLASS[status]
              )}
            >
              {status === 'done' && (
                <StatusDot status='done' className='size-[18px]' />
              )}
              {status === 'current' && (
                <StatusDot status='running' className='size-[18px]' />
              )}
              {status === 'upcoming' && (
                <StatusDot
                  status='number'
                  stepNumber={index + 1}
                  className='size-[18px] text-[13px]'
                />
              )}
              {/* the hidden bold copy keeps the label's width, so the steps
                  don't shift when the current one turns bold */}
              <span
                data-label={label}
                className='inline-flex flex-col after:invisible after:h-0 after:overflow-hidden after:font-semibold after:content-[attr(data-label)]'
              >
                {label}
              </span>
              {status === 'current' && (
                <motion.span
                  data-slot='stepper-line'
                  layoutId='stepper-line'
                  transition={LINE_SLIDE}
                  aria-hidden
                  className='absolute inset-x-0 -bottom-[15px] h-0.5 rounded-full bg-linear-to-r from-brand-1 via-brand-2 to-brand-3 shadow-(--nav-glow)'
                />
              )}
            </li>
          );
        })}
      </ol>
      <p className='text-xs font-medium text-foreground lg:hidden'>
        Step {step + 1} of {STEP_LABELS.length}
      </p>
      <div className='mt-1.5 h-1 w-[110px] overflow-hidden rounded-full bg-track lg:hidden'>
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
      className='sticky top-0 z-50 border-b border-border/60 bg-background sm:h-15'
    >
      <div className='flex items-center justify-between gap-4 px-4 py-3 sm:h-full sm:px-7 sm:py-0'>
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
