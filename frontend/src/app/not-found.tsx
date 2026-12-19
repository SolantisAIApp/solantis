import Link from 'next/link';
import { Button } from '@/components/ui/button';
import { PageActions, PageFrame } from '@/components/ui/page-frame';
import { NotFoundArt } from '@/components/not-found-art';

export default function NotFound() {
  return (
    <PageFrame
      title='This page is just out of reach'
      description='Our T-rex tried, but its arms are too short. The link may be old, or a run may have expired after 24 hours.'
    >
      <NotFoundArt />
      <PageActions align='center'>
        <Button asChild size='lg' className='text-[15px]'>
          <Link href='/'>Fill a dataset</Link>
        </Button>
      </PageActions>
    </PageFrame>
  );
}
