const CATCH_UP = 250; // ms over which small disagreements are evened out
const JUMP = 0.12; // seconds apart that means a seek or a loop, not drift
const STALLED = 60; // ms without news before we stop guessing

/**
 * Audio and video clocks advance in uneven steps, out of time with the
 * screen, so anything drawn straight from them judders. This runs at a steady
 * rate from frame to frame and only leans gently towards the real clock.
 */
export class SmoothClock {
  private shown = 0;
  private raw = NaN;
  private rawChanged = 0;
  private last = 0;

  /** `now` is the frame's timestamp in ms; `raw` the clock being followed. */
  read(now: number, raw: number, playing: boolean, rate: number): number {
    const elapsed = now - this.last;
    this.last = now;
    if (raw !== this.raw) this.rawChanged = now;
    this.raw = raw;

    if (!playing) return (this.shown = raw);
    if (now - this.rawChanged > STALLED) return this.shown; // buffering

    const next = this.shown + (elapsed / 1000) * rate;
    const off = raw - next;
    this.shown = Math.abs(off) > JUMP ? raw : next + off * (1 - Math.exp(-elapsed / CATCH_UP));
    return this.shown;
  }
}
