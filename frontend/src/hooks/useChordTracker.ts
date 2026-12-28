import { useEffect, useRef, useState } from "react";
import type { AnalysisDemoResponse } from "../services/api";

type TrackerState = {
  prevChord: string | null;
  currentChord: string | null;
  nextChord: string | null;
  progressToNext: number; // 0 → 1
};

const IDLE: TrackerState = { prevChord: null, currentChord: null, nextChord: null, progressToNext: 0 };

function stateAt(chords: AnalysisDemoResponse["chords"], time: number): TrackerState {
  const idx = chords.findIndex((c) => time >= c.start && time < c.end);
  if (idx === -1) return IDLE;
  const current = chords[idx];
  const duration = current.end - current.start;
  return {
    prevChord: chords[idx - 1]?.chord ?? null,
    currentChord: current.chord,
    nextChord: chords[idx + 1]?.chord ?? null,
    progressToNext: duration > 0 ? (time - current.start) / duration : 0,
  };
}

export function useChordTracker(analysisData: AnalysisDemoResponse | null) {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [state, setState] = useState<TrackerState>(IDLE);

  useEffect(() => {
    const chords = analysisData?.chords;
    if (!chords) return;

    const interval = setInterval(() => {
      const video = videoRef.current;
      if (!video) return;
      const next = stateAt(chords, video.currentTime);
      // Same object back = no re-render, so a paused song costs nothing.
      setState((prev) =>
        prev.progressToNext === next.progressToNext &&
        prev.currentChord === next.currentChord &&
        prev.prevChord === next.prevChord &&
        prev.nextChord === next.nextChord
          ? prev
          : next,
      );
    }, 50);

    return () => clearInterval(interval);
  }, [analysisData]);

  return { videoRef, ...state };
}
