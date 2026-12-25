'use client';

import { useEffect } from 'react';
import { usePathname } from 'next/navigation';
import { track, whenTrackingStarts } from '@/lib/analytics/track';
import { isRunPage } from '@/lib/routes';

const APP_LOADED_GUARD_KEY = 'solantis_app_loaded_fired';

// sends App Loaded once per browser session, when the upload form or a
// run's page is open and the visitor accepted analytics
export function AppLoadedEvent() {
  const onRunPage = isRunPage(usePathname());
  useEffect(() => {
    if (!onRunPage) return;
    return whenTrackingStarts(() => {
      if (sessionStorage.getItem(APP_LOADED_GUARD_KEY)) return;
      sessionStorage.setItem(APP_LOADED_GUARD_KEY, '1');
      track('App Loaded');
    });
  }, [onRunPage]);
  return null;
}
