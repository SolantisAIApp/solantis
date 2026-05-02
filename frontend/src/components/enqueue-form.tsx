'use client';

import { useEffect } from 'react';
import { useForm } from '@tanstack/react-form';
import { useMutation } from '@tanstack/react-query';
import { useRouter } from 'next/navigation';
import { useStep } from '@/components/providers/step-provider';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import FileInputField from '@/components/file-input-field';
import { ProcessingView } from '@/components/processing-view';
import { enqueueFormSchema } from '@/lib/validation/enqueue-form-schema';
import { fadeIn, slideUp } from '@/lib/animations/motion-variants';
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
      formData.append('source_files', value.source_files![0]); // gets the source files after submit button is clicked

      enqueueMutation.mutate(formData); // pass form data to the mutation function to send POST request to the backend
    },
  });

  // optimistic UX: as soon as Submit is clicked, swap the form for the
  // sample-mode ProcessingView so the user sees progress immediately
  // while the upload + enqueue request is still in flight. On success
  // we navigate to /results/{task_id} which mounts its own
  // ProcessingView, so the transition reads as continuous.
  if (enqueueMutation.isPending) {
    return (
      <motion.div
        {...fadeIn}
        className='flex min-h-[400px] w-full flex-1 flex-col'
      >
        <ProcessingView mode='sample' />
      </motion.div>
    );
  }

  return (
    // @ts-expect-error
    <motion.div {...slideUp} className='flex w-full flex-col'>
      <Card size='md' className='glass-card flex flex-col p-5 sm:p-8 md:p-10'>
        <h2 className='heading-xl mb-3'>
          Recover missing values from external sources
        </h2>
        <p className='mb-6 text-sm leading-relaxed text-muted-foreground sm:text-base'>
          Upload a target dataset with missing values and a source dataset.
          Solantis matches and fills true values, returning an updated dataset
          with confidence scores.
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
                description='Upload CSV or Parquet file (max 200MB)'
              />
            )}
          </form.Field>

          {/* source file input field */}
          {/* TODO: Change label to "Source Files" when multi-file is supported */}
          <form.Field name='source_files'>
            {(field) => (
              <FileInputField
                field={field}
                label='Source dataset (reference values)'
                accept='.csv,.parquet'
                description='Upload CSV or Parquet file'
                // TODO: Set multiple={true} when multi-file upload is supported
              />
            )}
          </form.Field>
          {/* disable button if form is submitting or POST request is pending */}
          <div className='flex justify-end'>
            <Button
              type='submit'
              disabled={form.state.isSubmitting || enqueueMutation.isPending}
            >
              {form.state.isSubmitting ? 'Uploading...' : 'Submit'}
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
