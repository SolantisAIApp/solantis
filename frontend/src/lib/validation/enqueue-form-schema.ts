'use client';

import { z } from 'zod';

// TODO: Multi-file upload planned for future - remove maxFiles validation
const fileListSchema = z.custom<FileList>((val) => {
  // ensure this is only run in the browser
  if (typeof FileList === 'undefined') return false;
  // Check if file is selected
  if (!val || !(val instanceof FileList)) return false;
  if (val.length === 0) return false;
  if (val.length > 1) return false; // TODO: Remove this check when multi-file is supported
  return true;
}, 'File is required');

const targetFileSchema = fileListSchema.superRefine((files, ctx) => {
  const file = files[0];
  if (!file || !file.name) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      message: 'File is required',
    });
    return;
  }
  if (!file.name.endsWith('.csv')) {
    // TODO: Re-enable when backend supports: || file.name.endsWith('.parquet')
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      message: 'Target file must be CSV',
    });
  }
});

const sourceFilesSchema = fileListSchema.superRefine((files, ctx) => {
  const file = files[0];
  if (!file || !file.name) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      message: 'File is required',
    });
    return;
  }
  const validExtensions = [
    '.csv',
    // TODO: Re-enable when backend supports:
    // '.parquet',
    // '.xlsx',
    // '.xls',
    // '.json',
    // '.txt',
  ];
  if (!validExtensions.some((ext) => file.name.endsWith(ext))) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      message: 'Source file must be CSV',
    });
  }
});

export const enqueueFormSchema = z.object({
  target_file: targetFileSchema,
  source_files: sourceFilesSchema,
});
