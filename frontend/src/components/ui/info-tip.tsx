'use client';

/*
  InfoTip — an info icon that shows a short text on hover, focus or tap. A
  tap keeps it open, since a tooltip closes on a click of its trigger, and
  a tap anywhere else closes it.
*/

import { useState } from 'react';
import { Info } from 'lucide-react';
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/components/ui/tooltip';

interface InfoTipProps {
  text: string;
  // the icon's name for screen readers, the text itself by default
  label?: string;
  className: string;
}

export function InfoTip({ text, label = text, className }: InfoTipProps) {
  const [isOpen, setIsOpen] = useState(false);
  return (
    <TooltipProvider>
      <Tooltip open={isOpen} onOpenChange={setIsOpen}>
        <TooltipTrigger asChild>
          <Info
            role='img'
            tabIndex={0}
            aria-label={label}
            className={className}
            onClick={(event) => {
              event.preventDefault();
              setIsOpen(true);
            }}
          />
        </TooltipTrigger>
        <TooltipContent className='max-w-60'>{text}</TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}
