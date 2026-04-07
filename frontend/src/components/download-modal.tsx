'use client';

import { useState, useEffect, useCallback } from 'react';
import { useRouter } from 'next/navigation';
import { CircleCheckBig, FileSpreadsheet, Zap } from 'lucide-react';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { ProcessingSpinner } from '@/components/ui/processing-spinner';
import { cn } from '@/lib/utils';

interface DownloadModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  csvUrl: string | null;
  parquetUrl: string | null;
}

type ModalState = 'format' | 'downloading' | 'complete';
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
}: DownloadModalProps) {
  const router = useRouter();
  const [state, setState] = useState<ModalState>('format');
  const [selectedFormat, setSelectedFormat] = useState<Format | null>(null);
  const [stayOnPage, setStayOnPage] = useState(false);

  const triggerDownload = (url: string) => {
    const a = document.createElement('a');
    a.href = url;
    a.download = '';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
  };

  const handleSelect = (format: Format) => {
    setSelectedFormat(format);
    setState('downloading');

    const url = format === 'csv' ? csvUrl : parquetUrl;

    setTimeout(() => {
      if (url) triggerDownload(url);
      setState('complete');
    }, 2000);
  };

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
                <FileSpreadsheet className='h-10 w-10 text-primary' />
                <span className='text-sm font-semibold'>CSV</span>
              </button>
              <button
                type='button'
                onClick={() => handleSelect('parquet')}
                className='flex cursor-pointer flex-col items-center gap-2 rounded-lg border border-border bg-card px-4 py-10 transition-all hover:border-primary/30 hover:bg-primary/5'
              >
                <Zap className='h-10 w-10 text-primary' />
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
                  Your imputed dataset has been downloaded.
                </DialogDescription>
              </DialogHeader>
            </div>

            {/* DEV ONLY: Remove before production. When no URLs exist,
                replace this warning with proper error handling (e.g. retry,
                show error state, contact support). */}
            <div className='mb-3 rounded-lg border border-warning/30 bg-warning/10 px-4 py-2 text-center text-xs font-semibold text-warning'>
              DEV: download mocked — no file was downloaded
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
      </DialogContent>
    </Dialog>
  );
}
