'use client';

// Right-side header dropdown that holds socials, the theme switch and
// policy links.

import { useEffect, useSyncExternalStore } from 'react';
import Link from 'next/link';
import { useTheme } from 'next-themes';
import { MoreHorizontal, Linkedin, Moon, Sun } from 'lucide-react';
import { SiX } from '@icons-pack/react-simple-icons';
import { Button } from '@/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';

const socials = [
  {
    label: 'LinkedIn',
    href: 'https://www.linkedin.com/company/solantis-data-ai/',
    icon: Linkedin,
  },
  {
    label: 'X',
    href: 'https://x.com/alex_solantis',
    icon: SiX,
  },
];

// the browser storage key holding the system theme the app saw last
const LAST_SYSTEM_THEME_KEY = 'solantis-last-system-theme';

const policies = [
  { label: 'Privacy policy', href: '/privacy-policy' },
  { label: 'Cookie policy', href: '/cookie-policy' },
];

// the browser query that matches when the system theme is dark
const DARK_SYSTEM_QUERY = '(prefers-color-scheme: dark)';

// the system theme read straight from the browser, 'light' or 'dark', and
// undefined on the server; it updates live when the system theme changes.
// next-themes' own systemTheme reports a saved manual choice at page load,
// so it can't tell whether the system changed
const useSystemTheme = () =>
  useSyncExternalStore(
    (onChange) => {
      const query = window.matchMedia(DARK_SYSTEM_QUERY);
      query.addEventListener('change', onChange);
      return () => query.removeEventListener('change', onChange);
    },
    () => (window.matchMedia(DARK_SYSTEM_QUERY).matches ? 'dark' : 'light'),
    () => undefined
  );

// switches between light and dark; picking the system's own theme goes back
// to following the system, only the opposite theme is kept in the browser
const ThemeMenuItem = () => {
  const { resolvedTheme, setTheme } = useTheme();
  const systemTheme = useSystemTheme();
  // the theme is only known in the browser, so the icon waits for it:
  // false on the server, true in the browser
  const inBrowser = useSyncExternalStore(
    () => () => {},
    () => true,
    () => false
  );
  const isDark = inBrowser && resolvedTheme === 'dark';
  return (
    <DropdownMenuItem
      onSelect={(event) => {
        // keep the menu open, so the user sees the switch and closes it
        event.preventDefault();
        const nextTheme = isDark ? 'light' : 'dark';
        setTheme(nextTheme === systemTheme ? 'system' : nextTheme);
      }}
    >
      {/* the item names the theme a click switches to */}
      {isDark ? <Sun className='h-4 w-4' /> : <Moon className='h-4 w-4' />}
      <span>{isDark ? 'Light theme' : 'Dark theme'}</span>
    </DropdownMenuItem>
  );
};

const HeaderMenu = () => {
  const { setTheme } = useTheme();
  const systemTheme = useSystemTheme();
  // when the system or browser theme changed since the app last saw it,
  // even while the app was closed, a manual choice is dropped and the app
  // follows the system again; otherwise a reload keeps the manual choice
  useEffect(() => {
    if (!systemTheme) return;
    try {
      const lastSystemTheme = localStorage.getItem(LAST_SYSTEM_THEME_KEY);
      if (lastSystemTheme && lastSystemTheme !== systemTheme) {
        setTheme('system');
      }
      localStorage.setItem(LAST_SYSTEM_THEME_KEY, systemTheme);
    } catch {
      // storage blocked, e.g. a private window: the theme still works,
      // only the closed-app system change isn't noticed
    }
  }, [systemTheme, setTheme]);

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant='ghost'
          size='icon'
          aria-label='Open menu'
          className='h-8 w-8 rounded-full text-muted-foreground hover:text-foreground'
        >
          <MoreHorizontal className='h-4 w-4' />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align='end' sideOffset={8} className='w-[220px]'>
        <ThemeMenuItem />
        {socials.map(({ label, href, icon: Icon }) => (
          <DropdownMenuItem key={label} asChild>
            <a
              href={href}
              target='_blank'
              rel='noopener noreferrer'
              aria-label={`${label} (opens in new tab)`}
            >
              <Icon className='h-4 w-4' />
              <span>{label}</span>
            </a>
          </DropdownMenuItem>
        ))}
        <DropdownMenuSeparator />
        {policies.map(({ label, href }) => (
          <DropdownMenuItem
            key={label}
            asChild
            className='text-muted-foreground'
          >
            <Link href={href}>{label}</Link>
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
};

export default HeaderMenu;
