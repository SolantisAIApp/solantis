'use client';

import { useEffect, useRef, useState } from 'react';
import { useForm, useStore } from '@tanstack/react-form';
import { useMutation } from '@tanstack/react-query';
import { useRouter } from 'next/navigation';
import { AnalyticsMask } from '@/components/analytics/analytics-mask';
import { STEPS, useStep } from '@/components/providers/step-provider';
import { Button } from '@/components/ui/button';
import { ExpandableSection } from '@/components/ui/expandable-section';
import { GlowCard } from '@/components/ui/glow-card';
import { PageActions, PageFrame } from '@/components/ui/page-frame';
import FileInputField from '@/components/file-input-field';
import { track } from '@/lib/analytics/track';
import { wakeWorkers } from '@/lib/api/wake-workers';
import { getDeviceHeader } from '@/lib/cookies';
import {
  enqueueFormSchema,
  MAX_SOURCE_FILES,
} from '@/lib/validation/enqueue-form-schema';

const BYTES_PER_MB = 1024 * 1024;

// an upload the API answered with an error status
class UploadError extends Error {
  constructor(
    message: string,
    readonly status: number
  ) {
    super(message);
    this.name = 'UploadError';
  }
}

// the four steps of a run, numbered in the fill view's step colors
const HOW_IT_WORKS = [
  {
    title: 'Solantis checks your data',
    text: 'It works out how to fill each column, in 2 to 4 minutes.',
    color: 'var(--brand-1-strong)',
  },
  {
    title: 'You review the plan',
    text: 'Nothing changes until you approve it.',
    color: 'var(--brand-2-strong)',
  },
  {
    title: 'Solantis fills your dataset',
    text: 'Watch the gaps fill in.',
    color: 'var(--brand-3-strong)',
  },
  {
    title: 'You review the result',
    text: "See each value's confidence and source, and keep only what you trust.",
    color: 'var(--brand-4-strong)',
  },
];

function HowItWorks() {
  return (
    <ExpandableSection
      variant='link'
      title='How it works'
      className='mt-3 sm:mt-8'
    >
      <ol className='mx-auto grid max-w-[820px] gap-3 text-left sm:mt-2.5 sm:mb-2 sm:grid-cols-2 sm:gap-x-12 sm:gap-y-6 sm:px-6'>
        {HOW_IT_WORKS.map(({ title, text, color }, index) => (
          <li
            key={title}
            className='flex items-start gap-2.5 text-[13px] leading-[1.45] text-muted-foreground sm:gap-3 sm:text-[15px] sm:leading-[1.55]'
          >
            <span
              aria-hidden
              className='grid size-[22px] shrink-0 place-items-center rounded-full text-[11px] font-bold sm:text-[13px]'
              style={{
                color,
                background: `color-mix(in srgb, ${color} 22%, transparent)`,
                boxShadow: `0 0 0 1.5px color-mix(in srgb, ${color} 55%, transparent)`,
              }}
            >
              {index + 1}
            </span>
            <span className='text-pretty'>
              <b className='block text-[13.5px] text-foreground sm:mb-1 sm:text-base'>
                {title}
              </b>
              {text}
            </span>
          </li>
        ))}
      </ol>
    </ExpandableSection>
  );
}

