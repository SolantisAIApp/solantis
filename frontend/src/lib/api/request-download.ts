// Client for POST /tasks/{run_id}/download: asks for the filled dataset
// without the fills below a confidence.

import { getDeviceHeader } from '@/lib/cookies';

export interface DownloadRequest {
  // the lowest confidence a filled value needs to stay, from 0 to 1
  min_confidence: number;
  format: 'parquet' | 'csv';
}

export interface DownloadReply {
  download_url: string;
  // the filled values the file holds
  filled_count: number;
}

/**
 * Ask the backend to prepare a filtered file.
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
