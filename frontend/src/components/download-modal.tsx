'use client';

import { useState, useEffect, useCallback } from 'react';
import { useRouter } from 'next/navigation';
import {
  AlertCircle,
  CircleCheckBig,
  FileSpreadsheet,
  Zap,
} from 'lucide-react';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from '@/components/ui/dialog';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { ProcessingSpinner } from '@/components/ui/processing-spinner';
import { downloadFile } from '@/lib/api/download-file';
import { postFeedback } from '@/lib/api/post-feedback';
import { track } from '@/lib/analytics/track';
import { cn } from '@/lib/utils';

interface DownloadModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  csvUrl: string | null;
  parquetUrl: string | null;
  runId: string;
  taskId: string;
  confidenceThreshold: number;
}

type ModalState = 'format' | 'downloading' | 'complete' | 'error';
type Format = 'csv' | 'parquet';

/* ── Countdown footer ──────────────────────────────────────── */

function RedirectFooter({
  seconds,
  onStay,
  onGo,
}: {
  seconds: number;
  onStay: () => void;
  onGo: () => void;
}) {
  const [count, setCount] = useState(seconds);

  useEffect(() => {
    setCount(seconds);
  }, [seconds]);

  useEffect(() => {
    if (count <= 0) {
      onGo();
      return;
    }
    const timer = setTimeout(() => setCount((c) => c - 1), 1000);
    return () => clearTimeout(timer);
  }, [count, onGo]);

  return (
    <div className='flex items-center justify-between border-t border-border pt-4'>
      <span className='font-mono text-xs font-semibold text-destructive'>
        Redirecting in {count}s
      </span>
      <div className='flex gap-2.5'>
        <Button
          variant='ghost'
          size='sm'
          className='text-success hover:bg-success/10 hover:text-success'
          onClick={onStay}
        >
          Stay on page
        </Button>
        <Button size='sm' onClick={onGo}>
          Go to upload
        </Button>
      </div>
    </div>
  );
}

/* ── Main modal ────────────────────────────────────────────── */

