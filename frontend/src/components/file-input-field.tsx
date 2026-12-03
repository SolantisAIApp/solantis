'use client';

import * as React from 'react';
import { X } from 'lucide-react';
import {
  Field,
  FieldLabel,
  FieldDescription,
  FieldError,
} from '@/components/ui/field';

type FileInputFieldProps = {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  field: any; // TanStack Form field object
  label: string;
  accept: string;
  /** File constraints, shown inside the control until files are chosen */
  hint?: string;
  /** What the system does with the field, shown below the control */
  description?: string;
  multiple?: boolean;
};

const FileInputField = ({
  field,
  label,
  accept,
  hint,
  description,
  multiple = false,
}: FileInputFieldProps) => {
  const inputRef = React.useRef<HTMLInputElement>(null);
  const isInvalid =
    field.state.meta.isTouched && field.state.meta.errors.length > 0;

  const files: File[] = field.state.value
    ? Array.from(field.state.value as FileList)
    : [];

  // a FileList can't be edited, so rebuild one without the dropped file
  // and assign it back so the input and the form hold the same value
  const removeFile = (indexToDrop: number) => {
    const transfer = new DataTransfer();
    files.forEach((file, index) => {
      if (index !== indexToDrop) transfer.items.add(file);
    });
    if (inputRef.current) inputRef.current.files = transfer.files;
    field.handleChange(transfer.files.length > 0 ? transfer.files : null);
  };

  return (
    // a white box like the plan's sections, with type sizes matching them
    <Field
      data-invalid={isInvalid}
      className='rounded-xl border bg-background px-4 py-5 sm:px-5'
    >
      <FieldLabel htmlFor={field.name} className='text-base font-semibold'>
        {label}
      </FieldLabel>

      <div className='border-input has-aria-invalid:border-destructive flex min-h-12 w-full flex-wrap items-center gap-3 rounded-md border bg-transparent px-4 py-2 dark:bg-input/30'>
        {/* the native input stays the only focusable control, so screen
            readers get the standard file input and the visible trigger
            below is a label pointing at it */}
        <input
          ref={inputRef}
          id={field.name}
          name={field.name}
          type='file'
          multiple={multiple}
          accept={accept}
          className='peer sr-only'
          onChange={(e) => field.handleChange(e.target.files)}
          onBlur={field.handleBlur}
          aria-invalid={isInvalid}
        />
        <label
          htmlFor={field.name}
          aria-hidden='true'
          className='text-brand-accent peer-focus-visible:ring-ring/50 cursor-pointer rounded text-[15px] font-medium peer-focus-visible:ring-[3px]'
        >
          {files.length > 0
            ? 'Change'
            : multiple
              ? 'Choose files'
              : 'Choose file'}
        </label>

        {files.length === 0 ? (
          hint && <span className='text-muted-foreground text-sm'>{hint}</span>
        ) : (
          <div className='flex flex-wrap items-center gap-1.5'>
            {files.map((file, index) => (
              <span
                key={`${file.name}-${file.size}-${file.lastModified}`}
                className='border-success/30 bg-success/10 text-success flex items-center gap-1 rounded border px-2 py-0.5 text-xs'
              >
                {file.name}
                <button
                  type='button'
                  onClick={() => removeFile(index)}
                  aria-label={`Remove ${file.name}`}
                  className='text-destructive/70 hover:text-destructive cursor-pointer'
                >
                  <X className='size-3' />
                </button>
              </span>
            ))}
          </div>
        )}
      </div>

      {description && (
        <FieldDescription className='text-[15px] text-foreground'>
          {description}
        </FieldDescription>
      )}
      {isInvalid && <FieldError errors={field.state.meta.errors} />}
    </Field>
  );
};

export default FileInputField;
