'use client';

// Mounts the vanilla-cookieconsent banner once and bridges consent to
// Amplitude. Region comes from the `cc-mode` cookie set by proxy.ts:
//   - opt-in (EEA/UK/CH/BR, and unknown/local): banner auto-shows, analytics
//     stays off until the user accepts.
//   - opt-out (US etc.): banner does NOT auto-show, analytics runs on load.
//     Visitors opt out via GPC or the "Manage cookie choices" link on the
//     cookie-policy page (which calls CookieConsent.show()).
// Global Privacy Control: in an opt-out region, a GPC signal downgrades the
// mode to opt-in so analytics never starts — GPC is treated as the opt-out.

import { useEffect } from 'react';
import * as CookieConsent from 'vanilla-cookieconsent';
import { readCookie } from '@/lib/cookies';
import { syncAmplitudeConsent } from '@/lib/analytics/amplitude';

const CookieConsentBanner = () => {
  useEffect(() => {
    // null / unknown region defaults to opt-in (safest)
    const region: 'opt-in' | 'opt-out' =
      readCookie('cc-mode') === 'opt-out' ? 'opt-out' : 'opt-in';
    const gpc =
      typeof navigator !== 'undefined' &&
      (navigator as Navigator & { globalPrivacyControl?: boolean })
        .globalPrivacyControl === true;

    // opt-out only survives in an opt-out region without a GPC signal
    const mode: 'opt-in' | 'opt-out' =
      region === 'opt-out' && !gpc ? 'opt-out' : 'opt-in';

    CookieConsent.run({
      mode,
      // banner auto-shows only in opt-in regions; opt-out is silent
      autoShow: region === 'opt-in',
      guiOptions: {
        consentModal: {
          // `bar inline` = full-width slim bar with body laid out as a
          // single horizontal row (text left, buttons right)
          layout: 'bar inline',
          position: 'bottom',
          // Accept, on the right, gets a periwinkle outline (globals.css);
          // Decline keeps the same size, so declining stays as easy
          equalWeightButtons: false,
          flipButtons: true,
        },
      },
      categories: {
        necessary: { enabled: true, readOnly: true },
        analytics: {
          enabled: mode === 'opt-out',
          autoClear: { cookies: [{ name: /^AMP_/ }] },
        },
      },
      language: {
        default: 'en',
        translations: {
          en: {
            consentModal: {
              label: 'Cookie consent',
              title: '',
              description:
                'We use analytics cookies to understand how Solantis is used and improve it.',
              acceptAllBtn: 'Accept',
              acceptNecessaryBtn: 'Decline',
            },
            // required by the type but never opened — withdrawal reopens the
            // Accept/Decline banner via CookieConsent.show() instead
            preferencesModal: {
              title: '',
              acceptAllBtn: 'Accept',
              acceptNecessaryBtn: 'Decline',
              sections: [],
            },
          },
        },
      },
      onConsent: syncAmplitudeConsent,
      onChange: syncAmplitudeConsent,
    }).then(() => {
      // opt-out has no banner click to record consent, so accept on the
      // user's behalf — unless they already chose, which we must respect
      if (mode === 'opt-out' && !CookieConsent.validConsent()) {
        CookieConsent.acceptCategory('all');
      }
      void syncAmplitudeConsent();
    });
  }, []);

  return null;
};

export default CookieConsentBanner;
