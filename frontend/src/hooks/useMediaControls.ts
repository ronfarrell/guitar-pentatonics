import { useEffect, useRef, useState } from "react";
import type { RefObject } from "react";
import { loadVolume, saveVolume } from "../services/sessionStore";

export const SONG_SPEEDS = [0.5, 0.6, 0.7, 0.75, 0.8, 0.9, 1, 1.1, 1.25];

export type MediaControls = {
  playing: boolean;
  currentTime: number;
  duration: number;
  volume: number;
  repeat: boolean;
  togglePlay: () => void;
  stop: () => void;
  restart: () => void;
  seek: (t: number) => void;
  setVolumeLevel: (v: number) => void;
  toggleRepeat: () => void;
  /** Playback speed, 1 = normal. Pitch is preserved. */
  speed: number;
  setSpeed: (speed: number) => void;
  formatTime: (s: number) => string;
};

export function useMediaControls(
  videoRef: RefObject<HTMLVideoElement | null>,
  videoSrc: string | null,
): MediaControls {
  const [playing, setPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  // Restored from the last session; the effect below applies it to the
  // element as soon as one is mounted.
  const [volume, setVolume] = useState(loadVolume);
  const [repeat, setRepeat] = useState(false);
  const repeatRef = useRef(false);
  const [speed, setSpeedState] = useState(1);
  const speedRef = useRef(1);
  const volumeRef = useRef(volume);

  useEffect(() => {
    const video = videoRef.current;
    if (!video || !videoSrc) return;

    video.volume = volumeRef.current;
    // Loading a source resets playbackRate to defaultPlaybackRate
    video.defaultPlaybackRate = speedRef.current;
    video.playbackRate = speedRef.current;
    setPlaying(!video.paused);
    setCurrentTime(video.currentTime);
    if (video.readyState >= 1) setDuration(video.duration);

    const onPlay = () => setPlaying(true);
    const onPause = () => setPlaying(false);
    const onTimeUpdate = () => setCurrentTime(video.currentTime);
    const onLoadedMetadata = () => setDuration(video.duration);
    // The single funnel for level changes — the slider, and anything else
    // that writes to the element — so persistence can't be bypassed.
    const onVolumeChange = () => {
      volumeRef.current = video.volume;
      setVolume(video.volume);
      saveVolume(video.volume);
    };
    const onEnded = () => {
      if (repeatRef.current) {
        video.currentTime = 0;
        video.play();
      }
    };

    video.addEventListener("play", onPlay);
    video.addEventListener("pause", onPause);
    video.addEventListener("timeupdate", onTimeUpdate);
    video.addEventListener("loadedmetadata", onLoadedMetadata);
    video.addEventListener("volumechange", onVolumeChange);
    video.addEventListener("ended", onEnded);

    return () => {
      video.removeEventListener("play", onPlay);
      video.removeEventListener("pause", onPause);
      video.removeEventListener("timeupdate", onTimeUpdate);
      video.removeEventListener("loadedmetadata", onLoadedMetadata);
      video.removeEventListener("volumechange", onVolumeChange);
      video.removeEventListener("ended", onEnded);
    };
  }, [videoSrc]); // eslint-disable-line react-hooks/exhaustive-deps

  function togglePlay() {
    const v = videoRef.current;
    if (!v) return;
    if (v.paused) void v.play();
    else v.pause();
  }

  function stop() {
    const v = videoRef.current;
    if (!v) return;
    v.pause();
    v.currentTime = 0;
  }

  function restart() {
    const v = videoRef.current;
    if (!v) return;
    v.currentTime = 0;
    v.play();
  }

  function seek(time: number) {
    const v = videoRef.current;
    if (!v) return;
    v.currentTime = time;
  }

  function toggleRepeat() {
    const next = !repeatRef.current;
    repeatRef.current = next;
    setRepeat(next);
  }

  function setSpeed(next: number) {
    speedRef.current = next;
    setSpeedState(next);
    const v = videoRef.current;
    if (!v) return;
    v.defaultPlaybackRate = next;
    v.playbackRate = next;
  }

  function setVolumeLevel(level: number) {
    volumeRef.current = level;
    saveVolume(level);
    const v = videoRef.current;
    // Still worth remembering with no video mounted — that's exactly the
    // state a refresh lands in.
    if (!v) {
      setVolume(level);
      return;
    }
    v.volume = level;
  }

  function formatTime(s: number) {
    if (!isFinite(s) || s < 0) return "0:00";
    const m = Math.floor(s / 60);
    const sec = Math.floor(s % 60);
    return `${m}:${sec.toString().padStart(2, "0")}`;
  }

  return { playing, currentTime, duration, volume, repeat, togglePlay, stop, restart, seek, setVolumeLevel, toggleRepeat, speed, setSpeed, formatTime };
}
