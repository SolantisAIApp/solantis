// Loads Cookiebot's CookieDeclaration widget, which renders a
// table of every cookie this site uses (name, provider, purpose,
// expiry) grouped by category, plus the visitor's current consent
// choices with controls to update them.

import Script from 'next/script';
import { Card } from '@/components/ui/card';

const CookiePolicyPage = () => {
  const cbid = process.env.NEXT_PUBLIC_COOKIEBOT_CBID;

  return (
    <Card size='md' className='glass-card flex flex-col p-5 sm:p-8 md:p-10'>
      <h1 className='heading-xl mb-6'>Cookie Policy</h1>
      {cbid ? (
        <Script
          id='CookieDeclaration'
          src={`https://consent.cookiebot.com/${cbid}/cd.js`}
          strategy='afterInteractive'
        />
      ) : (
        <p className='text-sm text-muted-foreground'>
          Cookie policy not configured.
        </p>
      )}
    </Card>
  );
};

export default CookiePolicyPage;
