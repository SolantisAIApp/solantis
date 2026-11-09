// Client for POST /tasks/wake-workers: starts the workers if they are idle
// while the user picks their files.

export function wakeWorkers(): void {
  fetch(`${process.env.NEXT_PUBLIC_API_URL}/tasks/wake-workers`, {
    method: 'POST',
    credentials: 'include',
  }).catch(() => {});
}
