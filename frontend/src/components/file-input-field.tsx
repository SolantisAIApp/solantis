'use client';

/*
  FileInputField — one section of the upload card: its label, a line on
  what the files are for, and a drop zone that also opens the file picker.
  Chosen files show as rows with their name and size, each with Remove.
*/

import * as React from 'react';
import { FileSpreadsheet, Upload } from 'lucide-react';
import { AnalyticsMask } from '@/components/analytics/analytics-mask';
import { Badge } from '@/components/ui/badge';
import { FieldError } from '@/components/ui/field';
import { cn, formatFileSize } from '@/lib/utils';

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
  // called when the user picks or drops files, not when they remove one
  onFilesChosen: () => void;
};

// "812 KB" under a megabyte, "1.4 MB" from there on
const FileInputField = ({
  field,
  label,
  optional = false,
  description,
  dropText,
  dropHint,
  accept,
  multiple = false,
  onFilesChosen,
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
    if (dropped.length > 0) onFilesChosen();
    field.handleBlur();
  };

  return (
    <div data-invalid={isInvalid} className='flex flex-col'>
      <div className='flex items-center gap-2 text-[15px] font-semibold sm:gap-2.5 sm:text-base'>
        {label}
        {optional && <Badge variant='tag'>Optional</Badge>}
      </div>
      <p className='mt-1 mb-3 text-[13px] leading-[1.45] text-muted-foreground sm:mb-3.5 sm:text-[15px]'>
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
        // amp-block keeps the chosen file's name out of session replays
        className='amp-block peer sr-only'
        onChange={(event) => {
          field.handleChange(event.target.files);
          if (event.target.files?.length) onFilesChosen();
        }}
        onBlur={field.handleBlur}
        aria-invalid={isInvalid}
        aria-label={label}
      />

      {files.length > 0 ? (
        <AnalyticsMask>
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
                  <p className='truncate text-sm font-semibold sm:text-base'>
                    {file.name}
                  </p>
                  <p className='text-[12.5px] text-muted-foreground sm:text-sm'>
                    {formatFileSize(file.size)}
                  </p>
                </div>
                <button
                  type='button'
                  onClick={() =>
                    setFiles(files.filter((_, kept) => kept !== index))
                  }
                  className='relative ml-auto text-[13px] text-muted-foreground transition-colors duration-(--duration-fast) hover:text-foreground'
                >
                  Remove
                  {/* as text, because replays mask no aria-label */}
                  <span className='sr-only'> {file.name}</span>
                </button>
              </li>
            ))}
          </ul>
        </AnalyticsMask>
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
            'flex items-center gap-3.5 rounded-xl border-[1.5px] border-dashed border-line-strong p-4 text-[13px] text-muted-foreground transition-colors duration-(--duration-fast) peer-focus-visible:ring-[3px] peer-focus-visible:ring-ring/50 hover:border-primary sm:gap-4 sm:px-6 sm:py-5 sm:text-base',
            isDragging && 'border-primary bg-primary/5',
            isInvalid && 'border-destructive'
          )}
        >
          <Upload aria-hidden className='size-6 shrink-0 text-brand-2' />
          <span>
            {dropText}, or{' '}
            <b className='font-semibold text-brand-accent'>browse</b>
            {dropHint && (
              <span className='mt-0.5 block text-xs sm:text-sm'>
                {dropHint}
              </span>
            )}
          </span>
        </label>
      )}
      {isInvalid && (
        // the message can name the user's file
        <AnalyticsMask>
          <FieldError className='mt-2' errors={field.state.meta.errors} />
        </AnalyticsMask>
      )}
    </div>
  );
};

export default FileInputField;
