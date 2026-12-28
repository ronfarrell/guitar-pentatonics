import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from "react";
import type { RefObject } from "react";
import type { GuitarNote, GuitarTab } from "../services/api";
import { TabEngine } from "../services/tabEngine";
import { lastStarted, splitPhrases, toStrokes, type Phrase } from "../theory/phrases";
import type { MediaControls } from "./useMediaControls";

/** "practice" plays the tab's own notes; "song" is the recording. */
export type TabMode = "practice" | "song";

export const PRACTICE_SPEEDS = [0.25, 0.4, 0.5, 0.6, 0.75, 0.9, 1];

const SHORTEST_LOOP = 0.3;

/**
 * Transport for the solo tab. The same buttons drive either the notes alone
 * or the recording, and only one of the two is ever playing.
 */
export function useTabPlayer(
  tab: GuitarTab | null,
  videoRef: RefObject<HTMLVideoElement | null>,
  media: MediaControls,
) {
  const notes = tab?.notes ?? null;
  const [engine] = useState(() => new TabEngine());
  const [mode, setModeState] = useState<TabMode>("song");
  const [practiceSpeed, setPracticeSpeed] = useState(0.5);
  // Belongs to one set of notes, so a new song starts without a loop
  const [loopState, setLoopState] = useState<{ notes: GuitarNote[]; loop: Phrase } | null>(null);
  const loop = loopState && loopState.notes === notes ? loopState.loop : null;

  const strokes = useMemo(() => toStrokes(notes ?? []), [notes]);
  const phrases = useMemo(() => splitPhrases(strokes), [strokes]);
  const enginePlaying = useSyncExternalStore(engine.subscribe, engine.isPlaying);
  const practicing = mode === "practice" && !!notes?.length;
  const playing = practicing ? enginePlaying : media.playing;

  const getTime = useCallback(
    () => (practicing ? engine.time() : (videoRef.current?.currentTime ?? 0)),
    [practicing, engine, videoRef],
  );

  useEffect(() => {
    engine.setNotes(notes ?? []);
    engine.seek(videoRef.current?.currentTime ?? 0);
    return () => engine.pause();
  }, [engine, notes, videoRef]);
  useEffect(() => () => engine.dispose(), [engine]);
  useEffect(() => engine.setLoop(loop), [engine, loop]);
  useEffect(() => engine.setSpeed(practiceSpeed), [engine, practiceSpeed]);
  useEffect(() => engine.setVolume(media.volume), [engine, media.volume]);

  // Starting the video anywhere else in the app means "with the song"
  useEffect(() => {
    const video = videoRef.current;
    if (!video || !notes) return;
    const onPlay = () => {
      engine.pause();
      setModeState("song");
    };
    video.addEventListener("play", onPlay);
    return () => video.removeEventListener("play", onPlay);
  }, [engine, notes, videoRef]);

  // Keep the recording inside the loop. Seeking past it is allowed.
  useEffect(() => {
    if (!loop || practicing || !media.playing) return;
    let frame = 0;
    let last = videoRef.current?.currentTime ?? 0;
    const tick = () => {
      const video = videoRef.current;
      if (video) {
        const time = video.currentTime;
        if (last < loop.end && time >= loop.end && time - last < 1) video.currentTime = loop.start;
        last = video.currentTime;
      }
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [loop, practicing, media.playing, videoRef]);

  // The paused video follows along, so chords and the media bar agree
  const parkVideo = (time: number) => {
    const video = videoRef.current;
    if (video?.paused) video.currentTime = time;
  };

  const seek = (time: number) => {
    if (practicing) {
      engine.seek(time);
      parkVideo(time);
    } else media.seek(time);
  };

  const pause = () => {
    if (practicing) {
      engine.pause();
      parkVideo(engine.time());
    } else videoRef.current?.pause();
  };

  const togglePlay = () => {
    if (playing) pause();
    else if (practicing) engine.play();
    else {
      const time = getTime();
      if (loop && (time < loop.start || time >= loop.end)) media.seek(loop.start);
      media.togglePlay();
    }
  };

  const setMode = (next: TabMode) => {
    if (next === mode) return;
    if (next === "practice") {
      videoRef.current?.pause();
      engine.seek(videoRef.current?.currentTime ?? 0);
    } else {
      engine.pause();
      parkVideo(engine.time());
    }
    setModeState(next);
  };

  /** Stop on the next (1) or previous (-1) note or chord and sound it. */
  const stepNote = (by: 1 | -1) => {
    if (!strokes.length) return;
    const index = lastStarted(strokes, getTime() + 0.002);
    const stroke = strokes[Math.min(strokes.length - 1, Math.max(0, index + by))];
    pause();
    seek(stroke.start);
    engine.pluck(stroke.notes);
  };

  const phraseIndex = () => Math.max(0, lastStarted(phrases, getTime() + 0.002));

  const applyLoop = (next: Phrase | null) =>
    setLoopState(next && notes ? { notes, loop: next } : null);

  /** Move a phrase on or back, taking the loop along if there is one. */
  const stepPhrase = (by: 1 | -1) => {
    if (!phrases.length) return;
    const time = getTime();
    const index = phraseIndex();
    // Like a CD player: "back" first returns to the start of this one
    const restart = by === -1 && !loop && time - phrases[index].start > 1;
    const target = restart || time < phrases[0].start
      ? index
      : Math.min(phrases.length - 1, Math.max(0, index + by));
    if (loop) applyLoop(phrases[target]);
    seek(phrases[target].start);
  };

  const toggleLoop = () => applyLoop(loop ? null : (phrases[phraseIndex()] ?? null));

  /** Put one end of the loop at the playhead. */
  const setLoopEdge = (edge: "start" | "end") => {
    const time = getTime();
    const phrase = phrases[phraseIndex()];
    if (!phrase) return;
    const current = loop ?? phrase;
    if (edge === "start") {
      const end = current.end > time + SHORTEST_LOOP ? current.end : phrase.end;
      applyLoop({ start: time, end: Math.max(end, time + SHORTEST_LOOP) });
    } else {
      const start = current.start < time - SHORTEST_LOOP ? current.start : phrase.start;
      applyLoop({ start: Math.max(0, Math.min(start, time - SHORTEST_LOOP)), end: Math.max(time, SHORTEST_LOOP) });
    }
  };

  return {
    mode, setMode, practicing, playing, togglePlay, seek, getTime,
    stepNote, stepPhrase, strokes, phrases, loop, toggleLoop, setLoopEdge,
    speed: practicing ? practiceSpeed : media.speed,
    setSpeed: practicing ? setPracticeSpeed : media.setSpeed,
    formatTime: media.formatTime,
  };
}

export type TabPlayer = ReturnType<typeof useTabPlayer>;
