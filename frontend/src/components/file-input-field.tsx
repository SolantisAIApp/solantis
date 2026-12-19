'use client';

/*
  FileInputField — one section of the upload card: its label, a line on
  what the files are for, and a drop zone that also opens the file picker.
  Chosen files show as rows with their name and size, each with Remove.
*/

import * as React from 'react';
import { FileSpreadsheet, Upload } from 'lucide-react';
import { FieldError } from '@/components/ui/field';
import { cn } from '@/lib/utils';

type FileInputFieldProps = {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  field: any; // TanStack Form field object
  label: string;
  // shows a muted "Optional" tag after the label
  optional?: boolean;
  // what the files are for
  description: string;
  // the drop zone's line, e.g. "Drop a CSV or Parquet file"
  dropText: string;
  // the small line under the drop zone's line
  dropHint?: string;
  accept: string;
  multiple?: boolean;
};

const BYTES_PER_KB = 1024;
const BYTES_PER_MB = 1024 * 1024;

// "812 KB" under a megabyte, "1.4 MB" from there on
function formatFileSize(bytes: number): string {
  const size =
    bytes < BYTES_PER_MB
      ? `${Math.max(1, Math.round(bytes / BYTES_PER_KB))} KB`
      : `${(bytes / BYTES_PER_MB).toFixed(1)} MB`;
  return size;
}

const FileInputField = ({
  field,
  label,
  optional = false,
  description,
  dropText,
  dropHint,
  accept,
  multiple = false,
}: FileInputFieldProps) => {
  const inputRef = React.useRef<HTMLInputElement>(null);
  const [isDragging, setIsDragging] = React.useState(false);
  const isInvalid =
    field.state.meta.isTouched && field.state.meta.errors.length > 0;

  const files: File[] = field.state.value
    ? Array.from(field.state.value as FileList)
    : [];

  // a FileList can't be edited, so build a new one and assign it to the
  // input too, so the input and the form hold the same files
  const setFiles = (nextFiles: File[]) => {
    const transfer = new DataTransfer();
    nextFiles.forEach((file) => transfer.items.add(file));
    if (inputRef.current) inputRef.current.files = transfer.files;
    field.handleChange(transfer.files.length > 0 ? transfer.files : null);
  };

  const dropFiles = (event: React.DragEvent<HTMLLabelElement>) => {
    event.preventDefault();
    setIsDragging(false);
    const dropped = Array.from(event.dataTransfer.files);
    setFiles(multiple ? dropped : dropped.slice(0, 1));
    field.handleBlur();
  };

  return (
    <div data-invalid={isInvalid} className='flex flex-col'>
      <div className='flex items-center gap-2 text-[15px] font-semibold'>
        {label}
        {optional && (
          <span className='rounded-md bg-muted px-1.5 py-0.5 text-xs font-medium text-muted-foreground'>
            Optional
          </span>
        )}
      </div>
      <p className='mt-1 mb-3 text-[13px] leading-[1.45] text-muted-foreground'>
        {description}
      </p>

      {/* the native input stays the only focusable control, so screen
          readers get the standard file input; the drop zone is its label */}
      <input
        ref={inputRef}
        id={field.name}
        name={field.name}
        type='file'
        multiple={multiple}
        accept={accept}
        className='peer sr-only'
        onChange={(event) => field.handleChange(event.target.files)}
        onBlur={field.handleBlur}
        aria-invalid={isInvalid}
        aria-label={label}
      />

      {files.length > 0 ? (
        <ul className='flex flex-col gap-2'>
          {files.map((file, index) => (
            <li
              key={`${file.name}-${file.size}-${file.lastModified}`}
              className='flex items-center gap-3.5 rounded-xl border border-border bg-muted/40 px-4 py-3'
            >
              <FileSpreadsheet
                aria-hidden
                className='size-6 shrink-0 text-brand-2'
              />
              <div className='min-w-0'>
                <p className='truncate text-sm font-semibold'>{file.name}</p>
                <p className='text-[12.5px] text-muted-foreground'>
                  {formatFileSize(file.size)}
                </p>
              </div>
              <button
                type='button'
                onClick={() =>
                  setFiles(files.filter((_, kept) => kept !== index))
                }
                aria-label={`Remove ${file.name}`}
                className='ml-auto text-[13px] text-muted-foreground transition-colors duration-(--duration-fast) hover:text-foreground'
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <label
          htmlFor={field.name}
          aria-hidden='true'
          onDragOver={(event) => {
            event.preventDefault();
            setIsDragging(true);
          }}
          onDragLeave={() => setIsDragging(false)}
          onDrop={dropFiles}
          className={cn(
            'flex items-center gap-3.5 rounded-xl border-[1.5px] border-dashed border-line-strong p-4 text-[13px] text-muted-foreground transition-colors duration-(--duration-fast) peer-focus-visible:ring-[3px] peer-focus-visible:ring-ring/50 hover:border-primary sm:p-5 sm:text-sm',
            isDragging && 'border-primary bg-primary/5',
            isInvalid && 'border-destructive'
          )}
        >
          <Upload aria-hidden className='size-6 shrink-0 text-brand-2' />
          <span>
            {dropText}, or{' '}
            <b className='font-semibold text-brand-accent'>browse</b>
            {dropHint && (
              <span className='mt-0.5 block text-xs'>{dropHint}</span>
            )}
          </span>
        </label>
      )}
      {isInvalid && (
        <FieldError className='mt-2' errors={field.state.meta.errors} />
      )}
    </div>
  );
};

export default FileInputField;
