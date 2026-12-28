import { useEffect, useRef, useState } from "react";
import { api, apiErrorMessage, type AnalysisDemoResponse } from "../services/api";
import { cleanYoutubeUrl } from "../services/youtubeUrl";
import { followJob, type JobProgress } from "../services/jobs";

export function useChordAnalysis(onComplete?: () => void) {
  const [analysisData, setAnalysisData] = useState<AnalysisDemoResponse | null>(null);
  // URL whose analysis is currently loaded (as opposed to whatever is typed in the input)
  const [loadedUrl, setLoadedUrl] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [progress, setProgress] = useState<JobProgress | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Every load gets a ticket; anything still running for an older one is stale.
  const ticketRef = useRef(0);
  const stopRef = useRef<(() => void) | null>(null);
  useEffect(() => () => stopRef.current?.(), []);

  function begin() {
    stopRef.current?.();
    stopRef.current = null;
    setLoading(true);
    setProgress(null);
    setError(null);
    return ++ticketRef.current;
  }

  function finish(message: string | null) {
    setError(message);
    setProgress(null);
    setLoading(false);
  }

  /** Fetch a stored analysis and make it the loaded song. */
  async function load(url: string, ticket: number) {
    try {
      const result = await api.analysis.analyze(url);
      if (ticketRef.current !== ticket) return;
      setAnalysisData(result);
      setLoadedUrl(url);
      finish(null);
    } catch (err) {
      if (ticketRef.current === ticket) finish(apiErrorMessage(err));
    }
    onComplete?.();
  }

  function track(jobId: string, url: string, ticket: number, afterSettled?: () => void) {
    // Not gated on the ticket: the caller's own state (e.g. "reanalyzing")
    // has to be cleared even if another song was picked meanwhile.
    stopRef.current = followJob(jobId, {
      onProgress: (p) => ticketRef.current === ticket && setProgress(p),
      onDone: () => {
        afterSettled?.();
        if (ticketRef.current === ticket) void load(url, ticket);
      },
      onError: (message) => {
        afterSettled?.();
        if (ticketRef.current === ticket) finish(message);
      },
    });
  }

  async function analyze(input: string) {
    // The server stores the clean link, so that's the one to remember
    const url = cleanYoutubeUrl(input) ?? input.trim();
    const ticket = begin();
    try {
      const { job_id } = await api.analysis.startAnalysis(url);
      if (ticketRef.current === ticket) track(job_id, url, ticket);
    } catch (err) {
      if (ticketRef.current === ticket) finish(apiErrorMessage(err));
    }
  }

  // For saved songs that are already cached — skip the job, just fetch the result
  async function loadCached(url: string) {
    await load(url, begin());
  }

  function analyzeWithJobId(jobId: string, url: string, afterSettled?: () => void) {
    const ticket = begin();
    track(jobId, url, ticket, afterSettled);
    // Superseded before it finished: the stream is closed, so settle now.
    const stop = stopRef.current;
    stopRef.current = () => {
      stop?.();
      afterSettled?.();
    };
  }

  /** Re-read the loaded song after its chords changed on the server. */
  async function reload() {
    if (!loadedUrl) return;
    const ticket = ticketRef.current;
    const result = await api.analysis.analyze(loadedUrl).catch(() => null);
    if (result && ticketRef.current === ticket) setAnalysisData(result);
  }

  return { analysisData, loadedUrl, loading, progress, error, analyze, loadCached, analyzeWithJobId, reload };
}
