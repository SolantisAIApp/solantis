/*
  CallToAction — the landing page's two buttons: the way to the upload form
  and the way to a call with the owner. The upload form is the main one at
  the top, the call at the bottom, under the invitation to talk.
*/

import { TrackedLink } from '@/components/analytics/tracked-link';
import { Button } from '@/components/ui/button';
import { APP_PATH } from '@/lib/routes';
import { BOOKING_URL } from '@/lib/site/site-config';

const BUTTON =
  'h-11 min-w-[132px] text-[15px] font-semibold max-sm:min-w-0 max-sm:flex-1 max-sm:px-3';

export function CallToAction({ placement }: { placement: 'top' | 'bottom' }) {
  const isCallMain = placement === 'bottom';
  const fillButton = (
    <Button
      key='fill'
      asChild
      size='lg'
      variant={isCallMain ? 'outline' : 'default'}
      className={BUTTON}
    >
      <TrackedLink
        href={APP_PATH}
        event='Try App Clicked'
        eventProps={{ placement }}
      >
        Fill my dataset
      </TrackedLink>
    </Button>
  );
  const callButton = (
    <Button
      key='call'
      asChild
      size='lg'
      variant={isCallMain ? 'default' : 'outline'}
      className={BUTTON}
    >
      <TrackedLink
        href={BOOKING_URL}
        target='_blank'
        rel='noopener noreferrer'
        event='Book Call Clicked'
        eventProps={{ placement }}
      >
        Book a call
      </TrackedLink>
    </Button>
  );
  const buttons = isCallMain
    ? [callButton, fillButton]
    : [fillButton, callButton];
  return (
    <div className='mt-6 flex flex-wrap justify-center gap-3'>{buttons}</div>
  );
}
