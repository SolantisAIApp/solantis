// Fetches an HTTPS GET in parts, counting the bytes, and saves it with a
// browser download. Used for the filled dataset from its S3 presigned URL.
// Requires the bucket to allow CORS GETs from the frontend origin.

// the share of the file received so far, from 0 to 1, or null when the
// server sent no file size
export type DownloadProgress = number | null;

/**
 * Download a file and save it under the given name.
 *
 * @param url The file's address, e.g. an S3 presigned URL.
 * @param filename The name the browser saves it as, e.g.
 *   "filled_dataset.parquet".
 * @param onProgress Called after each part with the share received.
 * @returns The size of the saved file in bytes.
 */
export async function downloadFile(
  url: string,
  filename: string,
  onProgress: (progress: DownloadProgress) => void
): Promise<number> {
  const res = await fetch(url);
  if (!res.ok || !res.body) throw new Error(`Download failed: ${res.status}`);
  // Content-Length is readable across origins without an expose header
  const totalBytes = Number(res.headers.get('content-length')) || null;

  const reader = res.body.getReader();
  const parts: Uint8Array<ArrayBuffer>[] = [];
  let receivedBytes = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    parts.push(value);
    receivedBytes += value.byteLength;
    onProgress(totalBytes ? Math.min(1, receivedBytes / totalBytes) : null);
  }
  const blob = new Blob(parts, {
    type: res.headers.get('content-type') ?? undefined,
  });

  // a same-origin Blob URL always honors the anchor's download name
  const blobUrl = URL.createObjectURL(blob);
  try {
    const link = document.createElement('a');
    link.href = blobUrl;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
  } finally {
    URL.revokeObjectURL(blobUrl);
  }
  return blob.size;
}
