/*
  GlowCard — the one card of the app, the shell around a page's main
  content. The brand tone glows in the logo's colors, the error tone has a
  cool red border, and the plain tone has neither.
*/

import { cn } from '@/lib/utils';

interface GlowCardProps extends React.ComponentProps<'div'> {
  tone?: 'brand' | 'error' | 'plain';
}

export function GlowCard({
  tone = 'brand',
  className,
  ...props
}: GlowCardProps) {
  return (
    <div
      data-slot='glow-card'
      data-tone={tone}
      className={cn(
        'rounded-2xl border border-border bg-card p-4 text-left sm:p-6',
        tone === 'brand' && 'shadow-card-glow',
        tone === 'error' && 'border-destructive/50',
        className
      )}
      {...props}
    />
  );
}
