// Solantis privacy notice. Update the "Last updated" date when substance
// of the policy changes.

import type { Metadata } from 'next';
import SolantisId from '@/components/solantis-id';
import { PageFrame } from '@/components/ui/page-frame';

export const metadata: Metadata = {
  title: 'Privacy policy',
  alternates: { canonical: '/privacy-policy' },
};

const PRIVACY_EMAIL = 'alex@solantis.app';

const PrivacyPolicyPage = () => {
  return (
    <PageFrame
      position='top'
      title='Privacy policy'
      description='Last updated 26 December 2026'
      width='text'
    >
      <div className='mt-8 space-y-6 text-[15px] leading-relaxed'>
        <h2 className='heading-md text-foreground'>1. Who we are</h2>
        <p>
          Solantis is operated by{' '}
          <span className='text-foreground'>Alexandra Hepburn</span> as a sole
          proprietor (Jersey, Channel Islands), trading as Solantis. We are the
          data controller for any personal information processed through{' '}
          <a
            href='https://solantis.app'
            className='text-brand-accent hover:underline'
          >
            solantis.app
          </a>
          . For any privacy question or request, email{' '}
          <a
            href={`mailto:${PRIVACY_EMAIL}`}
            className='text-brand-accent hover:underline'
          >
            {PRIVACY_EMAIL}
          </a>
          .
        </p>

        <h2 className='heading-md text-foreground'>2. What we collect</h2>
        <p>
          <strong className='text-foreground'>You provide:</strong> the dataset
          files (CSV or Parquet) you upload to have missing values filled, any
          free-text feedback you send when rejecting a result or after a
          download, your email address if you add it to that feedback, which we
          use only to reply to you, and what you decide in the app, such as
          approving a plan, downloading a result or rejecting it. Because the
          contents of uploaded files are entirely user-controlled, they may
          include any category of personal or sensitive information you choose
          to upload — we do not know what specific categories of data you will
          provide in advance.
        </p>
        <p>
          <strong className='text-foreground'>We collect automatically:</strong>{' '}
          IP address, approximate country, browser and device information, and
          basic usage telemetry (page views, interactions, timestamps).
          Cookie-based analytics events are only collected when you accept
          analytics consent.
        </p>

        <h2 className='heading-md text-foreground'>
          3. Why we use it (purposes and legal basis)
        </h2>
        <p>
          We use your information to deliver the missing value recovery service,
          secure and improve it, and comply with our legal obligations. For
          visitors in the EU or UK, our legal bases are:
        </p>
        <ul className='list-disc space-y-1 pl-6'>
          <li>
            <strong className='text-foreground'>
              Performance of a contract
            </strong>{' '}
            — to fill the missing values in the data you upload and return
            results.
          </li>
          <li>
            <strong className='text-foreground'>Legitimate interests</strong> —
            for security, fraud prevention, and product improvement.
          </li>
          <li>
            <strong className='text-foreground'>Consent</strong> — for analytics
            cookies; you can withdraw it at any time via the{' '}
            <a
              href='/cookie-policy'
              className='text-brand-accent hover:underline'
            >
              Cookie Policy
            </a>{' '}
            page.
          </li>
          <li>
            <strong className='text-foreground'>Legal obligations</strong> —
            where required by applicable law.
          </li>
        </ul>

        <h2 className='heading-md text-foreground'>4. Who we share with</h2>
        <p>
          We share information only with the service providers we need to
          deliver Solantis. Each operates under a written agreement that
          includes the EU Standard Contractual Clauses where applicable. We do
          not sell personal information.
        </p>
        <ul className='list-disc space-y-1 pl-6'>
          <li>
            <strong className='text-foreground'>Anthropic</strong> (US) —
            provides the AI model that fills the missing values. Your uploaded
            dataset content is sent to Anthropic for processing.
          </li>
          <li>
            <strong className='text-foreground'>Tavily</strong> (US) — a
            web-search API the AI agent uses to look up reference information
            while filling missing values.
          </li>
          <li>
            <strong className='text-foreground'>Amplitude</strong> (US) —
            product analytics and session replay (recording your on-page
            interactions), only when you accept analytics consent.
          </li>
          <li>
            <strong className='text-foreground'>Vercel</strong> (US) — hosts the
            frontend and provides platform analytics.
          </li>
          <li>
            <strong className='text-foreground'>Google</strong> (US) — hosts the
            demo video on YouTube. Nothing is loaded from YouTube until you
            click play. From then on YouTube receives your IP address and may
            store cookies or similar data in your browser.
          </li>
          <li>
            <strong className='text-foreground'>AWS</strong> (US) — hosts the
            backend and stores your uploaded datasets, the results and the
            record of each run.
          </li>
          <li>
            <strong className='text-foreground'>LangSmith</strong> by LangChain
            (US) — records each step of a run, so we can find errors and measure
            quality. Its records contain content from your uploaded dataset.
          </li>
        </ul>

        <h2 className='heading-md text-foreground'>
          5. International transfers
        </h2>
        <p>
          Our infrastructure and providers are primarily in the United States.
          If you are in the EEA, UK, or Switzerland, your data will be
          transferred to the US under the European Commission&apos;s Standard
          Contractual Clauses, which are included in our agreements with each
          provider.
        </p>

        <h2 className='heading-md text-foreground'>6. How long we keep it</h2>
        <p>
          We keep the files you upload, the results and the record of each run
          for up to 2 years, to evaluate and improve Solantis. The record of a
          run holds the plan, the steps the AI agent took, its cost and time,
          and what you decided. After 2 years they are deleted automatically.
          Technical logs and LangSmith&apos;s records, which can contain parts
          of your data, are deleted after 14 days. What you decided in the app
          and the feedback you sent, with your email address if you added it,
          are kept for up to 2 years after your last use of Solantis. You can
          ask us to delete your data at any time by emailing{' '}
          <a
            href={`mailto:${PRIVACY_EMAIL}`}
            className='text-brand-accent hover:underline'
          >
            {PRIVACY_EMAIL}
          </a>
          . Include your Solantis id, shown below, so we can find your data.
        </p>
        <SolantisId />
        <p>
          Anonymous identifier cookies persist for up to 10 years; the consent
          record cookie persists for 6 months. Analytics events follow
          Amplitude&apos;s default retention. We may keep some information
          longer if required by law.
        </p>

        <h2 className='heading-md text-foreground'>7. Your rights</h2>
        <p>
          Depending on where you live, you may have the right to access,
          correct, or delete the personal information we hold about you;
          restrict or object to our processing; receive a portable copy;
          withdraw consent where consent is the legal basis; and lodge a
          complaint with your local data protection authority. To exercise any
          of these rights, email{' '}
          <a
            href={`mailto:${PRIVACY_EMAIL}`}
            className='text-brand-accent hover:underline'
          >
            {PRIVACY_EMAIL}
          </a>
          . We will respond in line with applicable law.
        </p>
        <p>
          EU/UK visitors can also complain to your local{' '}
          <a
            href='https://ec.europa.eu/justice/data-protection/bodies/authorities/index_en.htm'
            target='_blank'
            rel='noopener noreferrer'
            className='text-brand-accent hover:underline'
          >
            data protection authority
          </a>{' '}
          or the{' '}
          <a
            href='https://ico.org.uk/make-a-complaint/data-protection-complaints/data-protection-complaints/'
            target='_blank'
            rel='noopener noreferrer'
            className='text-brand-accent hover:underline'
          >
            UK ICO
          </a>
          .
        </p>

        <h2 className='heading-md text-foreground'>8. Children</h2>
        <p>
          Solantis is not directed to children under 18 and we do not knowingly
          collect personal information from them. If you believe a minor has
          provided us with personal information, email{' '}
          <a
            href={`mailto:${PRIVACY_EMAIL}`}
            className='text-brand-accent hover:underline'
          >
            {PRIVACY_EMAIL}
          </a>{' '}
          and we will delete it.
        </p>

        <h2 className='heading-md text-foreground'>9. Cookies</h2>
        <p>
          Details of every cookie we set, what each one does, and how to change
          your consent are on the{' '}
          <a
            href='/cookie-policy'
            className='text-brand-accent hover:underline'
          >
            Cookie Policy
          </a>{' '}
          page. We also honor the Global Privacy Control (GPC) browser signal:
          if your browser sends GPC, we treat it as an opt-out of analytics
          tracking.
        </p>

        <h2 className='heading-md text-foreground'>10. Changes and contact</h2>
        <p>
          We may update this notice from time to time. The &quot;Last
          updated&quot; date above always reflects the most recent change;
          material updates will be communicated within the Services. For any
          question about this notice or your privacy, email{' '}
          <a
            href={`mailto:${PRIVACY_EMAIL}`}
            className='text-brand-accent hover:underline'
          >
            {PRIVACY_EMAIL}
          </a>
          .
        </p>
      </div>
    </PageFrame>
  );
};

export default PrivacyPolicyPage;
