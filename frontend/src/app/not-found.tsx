import { AppFrame } from '@/components/app-frame';
import { NewRunButton } from '@/components/new-run-button';
import { PageActions, PageFrame } from '@/components/ui/page-frame';
import { NotFoundArt } from '@/components/not-found-art';

export default function NotFound() {
  return (
    <AppFrame>
      <PageFrame
        title='This page is just out of reach'
        description='Our T-rex tried, but its arms are too short. The link may be old, or a run may have expired after 24 hours.'
      >
        <NotFoundArt />
        <PageActions align='center'>
          <NewRunButton from='not_found' size='lg' className='text-[15px]'>
            Fill a dataset
          </NewRunButton>
        </PageActions>
      </PageFrame>
    </AppFrame>
  );
}
