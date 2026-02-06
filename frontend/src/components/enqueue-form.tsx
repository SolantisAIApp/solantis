'use client';

import { useForm } from '@tanstack/react-form';
import { useMutation } from '@tanstack/react-query';
import { useRouter } from 'next/navigation';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import FileInputField from '@/components/file-input-field';
import { enqueueFormSchema } from '@/lib/validation/enqueue-form-schema';
import { slideUp } from '@/lib/animations/motion-variants';
import { motion } from 'framer-motion';

const EnqueueForm = () => {
  const router = useRouter();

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
      // redirect to the results page with the task id
      // as soon as the task is available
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

  return (
    // @ts-expect-error
    <motion.div
      {...slideUp}
      className='flex h-[32rem] w-full max-w-2xl flex-col p-6'
    >
      <Card className='glass-card flex h-[34rem] w-full max-w-2xl flex-col p-8'>
        <h2 className='mb-3 text-2xl font-bold'>
          Recover missing values from external sources
        </h2>
        <p className='mb-4 text-sm leading-relaxed text-muted-foreground'>
          Upload your target dataset and a source dataset you believe may
          contain the missing values. Horizon finds matching true values from
          the source dataset and fills them into the target dataset. You&apos;ll
          receive an updated dataset with a fill summary and confidence scores.
        </p>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            form.handleSubmit();
          }}
          className='space-y-4'
        >
          {/* target file input field */}
          <form.Field name='target_file'>
            {(field) => (
              <FileInputField
                field={field}
                label='Target dataset (has missing values)'
                accept='.csv' // TODO: Add .parquet when backend supports
                description='Upload CSV file (max 200MB)'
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
                accept='.csv' // TODO: Add .parquet,.xlsx,.xls,.json,.txt when backend supports
                description='Upload CSV file'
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
