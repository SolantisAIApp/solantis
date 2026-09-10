'use client';

import { useEffect } from 'react';
import { useForm } from '@tanstack/react-form';
import { useMutation } from '@tanstack/react-query';
import { useRouter } from 'next/navigation';
import { useStep } from '@/components/providers/step-provider';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Loader2 } from 'lucide-react';
import FileInputField from '@/components/file-input-field';
import { track } from '@/lib/analytics/track';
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
    setStep(0);
  }, [setStep]);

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
      setStep(1);
      router.push(`/results/${data.task_id}`);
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
    <motion.div {...slideUp} className='flex w-full flex-col'>
      <Card size='md' className='glass-card flex flex-col p-5 sm:p-8 md:p-10'>
        <h2 className='heading-xl mb-3'>
          Recover missing values from external sources
        </h2>
        <p className='mb-6 text-sm leading-relaxed text-muted-foreground sm:text-base'>
          Upload a dataset with missing values, and optionally the files that
          might hold the answers. Solantis tracks down the real values — from
          your sources or from other rows in your own data — and tells you how
          confident it is in each fill, so you know which ones to trust.
        </p>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            form.handleSubmit();
          }}
          className='space-y-5 sm:space-y-6'
        >
          {/* target file input field */}
          <form.Field name='target_file'>
            {(field) => (
              <FileInputField
                field={field}
                label='Target dataset (has missing values)'
                accept='.csv,.parquet'
                description={
                  'Upload CSV or Parquet file (max 200MB). Blank cells ' +
                  'count as missing — text like "unknown" or "NaN" is ' +
                  'treated as a real value.'
                }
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
                description={
                  `Up to ${MAX_SOURCE_FILES} CSV or Parquet files, max ` +
                  '200MB each. Without a source, Solantis attempts ' +
                  'recovery from within your target dataset itself.'
                }
              />
            )}
          </form.Field>
          {/* disable button if form is submitting or POST request is
              pending; pin a min-width that fits the wider "Uploading..."
              state so the button doesn't grow when the spinner appears */}
          <div className='flex justify-end'>
            <Button
              type='submit'
              disabled={form.state.isSubmitting || enqueueMutation.isPending}
              className='min-w-[140px]'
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
      </Card>
    </motion.div>
  );
};

export default EnqueueForm;
