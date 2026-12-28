import type { GuitarNote } from "./api";
import { lastStarted, type Phrase } from "../theory/phrases";

const LOOKAHEAD = 0.15; // seconds of audio queued up front
const TICK_MS = 30;
const RELEASE = 0.05;
const TAIL = 0.4;

/** From this moment on the audio clock, the song is at `song` seconds. */
type Anchor = { at: number; song: number };
type Voice = {
  source: AudioBufferSourceNode;
  gain: GainNode;
  at: number;
  wobble?: OscillatorNode;
};

// Without a new pick stroke, a note skips the bright start of the pluck
const UNPICKED_SKIP = 0.06;
const SLIDE_TIME = 0.09;
const VIBRATO = { hz: 5.5, cents: 28 };

/**
 * Plays a tab by itself, as plucked notes, on its own clock. Times are in
 * song seconds whatever the speed, so they line up with the recording.
 */
export class TabEngine {
  private ctx: AudioContext | null = null;
  private master: GainNode | null = null;
  private plucks = new Map<number, AudioBuffer>();
  private voices = new Set<Voice>();
  private listeners = new Set<() => void>();

  private notes: GuitarNote[] = [];
  private end = 0;
  private position = 0;
  private anchors: Anchor[] = [];
  private cursor = 0;
  private timer: number | undefined;
  private speed = 1;
  private volume = 1;
  private loop: Phrase | null = null;

