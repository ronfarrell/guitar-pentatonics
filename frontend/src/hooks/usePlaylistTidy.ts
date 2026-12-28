import { useCallback, useEffect, useRef, useState } from "react";
import { api, apiErrorMessage, type TidyRun } from "../services/api";
import { followJob } from "../services/jobs";

const DISMISSED_KEY = "tidy-dismissed";

/** Has the server sort loose songs into playlists, and takes it back on request. */
export function usePlaylistTidy(onChanged: () => Promise<unknown>) {
  const [progress, setProgress] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [run, setRun] = useState<TidyRun | null>(null);
  // Hiding the summary keeps the undo; it moves to a small link
  const [dismissed, setDismissed] = useState(() => Number(localStorage.getItem(DISMISSED_KEY)) || 0);
  const stopRef = useRef<(() => void) | null>(null);

  // If this fails only the summary is missing; the playlists are what matters
  const load = useCallback(() => api.playlists.lastTidy().then(setRun, () => {}), []);

  useEffect(() => {
    void load();
    return () => stopRef.current?.();
  }, [load]);

  const dismiss = (id: number) => {
    localStorage.setItem(DISMISSED_KEY, String(id));
    setDismissed(id);
  };

  async function start() {
    setNotice(null);
    setProgress("Starting...");
    const finish = (message: string | null) => {
      setProgress(null);
      setNotice(message);
    };
    try {
      const { job_id } = await api.playlists.tidy();
      stopRef.current = followJob(job_id, {
        onProgress: (p) => setProgress(p.message),
        onDone: async (runId) => {
          await Promise.all([onChanged(), load()]);
          finish(runId ? null : "No clear home for the songs that are left, so they stay in All Songs.");
        },
        onError: finish,
      });
    } catch (err) {
      finish(apiErrorMessage(err));
    }
  }

  async function undo() {
    if (!run) return;
    try {
      await api.playlists.undoTidy(run.id);
      // An older tidy-up may come up next; it was dealt with long ago
      dismiss(run.id);
      setNotice("Undone. Everything is back where it was.");
    } catch (err) {
      setNotice(apiErrorMessage(err));
    }
    await Promise.all([onChanged(), load()]);
  }

  return {
    progress,
    notice,
    clearNotice: () => setNotice(null),
    run,
    open: !!run && run.id > dismissed,
    start,
    undo,
    dismiss: () => run && dismiss(run.id),
    reopen: () => dismiss(0),
  };
}
