'use client';

// Hand-maintained cookie inventory. Update the table only when a tool that
// sets cookies is added or removed — there is no automated scanner. The
// "Manage cookie choices" button reopens the consent banner so visitors can
// change or withdraw their choice.

import * as CookieConsent from 'vanilla-cookieconsent';
import { Card } from '@/components/ui/card';
import { Button } from '@/components/ui/button';

const cookieGroups = [
  {
    category: 'Necessary',
    rows: [
      {
        name: 'solantis_user',
        provider: 'Solantis',
        purpose: 'Anonymous per-device identifier used for backend logging.',
        expiry: '10 years',
      },
      {
        name: 'solantis_device',
        provider: 'Solantis',
        purpose:
          'JS-readable mirror of solantis_user, used to seed the analytics device id.',
        expiry: '10 years',
      },
      {
        name: 'cc_cookie',
        provider: 'Solantis',
        purpose: 'Stores your cookie consent choice.',
        expiry: '6 months',
      },
      {
        name: 'cc-mode',
        provider: 'Solantis',
        purpose: 'Region-based consent mode (opt-in vs opt-out).',
        expiry: '6 months',
      },
    ],
  },
  {
    category: 'Analytics',
    rows: [
      {
        name: 'AMP_*',
        provider: 'Amplitude',
        purpose: 'Anonymous analytics and session identifiers.',
        expiry: '1 year',
      },
      {
        name: 'AMP_MKTG_*',
        provider: 'Amplitude',
        purpose: 'Anonymous marketing attribution data.',
        expiry: '1 year',
      },
    ],
  },
];

const CookiePolicyPage = () => {
  return (
    <Card size='md' className='glass-card flex flex-col p-5 sm:p-8 md:p-10'>
      <h1 className='heading-xl mb-3'>Cookie Policy</h1>
      <p className='mb-6 text-sm leading-relaxed text-muted-foreground sm:text-base'>
        These are the cookies Solantis uses, grouped by category. You can change
        or withdraw your consent at any time.
      </p>

      <Button
        variant='outline'
        className='mb-8 w-fit'
        onClick={() => CookieConsent.show(true)}
      >
        Manage cookie choices
      </Button>

      <div className='space-y-6'>
        {cookieGroups.map(({ category, rows }) => (
          <div key={category} className='space-y-2'>
            <h2 className='text-sm font-semibold text-foreground'>
              {category}
            </h2>
            <div className='overflow-x-auto rounded-md border border-border'>
              <table className='w-full text-left text-xs'>
                <thead className='bg-muted/50 text-muted-foreground'>
                  <tr>
                    <th className='px-3 py-2 font-medium'>Name</th>
                    <th className='px-3 py-2 font-medium'>Provider</th>
                    <th className='px-3 py-2 font-medium'>Purpose</th>
                    <th className='px-3 py-2 font-medium'>Expiry</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row.name} className='border-t border-border'>
                      <td className='px-3 py-2 font-mono'>{row.name}</td>
                      <td className='px-3 py-2'>{row.provider}</td>
                      <td className='px-3 py-2 text-muted-foreground'>
                        {row.purpose}
                      </td>
                      <td className='px-3 py-2 text-muted-foreground'>
                        {row.expiry}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ))}
      </div>
    </Card>
  );
};

export default CookiePolicyPage;
