import Link from 'next/link';
import { TrackedLink } from '@/components/analytics/tracked-link';
import { COLUMN } from '@/components/landing/section';
import { Logo } from '@/components/logo';
import { GITHUB_URL } from '@/lib/site/site-config';
import { cn } from '@/lib/utils';

const LINK =
  'text-brand-accent underline underline-offset-4 transition-opacity duration-(--duration-fast) hover:opacity-80';

export function SiteFooter() {
  return (
    <footer className='border-t border-border pt-6 pb-12 text-[13.5px]'>
      <div
        className={cn(COLUMN, 'flex flex-wrap items-center gap-x-6 gap-y-3')}
      >
        <span className='mr-auto flex items-center gap-2.5'>
          <Logo />
        </span>
        <TrackedLink
          href={GITHUB_URL}
          target='_blank'
          rel='noopener noreferrer'
          event='GitHub Clicked'
          eventProps={{ placement: 'footer' }}
          className={LINK}
        >
          GitHub
        </TrackedLink>
        <Link href='/privacy-policy' className={LINK}>
          Privacy policy
        </Link>
        <Link href='/cookie-policy' className={LINK}>
          Cookie policy
        </Link>
      </div>
    </footer>
  );
}
