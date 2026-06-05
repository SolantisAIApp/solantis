'use client';

// Consent-driven Amplitude bridge. Not a component — the cookie-consent
// banner calls syncAmplitudeConsent() from its onConsent/onChange callbacks.
// Init happens only after the `analytics` category is accepted; on revoke we
// opt out and reset. GPC is handled upstream (the banner downgrades opt-out to
// opt-in when GPC is set), so here we just trust the accepted-category state.

import { initAll, setOptOut, reset } from '@amplitude/unified';
import * as CookieConsent from 'vanilla-cookieconsent';
import { readCookie } from '@/lib/cookies';
import { setAmplitudeReady, track } from '@/lib/analytics/track';

const APP_LOADED_GUARD_KEY = 'solantis_app_loaded_fired';

let initialized = false;

// Only run in deployed envs with a key; local dev / preview-without-key no-op.
function analyticsEnabled(): boolean {
  const key = process.env.NEXT_PUBLIC_AMPLITUDE_API_KEY;
  const env = process.env.NEXT_PUBLIC_VERCEL_ENV;
  // DEBUG: remove before merge — shows which gate fails
  console.log('[amp-debug] analyticsEnabled', {
    hasKey: Boolean(key),
    env,
    result: Boolean(key) && (env === 'production' || env === 'preview'),
  });
  return Boolean(key) && (env === 'production' || env === 'preview');
}

export async function syncAmplitudeConsent(): Promise<void> {
  if (!analyticsEnabled()) return;

  // DEBUG: remove before merge — consent state at sync time
  console.log('[amp-debug] syncAmplitudeConsent', {
    analyticsAccepted: CookieConsent.acceptedCategory('analytics'),
    initialized,
    deviceCookie: readCookie('solantis_device'),
  });

  if (CookieConsent.acceptedCategory('analytics')) {
    if (initialized) return;
    initialized = true;

    try {
      await initAll(process.env.NEXT_PUBLIC_AMPLITUDE_API_KEY!, {
        analytics: {
          autocapture: true,
          // seed device_id with the same UUID the backend minted, mirrored
          // to the JS-readable solantis_device cookie
          deviceId: readCookie('solantis_device') ?? undefined,
        },
      });
      // DEBUG: remove before merge
      console.log('[amp-debug] initAll resolved');
    } catch (err) {
      // DEBUG: remove before merge — surface a rejected init
      console.error('[amp-debug] initAll threw', err);
      throw err;
    }
    setAmplitudeReady(true);

    // fire App Loaded once per browser session
    if (!sessionStorage.getItem(APP_LOADED_GUARD_KEY)) {
      sessionStorage.setItem(APP_LOADED_GUARD_KEY, '1');
      track('App Loaded');
    }
    return;
  }

  // consent absent or withdrawn — stop sending and clear identity
  if (initialized) {
    setAmplitudeReady(false);
    setOptOut(true);
    reset();
  }
}
