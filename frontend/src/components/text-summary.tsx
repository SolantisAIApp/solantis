'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { ChevronRight } from 'lucide-react';
import { cn } from '@/lib/utils';

interface TextSummaryProps {
  markdown: string;
}

const SUMMARY_HEADING_RE = /^(?:#{1,3}\s+summary|\*\*summary\*\*)\s*\n*/i;

const markdownComponents = {
  p: ({ children }: { children?: React.ReactNode }) => (
    <p className='text-xs leading-relaxed text-muted-foreground sm:text-[13px]'>
      {children}
    </p>
  ),
  strong: ({ children }: { children?: React.ReactNode }) => (
    <strong className='font-semibold text-foreground'>{children}</strong>
  ),
  code: ({ children }: { children?: React.ReactNode }) => (
    <code className='rounded bg-muted px-1.5 py-0.5 font-mono text-xs text-primary'>
      {children}
    </code>
  ),
  h1: ({ children }: { children?: React.ReactNode }) => (
    <h1 className='mb-2 text-lg font-bold text-foreground'>{children}</h1>
  ),
  h2: ({ children }: { children?: React.ReactNode }) => (
    <h2 className='mb-2 text-base font-bold text-foreground'>{children}</h2>
  ),
  h3: ({ children }: { children?: React.ReactNode }) => (
    <h3 className='mb-1 text-sm font-bold text-foreground'>{children}</h3>
  ),
  ul: ({ children }: { children?: React.ReactNode }) => (
    <ul className='list-disc pl-4 text-xs text-muted-foreground sm:text-[13px]'>
      {children}
    </ul>
  ),
  ol: ({ children }: { children?: React.ReactNode }) => (
    <ol className='list-decimal pl-4 text-xs text-muted-foreground sm:text-[13px]'>
      {children}
    </ol>
  ),
  li: ({ children }: { children?: React.ReactNode }) => (
    <li className='mb-1'>{children}</li>
  ),
};

const TextSummary = ({ markdown }: TextSummaryProps) => {
  const [isOpen, setIsOpen] = useState(false);
  const [hasOverflow, setHasOverflow] = useState(false);
  const contentRef = useRef<HTMLDivElement>(null);

  const cleanMarkdown = useMemo(
    () => markdown.replace(SUMMARY_HEADING_RE, ''),
    [markdown]
  );

  useEffect(() => {
    const el = contentRef.current;
    if (!el) return;

    const check = () => setHasOverflow(el.scrollHeight > el.clientHeight + 1);

    check();
    window.addEventListener('resize', check);
    return () => window.removeEventListener('resize', check);
  }, [cleanMarkdown]);

  return (
    <div className='rounded-lg border border-border bg-card p-3 sm:p-4'>
      <div className='relative'>
        <div
          ref={contentRef}
          className={cn(
            'overflow-hidden transition-[max-height] duration-300 ease-in-out',
            isOpen ? 'max-h-[4000px]' : 'max-h-[3.5rem]'
          )}
        >
          <ReactMarkdown
            remarkPlugins={[remarkGfm]}
            components={markdownComponents}
          >
            {cleanMarkdown}
          </ReactMarkdown>
        </div>

        {!isOpen && hasOverflow && (
          <div className='pointer-events-none absolute inset-x-0 bottom-0 h-8 bg-gradient-to-t from-card to-transparent' />
        )}
      </div>

      {(hasOverflow || isOpen) && (
        <button
          type='button'
          onClick={() => setIsOpen((o) => !o)}
          className='mt-2 flex items-center gap-1 text-xs text-primary hover:underline'
        >
          <ChevronRight
            className={cn(
              'h-3 w-3 transition-transform duration-150',
              isOpen && 'rotate-90'
            )}
          />
          {isOpen ? 'Show less' : 'Show more'}
        </button>
      )}
    </div>
  );
};

export default TextSummary;
