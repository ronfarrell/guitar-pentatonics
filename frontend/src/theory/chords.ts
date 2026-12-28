import { NOTE_NAMES, noteIndex } from "./notes";
import type { NoteName } from "./notes";

/** What the backend reports for passages without harmony (drum breaks, silence). */
export const NO_CHORD = "N.C.";

// Chord tones in semitones above the root, for every quality the backend can
// detect (LABELS in backend/app/services/chord_model.py).
const INTERVALS: Record<string, number[]> = {
  "": [0, 4, 7],
  m: [0, 3, 7],
  dim: [0, 3, 6],
  aug: [0, 4, 8],
  "6": [0, 4, 7, 9],
  m6: [0, 3, 7, 9],
  "7": [0, 4, 7, 10],
  maj7: [0, 4, 7, 11],
  m7: [0, 3, 7, 10],
  mMaj7: [0, 3, 7, 11],
  dim7: [0, 3, 6, 9],
  m7b5: [0, 3, 6, 10],
  sus2: [0, 2, 7],
  sus4: [0, 5, 7],
};

const TRIAD_OF: Record<string, string> = {
  "6": "", "7": "", maj7: "", sus2: "", sus4: "",
  m6: "m", m7: "m", mMaj7: "m",
  dim7: "dim", m7b5: "dim",
};

export type ParsedChord = {
  root: NoteName;
  rootIdx: number;
  quality: string;
  /** Has a minor third: minor and diminished chords. */
  minor: boolean;
  /** Chord tones, root first. */
  notes: NoteName[];
};

/** Parse a detected chord like "Bbmaj7". Null for "no chord" or anything unknown. */
export function parseChord(label: string | null | undefined): ParsedChord | null {
  const m = label?.match(/^([A-G][#b]?)(.*)$/);
  const intervals = m ? INTERVALS[m[2]] : undefined;
  if (!m || !intervals) return null;
  const rootIdx = noteIndex(m[1]);
  return {
    root: NOTE_NAMES[rootIdx],
    rootIdx,
    quality: m[2],
    minor: intervals[1] === 3,
    notes: intervals.map((i) => NOTE_NAMES[(rootIdx + i) % 12]),
  };
}

/** Root note of a key ("Bb minor") or chord, in the fretboard's sharp spelling. */
export function rootOf(label: string | null | undefined): NoteName | null {
  const m = label?.match(/^[A-G][#b]?/);
  return m ? NOTE_NAMES[noteIndex(m[0])] : null;
}

type Segment = { start: number; end: number; chord: string };

/** Reduce chords to plain triads ("Fmaj7" → "F"), joining neighbours that become equal. */
export function simplifyChords(chords: Segment[]): Segment[] {
  const out: Segment[] = [];
  for (const seg of chords) {
    const parsed = parseChord(seg.chord);
    const chord = parsed
      ? seg.chord.slice(0, seg.chord.length - parsed.quality.length) +
        (TRIAD_OF[parsed.quality] ?? parsed.quality)
      : seg.chord;
    const last = out[out.length - 1];
    if (last?.chord === chord) last.end = seg.end;
    else out.push({ ...seg, chord });
  }
  return out;
}
