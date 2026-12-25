'use client';

import { useEffect, useSyncExternalStore } from 'react';
import { useTheme } from 'next-themes';

// the browser storage key holding the system theme the app saw last
const LAST_SYSTEM_THEME_KEY = 'solantis-last-system-theme';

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

/**
 * The switch between the light and the dark theme, for a page's header.
 *
 * Picking the system's own theme goes back to following the system, only
 * the opposite theme is kept in the browser.
 *
 * @returns isDark, false on the server, where the theme is not known, and
 *   switchTheme, which shows the other theme.
 */
export function useThemeSwitch(): { isDark: boolean; switchTheme: () => void } {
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

  const switchTheme = () => {
    const nextTheme = isDark ? 'light' : 'dark';
    setTheme(nextTheme === systemTheme ? 'system' : nextTheme);
  };
  return { isDark, switchTheme };
}