export default function DownloadModal({
  open,
  onOpenChange,
  csvUrl,
  parquetUrl,
  runId,
  taskId,
  confidenceThreshold,
}: DownloadModalProps) {
  const router = useRouter();
  const [state, setState] = useState<ModalState>('format');
  const [selectedFormat, setSelectedFormat] = useState<Format | null>(null);
  const [stayOnPage, setStayOnPage] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const handleSelect = useCallback(
    async (format: Format) => {
      // pick the matching presigned URL; bail with an error if it
      // wasn't provided (only happens on a malformed FullRunResult)
      const url = format === 'csv' ? csvUrl : parquetUrl;
      if (!url) {
        setSelectedFormat(format);
        setErrorMessage('Download link is unavailable for this run.');
        setState('error');
        return;
      }

      setSelectedFormat(format);
      setErrorMessage(null);
      setState('downloading');

      // fetch + Blob via shared helper; existing per-card spinner
      // handles the loading affordance, no progress bar needed
      try {
        await downloadFile(url, `filled_dataset.${format}`);
        track('Dataset Downloaded', { format });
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
        setState('complete');
      } catch (err) {
        setErrorMessage((err as Error).message);
        setState('error');
      }
    },
    [csvUrl, parquetUrl, runId, taskId, confidenceThreshold]
  );

  const goHome = useCallback(() => {
    router.push('/');
  }, [router]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        {/* ── Format selection ──────────────────────────── */}
        {state === 'format' && (
          <>
            <DialogHeader>
              <DialogTitle>Select download format</DialogTitle>
            </DialogHeader>

            <div className='mt-4 grid grid-cols-2 gap-3'>
              <button
                type='button'
                onClick={() => handleSelect('csv')}
                className='flex cursor-pointer flex-col items-center gap-2 rounded-lg border border-border bg-card px-4 py-10 transition-all hover:border-primary/30 hover:bg-primary/5'
              >
                <FileSpreadsheet className='h-10 w-10 text-brand-accent' />
                <span className='text-sm font-semibold'>CSV</span>
              </button>
              <button
                type='button'
                onClick={() => handleSelect('parquet')}
                className='flex cursor-pointer flex-col items-center gap-2 rounded-lg border border-border bg-card px-4 py-10 transition-all hover:border-primary/30 hover:bg-primary/5'
              >
                <Zap className='h-10 w-10 text-brand-accent' />
                <span className='text-sm font-semibold'>Parquet</span>
              </button>
            </div>

            <DialogFooter className='mt-5'>
              <Button variant='ghost' onClick={() => onOpenChange(false)}>
                Cancel
              </Button>
            </DialogFooter>
          </>
        )}

        {/* ── Downloading ───────────────────────────────── */}
        {state === 'downloading' && (
          <>
            <DialogHeader>
              <DialogTitle>Select download format</DialogTitle>
            </DialogHeader>

            <div className='mt-4 grid grid-cols-2 gap-3'>
              <div
                className={cn(
                  'flex flex-col items-center gap-2 rounded-lg border px-4 py-10',
                  selectedFormat === 'csv'
                    ? 'border-primary/30 bg-primary/5'
                    : 'border-border bg-card opacity-40'
                )}
              >
                {selectedFormat === 'csv' ? (
                  <ProcessingSpinner size='sm' />
                ) : (
                  <FileSpreadsheet className='h-10 w-10 text-muted-foreground' />
                )}
                <span className='text-sm font-semibold'>CSV</span>
              </div>
              <div
                className={cn(
                  'flex flex-col items-center gap-2 rounded-lg border px-4 py-10',
                  selectedFormat === 'parquet'
                    ? 'border-primary/30 bg-primary/5'
                    : 'border-border bg-card opacity-40'
                )}
              >
                {selectedFormat === 'parquet' ? (
                  <ProcessingSpinner size='sm' />
                ) : (
                  <Zap className='h-10 w-10 text-muted-foreground' />
                )}
                <span className='text-sm font-semibold'>Parquet</span>
              </div>
            </div>

            <DialogFooter className='mt-5'>
              <Button variant='ghost' disabled>
                Cancel
              </Button>
            </DialogFooter>
          </>
        )}

        {/* ── Download complete ─────────────────────────── */}
        {state === 'complete' && (
          <>
            <div className='flex flex-col items-center gap-3 py-10'>
              <CircleCheckBig className='h-12 w-12 text-success' />
              <DialogHeader className='items-center'>
                <DialogTitle>Download complete</DialogTitle>
                <DialogDescription>
                  Your filled dataset has been downloaded.
                </DialogDescription>
              </DialogHeader>
            </div>

            <div>
              {!stayOnPage ? (
                <RedirectFooter
                  seconds={15}
                  onStay={() => setStayOnPage(true)}
                  onGo={goHome}
                />
              ) : (
                <DialogFooter className='border-t border-border pt-4'>
                  <Button onClick={goHome}>Go to upload</Button>
                </DialogFooter>
              )}
            </div>
          </>
        )}

        {/* ── Error ─────────────────────────────────────── */}
        {state === 'error' && (
          <>
            <DialogHeader>
              <DialogTitle>Download failed</DialogTitle>
            </DialogHeader>

            <Alert variant='destructive' className='mt-4'>
              <AlertCircle className='h-4 w-4' />
              <AlertTitle>We couldn&apos;t download your file</AlertTitle>
              <AlertDescription>
                {errorMessage ?? 'An unexpected error occurred.'}
              </AlertDescription>
            </Alert>

            <DialogFooter className='mt-5'>
              <Button variant='ghost' onClick={() => onOpenChange(false)}>
                Cancel
              </Button>
              <Button
                onClick={() => {
                  if (selectedFormat) handleSelect(selectedFormat);
                }}
                disabled={!selectedFormat}
              >
                Retry
              </Button>
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
