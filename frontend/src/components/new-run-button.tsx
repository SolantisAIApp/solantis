/*
  NewRunButton — the way from the end of a run, or from a page that leads
  nowhere, to a new run on the upload form.
*/

import { TrackedLink } from '@/components/analytics/tracked-link';
import { Button } from '@/components/ui/button';
import { APP_PATH } from '@/lib/routes';

interface NewRunButtonProps extends Omit<
  React.ComponentProps<typeof Button>,
  'asChild'
> {
  // the page the user starts the new run from
  from: 'download' | 'gate' | 'feedback' | 'stopped_run' | 'not_found';
}

export function NewRunButton({
  from,
  children = 'Fill another dataset',
  ...props
}: NewRunButtonProps) {
  return (
    <Button asChild {...props}>
      <TrackedLink
        href={APP_PATH}
        event='New Run Clicked'
        eventProps={{ from }}
      >
        {children}
      </TrackedLink>
    </Button>
  );
}
