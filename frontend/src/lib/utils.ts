import { clsx, type ClassValue } from 'clsx';
import { twMerge } from 'tailwind-merge';

const BYTES_PER_KB = 1024;
const BYTES_PER_MB = 1024 * 1024;

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

// a count with thousands separators, e.g. 12423 -> "12,423"
export function formatCount(count: number): string {
  return count.toLocaleString('en-US');
}

// a file size in KB below 1 MB, else in MB with one decimal, e.g. "812 KB"
export function formatFileSize(bytes: number): string {
  const size =
    bytes < BYTES_PER_MB
      ? `${Math.max(1, Math.round(bytes / BYTES_PER_KB))} KB`
      : `${(bytes / BYTES_PER_MB).toFixed(1)} MB`;
  return size;
}
