'use client';

// Right-side header dropdown that holds socials, the theme switch, the way
// to the landing page and policy links.

import Link from 'next/link';
import { Info, MoreHorizontal, Linkedin, Moon, Sun } from 'lucide-react';
import { SiX } from '@icons-pack/react-simple-icons';
import { Button } from '@/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { useThemeSwitch } from '@/hooks/use-theme-switch';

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
  { label: 'Privacy policy', href: '/privacy-policy' },
  { label: 'Cookie policy', href: '/cookie-policy' },
];

const HeaderMenu = () => {
  const { isDark, switchTheme } = useThemeSwitch();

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
        <DropdownMenuItem
          onSelect={(event) => {
            // keep the menu open, so the user sees the switch and closes it
            event.preventDefault();
            switchTheme();
          }}
        >
          {/* the item names the theme a click switches to */}
          {isDark ? <Sun className='h-4 w-4' /> : <Moon className='h-4 w-4' />}
          <span>{isDark ? 'Light theme' : 'Dark theme'}</span>
        </DropdownMenuItem>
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
        <DropdownMenuItem asChild>
          <Link href='/'>
            <Info className='h-4 w-4' />
            <span>About Solantis</span>
          </Link>
        </DropdownMenuItem>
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
