'use client';

import { z } from 'zod';

// TODO: Multi-file upload planned for future - remove maxFiles validation
const fileListSchema = z
  .custom<FileList>((val) => {
    // ensure this is only run in the browser, the FileList object is not defined in the server
    // this code is run when form values change, which is in the browser
    if (typeof FileList === 'undefined') return false;
    return val instanceof FileList;
  }, 'Invalid file input')
  .refine((files) => files.length > 0, 'File is required')
  .refine((files) => files.length <= 1, 'Only 1 file allowed for now'); // TODO: Remove this line when multi-file is supported

const targetFileSchema = fileListSchema.refine((files) => {
  const file = files[0];
  return file.name.endsWith('.csv') || file.name.endsWith('.parquet');
}, 'Target file must be CSV or Parquet');

const sourceFilesSchema = fileListSchema.refine((files) => {
  const file = files[0];
  const validExtensions = [
    '.csv',
    '.parquet',
    '.xlsx',
    '.xls',
    '.json',
    '.txt',
  ];
  return validExtensions.some((ext) => file.name.endsWith(ext));
}, 'Source file must be CSV, Parquet, XLSX, XLS, JSON, or TXT');

export const enqueueFormSchema = z.object({
  target_file: targetFileSchema,
  source_files: sourceFilesSchema,
});
