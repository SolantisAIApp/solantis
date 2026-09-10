'use client';

import { z } from 'zod';

// keep in sync with MAX_SOURCE_FILES in the API constants
export const MAX_SOURCE_FILES = 3;

const VALID_EXTENSIONS = ['.csv', '.parquet'];

// a run has exactly one target, so it stays a single required file
const targetFileSchema = z
  .custom<FileList>((val) => {
    // no FileList during SSR, so there is nothing to validate yet
    if (typeof FileList === 'undefined') return false;
    // the field was never touched, or holds something other than files
    if (!val || !(val instanceof FileList)) return false;
    // the picker was opened but nothing was chosen
    if (val.length === 0) return false;
    // more than one target dataset per run is not supported
    if (val.length > 1) return false;
    return true;
  }, 'File is required')
  .superRefine((files, ctx) => {
    const file = files[0];
    if (!file || !file.name) {
      ctx.addIssue({
        code: 'custom',
        message: 'File is required',
      });
      return;
    }
    // the graph reads CSV and Parquet only
    if (!VALID_EXTENSIONS.some((ext) => file.name.endsWith(ext))) {
      ctx.addIssue({
        code: 'custom',
        message: 'Target file must be CSV or Parquet',
      });
    }
  });

// sources are optional and capped at MAX_SOURCE_FILES
const sourceFilesSchema = z
  .custom<FileList | null>((val) => {
    // no FileList during SSR, so defer to the browser-side run
    if (typeof FileList === 'undefined') return true;
    // nothing selected is valid: recovery falls back to the target
    if (val === null || val === undefined) return true;
    // the field holds something other than files
    if (!(val instanceof FileList)) return false;
    // the API enforces the same cap, this only saves a round trip
    return val.length <= MAX_SOURCE_FILES;
  }, `Please select at most ${MAX_SOURCE_FILES} source files`)
  .superRefine((files, ctx) => {
    // no sources at all, so there are no extensions to check
    if (!files) return;
    // every file is checked, not just the first
    for (const file of Array.from(files)) {
      const hasValidExt = VALID_EXTENSIONS.some((ext) =>
        file.name.endsWith(ext)
      );
      // the graph reads CSV and Parquet only
      if (!file.name || !hasValidExt) {
        ctx.addIssue({
          code: 'custom',
          message: `Source file "${file.name}" must be CSV or Parquet`,
        });
      }
    }
  });

export const enqueueFormSchema = z.object({
  target_file: targetFileSchema,
  source_files: sourceFilesSchema,
});
