'use client';

import { useEffect } from 'react';
import { useForm } from '@tanstack/react-form';
import { useMutation } from '@tanstack/react-query';
import { useRouter } from 'next/navigation';
import { STEPS, useStep } from '@/components/providers/step-provider';
import { Button } from '@/components/ui/button';
import { GlowCard } from '@/components/ui/glow-card';
import { Loader2 } from 'lucide-react';
import FileInputField from '@/components/file-input-field';
import { track } from '@/lib/analytics/track';
import { wakeWorkers } from '@/lib/api/wake-workers';
import { getDeviceHeader } from '@/lib/cookies';
import {
  enqueueFormSchema,
  MAX_SOURCE_FILES,
} from '@/lib/validation/enqueue-form-schema';
import { slideUp } from '@/lib/animations/motion-variants';
import { motion } from 'framer-motion';

const EnqueueForm = () => {
  const router = useRouter();
  const { setStep } = useStep();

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
        const error = await response.json();
        throw new Error(error.detail || 'Upload failed');
      }

      return response.json();
    },
    onSuccess: (data) => {
      track('Dataset Uploaded');
      setStep(STEPS.planning);
      // open the processing view shown while the backend plans the fill
      router.push(`/results/${data.task_id}?stage=planning`);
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

  return (
    // @ts-expect-error
    <motion.div
      {...slideUp}
      className='mx-auto flex w-full max-w-4xl flex-col gap-3'
    >
      {/* the value proposition, the page's headline */}
      <header className='mt-10 mb-12 flex flex-col gap-4'>
        {/* one line on desktop */}
        <h1 className='font-display text-[30px] leading-tight font-semibold tracking-[-0.03em] sm:text-[40px]'>
          Fill the missing values in your dataset
        </h1>
        <p className='max-w-3xl text-base leading-relaxed'>
          Upload a target dataset with missing values, and optionally source
          datasets to fill them from. Solantis fills each gap with a value found
          in your sources, in other rows of your target dataset or on the web,
          and gives every fill a confidence score.
        </p>
      </header>

      {/* the step title, in the same style as the plan page's title */}
      <h2 className='heading-lg font-heading'>
        What dataset do you want to fill?
      </h2>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          form.handleSubmit();
        }}
        className='flex flex-col gap-3'
      >
        <GlowCard>
          {/* the plan card's style, each field in a white box like the
              plan's sections */}
          <div className='flex flex-col gap-3.5 rounded-2xl border bg-card p-4 sm:p-9'>
            {/* target file input field */}
            <form.Field name='target_file'>
              {(field) => (
                <FileInputField
                  field={field}
                  label='Target dataset (has missing values)'
                  accept='.csv,.parquet'
                  hint='CSV or Parquet, max 200MB'
                  description='Only blank cells count as missing.'
                />
              )}
            </form.Field>

            {/* source file input field */}
            <form.Field name='source_files'>
              {(field) => (
                <FileInputField
                  field={field}
                  label='Source datasets (optional)'
                  accept='.csv,.parquet'
                  multiple={true}
                  hint={`CSV or Parquet, up to ${MAX_SOURCE_FILES} files, 200MB each`}
                  description={
                    'If none provided, Solantis attempts to fill from ' +
                    'related rows and columns within your target dataset ' +
                    'or from the web.'
                  }
                />
              )}
            </form.Field>
          </div>
        </GlowCard>
        {/* disable button if form is submitting or POST request is
              pending; pin a min-width that fits the wider "Uploading..."
              state so the button doesn't grow when the spinner appears */}
        <div className='flex justify-end'>
          <Button
            type='submit'
            disabled={form.state.isSubmitting || enqueueMutation.isPending}
            size='lg'
            className='min-w-[140px] text-[15px]'
          >
            {(form.state.isSubmitting || enqueueMutation.isPending) && (
              <Loader2 className='size-4 animate-spin' />
            )}
            {form.state.isSubmitting || enqueueMutation.isPending
              ? 'Uploading...'
              : 'Submit'}
          </Button>
        </div>

        {/* show error message if the mutation is unsuccessful */}
        {enqueueMutation.isError && (
          <div className='rounded-lg bg-destructive/10 p-4 text-destructive'>
            <p className='font-semibold'>Error</p>
            <p className='text-sm'>{enqueueMutation.error.message}</p>
          </div>
        )}
      </form>
    </motion.div>
  );
};

export default EnqueueForm;
