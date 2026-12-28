import { useEffect, useRef, useState, useMemo } from "react";
import { buildFretboard, FRET_COUNT } from "../theory/fretboard";
import { getScaleNotes, getPentatonicSubset } from "../theory/scales";
import type { ScaleType } from "../theory/scales";
import FretboardColorSettings from "./FretboardColorSettings";
import type { FretboardColors } from "../theme/fretboardColors";
import { usePlayedStroke } from "../hooks/usePlayedStroke";
import type { Stroke } from "../theory/phrases";

type FretboardProps = {
  root: string;
  scaleType: ScaleType;
  progress: number;
  prevChord: string | null;
  currentChord: string | null;
  nextChord: string | null;
  chordNotes?: string[];
  colors: FretboardColors;
  onColorsChange: (colors: FretboardColors) => void;
  /** Beta: notes to light up as they play, and where playback is. */
  strokes?: Stroke[] | null;
  getTime?: () => number;
};

// How far ahead to show, so the hand can get there in time
const STROKES_AHEAD = 2;

const Fretboard = ({
  root,
  scaleType,
  progress,
  prevChord,
  currentChord,
  nextChord,
  chordNotes,
  colors,
  onColorsChange,
  strokes = null,
  getTime,
}: FretboardProps) => {
  const fretboard = useMemo(() => buildFretboard(FRET_COUNT), []);

  const scaleNotes = useMemo(
    () => getScaleNotes(root, scaleType),
    [root, scaleType],
  );

  // pentatonic embedded in the current scale (null for pentatonics/triads)
  const pentatonicNotes = useMemo(
    () => getPentatonicSubset(root, scaleType),
    [root, scaleType],
  );
  const pentatonicSet = useMemo(
    () => new Set(pentatonicNotes ?? []),
    [pentatonicNotes],
  );

  const chordNoteSet = useMemo(() => new Set(chordNotes ?? []), [chordNotes]);

  const rootNote = scaleNotes[0];
  const chordRoot = chordNotes?.[0] ?? null;

  const showChordCards = prevChord !== null || currentChord !== null || nextChord !== null;

  const [chordAnimKey, setChordAnimKey] = useState(0);
  const prevChordRef = useRef(currentChord);
  useEffect(() => {
    if (currentChord !== prevChordRef.current) {
      prevChordRef.current = currentChord;
      setChordAnimKey((k) => k + 1);
    }
  }, [currentChord]);

  const { index: strokeIdx, sounding } = usePlayedStroke(strokes, getTime);
  // "string-fret" → 0 for the note being played, 1.. for the ones after it
  const hits = useMemo(() => {
    const map = new Map<string, number>();
    if (!strokes) return map;
    for (let ahead = STROKES_AHEAD; ahead >= 0; ahead--) {
      const stroke = strokes[strokeIdx + ahead];
      if (!stroke || (ahead === 0 && !sounding)) continue;
      for (const note of stroke.notes) map.set(`${note.string}-${note.fret}`, ahead);
    }
    return map;
  }, [strokes, strokeIdx, sounding]);

  const [showSettings, setShowSettings] = useState(false);

  const cssVars = {
    "--fb-root": colors.rootColor,
    "--fb-triad": colors.triadColor,
    "--fb-scale": colors.scaleColor,
    "--fb-pent": colors.pentatonicColor,
  } as React.CSSProperties;

  return (
    <section className="fretboard-card" style={cssVars}>
      {/* HEADER */}
      <div className="fretboard-title">
        <div>
          <span className="fretboard-label">Standard guitar tab</span>
          <h2>
            {root} {scaleType}
          </h2>
        </div>

        <div className="scale-meta">
          {chordNotes ? (
            <>
              <span>
                Chord tones:{" "}
                <span className="chord-tone-label">{chordNotes.join(" • ")}</span>
              </span>
              <span>Scale: {scaleNotes.join(" • ")}</span>
            </>
          ) : (
            <>
              <span>Highlight: {scaleNotes.join(" • ")}</span>
              {pentatonicNotes && (
                <span>
                  Pentatonic core:{" "}
                  <span className="pentatonic-label">
                    {pentatonicNotes.join(" • ")}
                  </span>
                </span>
              )}
            </>
          )}
        </div>

        <div className="fb-settings-anchor">
          <button
            className="fb-settings-btn"
            onClick={() => setShowSettings((s) => !s)}
            aria-label="Fretboard color settings"
            title="Color settings"
          >
            ⚙
          </button>
          {showSettings && (
            <FretboardColorSettings
              colors={colors}
              onChange={onColorsChange}
              onClose={() => setShowSettings(false)}
            />
          )}
        </div>
      </div>

      {/* 3-CARD CHORD DISPLAY */}
      {showChordCards && (
        <div className="chord-cards-wrap">
          <div className="chord-cards" key={chordAnimKey}>
            <div className="chord-card chord-card--prev">
              <div className="chord-card-label">Last</div>
              <div className="chord-card-name">{prevChord ?? "—"}</div>
            </div>

            <div className="chord-card chord-card--current">
              <div className="chord-card-label">Now</div>
              <div className="chord-card-name">{currentChord ?? "—"}</div>
            </div>

            <div className="chord-card chord-card--next">
              <div className="chord-card-label">Next</div>
              <div className="chord-card-name">{nextChord ?? "—"}</div>
            </div>
          </div>

          <div className="chord-mini-bar">
            <div
              className="chord-mini-bar-fill"
              style={{ width: `${Math.min(100, Math.max(0, progress * 100))}%` }}
            />
          </div>
        </div>
      )}

      {/* FRETBOARD */}
      <div className="fretboard-scroll">
        <div className={`fretboard-grid${strokes ? " fretboard-grid--notes" : ""}`}>
          <div className="fretboard-row header-row">
            <div className="string-name header-cell">String</div>
            {Array.from({ length: FRET_COUNT + 1 }, (_, fret) => (
              <div key={fret} className="fret-cell header-cell">
                {fret}
              </div>
            ))}
          </div>

          {fretboard.map((stringRow, index) => (
            <div
              key={`${stringRow.stringName}-${index}`}
              className="fretboard-row"
            >
              <div className="string-name">{stringRow.stringName}</div>

              {stringRow.notes.map((note, fret) => {
                let cls = "fret-cell";
                if (chordRoot) {
                  if (note === chordRoot) cls += " root-note";
                  else if (chordNoteSet.has(note)) cls += " chord-tone";
                  else if (pentatonicSet.has(note)) cls += " pentatonic-note";
                  else if (scaleNotes.includes(note)) cls += " scale-note";
                } else {
                  if (note === rootNote) cls += " root-note";
                  else if (pentatonicSet.has(note)) cls += " pentatonic-note";
                  else if (scaleNotes.includes(note)) cls += " scale-note";
                }

                const ahead = hits.get(`${index}-${fret}`);
                if (ahead === 0) cls += " played-note";
                else if (ahead) cls += ` upcoming-note upcoming-note--${ahead}`;

                return (
                  // Remounting a played cell restarts its flash when the same
                  // note is picked twice in a row
                  <div key={ahead === 0 ? `played-${strokeIdx}` : `${note}-${fret}`} className={cls}>
                    {note}
                  </div>
                );
              })}
            </div>
          ))}
        </div>
      </div>
    </section>
  );
};

export default Fretboard;
