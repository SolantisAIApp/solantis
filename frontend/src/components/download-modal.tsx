'use client';

/*
  DownloadModal — the format dialog of "Accept and download": Parquet or
  CSV, then Download. It asks the API for a new link to the file, without
  the fills below the chosen confidence. The button says "Downloading" with
  counting dots on click. A file that takes longer than 2 seconds to arrive
  fills the button from left to right with its percent. When it ends, the
  button says "Downloaded" and the caller shows the download page.
*/

import { useEffect, useRef, useState } from 'react';
import { Check, FileSpreadsheet, Zap } from 'lucide-react';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { downloadFile, type DownloadProgress } from '@/lib/api/download-file';
import { postFeedback } from '@/lib/api/post-feedback';
import { requestDownload } from '@/lib/api/request-download';
import { track } from '@/lib/analytics/track';
import { cn } from '@/lib/utils';

export type DownloadFormat = 'parquet' | 'csv';

// what the download page shows about the saved file
export interface DownloadedFile {
  format: DownloadFormat;
  fileName: string;
  sizeBytes: number;
  filledCount: number;
}

// a faster download shows no percent, so the button doesn't flash
const COUNT_AFTER_MS = 2000;
// how long the button says "Downloaded" before the download page shows
const DOWNLOADED_HOLD_MS = 800;

const FORMATS: {
  format: DownloadFormat;
  label: string;
  hint: string;
  icon: typeof Zap;
}[] = [
  {
    format: 'parquet',
    label: 'Parquet',
    hint: 'Smaller, keeps column types',
    icon: Zap,
  },
  {
    format: 'csv',
    label: 'CSV',
    hint: 'Opens in any spreadsheet',
    icon: FileSpreadsheet,
  },
];

type DownloadState = 'choose' | 'downloading' | 'downloaded' | 'error';

interface DownloadModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onDownloaded: (file: DownloadedFile) => void;
  runId: string;
  taskId: string;
  confidenceThreshold: number;
  // the filled values of the whole dataset, before any filter
  totalFilled: number;
}

function readButtonLabel(
  state: DownloadState,
  isCounting: boolean,
  progress: DownloadProgress
): React.ReactNode {
  let label: React.ReactNode = 'Download';
  if (state === 'downloaded') {
    label = (
      <>
        Downloaded <Check aria-hidden className='size-4' />
      </>
    );
  } else if (state === 'downloading') {
    label =
      isCounting && progress !== null ? (
        `Downloading ${Math.round(progress * 100)}%`
      ) : (
        <span className='counting-dots'>Downloading</span>
      );
  }
  return label;
}

export default function DownloadModal({
  open,
  onOpenChange,
  onDownloaded,
  runId,
  taskId,
  confidenceThreshold,
  totalFilled,
}: DownloadModalProps) {
  const [format, setFormat] = useState<DownloadFormat>('parquet');
  const [state, setState] = useState<DownloadState>('choose');
  const [progress, setProgress] = useState<DownloadProgress>(0);
  const [isCounting, setIsCounting] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const timersRef = useRef<number[]>([]);

  useEffect(() => {
    const timers = timersRef.current;
    return () => timers.forEach((timer) => window.clearTimeout(timer));
  }, []);

  const isBusy = state === 'downloading' || state === 'downloaded';

  const startDownload = async () => {
    const fileName = `filled_dataset.${format}`;
    setErrorMessage(null);
    // no percent while the API prepares the file
    setProgress(null);
    setIsCounting(false);
    setState('downloading');
    let countTimer: number | undefined;

    try {
      const reply = await requestDownload(runId, {
        min_confidence: confidenceThreshold,
        format,
      });
      const filledCount = reply.filled_count ?? totalFilled;
      // a file without any filled value is never saved
      if (filledCount === 0 && totalFilled > 0) {
        const percent = Math.round(confidenceThreshold * 100);
        throw new Error(
          `No filled value reaches ${percent}% confidence. Move the slider to a lower value to download.`
        );
      }
      // starts with the file and not on click, so a small file that took
      // long to prepare doesn't flash its percent at the end
      countTimer = window.setTimeout(() => setIsCounting(true), COUNT_AFTER_MS);
      timersRef.current.push(countTimer);
      const sizeBytes = await downloadFile(
        reply.download_url,
        fileName,
        setProgress
      );
      window.clearTimeout(countTimer);
      track('Dataset Downloaded', {
        run_id: runId,
        format,
        confidence_threshold: confidenceThreshold,
      });
      // the download is the only sign the user accepted the result; not
      // awaited and its failure ignored, so the user never waits or sees it
      postFeedback({
        type: 'download',
        run_id: runId,
        task_id: taskId,
        format,
        confidence_threshold: confidenceThreshold,
        timestamp: new Date().toISOString(),
      }).catch(() => {});
      setState('downloaded');
      timersRef.current.push(
        window.setTimeout(
          () => onDownloaded({ format, fileName, sizeBytes, filledCount }),
          DOWNLOADED_HOLD_MS
        )
      );
    } catch (err) {
      window.clearTimeout(countTimer);
      track('Download Failed', { run_id: runId, format });
      setErrorMessage((err as Error).message);
      setState('error');
    }
  };

  const showFill = state === 'downloading' && isCounting && progress !== null;

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!isBusy) onOpenChange(nextOpen);
      }}
    >
      <DialogContent>
        <DialogHeader>
          <DialogTitle>
            {state === 'error'
              ? 'The download did not work'
              : 'Download your filled dataset'}
          </DialogTitle>
          <DialogDescription>
            {state === 'error'
              ? (errorMessage ?? 'Something went wrong.')
              : 'Choose a format.'}
          </DialogDescription>
        </DialogHeader>

        <div
          role='radiogroup'
          aria-label='Format'
          className='mt-5 grid grid-cols-2 gap-3'
        >
          {FORMATS.map(({ format: tileFormat, label, hint, icon: Icon }) => {
            const isChosen = format === tileFormat;
            return (
              <button
                key={tileFormat}
                type='button'
                role='radio'
                aria-checked={isChosen}
                disabled={isBusy}
                onClick={() => setFormat(tileFormat)}
                className={cn(
                  'flex flex-col items-start gap-1 rounded-xl border p-4 text-left transition-colors duration-(--duration-fast) disabled:cursor-default',
                  isChosen
                    ? 'border-primary bg-primary/10'
                    : 'border-border hover:bg-muted'
                )}
              >
                <Icon aria-hidden className='mb-1 size-5 text-brand-accent' />
                <span className='text-sm font-semibold'>{label}</span>
                <span className='text-xs text-muted-foreground'>{hint}</span>
              </button>
            );
          })}
        </div>

        <DialogFooter>
          <Button
            variant='outline'
            disabled={isBusy}
            onClick={() => onOpenChange(false)}
          >
            Cancel
          </Button>
          <Button
            className='relative min-w-[168px] overflow-hidden aria-disabled:cursor-default'
            aria-disabled={isBusy}
            onClick={() => {
              if (!isBusy) startDownload();
            }}
          >
            {showFill && (
              <span
                aria-hidden
                className='absolute inset-y-0 left-0 bg-primary-foreground/20 transition-[width] duration-600 ease-out motion-reduce:transition-none'
                style={{ width: `${Math.round((progress ?? 0) * 100)}%` }}
              />
            )}
            <span className='relative inline-flex items-center gap-1.5'>
              {readButtonLabel(state, isCounting, progress)}
            </span>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
