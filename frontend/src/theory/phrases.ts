import type { GuitarNote } from "../services/api";

/** Notes struck together: one note of a solo, or a chord. */
export type Stroke = { start: number; end: number; notes: GuitarNote[] };

export function toStrokes(notes: GuitarNote[]): Stroke[] {
  const strokes: Stroke[] = [];
  for (const note of notes) {
    const last = strokes[strokes.length - 1];
    if (last?.start === note.start) {
      last.notes.push(note);
      last.end = Math.max(last.end, note.end);
    } else {
      // Strings left ringing don't count: the hand has moved on
      if (last) last.end = Math.min(last.end, note.start);
      strokes.push({ start: note.start, end: note.end, notes: [note] });
    }
  }
  return strokes;
}

/** A stretch of a solo short enough to learn in one go, in song seconds. */
export type Phrase = { start: number; end: number };

const REST = 0.7; // silence that always ends a phrase
const LONGEST = 6;
const LEAD_IN = 0.15;
const TAIL = 0.35;

/** Index of the last item starting by `time`, or -1 before the first. */
export function lastStarted(items: { start: number }[], time: number): number {
  let lo = 0;
  let hi = items.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (items[mid].start <= time) lo = mid + 1;
    else hi = mid;
  }
  return lo - 1;
}

/**
 * Cut a solo where the player breathes: at every rest, then at the widest
 * gap of whatever is still too long to loop.
 */
export function splitPhrases(notes: { start: number; end: number }[]): Phrase[] {
  const groups: [number, number][] = []; // first and last note, inclusive

  const split = (first: number, last: number) => {
    if (first === last || notes[last].end - notes[first].start <= LONGEST) {
      groups.push([first, last]);
      return;
    }
    // On a run without gaps, the longest-held note is the best place to stop.
    // Cuts near the edges would leave a phrase of a note or two.
    const middle = (notes[first].start + notes[last].end) / 2;
    const half = middle - notes[first].start;
    let cut = first;
    let best = -Infinity;
    for (let i = first; i < last; i++) {
      const gap = notes[i + 1].start - notes[i].end;
      const spacing = notes[i + 1].start - notes[i].start;
      const offCentre = Math.abs(notes[i + 1].start - middle) / half;
      const score = gap * 2 + spacing - offCentre * 0.5;
      if (score > best) {
        best = score;
        cut = i;
      }
    }
    split(first, cut);
    split(cut + 1, last);
  };

  let first = 0;
  notes.forEach((note, i) => {
    const next = notes[i + 1];
    if (next && next.start - note.end < REST) return;
    split(first, i);
    first = i + 1;
  });

  const starts = groups.map(([a], i) =>
    Math.max(0, i ? notes[groups[i - 1][1]].end : 0, notes[a].start - LEAD_IN),
  );
  return groups.map(([, b], i) => ({
    start: starts[i],
    end: Math.min(starts[i + 1] ?? Infinity, notes[b].end + TAIL),
  }));
}
