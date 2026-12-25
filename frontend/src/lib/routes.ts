// The addresses of the app's own pages.

// the upload form, where every run starts
export const APP_PATH = '/app';
const RUN_PATH = '/results/';

// true on the upload form and on a run's pages; the landing page, the
// policies and the 404 belong to no run
export function isRunPage(pathname: string): boolean {
  const runPage = pathname === APP_PATH || pathname.startsWith(RUN_PATH);
  return runPage;
}
