'use client';

import { useState, useEffect, useCallback } from 'react';
import { useRouter } from 'next/navigation';
import { Check, Loader2, RotateCcw, Heart } from 'lucide-react';
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/components/ui/tooltip';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { cn } from '@/lib/utils';
import { postFeedback } from '@/lib/api/post-feedback';
import { track } from '@/lib/analytics/track';

// validation bounds — backend FeedbackPayload caps text at 2000
// chars (max_length=2000); the min char count only kicks in when
// the user submits without selecting any checkbox option
const MAX_TEXT_LEN = 2000;
const MIN_TEXT_LEN_WHEN_NO_OPTIONS = 3;

interface FeedbackRejectModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  taskId: string;
  runId: string;
  confidenceThreshold: number;
  mode?: 'sample_review' | 'full_review';
}

type ModalState = 'form' | 'retry' | 'thankyou';

const SAMPLE_FEEDBACK_OPTIONS = [
  'The imputed values look incorrect',
  'Not enough values were filled',
  'Values filled but formatting is wrong',
  'Something else (add details below)',
];

const FULL_REVIEW_FEEDBACK_OPTIONS = [
  'Unexpected values appeared in rows not in the sample',
  'Too many cells were left empty at this confidence level',
  'Data types or formatting issues in imputed values',
  'Something else (add details below)',
];

const RETRY_TIPS = [
  'Try with a smaller, focused target and source datasets.',
  'Align column names between your target and source.',
  'Validate that your source covers the missing values.',
  // TODO: re-enable once the dataset-relationship prompt input is shipped
  // 'Add a prompt describing how your datasets relate.',
];

/* ── Tips list ─────────────────────────────────────────────── */

