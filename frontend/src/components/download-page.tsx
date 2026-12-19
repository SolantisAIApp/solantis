'use client';

/*
  DownloadPage — shown in place of the result once the filled dataset is
  saved: the file's name, how many values were filled and its size, and
  the way to a new run. It never leaves the page on its own.
*/

import Link from 'next/link';
import { Check } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { GlowCard } from '@/components/ui/glow-card';
import { PageActions, PageFrame } from '@/components/ui/page-frame';
import type { DownloadedFile } from '@/components/download-modal';
import { formatCount, formatFileSize } from '@/lib/utils';

const FORMAT_NAMES = { parquet: 'Parquet', csv: 'CSV' } as const;

interface DownloadPageProps {
  file: DownloadedFile;
  filledCount: number;
}

export function DownloadPage({ file, filledCount }: DownloadPageProps) {
  return (
    <PageFrame
      title='Your filled dataset'
      description={`Downloaded as ${FORMAT_NAMES[file.format]}.`}
    >
      <GlowCard className='mt-6 flex items-center gap-3.5'>
        <span className='grid size-9 shrink-0 place-items-center rounded-full bg-success/15 text-success'>
          <Check aria-hidden className='size-5' />
        </span>
        <div className='min-w-0'>
          <p className='truncate font-mono text-sm font-semibold'>
            {file.fileName}
          </p>
          <p className='text-[13px] text-muted-foreground'>
            {formatCount(filledCount)} values filled ·{' '}
            {formatFileSize(file.sizeBytes)}
          </p>
        </div>
      </GlowCard>
      <PageActions>
        <Button asChild size='lg' className='text-[15px]'>
          <Link href='/'>Fill another dataset</Link>
        </Button>
      </PageActions>
    </PageFrame>
  );
}
