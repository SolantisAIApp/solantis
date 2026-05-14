'use client';

// AmplitudeProvider — gates Amplitude initialization on consent.
//
// Cookiebot's injected script fires window events when the user
// accepts/declines, and exposes `window.Cookiebot.consent.*` flags.
// We listen for both `CookiebotOnAccept` and `CookiebotOnConsentReady`
// (the latter fires on every page load once Cookiebot finishes,
// even if consent was granted on a previous visit), AND check the
// global synchronously on mount — the consent event may have fired
// before this component mounted in the React tree.

import { useEffect } from 'react';
import { initAll } from '@amplitude/unified';
import { readCookie } from '@/lib/cookies';
import { markAmplitudeInitialized, track } from '@/lib/analytics/track';

declare global {
  interface Window {
    Cookiebot?: {
      consent?: { statistics?: boolean };
    };
  }
}

const APP_LOADED_GUARD_KEY = 'solantis_app_loaded_fired';

const AmplitudeProvider = () => {
  useEffect(() => {
    const apiKey = process.env.NEXT_PUBLIC_AMPLITUDE_API_KEY;
    const vercelEnv = process.env.NEXT_PUBLIC_VERCEL_ENV;
    const envAllowsAnalytics =
      vercelEnv === 'production' || vercelEnv === 'preview';

    // local dev (env vars unset) or non-deployed env → never init
    if (!apiKey || !envAllowsAnalytics) return;

    // guard so a re-mount or duplicate consent event doesn't init twice
    let didInit = false;

    const initIfConsented = async () => {
      if (didInit) return;
      if (!window.Cookiebot?.consent?.statistics) return;
      didInit = true;

      await initAll(apiKey, {
        analytics: {
          autocapture: true,
          // seed Amplitude's device_id with the same UUID the backend
          // minted in solantis_user, mirrored to a JS-readable cookie
          deviceId: readCookie('solantis_device') ?? undefined,
        },
      });
      markAmplitudeInitialized();

      // fire App Loaded once per browser session — sessionStorage
      // clears on tab close, so a new session re-fires it
      if (!sessionStorage.getItem(APP_LOADED_GUARD_KEY)) {
        sessionStorage.setItem(APP_LOADED_GUARD_KEY, '1');
        track('App Loaded');
      }
    };

    // case 1: consent already granted before this effect ran
    initIfConsented();

    // case 2: consent granted now or on a future banner interaction
    window.addEventListener('CookiebotOnAccept', initIfConsented);
    window.addEventListener('CookiebotOnConsentReady', initIfConsented);

    return () => {
      window.removeEventListener('CookiebotOnAccept', initIfConsented);
      window.removeEventListener('CookiebotOnConsentReady', initIfConsented);
    };
  }, []);

  return null;
};

export default AmplitudeProvider;