function TipsList() {
  return (
    <div className='mt-4'>
      <p className='mb-2 text-sm font-semibold text-muted-foreground'>
        Tips for your next run
      </p>
      <ul className='flex flex-col gap-1.5'>
        {RETRY_TIPS.map((tip) => (
          <li
            key={tip}
            className='flex items-start gap-2.5 rounded-lg border border-border bg-muted/30 px-3 py-2.5'
          >
            <Check className='mt-0.5 h-3.5 w-3.5 shrink-0 text-success' />
            <span className='text-sm text-muted-foreground'>{tip}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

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
          className='text-success hover:text-success hover:bg-success/10'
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

export default function FeedbackRejectModal({
  open,
  onOpenChange,
  taskId,
  runId,
  confidenceThreshold,
  mode = 'sample_review',
}: FeedbackRejectModalProps) {
  const router = useRouter();
  const feedbackOptions =
    mode === 'full_review'
      ? FULL_REVIEW_FEEDBACK_OPTIONS
      : SAMPLE_FEEDBACK_OPTIONS;
  const [state, setState] = useState<ModalState>('form');
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [text, setText] = useState('');
  const [stayOnPage, setStayOnPage] = useState(false);
  // in-flight + error state for the POST /persist-feedback call
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const toggleOption = (option: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(option)) next.delete(option);
      else next.add(option);
      return next;
    });
  };

  // require either a selected option or 3+ chars of text
  const needsMoreInput =
    selected.size === 0 && text.trim().length < MIN_TEXT_LEN_WHEN_NO_OPTIONS;

  const handleSubmit = async () => {
    // disable Submit and clear any previous error before posting
    setIsSubmitting(true);
    setSubmitError(null);
    try {
      await postFeedback({
        type: 'reject',
        run_id: runId,
        task_id: taskId,
        // map UI vocab to backend graph_mode vocab
        mode: mode === 'full_review' ? 'full' : 'sample',
        selected: [...selected],
        // strip leading/trailing whitespace before sending
        text: text.trim(),
        confidence_threshold: confidenceThreshold,
        timestamp: new Date().toISOString(),
      });
      track(
        mode === 'full_review' ? 'Full Result Rejected' : 'Sample Rejected'
      );
      // only advance to the thank-you state after S3 confirms write
      setState('thankyou');
    } catch {
      // stay on the form so selection + text are preserved for retry
      setSubmitError("Couldn't save feedback. Try again.");
    } finally {
      // always re-enable Submit, success or failure
      setIsSubmitting(false);
    }
  };

  const goHome = useCallback(() => {
    router.push('/');
  }, [router]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {/* fixed min-h keeps all three states at the same dialog height
          so the box doesn't jump on transition; per-state wrappers
          handle vertical layout (form centered, retry/thank-you push
          their footer to the bottom); sm:max-w-3xl widens past
          the shadcn default */}
      <DialogContent className='flex min-h-[600px] flex-col pb-10 sm:max-w-3xl'>
        {/* ── Form state ────────────────────────────────── */}
        {state === 'form' && (
          // same two-section layout as retry/thank-you so the footer
          // sits at the same vertical position across all states
          <div className='flex flex-1 flex-col'>
            {/* form content centered in its share of the space */}
            <div className='flex flex-1 flex-col justify-center'>
              <DialogHeader>
                <DialogTitle>What went wrong?</DialogTitle>
                <DialogDescription>
                  Your feedback helps Solantis improve future runs.
                </DialogDescription>
              </DialogHeader>

              <div className='mt-4 flex flex-col gap-1.5'>
                {feedbackOptions.map((option) => {
                  const isSelected = selected.has(option);
                  return (
                    <button
                      key={option}
                      type='button'
                      onClick={() => toggleOption(option)}
                      className={cn(
                        'cursor-pointer rounded-lg border px-3 py-2 text-left text-[13px] transition-all',
                        isSelected
                          ? 'border-primary/30 bg-primary/8 font-semibold text-primary'
                          : 'border-border bg-card text-muted-foreground hover:bg-muted'
                      )}
                    >
                      {isSelected && (
                        <Check className='mr-1.5 inline h-3.5 w-3.5' />
                      )}
                      {option}
                    </button>
                  );
                })}
              </div>

              <div className='mt-6'>
                <p className='mb-1.5 text-xs text-muted-foreground'>
                  The more specific, the better — but anything helps.
                </p>
                <Textarea
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  placeholder='e.g. Some values seem incorrect because... / I noticed that...'
                  rows={3}
                  maxLength={MAX_TEXT_LEN}
                />
                <div className='mt-1 text-right font-mono text-[10px] text-muted-foreground'>
                  {text.length}/{MAX_TEXT_LEN}
                </div>
              </div>

              {/* shown on persistFeedback failure; the form below
                  stays mounted so retry is one click away */}
              {submitError && (
                <div className='mt-3 rounded border border-destructive/20 bg-destructive/10 px-3 py-2 text-sm text-destructive'>
                  {submitError}
                </div>
              )}
            </div>

            {/* footer pinned to the bottom — matches retry/thank-you */}
            <DialogFooter className='border-t border-border pt-4'>
              <Button
                variant='ghost'
                onClick={() => setState('retry')}
                disabled={isSubmitting}
              >
                Skip Feedback
              </Button>
              <TooltipProvider>
                <Tooltip>
                  <TooltipTrigger asChild>
                    <span tabIndex={0}>
                      <Button
                        variant='success'
                        onClick={handleSubmit}
                        disabled={needsMoreInput || isSubmitting}
                      >
                        {/* always render an icon slot to keep the
                            button width stable when toggling state */}
                        {isSubmitting ? (
                          <Loader2 className='size-4 animate-spin' />
                        ) : (
                          <Check className='size-4' />
                        )}
                        Submit
                      </Button>
                    </span>
                  </TooltipTrigger>
                  {needsMoreInput && (
                    <TooltipContent>
                      Select an option or add at least{' '}
                      {MIN_TEXT_LEN_WHEN_NO_OPTIONS} characters of feedback
                    </TooltipContent>
                  )}
                </Tooltip>
              </TooltipProvider>
            </DialogFooter>
          </div>
        )}

        {/* ── Retry state ───────────────────────────────── */}
        {state === 'retry' && (
          <div className='flex flex-1 flex-col'>
            {/* header + tips centered in their share of the space */}
            <div className='flex flex-1 flex-col justify-center'>
              <DialogHeader>
                <div className='flex items-center gap-2'>
                  <RotateCcw className='h-5 w-5 text-foreground' />
                  <DialogTitle>Retry?</DialogTitle>
                </div>
              </DialogHeader>

              <TipsList />
            </div>

            {/* footer pinned to the bottom */}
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
          </div>
        )}

        {/* ── Thank you state ───────────────────────────── */}
        {state === 'thankyou' && (
          <div className='flex flex-1 flex-col'>
            {/* header + tips centered in their share of the space */}
            <div className='flex flex-1 flex-col justify-center'>
              <DialogHeader>
                <div className='flex items-center gap-2'>
                  <Heart className='h-5 w-5 text-primary' />
                  <DialogTitle>Thank you!</DialogTitle>
                </div>
                <DialogDescription>
                  Your feedback means a lot! This helps Solantis learn and
                  improve for future runs.
                </DialogDescription>
              </DialogHeader>

              <TipsList />
            </div>

            {/* footer pinned to the bottom */}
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
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
