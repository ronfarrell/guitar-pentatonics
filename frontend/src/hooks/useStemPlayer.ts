import { useEffect, useMemo, useRef, useState } from "react";
import type { RefObject } from "react";
import { api, apiErrorMessage, mediaUrl } from "../services/api";
import { activateAnalyser, registerMedia, setMediaGain } from "../services/audioGraph";
import { followJob } from "../services/jobs";

export const STEM_NAMES = ["vocals", "drums", "bass", "guitar", "piano", "other"] as const;
// Beta: the guitar stem re-split into rhythm/lead. Optional add-ons that only
// exist once the user runs the guitar split.
export const BETA_GUITAR_STEMS = ["guitar_rhythm", "guitar_lead"] as const;
export type StemName =
  | (typeof STEM_NAMES)[number]
  | (typeof BETA_GUITAR_STEMS)[number];
/** One mixer strip. A muted stem keeps its level for when it comes back. */
export type StemChannel = { level: number; muted: boolean };
export type StemMix = {
  channels: Record<string, StemChannel>;
  /** While any stem is soloed, only soloed stems are heard. */
  solo: string[];
};

/**
 * The stems to actually play/show for a given stem set, in a stable order.
 * When the beta rhythm/lead split exists we surface those two in place of the
 * combined `guitar` stem (playing all three would double the guitar).
 */
export function playableStems(stems: Record<string, string>): StemName[] {
  const hasRoles = !!stems.guitar_rhythm && !!stems.guitar_lead;
  const names: StemName[] = [];
  for (const name of STEM_NAMES) {
    if (name === "guitar" && hasRoles) {
      names.push("guitar_rhythm", "guitar_lead");
    } else if (stems[name]) {
      names.push(name);
    }
  }
  return names;
}

export type StemPlayer = {
  /** Mic button: instrumental (vocals-stripped) playback, or the vocals stem when the mixer is active */
  vocalsOff: boolean;
  vocalsBusy: boolean;
  vocalsProgress: number;
  toggleVocals: () => void;

  /** Stem mixer */
  stemsAvailable: boolean;
  mixActive: boolean;
  mix: StemMix;
  /** Whether a stem can be heard, with mutes and solos taken into account */
  isAudible: (stem: StemName) => boolean;
  channel: (stem: StemName) => StemChannel;
  setStemLevel: (stem: StemName, level: number) => void;
  toggleMute: (stem: StemName) => void;
  toggleSolo: (stem: StemName) => void;
  resetMix: () => void;
  setMixActive: (on: boolean) => void;
  generateStems: () => void;
  /** The stems predate the current separation; generateStems() redoes them */
  stemsOutdated: boolean;
  stemsBusy: boolean;
  stemsProgress: number;
  /** Ordered stems to show in the mixer (accounts for the beta guitar split) */
  mixerStems: StemName[];

  /** Beta: split the guitar stem into rhythm/lead */
  guitarSplitAvailable: boolean;
  splitGuitar: () => void;
  guitarSplitBusy: boolean;
  guitarSplitProgress: number;

  error: string | null;
};

const DEFAULT_MIX: StemMix = { channels: {}, solo: [] };
const DEFAULT_CHANNEL: StemChannel = { level: 1, muted: false };

const channelOf = (mix: StemMix, name: string) => mix.channels[name] ?? DEFAULT_CHANNEL;

/** How loud a stem plays, 0 to 1, before the master volume. */
function gainOf(mix: StemMix, name: string): number {
  if (mix.solo.length > 0 ? !mix.solo.includes(name) : channelOf(mix, name).muted) return 0;
  return channelOf(mix, name).level;
}

const withChannel = (mix: StemMix, name: string, patch: Partial<StemChannel>): StemMix => ({
  ...mix,
  channels: { ...mix.channels, [name]: { ...channelOf(mix, name), ...patch } },
});

// Keeping the tracks with the video: far out, they stop and restart in place,
// which is audible, so smaller drift is instead worked off by playing slightly
// fast or slow until within SYNCED. Every track always gets the same treatment,
// because being out of step with each other is far more audible than being a
// few hundredths of a second off the picture.
const HARD_SYNC = 0.25;
const SOFT_SYNC = 0.04;
const SYNCED = 0.01;
const MAX_SPREAD = 0.02;
const NUDGE = 0.02;
const SYNC_INTERVAL_MS = 200;

