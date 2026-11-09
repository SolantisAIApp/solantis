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
const USER_INTERACTED_GUARD_KEY = 'solantis_user_interacted_fired';
// a person taps, types or scrolls; a bot that only loads the page does not
const INTERACTION_EVENTS = ['pointerdown', 'keydown', 'scroll'];

let initialized = false;

// for analytics only, sends User Interacted once per browser session, on
// the user's first tap, key press or scroll
function recordUserInteraction(): void {
  // stop listening, since one interaction is all this event needs
  INTERACTION_EVENTS.forEach((name) =>
    window.removeEventListener(name, recordUserInteraction, { capture: true })
  );
  // sessionStorage lasts as long as the browser tab, so this is set when
  // the event was already sent in this tab, e.g. before a page reload
  if (sessionStorage.getItem(USER_INTERACTED_GUARD_KEY)) return;
  // remember the event is sent, so a page reload doesn't send it again
  sessionStorage.setItem(USER_INTERACTED_GUARD_KEY, '1');
  // track the interaction in Amplitude, for analytics only
  track('User Interacted');
}

// for analytics only, waits for the user's first interaction and then runs
// recordUserInteraction, which is what tells a person from a bot
function listenForFirstInteraction(): void {
  // nothing to wait for when the event was already sent in this tab
  if (sessionStorage.getItem(USER_INTERACTED_GUARD_KEY)) return;
  // capture also catches scrolling inside the page's scroll area, since a
  // scroll event does not bubble up to the window
  INTERACTION_EVENTS.forEach((name) =>
    window.addEventListener(name, recordUserInteraction, {
      capture: true,
      passive: true,
    })
  );
}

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
        // record every session that accepted analytics
        sessionReplay: { sampleRate: 1 },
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
    listenForFirstInteraction();
    return;
  }

  // consent absent or withdrawn — stop sending and clear identity
  if (initialized) {
    setAmplitudeReady(false);
    setOptOut(true);
    reset();
  }
}
