'use client';

// Right-side header dropdown that holds socials, the theme switch and
// policy links.

import { useSyncExternalStore } from 'react';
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

const policies = [
  { label: 'Privacy Policy', href: '/privacy-policy' },
  { label: 'Cookie Policy', href: '/cookie-policy' },
];

// switches between light and dark; the theme follows the system until the
// user clicks, then the choice is kept in the browser
const ThemeMenuItem = () => {
  const { resolvedTheme, setTheme } = useTheme();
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
        setTheme(isDark ? 'light' : 'dark');
      }}
    >
      {isDark ? <Sun className='h-4 w-4' /> : <Moon className='h-4 w-4' />}
      <span>Theme</span>
    </DropdownMenuItem>
  );
};

const HeaderMenu = () => {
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
      <DropdownMenuContent align='end' sideOffset={8} className='w-48'>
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
        <ThemeMenuItem />
        <DropdownMenuSeparator />
        {policies.map(({ label, href }) => (
          <DropdownMenuItem key={label} asChild>
            <Link href={href}>{label}</Link>
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
};

export default HeaderMenu;
