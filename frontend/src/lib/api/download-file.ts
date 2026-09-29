// Fetches an HTTPS GET into a Blob and triggers a browser download.
// Used for the recovered dataset download via S3 presigned URLs.
// Requires the bucket to allow CORS GETs from the frontend origin.

export async function downloadFile(
  url: string,
  filename: string
): Promise<void> {
  // fetch the full file as a Blob — no streaming or progress
  const res = await fetch(url);
  if (!res.ok) throw new Error(`Download failed: ${res.status}`);
  const blob = await res.blob();

  // create a same-origin Blob URL and trigger the browser's
  // native save-as via a hidden anchor; the download attribute
  // is always respected on same-origin Blob URLs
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
}
