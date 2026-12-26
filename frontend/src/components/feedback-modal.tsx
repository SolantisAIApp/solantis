'use client';

/*
  FeedbackModal — the dialog in which the user says how a run went. After
  Reject it asks what went wrong, with reasons to tick, and gives tips for
  the next run once it is sent. After the download it asks for a message
  and, for a reply, an email address. It never leaves the page on its own.
*/

import { useState } from 'react';
import { Check } from 'lucide-react';
import { z } from 'zod';
import { AnalyticsMask } from '@/components/analytics/analytics-mask';
import { NewRunButton } from '@/components/new-run-button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { cn } from '@/lib/utils';
import { postFeedback } from '@/lib/api/post-feedback';
import { track } from '@/lib/analytics/track';

// validation bounds — backend FeedbackPayload caps text at 2000
// chars (max_length=2000); the min char count only kicks in when
// the user submits without selecting any checkbox option
const MAX_TEXT_LEN = 2000;
const MIN_TEXT_LEN_WHEN_NO_OPTIONS = 3;
// the longest email address the backend takes
const MAX_EMAIL_LEN = 254;

type FeedbackKind = 'reject' | 'message';

const TEXTS: Record<
  FeedbackKind,
  { title: string; description: string; placeholder?: string; hint: string }
> = {
  reject: {
    title: 'What went wrong?',
    description: 'Tell us what to improve.',
    placeholder: 'Some values look wrong because',
    hint: 'Choose a reason or write a few words',
  },
  message: {
    title: 'How did it go?',
    description: 'Tell me what worked and what didn’t.',
    hint: 'Write a few words',
  },
};

interface FeedbackModalProps {
  kind: FeedbackKind;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  taskId: string;
  runId: string;
  confidenceThreshold: number;
}

type ModalState = 'form' | 'thankyou';

const FEEDBACK_OPTIONS = [
  'The filled values look incorrect',
  'Not enough values were filled',
  'Values filled but formatting is wrong',
  'Something else, add details below',
];

const RETRY_TIPS = [
  'Try with a smaller, focused target and source datasets.',
  'Align column names between your target and source.',
  'Validate that your source covers the missing values.',
  // TODO: re-enable once the dataset-relationship prompt input is shipped
  // 'Add a prompt describing how your datasets relate.',
];

