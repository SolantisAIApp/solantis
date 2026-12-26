// Client for POST /tasks/{run_id}/download: asks for a new link to the
// filled dataset, without the fills below a confidence.

import { getDeviceHeader } from '@/lib/cookies';

export interface DownloadRequest {
  // the lowest confidence a filled value needs to stay, from 0 to 1
  min_confidence: number;
  format: 'parquet' | 'csv';
}

export interface DownloadReply {
  download_url: string;
  // the filled values the file holds; null when it holds every fill
  filled_count: number | null;
}

/**
 * Ask the backend for a link to the file, filtered when needed.
 *
 * @param runId The run whose result the user downloads.
 * @param request The lowest confidence to keep and the file format.
 * @returns The file's link and how many filled values it holds.
 */
export async function requestDownload(
  runId: string,
  request: DownloadRequest
): Promise<DownloadReply> {
  const response = await fetch(
    `${process.env.NEXT_PUBLIC_API_URL}/tasks/${runId}/download`,
    {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...getDeviceHeader() },
      body: JSON.stringify(request),
    }
  );
  if (!response.ok) throw new Error(`Download failed: ${response.status}`);
  const reply: DownloadReply = await response.json();
  return reply;
}