  isPlaying = () => this.timer !== undefined;

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => void this.listeners.delete(listener);
  };

  time = (): number => {
    if (!this.ctx || !this.isPlaying()) return this.position;
    // What's being heard now left here a moment ago, more so over Bluetooth
    const now = this.ctx.currentTime - (this.ctx.outputLatency || 0);
    while (this.anchors.length > 1 && this.anchors[1].at <= now) this.anchors.shift();
    const { at, song } = this.anchors[0];
    return song + Math.max(0, now - at) * this.speed;
  };

  setNotes(notes: GuitarNote[]) {
    this.pause();
    this.notes = notes;
    this.end = notes.reduce((end, n) => Math.max(end, n.end), 0);
    this.position = 0;
    this.loop = null;
  }

  setVolume(volume: number) {
    this.volume = volume;
    if (this.master && this.ctx) this.master.gain.setTargetAtTime(volume, this.ctx.currentTime, 0.015);
  }

  setSpeed(speed: number) {
    this.retime(() => { this.speed = speed; });
  }

  setLoop(loop: Phrase | null) {
    this.retime(() => { this.loop = loop; });
  }

  seek(time: number) {
    this.retime(() => { this.position = Math.max(0, time); });
  }

  play() {
    if (this.isPlaying() || !this.notes.length) return;
    const ctx = this.open();
    if (!ctx) return;
    const { loop } = this;
    if (loop && (this.position < loop.start || this.position >= loop.end - 0.01))
      this.position = loop.start;
    else if (this.position >= this.end) this.position = 0;
    this.start(ctx);
    this.emit();
  }

  pause() {
    if (!this.isPlaying()) return;
    this.halt();
    this.emit();
  }

  /** Sound one note or chord on its own, for stepping through. */
  pluck(notes: GuitarNote[]) {
    const ctx = this.open();
    if (!ctx) return;
    this.silence();
    for (const note of notes)
      this.voice(ctx, note, ctx.currentTime + 0.01, Math.max(0.6, note.end - note.start), notes.length, 1);
  }

  dispose() {
    this.pause();
    void this.ctx?.close().catch(() => {});
    this.ctx = this.master = null;
    this.plucks.clear();
  }

  private emit() {
    this.listeners.forEach((l) => l());
  }

  private open(): AudioContext | null {
    if (!this.ctx) {
      try {
        this.ctx = new AudioContext();
      } catch {
        return null;
      }
      this.master = this.ctx.createGain();
      this.master.gain.value = this.volume;
      this.master.connect(this.ctx.destination);
    }
    if (this.ctx.state === "suspended") void this.ctx.resume().catch(() => {});
    return this.ctx;
  }

  /** Change something the queued audio depends on, without losing the place. */
  private retime(change: () => void) {
    const playing = this.isPlaying();
    if (playing) this.halt();
    change();
    if (playing && this.ctx) this.start(this.ctx);
  }

  private start(ctx: AudioContext) {
    this.anchors = [{ at: ctx.currentTime + 0.05, song: this.position }];
    this.cursor = this.firstFrom(this.position);
    this.timer = window.setInterval(() => this.schedule(ctx), TICK_MS);
    this.schedule(ctx);
  }

  private halt() {
    this.position = this.time();
    window.clearInterval(this.timer);
    this.timer = undefined;
    this.silence();
  }

  private firstFrom(time: number) {
    return lastStarted(this.notes, time - 0.005) + 1;
  }

  private schedule(ctx: AudioContext) {
    const horizon = ctx.currentTime + LOOKAHEAD;
    for (;;) {
      const from = this.anchors[this.anchors.length - 1];
      const when = (song: number) => from.at + (song - from.song) / this.speed;
      const looping = this.loop !== null && from.song < this.loop.end;
      const end = looping ? this.loop!.end : this.end + TAIL;

      for (; this.cursor < this.notes.length; this.cursor++) {
        const note = this.notes[this.cursor];
        if (note.start >= end || when(note.start) > horizon) break;
        const length = (Math.min(note.end, end) - note.start) / this.speed;
        const together = this.notes.filter(
          (n, i) => Math.abs(i - this.cursor) < 6 && n.start === note.start,
        ).length;
        this.voice(ctx, note, when(note.start), length, together, this.speed);
      }
      if (when(end) > horizon) return;
      if (!looping) {
        if (when(end) <= ctx.currentTime) this.pause();
        return;
      }
      this.anchors.push({ at: when(end), song: this.loop!.start });
      this.cursor = this.firstFrom(this.loop!.start);
    }
  }

  private voice(
    ctx: AudioContext,
    note: GuitarNote,
    at: number,
    length: number,
    together: number,
    speed: number,
  ) {
    const begin = Math.max(at, ctx.currentTime);
    const source = ctx.createBufferSource();
    source.buffer = this.buffer(ctx, note.midi);
    const gain = ctx.createGain();
    gain.gain.setValueAtTime((note.link ? 0.8 : 1) / Math.sqrt(together), begin);
    gain.gain.setTargetAtTime(0, begin + length, RELEASE / 3);
    source.connect(gain).connect(this.master!);

    const detune = source.detune;
    if (note.link === "slide" && note.from) {
      detune.setValueAtTime((note.from.midi - note.midi) * 100, begin);
      detune.linearRampToValueAtTime(0, begin + SLIDE_TIME / speed);
    }
    note.bend?.forEach(([time, semitones], i) => {
      const point = begin + (time - note.start) / speed;
      if (i === 0) detune.setValueAtTime(semitones * 100, point);
      else detune.linearRampToValueAtTime(semitones * 100, point);
    });
    let wobble: OscillatorNode | undefined;
    if (note.vibrato) {
      wobble = ctx.createOscillator();
      wobble.frequency.value = VIBRATO.hz;
      const depth = ctx.createGain();
      depth.gain.setValueAtTime(0, begin);
      depth.gain.linearRampToValueAtTime(VIBRATO.cents, begin + 0.3);
      wobble.connect(depth).connect(detune);
      wobble.start(begin);
      wobble.stop(begin + length + RELEASE * 2);
    }

    source.start(begin, note.link ? UNPICKED_SKIP : 0);
    source.stop(begin + length + RELEASE * 2);
    const voice = { source, gain, at: begin, wobble };
    this.voices.add(voice);
    source.onended = () => {
      this.voices.delete(voice);
      gain.disconnect();
    };
  }

  private silence() {
    const now = this.ctx?.currentTime ?? 0;
    this.voices.forEach(({ source, gain, at, wobble }) => {
      gain.gain.cancelScheduledValues(0);
      if (at <= now) gain.gain.setTargetAtTime(0, now, RELEASE / 3);
      else gain.gain.value = 0;
      source.stop(Math.max(now, at) + RELEASE);
      wobble?.stop(Math.max(now, at) + RELEASE);
    });
    this.voices.clear();
  }

  /** A plucked string: harmonics that die away faster the higher they are. */
  private buffer(ctx: AudioContext, midi: number): AudioBuffer {
    const cached = this.plucks.get(midi);
    if (cached) return cached;
    const rate = ctx.sampleRate;
    const buffer = ctx.createBuffer(1, Math.round(rate * 4), rate);
    const data = buffer.getChannelData(0);
    const hz = 440 * 2 ** ((midi - 69) / 12);
    for (let h = 1; h <= 10 && hz * h < rate / 2.5; h++) {
      const step = (2 * Math.PI * hz * h) / rate;
      const decay = Math.exp(-(0.7 + 0.55 * h) / rate);
      let level = 0.28 / h ** 1.1;
      for (let i = 0; i < data.length && level > 1e-4; i++) {
        data[i] += level * Math.sin(step * i);
        level *= decay;
      }
    }
    const attack = Math.round(rate * 0.003);
    for (let i = 0; i < attack; i++) data[i] *= i / attack;
    this.plucks.set(midi, buffer);
    return buffer;
  }
}