function applyGain(a: HTMLAudioElement, volume: number, gain: number) {
  a.volume = setMediaGain(a, gain) ? volume : volume * gain;
}

/**
 * Separated-audio playback: the quick "vocals off" backing track and the
 * per-stem mixer, sharing one audio engine.
 *
 * The video element stays the source of truth for time/transport; when
 * either mode is on, it is muted and hidden Audio elements play the
 * separated tracks, kept in sync with the video's play/pause/seek/rate/
 * volume. The video keeps its sound until every track has loaded, so
 * switching over never leaves a gap. In mixer mode all six stems play
 * simultaneously and mixing just changes their volumes, so it's instant.
 *
 * Missing audio is generated on demand by backend Demucs jobs (two-stem for
 * the instrumental, six-stem for the mixer), tracked over the existing
 * progress SSE stream. All state is keyed by URL and derived against
 * loadedUrl, so switching songs naturally turns everything off.
 */
export function useStemPlayer(
  videoRef: RefObject<HTMLVideoElement | null>,
  loadedUrl: string | null,
  instrumentalPath: string | null,
  stemPaths: Record<string, string> | null,
  stemPathsOutdated: boolean,
): StemPlayer {
  // Results produced by separations this session (before analysisData refetch)
  const [separated, setSeparated] = useState<{ url: string; path: string } | null>(null);
  const [sessionStems, setSessionStems] = useState<{ url: string; stems: Record<string, string>; fresh: boolean } | null>(null);

  const [backingUrl, setBackingUrl] = useState<string | null>(null);
  const [mixUrl, setMixUrl] = useState<string | null>(null);
  const [mixState, setMixState] = useState<{ url: string; mix: StemMix } | null>(null);

  const [instrumentalJob, setInstrumentalJob] = useState<{ url: string; progress: number } | null>(null);
  const [stemsJob, setStemsJob] = useState<{ url: string; progress: number } | null>(null);
  const [guitarSplitJob, setGuitarSplitJob] = useState<{ url: string; progress: number } | null>(null);
  const [failure, setFailure] = useState<{ url: string; message: string } | null>(null);

  // Stops following whichever jobs belong to the current song
  const stopJobsRef = useRef<Array<() => void>>([]);
  const loadedUrlRef = useRef(loadedUrl);
  useEffect(() => {
    loadedUrlRef.current = loadedUrl;
  }, [loadedUrl]);

  // Drop any in-flight progress stream when the song changes / on unmount
  useEffect(() => {
    return () => {
      stopJobsRef.current.forEach((stop) => stop());
      stopJobsRef.current = [];
      // Their results are ignored from here on, so don't show them as running
      // if this song is loaded again; asking again rejoins or reuses the work.
      setInstrumentalJob(null);
      setStemsJob(null);
      setGuitarSplitJob(null);
    };
  }, [loadedUrl]);

  const instrumental =
    instrumentalPath ??
    (separated && separated.url === loadedUrl ? separated.path : null);
  const stems =
    (sessionStems && sessionStems.url === loadedUrl ? sessionStems.stems : null) ?? stemPaths;
  const stemsOutdated =
    !!stems && stemPathsOutdated && !(sessionStems?.url === loadedUrl && sessionStems.fresh);

  const mixActive = !!loadedUrl && mixUrl === loadedUrl && !!stems;
  const backingActive = !mixActive && !!loadedUrl && backingUrl === loadedUrl && !!instrumental;
  const mix: StemMix =
    mixState && mixState.url === loadedUrl ? mixState.mix : DEFAULT_MIX;

  const vocalsOff = mixActive ? gainOf(mix, "vocals") === 0 : backingActive;
  const vocalsBusy = !!loadedUrl && instrumentalJob?.url === loadedUrl;
  const stemsBusy = !!loadedUrl && stemsJob?.url === loadedUrl;
  const guitarSplitBusy = !!loadedUrl && guitarSplitJob?.url === loadedUrl;
  const guitarSplitAvailable = !!stems?.guitar_rhythm && !!stems?.guitar_lead;
  const error = failure && failure.url === loadedUrl ? failure.message : null;

  const toSrc = (path: string) => mediaUrl("audio", path);

  // The set of audio tracks the engine should be playing right now
  const tracks = useMemo(() => {
    if (mixActive && stems) {
      return playableStems(stems).map((name) => ({
        key: name as string,
        src: toSrc(stems[name]),
      }));
    }
    if (backingActive && instrumental) {
      return [{ key: "instrumental", src: toSrc(instrumental) }];
    }
    return [];
  }, [mixActive, backingActive, stems, instrumental]);

  const audioMapRef = useRef<Map<string, HTMLAudioElement>>(new Map());
  // Per-track gain the engine applies on top of the master volume. The
  // instrumental isn't a mixer stem, so it always plays at full level.
  const gainRef = useRef<(key: string) => number>(() => 1);
  useEffect(() => {
    gainRef.current = (key) => (mixActive ? gainOf(mix, key) : 1);
    const video = videoRef.current;
    if (!video) return;
    audioMapRef.current.forEach((a, key) => applyGain(a, video.volume, gainRef.current(key)));
  }, [mix, mixActive, videoRef]);

  const tracksKey = tracks.map((t) => t.src).join("|");

  // Engine: keep the separated audio locked to the video
  useEffect(() => {
    const video = videoRef.current;
    if (!video || tracks.length === 0) return;

    activateAnalyser(); // puts the tracks on one clock; see audioGraph
    const audios = new Map<string, HTMLAudioElement>();
    const unregister: Array<() => void> = [];
    for (const t of tracks) {
      const a = new Audio();
      a.preload = "auto";
      audios.set(t.key, a);
      // These replace the video's own audio, so the visualizer follows them.
      unregister.push(registerMedia(a));
      applyGain(a, video.volume, gainRef.current(t.key));
    }
    audioMapRef.current = audios;
    const all = [...audios.values()];

    // Tracks only ever start together: align() stops them and moves them to
    // the video's position, and once every one has data there they all go.
    let aligning = true;
    const align = () => {
      aligning = true;
      all.forEach((a) => {
        a.pause();
        a.currentTime = video.currentTime;
        a.playbackRate = video.playbackRate;
      });
      startIfReady();
    };
    const startIfReady = () => {
      if (!aligning || !all.every((a) => a.readyState >= 3 && !a.seeking)) return;
      if (!video.paused && Math.abs(all[0].currentTime - video.currentTime) > HARD_SYNC) {
        // Loading took a while and the video has moved on: catch up first
        all.forEach((a) => { a.currentTime = video.currentTime; });
        return;
      }
      aligning = false;
      video.muted = true;
      if (!video.paused && video.readyState >= 3) all.forEach((a) => a.play().catch(() => {}));
    };
    const pause = () => all.forEach((a) => a.pause());
    const onRateChange = () => all.forEach((a) => { a.playbackRate = video.playbackRate; });
    const onVolumeChange = () =>
      audios.forEach((a, key) => applyGain(a, video.volume, gainRef.current(key)));
    const onFailed = () => {
      // Without every track there's no full mix: hand back to the video.
      setFailure({ url: loadedUrlRef.current ?? "", message: "Couldn't load the separated audio" });
      setMixUrl(null);
      setBackingUrl(null);
    };

    const syncTimer = setInterval(() => {
      if (aligning || video.paused || video.seeking || video.readyState < 3) return;
      const times = all.map((a) => a.currentTime);
      const drift = times[0] - video.currentTime;
      if (
        Math.abs(drift) > HARD_SYNC ||
        Math.max(...times) - Math.min(...times) > MAX_SPREAD ||
        all.some((a) => a.paused)
      ) {
        // Past the end of the shortest track there's nothing to line up
        if (!all.some((a) => a.ended)) align();
        return;
      }
      const rate = video.playbackRate;
      if (Math.abs(drift) > SOFT_SYNC) {
        const nudged = rate * (drift > 0 ? 1 - NUDGE : 1 + NUDGE);
        all.forEach((a) => { a.playbackRate = nudged; });
      } else if (Math.abs(drift) < SYNCED) {
        onRateChange();
      }
    }, SYNC_INTERVAL_MS);

    // Downloaded whole rather than streamed. Browsers allow six connections
    // per server and a streaming element can hold on to one indefinitely, so
    // seven stems and a video would wait on each other forever. Seeking is
    // instant this way too.
    const download = new AbortController();
    const objectUrls: string[] = [];
    for (const t of tracks) {
      fetch(t.src, { signal: download.signal })
        .then((res) => (res.ok ? res.blob() : Promise.reject(new Error(`HTTP ${res.status}`))))
        .then((blob) => {
          if (download.signal.aborted) return;
          const url = URL.createObjectURL(blob);
          objectUrls.push(url);
          const a = audios.get(t.key)!;
          a.src = url;
          a.currentTime = video.currentTime;
        })
        .catch(() => {
          if (!download.signal.aborted) onFailed();
        });
    }

    all.forEach((a) => {
      a.addEventListener("canplay", startIfReady);
      a.addEventListener("seeked", startIfReady);
      a.addEventListener("error", onFailed);
    });
    video.addEventListener("playing", align);
    video.addEventListener("seeked", align);
    video.addEventListener("pause", pause);
    // The video ran out of data: hold the tracks until "playing" fires again
    video.addEventListener("waiting", pause);
    video.addEventListener("ratechange", onRateChange);
    video.addEventListener("volumechange", onVolumeChange);
    align();

    return () => {
      clearInterval(syncTimer);
      download.abort();
      video.removeEventListener("playing", align);
      video.removeEventListener("seeked", align);
      video.removeEventListener("pause", pause);
      video.removeEventListener("waiting", pause);
      video.removeEventListener("ratechange", onRateChange);
      video.removeEventListener("volumechange", onVolumeChange);
      all.forEach((a) => {
        a.removeEventListener("canplay", startIfReady);
        a.removeEventListener("seeked", startIfReady);
        // Clearing the src below fires "error"
        a.removeEventListener("error", onFailed);
        a.pause();
        a.src = "";
      });
      objectUrls.forEach((url) => URL.revokeObjectURL(url));
      unregister.forEach((off) => off());
      audioMapRef.current = new Map();
      video.muted = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tracksKey]);

  function updateMix(change: (mix: StemMix) => StemMix) {
    if (!loadedUrl) return;
    setMixState((prev) => ({
      url: loadedUrl,
      mix: change(prev?.url === loadedUrl ? prev.mix : DEFAULT_MIX),
    }));
  }

  const setStemLevel = (stem: StemName, level: number) =>
    updateMix((m) => withChannel(m, stem, { level, muted: false }));
  const toggleMute = (stem: StemName) =>
    updateMix((m) => withChannel(m, stem, { muted: !channelOf(m, stem).muted }));
  const toggleSolo = (stem: StemName) =>
    updateMix((m) => ({
      ...m,
      solo: m.solo.includes(stem) ? m.solo.filter((s) => s !== stem) : [...m.solo, stem],
    }));

  function activateMix(vocalsAudible: boolean) {
    if (!loadedUrl) return;
    if (!mixState || mixState.url !== loadedUrl) {
      setMixState({ url: loadedUrl, mix: withChannel(DEFAULT_MIX, "vocals", { muted: !vocalsAudible }) });
    }
    setMixUrl(loadedUrl);
  }

  function setMixActive(on: boolean) {
    if (!loadedUrl) return;
    if (!on) {
      setMixUrl(null);
      return;
    }
    if (stems) {
      // carry the current vocal muting into the mixer
      activateMix(!vocalsOff);
    } else if (!stemsBusy) {
      generateStems();
    }
  }

  function toggleVocals() {
    if (!loadedUrl) return;
    if (mixActive) {
      // Un-soloing too: "vocals off" has to mean what it says
      const on = vocalsOff;
      updateMix((m) => ({
        ...withChannel(m, "vocals", on ? { muted: false, level: channelOf(m, "vocals").level || 1 } : { muted: true }),
        solo: on ? [] : m.solo.filter((s) => s !== "vocals"),
      }));
      return;
    }
    if (backingActive) {
      setBackingUrl(null);
      return;
    }
    if (instrumental) {
      setBackingUrl(loadedUrl);
      return;
    }
    if (vocalsBusy) return;
    void startInstrumentalJob(loadedUrl);
  }

  function generateStems() {
    if (!loadedUrl || stemsBusy) return;
    void startStemsJob(loadedUrl);
  }

  /**
   * Follow a backend separation job, then refetch the analysis (jobs store
   * results server-side) and apply it.
   */
  function trackJob(
    url: string,
    jobId: string,
    setJob: (j: { url: string; progress: number } | null) => void,
    onDone: (result: { instrumental_path?: string; stems?: Record<string, string> }) => boolean,
    failMessage: string,
  ) {
    const fail = (message: string) => {
      setFailure({ url, message });
      setJob(null);
    };
    const stop = followJob(jobId, {
      onProgress: (p) => setJob({ url, progress: Math.max(0, p.percentage) }),
      onDone: () => {
        api.analysis
          .analyze(url)
          .then((result) => {
            if (loadedUrlRef.current !== url) return;
            if (onDone(result)) setJob(null);
            else fail(failMessage);
          })
          .catch(() => fail(failMessage));
      },
      onError: fail,
    });
    stopJobsRef.current.push(stop);
  }

  async function startInstrumentalJob(url: string) {
    setInstrumentalJob({ url, progress: 0 });
    setFailure(null);

    const apply = (path: string | undefined) => {
      if (!path) return false;
      setSeparated({ url, path });
      setBackingUrl(url);
      return true;
    };

    try {
      const res = await api.analysis.startInstrumental(url);
      if (loadedUrlRef.current !== url) return;
      if (res.status === "completed") {
        if (apply(res.instrumental_path)) setInstrumentalJob(null);
        else {
          setFailure({ url, message: "Backing track unavailable" });
          setInstrumentalJob(null);
        }
        return;
      }
      trackJob(url, res.job_id!, setInstrumentalJob, (r) => apply(r.instrumental_path), "Backing track unavailable");
    } catch (err) {
      setFailure({ url, message: apiErrorMessage(err) });
      setInstrumentalJob(null);
    }
  }

  async function startStemsJob(url: string) {
    setStemsJob({ url, progress: 0 });
    setFailure(null);

    const wasVocalsOff = vocalsOff;
    const redo = !!stems;
    const apply = (result: Record<string, string> | undefined) => {
      if (!result) return false;
      setSessionStems({ url, stems: result, fresh: true });
      // A redo keeps the mix that was dialled in
      if (!redo)
        setMixState({ url, mix: withChannel(DEFAULT_MIX, "vocals", { muted: wasVocalsOff }) });
      setMixUrl(url);
      return true;
    };

    try {
      const res = await api.analysis.startStems(url, redo);
      if (loadedUrlRef.current !== url) return;
      if (res.status === "completed") {
        if (apply(res.stems)) setStemsJob(null);
        else {
          setFailure({ url, message: "Stems unavailable" });
          setStemsJob(null);
        }
        return;
      }
      trackJob(url, res.job_id!, setStemsJob, (r) => apply(r.stems), "Stems unavailable");
    } catch (err) {
      setFailure({ url, message: apiErrorMessage(err) });
      setStemsJob(null);
    }
  }

  function splitGuitar() {
    if (!loadedUrl || guitarSplitBusy) return;
    void startGuitarSplitJob(loadedUrl);
  }

  async function startGuitarSplitJob(url: string) {
    setGuitarSplitJob({ url, progress: 0 });
    setFailure(null);

    const apply = (result: Record<string, string> | undefined) => {
      if (!result || !result.guitar_rhythm || !result.guitar_lead) return false;
      setSessionStems({ url, stems: result, fresh: !stemsOutdated });
      // Keep the current mix; the new role stems start at full level, and
      // playableStems() drops the combined guitar when they're present.
      setMixUrl(url);
      return true;
    };

    try {
      const res = await api.analysis.startGuitarSplit(url);
      if (loadedUrlRef.current !== url) return;
      if (res.status === "completed") {
        if (apply(res.stems)) setGuitarSplitJob(null);
        else {
          setFailure({ url, message: "Guitar split unavailable" });
          setGuitarSplitJob(null);
        }
        return;
      }
      trackJob(url, res.job_id!, setGuitarSplitJob, (r) => apply(r.stems), "Guitar split unavailable");
    } catch (err) {
      setFailure({ url, message: apiErrorMessage(err) });
      setGuitarSplitJob(null);
    }
  }

  return {
    vocalsOff,
    vocalsBusy,
    vocalsProgress: vocalsBusy && instrumentalJob ? instrumentalJob.progress : 0,
    toggleVocals,
    stemsAvailable: !!stems,
    mixActive,
    mix,
    isAudible: (stem) => gainOf(mix, stem) > 0,
    channel: (stem) => channelOf(mix, stem),
    setStemLevel,
    toggleMute,
    toggleSolo,
    resetMix: () => updateMix(() => DEFAULT_MIX),
    setMixActive,
    generateStems,
    stemsOutdated,
    stemsBusy,
    stemsProgress: stemsBusy && stemsJob ? stemsJob.progress : 0,
    mixerStems: stems ? playableStems(stems) : [],
    guitarSplitAvailable,
    splitGuitar,
    guitarSplitBusy,
    guitarSplitProgress: guitarSplitBusy && guitarSplitJob ? guitarSplitJob.progress : 0,
    error,
  };
}
