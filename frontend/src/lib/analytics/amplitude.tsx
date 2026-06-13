'use client';

// Consent-driven Amplitude bridge. Not a component — the cookie-consent
// banner calls syncAmplitudeConsent() from its onConsent/onChange callbacks.
// Init happens only after the `analytics` category is accepted; on revoke we
// opt out and reset. GPC is handled upstream (the banner downgrades opt-out to
// opt-in when GPC is set), so here we just trust the accepted-category state.

import { initAll, setOptOut, reset, add } from '@amplitude/unified';
import * as CookieConsent from 'vanilla-cookieconsent';
import { readCookie } from '@/lib/cookies';
import { setAmplitudeReady, track } from '@/lib/analytics/track';

const APP_LOADED_GUARD_KEY = 'solantis_app_loaded_fired';

let initialized = false;

// Only run in deployed envs with a key; local dev / preview-without-key no-op.
function analyticsEnabled(): boolean {
  const key = process.env.NEXT_PUBLIC_AMPLITUDE_API_KEY;
  const env = process.env.NEXT_PUBLIC_VERCEL_ENV;
  return Boolean(key) && (env === 'production' || env === 'preview');
}

export async function syncAmplitudeConsent(): Promise<void> {
  if (!analyticsEnabled()) return;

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
      // tag every event (incl. autocapture) with the deploy env so charts
      // can filter staging vs production
      add({
        name: 'environment-enrichment',
        type: 'enrichment',
        execute: async (event) => {
          event.event_properties = {
            ...event.event_properties,
            environment: process.env.NEXT_PUBLIC_VERCEL_ENV,
          };
          return event;
        },
      });
    } catch {
      // init failed; allow a later consent change to retry
      initialized = false;
      return;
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
