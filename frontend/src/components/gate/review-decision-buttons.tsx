'use client';

/*
  ReviewDecisionButtons — the two buttons of a review_decision gate field:
  Request changes, then Approve as the main action on the right.
*/

import { Button } from '@/components/ui/button';
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/components/ui/tooltip';

interface ReviewDecisionButtonsProps {
  // the field's label, read by screen readers for the button group
  label: string;
  // true while the reply is being sent, which disables both buttons
  sending: boolean;
  onApprove: () => void;
}

export function ReviewDecisionButtons({
  label,
  sending,
  onApprove,
}: ReviewDecisionButtonsProps) {
  return (
    <div
      role='group'
      aria-label={label}
      className='flex w-full gap-2 *:flex-1 sm:w-auto sm:gap-3 sm:*:flex-none'
    >
      {/* TODO(#339): send the revise decision with the user's feedback */}
      <TooltipProvider>
        <Tooltip>
          {/* a disabled button gets no pointer events, so the tooltip
              listens on a wrapper around it; a feature that is coming soon
              says so in the tooltip only */}
          <TooltipTrigger asChild>
            <span tabIndex={0} className='inline-flex rounded-lg'>
              <Button
                variant='outline'
                size='lg'
                disabled
                className='w-full min-w-[132px] text-[15px]'
              >
                Request changes
              </Button>
            </span>
          </TooltipTrigger>
          <TooltipContent>Coming soon</TooltipContent>
        </Tooltip>
      </TooltipProvider>
      <Button
        size='lg'
        className='min-w-[132px] text-[15px]'
        onClick={onApprove}
        disabled={sending}
      >
        Approve
      </Button>
    </div>
  );
}
