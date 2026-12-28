import { useEffect, useMemo, useState } from "react";
import type { NoteName } from "../theory/notes";
import { normalizeNote } from "../theory/notes";
import {
  ENHARMONIC_KEYS,
  MAJOR_KEYS,
  MINOR_KEYS,
  diatonicChords,
  keyLabel,
  keySignature,
  positionOf,
  prettyNote,
  segmentNumerals,
  spellScale,
  tonicAt,
  wrapPosition,
  type KeyMode,
} from "../theory/circleOfFifths";

type Props = {
  root: NoteName;
  isMinor: boolean;
  songKey: string | null;
  onApply: (root: NoteName, mode: KeyMode) => void;
  onClose: () => void;
};

// SVG geometry, in viewBox units centred on 0,0
const R_OUTER = 190;
const R_MID = 124;
const R_INNER = 74;

function polar(r: number, deg: number): [number, number] {
  const rad = ((deg - 90) * Math.PI) / 180;
  return [r * Math.cos(rad), r * Math.sin(rad)];
}

function sectorPath(pos: number, r1: number, r2: number): string {
  const a1 = pos * 30 - 15;
  const a2 = pos * 30 + 15;
  const [x1, y1] = polar(r2, a1);
  const [x2, y2] = polar(r2, a2);
  const [x3, y3] = polar(r1, a2);
  const [x4, y4] = polar(r1, a1);
  return `M${x1} ${y1} A${r2} ${r2} 0 0 1 ${x2} ${y2} L${x3} ${y3} A${r1} ${r1} 0 0 0 ${x4} ${y4}Z`;
}

