'use client';

import Image from 'next/image';
import Link from 'next/link';
import { motion } from 'framer-motion';
import { useStep } from '@/components/providers/step-provider';
import HeaderMenu from '@/components/header-menu';

const steps = [
  'Upload',
  'Processing',
  'Sample Review',
  'Processing',
  'Full Review',
  'Download',
];

const Navbar = () => {
  const { step } = useStep();

  return (
    <header className='sticky top-0 z-50 border-b border-border bg-card'>
      <div className='flex items-center justify-between px-4 py-3 sm:px-7 sm:py-3.5'>
        <Link
          href='/'
          aria-label='Solantis home'
          className='flex items-center gap-2.5 transition-opacity hover:opacity-80'
        >
          <Image
            src='/icon.png'
            alt='Solantis'
            width={28}
            height={28}
            className='h-7 w-7 drop-shadow-[0_1px_3px_oklch(0.5_0.12_274)] sm:h-8 sm:w-8'
          />
          <span className='font-heading text-base font-bold text-foreground sm:text-[17px]'>
            Solantis
          </span>
        </Link>

        {/* Desktop stepper */}
        <nav className='hidden items-center gap-2 lg:flex'>
          {steps.map((label, i) => {
            const isActive = i <= step;
            const isCurrent = i === step;

            return (
              <div key={`${label}-${i}`} className='flex items-center gap-2'>
                {i > 0 && (
                  <div
                    className={`h-px w-5 transition-colors duration-300 ${
                      isActive ? 'bg-primary' : 'bg-border'
                    }`}
                  />
                )}
                <span
                  className={`text-[13px] transition-colors duration-300 ${
                    isCurrent
                      ? 'font-bold text-primary'
                      : isActive
                        ? 'font-medium text-muted-foreground'
                        : 'font-medium text-muted-foreground/50'
                  }`}
                >
                  {label}
                </span>
              </div>
            );
          })}
        </nav>

        {/* Mobile step indicator */}
        <span className='text-xs font-semibold text-primary lg:hidden'>
          {steps[step]}{' '}
          <span className='font-medium text-muted-foreground'>
            ({step + 1} of {steps.length})
          </span>
        </span>

        <HeaderMenu />
      </div>

      {/* Mobile progress bar */}
      <div className='absolute bottom-0 left-0 h-0.5 w-full bg-border lg:hidden'>
        <motion.div
          className='h-full bg-primary'
          initial={false}
          animate={{ width: `${((step + 1) / steps.length) * 100}%` }}
          transition={{ type: 'spring', stiffness: 300, damping: 30 }}
        />
      </div>
    </header>
  );
};

export default Navbar;