export default function FeedbackModal({
  kind,
  open,
  onOpenChange,
  taskId,
  runId,
  confidenceThreshold,
}: FeedbackModalProps) {
  const [state, setState] = useState<ModalState>('form');
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [text, setText] = useState('');
  const [email, setEmail] = useState('');
  const [isEmailInvalid, setIsEmailInvalid] = useState(false);
  // in-flight + error state for the POST /persist-feedback call
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const isReject = kind === 'reject';
  const texts = TEXTS[kind];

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
    const replyTo = email.trim();
    if (replyTo && !z.email().safeParse(replyTo).success) {
      setIsEmailInvalid(true);
      return;
    }
    setIsSubmitting(true);
    setSubmitError(null);
    const run = { run_id: runId, task_id: taskId };
    const timestamp = new Date().toISOString();
    try {
      if (isReject) {
        await postFeedback({
          type: 'reject',
          ...run,
          selected: [...selected],
          text: text.trim(),
          confidence_threshold: confidenceThreshold,
          timestamp,
        });
        track('Result Rejected', { run_id: runId, reasons: [...selected] });
      } else {
        await postFeedback({
          type: 'message',
          ...run,
          text: text.trim(),
          email: replyTo || null,
          confidence_threshold: confidenceThreshold,
          timestamp,
        });
        track('Feedback Sent', { run_id: runId, wants_reply: replyTo !== '' });
      }
      // only advance to the thank-you state after S3 confirms write
      setState('thankyou');
    } catch {
      // stay on the form so selection + text are preserved for retry
      setSubmitError('The feedback was not saved. Please try again.');
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className='sm:max-w-[560px]'>
        {state === 'form' ? (
          <>
            <DialogHeader>
              <DialogTitle>{texts.title}</DialogTitle>
              <DialogDescription>{texts.description}</DialogDescription>
            </DialogHeader>

            {isReject && (
              <div
                role='group'
                aria-label='Reasons'
                className='mt-5 flex flex-col gap-1.5'
              >
                {FEEDBACK_OPTIONS.map((option) => {
                  const isSelected = selected.has(option);
                  return (
                    <button
                      key={option}
                      type='button'
                      role='checkbox'
                      aria-checked={isSelected}
                      onClick={() => toggleOption(option)}
                      className={cn(
                        'flex items-center gap-2 rounded-lg border px-3 py-2 text-left text-sm transition-colors duration-(--duration-fast)',
                        isSelected
                          ? 'border-primary bg-primary/10 font-semibold'
                          : 'border-border hover:bg-muted'
                      )}
                    >
                      <Check
                        aria-hidden
                        className={cn(
                          'size-3.5 shrink-0 text-brand-accent',
                          !isSelected && 'invisible'
                        )}
                      />
                      {option}
                    </button>
                  );
                })}
              </div>
            )}

            <AnalyticsMask>
              <Textarea
                aria-label={isReject ? 'Details' : 'Your feedback'}
                className='mt-4'
                value={text}
                onChange={(e) => setText(e.target.value)}
                placeholder={texts.placeholder}
                rows={isReject ? 3 : 5}
                maxLength={MAX_TEXT_LEN}
              />

              {!isReject && (
                <div className='mt-4 flex flex-col gap-2'>
                  <Label htmlFor='feedback-email'>
                    Your email, if you want a reply
                  </Label>
                  <Input
                    id='feedback-email'
                    type='email'
                    autoComplete='email'
                    value={email}
                    onChange={(e) => {
                      setEmail(e.target.value);
                      setIsEmailInvalid(false);
                    }}
                    maxLength={MAX_EMAIL_LEN}
                    aria-invalid={isEmailInvalid}
                    aria-describedby={
                      isEmailInvalid ? 'feedback-email-error' : undefined
                    }
                  />
                  {isEmailInvalid && (
                    <p
                      id='feedback-email-error'
                      role='alert'
                      className='text-sm text-destructive'
                    >
                      Enter a valid email address or leave it empty.
                    </p>
                  )}
                </div>
              )}
            </AnalyticsMask>

            {submitError && (
              <p role='alert' className='mt-3 text-sm text-destructive'>
                {submitError}
              </p>
            )}

            <DialogFooter className='flex-wrap'>
              {needsMoreInput && (
                <span className='mr-auto text-[13px] text-muted-foreground'>
                  {texts.hint}
                </span>
              )}
              <Button
                variant='outline'
                onClick={() => onOpenChange(false)}
                disabled={isSubmitting}
              >
                Cancel
              </Button>
              <Button
                onClick={handleSubmit}
                disabled={needsMoreInput || isSubmitting}
              >
                {isSubmitting ? (
                  <span className='counting-dots'>Sending</span>
                ) : (
                  'Send feedback'
                )}
              </Button>
            </DialogFooter>
          </>
        ) : (
          <>
            <DialogHeader>
              <DialogTitle>Thank you</DialogTitle>
              <DialogDescription>
                Your feedback helps Solantis improve future runs.
              </DialogDescription>
            </DialogHeader>

            {isReject && (
              <>
                <p className='mt-5 mb-2 text-sm font-semibold'>
                  Tips for your next run
                </p>
                <ul className='flex flex-col gap-1.5'>
                  {RETRY_TIPS.map((tip) => (
                    <li key={tip} className='flex items-start gap-2.5 text-sm'>
                      <Check
                        aria-hidden
                        className='mt-0.5 size-3.5 shrink-0 text-success'
                      />
                      {tip}
                    </li>
                  ))}
                </ul>
              </>
            )}

            <DialogFooter>
              <Button variant='outline' onClick={() => onOpenChange(false)}>
                Close
              </Button>
              <NewRunButton from='feedback' />
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
