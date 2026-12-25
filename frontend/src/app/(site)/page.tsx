import type { Metadata } from 'next';
import { CallToAction } from '@/components/landing/call-to-action';
import { DemoVideo } from '@/components/landing/demo-video';
import { EvaluationResults } from '@/components/landing/evaluation-results';
import { Fold } from '@/components/landing/fold';
import { HowItWorks } from '@/components/landing/how-it-works';
import { LandingEvents } from '@/components/landing/landing-events';
import { Questions } from '@/components/landing/questions';
import { COLUMN, Section } from '@/components/landing/section';
import { StructuredData } from '@/components/landing/structured-data';
import { TRANSCRIPT } from '@/lib/site/content';
import { cn } from '@/lib/utils';

export const metadata: Metadata = {
  title: { absolute: 'Solantis | Fill Missing Values With Real Data' },
  alternates: { canonical: '/' },
};

// each section's name in Amplitude by its id on the page
const TRACKED_SECTIONS = {
  how: 'how_it_works',
  results: 'results',
  faq: 'questions',
  call: 'book_call',
};

export default function LandingPage() {
  return (
    <>
      <StructuredData />
      <LandingEvents sections={TRACKED_SECTIONS} />
      {/* the title starts at the height of the upload page's title, which
          depends on the window's height */}
      <div
        className={cn(
          COLUMN,
          'pt-8 pb-12 sm:pt-[clamp(40px,calc(35svh-241px),96px)] sm:pb-16'
        )}
      >
        <div className='text-center'>
          <h1 className='heading-hero text-balance max-sm:text-[28px]'>
            Fill the gaps in your data without guessing
          </h1>
          <p className='mx-auto mt-4 mb-8 max-w-[68ch] text-balance'>
            Your agent can’t act on an empty cell, and a guess leads it to the
            wrong action. Solantis fills the gaps with actual values from your
            other files, the table itself or the web.
          </p>
          <CallToAction placement='top' />
        </div>
        <DemoVideo />
        <div className='mt-6'>
          <Fold title='Read the transcript'>
            {TRANSCRIPT.map((paragraph) => (
              <p key={paragraph}>{paragraph}</p>
            ))}
          </Fold>
        </div>
      </div>
      <HowItWorks />
      <EvaluationResults />
      <Questions />
      <Section
        id='call'
        title='Talk to me about your data'
        description='I’m Alexandra Hepburn, and I build Solantis. Tell me what is missing in your data, or which agents you want to build.'
      >
        <CallToAction placement='bottom' />
      </Section>
    </>
  );
}
