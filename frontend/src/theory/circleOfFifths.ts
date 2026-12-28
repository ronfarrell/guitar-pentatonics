import { normalizeNote, type NoteName } from "./notes";

export type KeyMode = "major" | "minor";

// Clockwise from the top, each a fifth above the last. Index = circle position.
export const MAJOR_KEYS = ["C", "G", "D", "A", "E", "B", "F#", "Db", "Ab", "Eb", "Bb", "F"] as const;
export const MINOR_KEYS = ["A", "E", "B", "F#", "C#", "G#", "D#", "Bb", "F", "C", "G", "D"] as const;

// Positions at the bottom of the circle that are commonly written either way
export const ENHARMONIC_KEYS: Record<number, { major: string; minor: string }> = {
  5: { major: "Cb", minor: "Abm" },
  6: { major: "Gb", minor: "Ebm" },
  7: { major: "C#", minor: "A#m" },
};

const LETTERS = "CDEFGAB";
const LETTER_PITCH = [0, 2, 4, 5, 7, 9, 11];

const MAJOR_STEPS = [0, 2, 4, 5, 7, 9, 11];
const MINOR_STEPS = [0, 2, 3, 5, 7, 8, 10];

const DIATONIC: Record<KeyMode, { numeral: string; suffix: string }[]> = {
  major: [
    { numeral: "I", suffix: "" },
    { numeral: "ii", suffix: "m" },
    { numeral: "iii", suffix: "m" },
    { numeral: "IV", suffix: "" },
    { numeral: "V", suffix: "" },
    { numeral: "vi", suffix: "m" },
    { numeral: "vii°", suffix: "°" },
  ],
  minor: [
    { numeral: "i", suffix: "m" },
    { numeral: "ii°", suffix: "°" },
    { numeral: "III", suffix: "" },
    { numeral: "iv", suffix: "m" },
    { numeral: "v", suffix: "m" },
    { numeral: "VI", suffix: "" },
    { numeral: "VII", suffix: "" },
  ],
};

export type DiatonicChord = {
  numeral: string;
  name: string;
  notes: string[];
};

const mod = (n: number, m: number) => ((n % m) + m) % m;

export const wrapPosition = (pos: number) => mod(pos, 12);

export const tonicAt = (pos: number, mode: KeyMode): string =>
  mode === "major" ? MAJOR_KEYS[pos] : MINOR_KEYS[pos];

export const keyLabel = (pos: number, mode: KeyMode): string =>
  mode === "major" ? MAJOR_KEYS[pos] : `${MINOR_KEYS[pos]}m`;

/** Circle position of a key, matched by pitch so "C#" finds Db major. */
export const positionOf = (root: NoteName, mode: KeyMode): number => {
  const keys = mode === "major" ? MAJOR_KEYS : MINOR_KEYS;
  const pos = keys.findIndex((k) => normalizeNote(k) === root);
  return pos === -1 ? 0 : pos;
};

/** Sharps/flats in the key signature shared by the major key and its relative minor. */
export const keySignature = (pos: number): string => {
  if (pos === 0) return "No sharps or flats";
  if (pos === 6) return "6 sharps / 6 flats";
  if (pos < 6) return `${pos} sharp${pos === 1 ? "" : "s"}`;
  const flats = 12 - pos;
  return `${flats} flat${flats === 1 ? "" : "s"}`;
};

const pitchOf = (note: string): number => {
  let pitch = LETTER_PITCH[LETTERS.indexOf(note[0])];
  for (const ch of note.slice(1)) pitch += ch === "#" ? 1 : ch === "b" ? -1 : 0;
  return mod(pitch, 12);
};

/**
 * Spell a seven-note scale with one of each letter, so F# major gets E#
 * rather than F and the chords below read the way they're written.
 */
export const spellScale = (tonic: string, mode: KeyMode): string[] => {
  const steps = mode === "major" ? MAJOR_STEPS : MINOR_STEPS;
  const letter = LETTERS.indexOf(tonic[0]);
  const base = pitchOf(tonic);
  return steps.map((semitones, degree) => {
    const l = (letter + degree) % 7;
    const offset = mod(base + semitones - LETTER_PITCH[l] + 6, 12) - 6;
    return LETTERS[l] + (offset > 0 ? "#".repeat(offset) : "b".repeat(-offset));
  });
};

export const diatonicChords = (tonic: string, mode: KeyMode): DiatonicChord[] => {
  const scale = spellScale(tonic, mode);
  return DIATONIC[mode].map(({ numeral, suffix }, degree) => ({
    numeral,
    name: scale[degree] + suffix,
    notes: [0, 2, 4].map((step) => scale[(degree + step) % 7]),
  }));
};

/**
 * Roman numerals the selected key gives each circle segment. A key's six
 * major/minor chords sit in one three-wide wedge; the diminished chord is
 * the inner segment just past it.
 */
export const segmentNumerals = (pos: number, mode: KeyMode) => {
  const outer = new Map<number, string>();
  const inner = new Map<number, string>();
  const [o, i] =
    mode === "major"
      ? [["IV", "I", "V"], ["ii", "vi", "iii"]]
      : [["VI", "III", "VII"], ["iv", "i", "v"]];
  [-1, 0, 1].forEach((d, k) => {
    outer.set(wrapPosition(pos + d), o[k]);
    inner.set(wrapPosition(pos + d), i[k]);
  });
  inner.set(wrapPosition(pos + 2), mode === "major" ? "vii°" : "ii°");
  return { outer, inner };
};

/** Typeset accidentals for display. */
export const prettyNote = (name: string): string =>
  name.replace(/([A-G])([#b]*)/g, (_, letter: string, acc: string) =>
    letter + acc.replace(/#/g, "♯").replace(/b/g, "♭"),
  );
