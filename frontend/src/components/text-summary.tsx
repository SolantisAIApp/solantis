'use client';

import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { ExpandableSection } from '@/components/ui/expandable-section';

interface TextSummaryProps {
  markdown: string;
}

/** Custom class mappings for markdown elements */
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
    <code className='rounded bg-muted px-1.5 py-0.5 font-mono text-xs text-brand-accent sm:text-[13px]'>
      {children}
    </code>
  ),
  // first:mt-0 keeps the opening heading tight to the section title,
  // while later ones get air between the section above and their own text
  h1: ({ children }: { children?: React.ReactNode }) => (
    <h1 className='mt-6 mb-2 text-lg font-bold text-foreground first:mt-0'>
      {children}
    </h1>
  ),
  h2: ({ children }: { children?: React.ReactNode }) => (
    <h2 className='mt-5 mb-2 text-base font-bold text-foreground first:mt-0'>
      {children}
    </h2>
  ),
  h3: ({ children }: { children?: React.ReactNode }) => (
    <h3 className='mt-4 mb-1 text-sm font-bold text-foreground first:mt-0'>
      {children}
    </h3>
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
