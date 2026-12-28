export type FretboardColors = {
  rootColor: string;
  triadColor: string;
  scaleColor: string;
  pentatonicColor: string;
};

export const DEFAULT_FRETBOARD_COLORS: FretboardColors = {
  rootColor: "#22c55e",
  triadColor: "#ea580c",
  scaleColor: "#6355e8",
  pentatonicColor: "#0ea5e9",
};

const STORAGE_KEY = "fretboard-colors";

export function loadFretboardColors(): FretboardColors {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) return { ...DEFAULT_FRETBOARD_COLORS, ...JSON.parse(raw) };
  } catch {
    // corrupted entry: use the defaults
  }
  return DEFAULT_FRETBOARD_COLORS;
}

export function saveFretboardColors(colors: FretboardColors) {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(colors));
}
