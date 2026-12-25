'use client';

/*
  SiteHeader — the landing page's header: the logo, which leads back to the
  top, the links to the page's sections and the theme button. A phone shows
  no section links.
*/

import Link from 'next/link';
import { Moon, Sun } from 'lucide-react';
import { COLUMN } from '@/components/landing/section';
import { Logo } from '@/components/logo';
import { Button } from '@/components/ui/button';
import { useThemeSwitch } from '@/hooks/use-theme-switch';
import { cn } from '@/lib/utils';

const SECTION_LINKS = [
  { label: 'How it works', href: '#how' },
  { label: 'Results', href: '#results' },
  { label: 'Questions', href: '#faq' },
];

// a link to the page that is already open doesn't scroll by itself
function scrollToTop() {
  window.scrollTo({ top: 0 });
}

export function SiteHeader() {
  const { isDark, switchTheme } = useThemeSwitch();
  return (
    <header className='sticky top-0 z-50 border-b border-border bg-background'>
      <div className={cn(COLUMN, 'flex h-14 items-center gap-6')}>
        {/* Link and not a plain anchor, or the browser's back button shows
            the wrong page after a click on a section link */}
        <Link
          href='/'
          aria-label='Back to the top'
          onClick={scrollToTop}
          className='mr-auto flex items-center gap-2.5 transition-opacity duration-(--duration-fast) hover:opacity-80'
        >
          <Logo />
        </Link>
        <nav aria-label='Sections' className='hidden gap-6 md:flex'>
          {SECTION_LINKS.map(({ label, href }) => (
            <Link
              key={href}
              href={href}
              className='text-[13.5px] transition-colors duration-(--duration-fast) hover:text-brand-accent'
            >
              {label}
            </Link>
          ))}
        </nav>
        <Button
          variant='ghost'
          size='icon-lg'
          aria-label={
            isDark ? 'Switch to the light theme' : 'Switch to the dark theme'
          }
          onClick={switchTheme}
        >
          {isDark ? (
            <Sun className='size-[18px]' />
          ) : (
            <Moon className='size-[18px]' />
          )}
        </Button>
      </div>
    </header>
  );
}