const EnqueueForm = () => {
  const router = useRouter();
  const { setStep } = useStep();
  // set in the submit handler before the request starts, so a second click
  // or Enter in the same frame sends nothing; both stay set after success
  // until the planning page shows, and reset only on an error
  const uploadStarted = useRef(false);
  const [isUploading, setIsUploading] = useState(false);

  useEffect(() => {
    setStep(STEPS.upload);
  }, [setStep]);

  // the workers take about a minute to start, so start them if they are
  // idle when the page opens rather than after the user submits
  useEffect(() => {
    wakeWorkers();
  }, []);

  const enqueueMutation = useMutation({
    // define the mutation function to send the files to the backend
    // and manage the state of the mutation
    mutationFn: async (formData: FormData) => {
      const response = await fetch(
        `${process.env.NEXT_PUBLIC_API_URL}/tasks/enqueue`,
        {
          method: 'POST',
          credentials: 'include',
          // send solantis_device so the backend identifies the user by
          // the same id Amplitude uses
          headers: { ...getDeviceHeader() },
          body: formData,
        }
      );

      if (!response.ok) {
        // the API's own errors are JSON with a detail to show; a page in
        // front of it, e.g. the load balancer's 502, answers with HTML
        const errorBody = await response.json().catch(() => null);
        // a 409 already explains itself: the run is on its way
        let errorText = `The upload did not work (error ${response.status}). Please try again.`;
        if (response.status === 409 && errorBody?.detail) {
          errorText = errorBody.detail;
        } else if (errorBody?.detail) {
          errorText = `The upload did not work. ${errorBody.detail}`;
        }
        throw new UploadError(errorText, response.status);
      }

      return response.json();
    },
    onSuccess: (data, formData) => {
      const targetFile = formData.get('target_file') as File;
      track('Dataset Uploaded', {
        // the run gets the id of its first task
        run_id: data.task_id,
        source_count: formData.getAll('source_files').length,
        file_type: targetFile.name.split('.').pop()?.toLowerCase(),
        size_mb: Number((targetFile.size / BYTES_PER_MB).toFixed(2)),
      });
      // open the processing view shown while the backend plans the fill;
      // it moves the nav bar to Planning once it shows
      router.push(`/results/${data.task_id}?stage=planning`);
    },
    // the button comes back, with the error under it
    onError: (error) => {
      track('Upload Failed', {
        // without an answer from the API there is no status
        status: error instanceof UploadError ? error.status : 'network',
      });
      uploadStarted.current = false;
      setIsUploading(false);
    },
  });

  const form = useForm({
    // define initial state when the form first renders
    defaultValues: {
      target_file: null as FileList | null,
      source_files: null as FileList | null,
    },
    // define validators for the form, this is a Zod schema
    // only validate on submit, not on every change
    validators: {
      onSubmit: enqueueFormSchema,
    },
    onSubmit: async ({ value }) => {
      // Schema validation runs before this, so files are guaranteed to be valid here
      // create a new empty FormData object to send the files to the backend
      const formData = new FormData();
      // add files to the FormData object
      formData.append('target_file', value.target_file![0]); // gets the target file after submit button is clicked
      // sources are optional, so append each selected file if any
      for (const sourceFile of Array.from(value.source_files ?? [])) {
        formData.append('source_files', sourceFile);
      }

      enqueueMutation.mutate(formData); // pass form data to the mutation function to send POST request to the backend
    },
  });

  const targetFile = useStore(form.store, (state) => state.values.target_file);
  const hasTarget = (targetFile?.length ?? 0) > 0;

  return (
    <PageFrame
      hero
      title='Fill the missing values in your dataset'
      description='Upload a table with missing values. Solantis finds the actual values in your files, other rows or on the web. It never guesses, and shows how sure it is of every value.'
    >
      <HowItWorks />
      <form
        onSubmit={async (event) => {
          event.preventDefault();
          if (uploadStarted.current) return;
          uploadStarted.current = true;
          setIsUploading(true);
          await form.handleSubmit();
          // a form that fails its checks sends nothing, so the button comes
          // back at once
          if (!form.state.isValid) {
            uploadStarted.current = false;
            setIsUploading(false);
          }
        }}
        className='mt-6 flex flex-col sm:mt-10'
      >
        <GlowCard className='flex flex-col divide-y divide-border *:py-5 *:first:pt-0 *:last:pb-0'>
          <form.Field name='target_file'>
            {(field) => (
              <FileInputField
                field={field}
                label='Target dataset'
                description='The table with missing values to fill.'
                dropText='Drop a CSV or Parquet file'
                dropHint='Up to 200 MB'
                accept='.csv,.parquet'
                onFilesChosen={() =>
                  track('File Selected', { field: 'target' })
                }
              />
            )}
          </form.Field>
          <form.Field name='source_files'>
            {(field) => (
              <FileInputField
                field={field}
                label='Source datasets'
                optional
                description='Files that hold the missing values. Without them, Solantis fills from other rows of your table or from the web.'
                dropText={`Drop up to ${MAX_SOURCE_FILES} CSV or Parquet files`}
                dropHint='Up to 200 MB each'
                accept='.csv,.parquet'
                onFilesChosen={() =>
                  track('File Selected', { field: 'source' })
                }
                multiple
              />
            )}
          </form.Field>
        </GlowCard>

        <PageActions>
          {/* the label changes at once while the files upload, and its
              dots count, so the button never changes size */}
          <Button
            type='submit'
            disabled={!hasTarget || isUploading}
            size='lg'
            className='min-w-[132px] text-[15px]'
          >
            {isUploading ? (
              <span className='counting-dots'>Uploading</span>
            ) : (
              'Start'
            )}
          </Button>
        </PageActions>

        {enqueueMutation.isError && !isUploading && (
          <p
            role='alert'
            className='mt-4 rounded-xl border border-destructive/50 p-4 text-sm'
          >
            {/* the API's message can name the user's columns */}
            <AnalyticsMask>{enqueueMutation.error.message}</AnalyticsMask>
          </p>
        )}
      </form>
    </PageFrame>
  );
};

export default EnqueueForm;
