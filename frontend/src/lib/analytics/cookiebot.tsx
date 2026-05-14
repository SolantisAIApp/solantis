'use client';

// CookiebotScript — injects Cookiebot's `uc.js` loader.
//
// Once loaded, Cookiebot:
//   • renders the consent banner UI (styled in the Cookiebot dashboard)
//   • writes a first-party `CookieConsent` cookie on Accept/Decline
//   • fires `CookiebotOnAccept` / `CookiebotOnDecline` /
//     `CookiebotOnConsentReady` events on `window`
//   • exposes the `Cookiebot` global with the current consent state
//   • auto-blocks any third-party scripts tagged with
//     `data-cookieconsent="statistics"` until consent is granted
//
// `beforeInteractive` ensures Cookiebot is in place before any
// downstream cookie-setting code can run. No-ops when CBID is unset
// (local dev) so the app still works without a Cookiebot account.

import Script from 'next/script';

const CookiebotScript = () => {
  const cbid = process.env.NEXT_PUBLIC_COOKIEBOT_CBID;
  if (!cbid) return null;

  return (
    <Script
      id='Cookiebot'
      src='https://consent.cookiebot.com/uc.js'
      data-cbid={cbid}
      data-blockingmode='auto'
      strategy='beforeInteractive'
    />
  );
};

export default CookiebotScript;
