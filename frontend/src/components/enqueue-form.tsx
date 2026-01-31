'use client';

import { useForm } from '@tanstack/react-form';
import { useMutation } from '@tanstack/react-query';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import FileInputField from '@/components/file-input-field';
import { enqueueFormSchema } from '@/lib/validation/enqueue-form-schema';

interface EnqueueFormProps {
  onTaskEnqueued?: (taskId: string) => void;
}

const EnqueueForm = ({ onTaskEnqueued }: EnqueueFormProps) => {
  const enqueueMutation = useMutation({
    // define the mutation function to send the files to the backend
    // and manage the state of the mutation
    mutationFn: async (formData: FormData) => {
      const response = await fetch('http://localhost:8000/tasks/enqueue', {
        method: 'POST',
        body: formData,
      });

      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.detail || 'Upload failed');
      }

      return response.json();
    },
    onSuccess: (data) => {
      onTaskEnqueued?.(data.task_id);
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
    <Card className='w-full max-w-2xl p-6'>
      <h2 className='text-2xl font-bold'>
        Recover True Missing Values in Your Dataset
      </h2>
      <p className='mb-6 text-sm text-muted-foreground'>
        Upload your <strong>target dataset</strong> (the one with missing
        values) and a <strong>source dataset</strong> (reference data to fill
        the gaps). You&apos;ll get back your target dataset with missing values
        filled and a confidence score for each imputed value showing how likely
        it is to be correct.
      </p>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          form.handleSubmit();
        }}
        className='space-y-6'
      >
        {/* target file input field */}
        <form.Field name='target_file'>
          {(field) => (
            <FileInputField
              field={field}
              label='Target File'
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
              label='Source File'
              accept='.csv' // TODO: Add .parquet,.xlsx,.xls,.json,.txt when backend supports
              description='Upload CSV file'
            />
          )}
        </form.Field>
        {/* disable button if form is submitting or POST request is pending */}
        <Button
          type='submit'
          disabled={form.state.isSubmitting || enqueueMutation.isPending}
        >
          {form.state.isSubmitting ? 'Uploading...' : 'Submit'}
        </Button>

        {/* show error message if the mutation is unsuccessful */}
        {enqueueMutation.isError && (
          <div className='rounded-lg bg-red-50 p-4 text-red-800'>
            <p className='font-semibold'>Error</p>
            <p className='text-sm'>{enqueueMutation.error.message}</p>
          </div>
        )}
      </form>
    </Card>
  );
};

export default EnqueueForm;
