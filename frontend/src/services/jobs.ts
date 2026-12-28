import { api } from "./api";

export type JobProgress = { status: string; percentage: number; message: string };

// EventSource reconnects by itself; this is how many times in a row it may
// fail before we call the server unreachable.
const MAX_FAILURES = 5;

/**
 * Follow a backend job's progress stream until it finishes. Exactly one of
 * onDone / onError is called, unless the returned stop function comes first.
 */
export function followJob(
  jobId: string,
  handlers: {
    onProgress?: (progress: JobProgress) => void;
    onDone: (message: string) => void;
    onError: (message: string) => void;
  },
): () => void {
  const source = api.analysis.streamProgress(jobId);
  let failures = 0;

  source.onmessage = (event) => {
    failures = 0;
    const progress = JSON.parse(event.data) as JobProgress;
    if (progress.status === "completed") {
      source.close();
      handlers.onDone(progress.message);
    } else if (progress.status === "error") {
      source.close();
      handlers.onError(progress.message || "Something went wrong");
    } else {
      handlers.onProgress?.(progress);
    }
  };

  source.onerror = () => {
    failures++;
    if (source.readyState !== EventSource.CLOSED && failures <= MAX_FAILURES) return;
    source.close();
    handlers.onError("Lost connection to the server");
  };

  return () => source.close();
}
