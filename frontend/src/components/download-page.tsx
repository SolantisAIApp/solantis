'use client';

/*
  DownloadPage — shown in place of the result once the filled dataset is
  saved: the file's name, how many values were filled and its size, the
  way to a new run, and two ways to say how it went, in writing or in a
  call. It never leaves the page on its own.
*/

import { useState } from 'react';
import { Check } from 'lucide-react';
import { TrackedLink } from '@/components/analytics/tracked-link';
import FeedbackModal from '@/components/feedback-modal';
import { NewRunButton } from '@/components/new-run-button';
import { Button } from '@/components/ui/button';
import { GlowCard } from '@/components/ui/glow-card';
import { PageActions, PageFrame } from '@/components/ui/page-frame';
import type { DownloadedFile } from '@/components/download-modal';
import { BOOKING_URL } from '@/lib/site/site-config';
import { formatCount, formatFileSize } from '@/lib/utils';

const FORMAT_NAMES = { parquet: 'Parquet', csv: 'CSV' } as const;

interface DownloadPageProps {
  file: DownloadedFile;
  taskId: string;
  runId: string;
  confidenceThreshold: number;
}

export function DownloadPage({
  file,
  taskId,
  runId,
  confidenceThreshold,
}: DownloadPageProps) {
  const [feedbackOpen, setFeedbackOpen] = useState(false);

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
            {formatCount(file.filledCount)} values filled ·{' '}
            {formatFileSize(file.sizeBytes)}
          </p>
        </div>
      </GlowCard>
      <PageActions>
        <Button asChild variant='ghost' size='lg' className='text-[15px]'>
          <TrackedLink
            href={BOOKING_URL}
            target='_blank'
            rel='noopener noreferrer'
            event='Book Call Clicked'
            eventProps={{ placement: 'download' }}
          >
            Book a call
          </TrackedLink>
        </Button>
        <Button
          variant='outline'
          size='lg'
          className='text-[15px]'
          onClick={() => setFeedbackOpen(true)}
        >
          Give feedback
        </Button>
        <NewRunButton from='download' size='lg' className='text-[15px]' />
      </PageActions>
      {feedbackOpen && (
        <FeedbackModal
          kind='message'
          open={feedbackOpen}
          onOpenChange={setFeedbackOpen}
          taskId={taskId}
          runId={runId}
          confidenceThreshold={confidenceThreshold}
        />
      )}
    </PageFrame>
  );
}