function parseSongKey(key: string | null): { root: NoteName; mode: KeyMode } | null {
  const match = key?.match(/^[A-G](#|b)?/);
  if (!match) return null;
  return { root: normalizeNote(match[0]), mode: /minor/i.test(key!) ? "minor" : "major" };
}

export default function CircleOfFifthsPage({ root, isMinor, songKey, onApply, onClose }: Props) {
  const initialMode: KeyMode = isMinor ? "minor" : "major";
  const [mode, setMode] = useState<KeyMode>(initialMode);
  const [pos, setPos] = useState(() => positionOf(root, initialMode));

  const song = useMemo(() => parseSongKey(songKey), [songKey]);
  const songPos = song ? positionOf(song.root, song.mode) : null;

  const tonic = tonicAt(pos, mode);
  const scale = useMemo(() => spellScale(tonic, mode), [tonic, mode]);
  const chords = useMemo(() => diatonicChords(tonic, mode), [tonic, mode]);
  const numerals = useMemo(() => segmentNumerals(pos, mode), [pos, mode]);

  const select = (p: number, m: KeyMode) => {
    setPos(wrapPosition(p));
    setMode(m);
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      else if (e.key === "ArrowRight") setPos((p) => wrapPosition(p + 1));
      else if (e.key === "ArrowLeft") setPos((p) => wrapPosition(p - 1));
      else if (e.key === "ArrowUp" || e.key === "ArrowDown")
        setMode((m) => (m === "major" ? "minor" : "major"));
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const relativeLabel = mode === "major" ? keyLabel(pos, "minor") : keyLabel(pos, "major");
  const alt = ENHARMONIC_KEYS[pos]?.[mode];

  function renderRing(ring: KeyMode) {
    const keys = ring === "major" ? MAJOR_KEYS : MINOR_KEYS;
    const [r1, r2] = ring === "major" ? [R_MID, R_OUTER] : [R_INNER, R_MID];
    const ringNumerals = ring === "major" ? numerals.outer : numerals.inner;
    const labelR = ring === "major" ? 164 : 106;
    const numeralR = ring === "major" ? 138 : 86;

    return keys.map((_, p) => {
      const isTonic = p === pos && ring === mode;
      const numeral = ringNumerals.get(p);
      const isDim = numeral?.endsWith("°");
      const isSong = song && songPos === p && song.mode === ring;
      const [lx, ly] = polar(labelR, p * 30);
      const [nx, ny] = polar(numeralR, p * 30);
      const label = keyLabel(p, ring);
      const cls = [
        "cof-seg",
        numeral && !isDim ? "cof-seg--diatonic" : "",
        isDim ? "cof-seg--dim" : "",
        isTonic ? "cof-seg--tonic" : "",
      ].join(" ");

      return (
        <g
          key={`${ring}-${p}`}
          className={cls}
          role="button"
          tabIndex={0}
          aria-label={`${prettyNote(label)} ${ring}`}
          aria-pressed={isTonic}
          onClick={() => select(p, ring)}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              select(p, ring);
            }
          }}
        >
          <path d={sectorPath(p, r1, r2)} />
          <text x={lx} y={ly} className={`cof-label cof-label--${ring}`}>
            {prettyNote(label)}
          </text>
          {numeral && (
            <text x={nx} y={ny} className="cof-numeral">
              {numeral}
            </text>
          )}
          {isSong && (
            <circle
              cx={polar(labelR, p * 30 + (ring === "major" ? 11 : 10))[0]}
              cy={polar(labelR, p * 30 + (ring === "major" ? 11 : 10))[1]}
              r={4}
              className="cof-song-dot"
            >
              <title>Song key</title>
            </circle>
          )}
        </g>
      );
    });
  }

  return (
    <div className="settings-page cof-page">
      <div className="cof-container">
        <header className="settings-header">
          <button className="settings-back" onClick={onClose} aria-label="Close circle of fifths" title="Close (Esc)">
            ←
          </button>
          <h2>Circle of Fifths</h2>
        </header>

        <div className="cof-layout">
          <div className="cof-wheel-card">
            <svg className="cof-wheel" viewBox="-200 -200 400 400" role="group" aria-label="Circle of fifths">
              {renderRing("major")}
              {renderRing("minor")}
              <circle r={R_INNER - 4} className="cof-hub" />
              <text y={-14} className="cof-hub-key">{prettyNote(keyLabel(pos, mode))}</text>
              <text y={12} className="cof-hub-mode">{mode}</text>
              <text y={30} className="cof-hub-sig">{keySignature(pos)}</text>
            </svg>
            <p className="settings-hint cof-hint">
              Outer ring: major keys · inner ring: relative minors. Arrow keys move around the circle.
              {song && " The dot marks the analyzed song's key."}
            </p>
          </div>

          <div className="cof-info">
            <section className="settings-section">
              <div className="cof-key-head">
                <div>
                  <h3 className="cof-key-title">
                    {prettyNote(tonic)} {mode}
                    {alt && <span className="cof-alt"> / {prettyNote(alt)}</span>}
                  </h3>
                  <p className="settings-hint">{keySignature(pos)}</p>
                </div>
                <button
                  className="settings-save-btn"
                  onClick={() => onApply(normalizeNote(tonic), mode)}
                  title="Set the fretboard's key to this one"
                >
                  Use on fretboard
                </button>
              </div>

              <div className="cof-scale">
                {scale.map((n, i) => (
                  <span key={i} className={`cof-note${i === 0 ? " cof-note--root" : ""}`}>
                    {prettyNote(n)}
                  </span>
                ))}
              </div>
            </section>

            <section className="settings-section">
              <h3>Diatonic chords</h3>
              <p className="settings-hint">The triads built on each note of the scale.</p>
              <div className="cof-chords">
                {chords.map((c) => (
                  <div key={c.numeral} className="cof-chord">
                    <span className="cof-chord-numeral">{c.numeral}</span>
                    <span className="cof-chord-name">{prettyNote(c.name)}</span>
                    <span className="cof-chord-notes">{c.notes.map(prettyNote).join(" ")}</span>
                  </div>
                ))}
              </div>
            </section>

            <section className="settings-section">
              <h3>Related keys</h3>
              <div className="cof-related">
                <button className="suggestion-chip" onClick={() => select(pos, mode === "major" ? "minor" : "major")}>
                  Relative {mode === "major" ? "minor" : "major"}: {prettyNote(relativeLabel)}
                </button>
                <button className="suggestion-chip" onClick={() => select(pos + 1, mode)}>
                  Dominant: {prettyNote(keyLabel(wrapPosition(pos + 1), mode))}
                </button>
                <button className="suggestion-chip" onClick={() => select(pos - 1, mode)}>
                  Subdominant: {prettyNote(keyLabel(wrapPosition(pos - 1), mode))}
                </button>
                <button
                  className="suggestion-chip"
                  onClick={() => {
                    const parallel: KeyMode = mode === "major" ? "minor" : "major";
                    select(positionOf(normalizeNote(tonic), parallel), parallel);
                  }}
                >
                  Parallel {mode === "major" ? "minor" : "major"}: {prettyNote(tonic)}
                  {mode === "major" ? "m" : ""}
                </button>
              </div>
            </section>
          </div>
        </div>
      </div>
    </div>
  );
}
