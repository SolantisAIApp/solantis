'use client';

import { Children, type ReactNode } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Badge } from '@/components/ui/badge';
import { ExpandableSection } from '@/components/ui/expandable-section';

interface TextSummaryProps {
  markdown: string;
}

// the markers the summary puts at the end of a step title, and the tag the
// page shows for each
const STATUS_TAGS: Record<string, string> = {
  '[Failed]': 'Failed',
  "[Didn't run]": "Didn't run",
};

/** Split a step title's status marker off into a tag. */
const renderTitle = (children: ReactNode) => {
  const parts = Children.toArray(children);
  const last = parts[parts.length - 1];
  if (typeof last !== 'string') return children;
  const marker = Object.keys(STATUS_TAGS).find((tag) => last.endsWith(tag));
  if (!marker) return children;
  return (
    <>
      {parts.slice(0, -1)}
      {last.slice(0, -marker.length).trimEnd()}
      <Badge variant='tag' className='ml-2 align-[1px]'>
        {STATUS_TAGS[marker]}
      </Badge>
    </>
  );
};

/** Plain text of a heading, e.g. "Left empty · 1,894 values". */
const headingText = (children: ReactNode) =>
  Children.toArray(children)
    .map((child) => (typeof child === 'string' ? child : ''))
    .join('');

/** Custom class mappings for markdown elements */
const markdownComponents = {
  // the first paragraph is the summary's first line, which reads as a lead
  p: ({ children }: { children?: ReactNode }) => (
    <p className='mb-2.5 text-sm leading-relaxed text-foreground first:mb-[18px] first:text-[15px] first:font-semibold sm:text-[15px] sm:first:text-base'>
      {children}
    </p>
  ),
  // inside a summary bullet the bold text is the bullet's title line
  strong: ({ children }: { children?: ReactNode }) => (
    <strong className='font-semibold text-foreground in-[li]:block in-[li]:font-medium'>
      {renderTitle(children)}
    </strong>
  ),
  code: ({ children }: { children?: ReactNode }) => (
    <code className='rounded bg-muted px-1.5 py-0.5 font-mono text-xs text-brand-accent sm:text-[13px]'>
      {children}
    </code>
  ),
  // "Left empty · 1,894 values" shows its count on the right
  h2: ({ children }: { children?: ReactNode }) => {
    const [title, count] = headingText(children).split(' · ');
    return (
      <h2 className='mb-2 flex items-baseline text-sm font-semibold text-foreground sm:text-[15px]'>
        {count ? title : children}
        {count && (
          <span className='ml-auto text-[13px] font-normal text-muted-foreground sm:text-sm'>
            {count}
          </span>
        )}
      </h2>
    );
  },
  h3: ({ children }: { children?: ReactNode }) => (
    <h3 className='mt-4 mb-1 text-sm font-bold text-foreground first:mt-0'>
      {children}
    </h3>
  ),
  ul: ({ children }: { children?: ReactNode }) => (
    <ul className='mb-[18px] grid list-none gap-2.5 p-0 text-sm leading-relaxed text-foreground sm:text-[15px]'>
      {children}
    </ul>
  ),
  ol: ({ children }: { children?: ReactNode }) => (
    <ol className='mb-[18px] list-decimal pl-4 text-sm text-foreground sm:text-[15px]'>
      {children}
    </ol>
  ),
  li: ({ children }: { children?: ReactNode }) => (
    <li className='border-l-2 border-border pl-3.5'>{children}</li>
  ),
};

const TextSummary = ({ markdown }: TextSummaryProps) => {
  return (
    <ExpandableSection
      title='Summary'
      count={
        <span className='max-sm:hidden'>
          what was filled, from where, and what stayed empty
        </span>
      }
    >
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={markdownComponents}
      >
        {markdown}
      </ReactMarkdown>
    </ExpandableSection>
  );
};

export default TextSummary;
