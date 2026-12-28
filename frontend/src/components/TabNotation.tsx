import { memo } from "react";
import type { GuitarNote } from "../services/api";
import type { Bar } from "./sheetLayout";
import { LINE_HEIGHT, STAFF_HEIGHT, STAFF_TOP } from "./tabLayout";

const VIBRATO_Y = 9;
const BEND_TOP = 20;
const LETTER_Y = 42;
const STAFF_BOTTOM = STAFF_TOP + STAFF_HEIGHT;

/** Where a moment in the song sits across the page, in pixels. */
type XOf = (time: number) => number;
const yOf = (string: number) => STAFF_TOP + (string + 0.5) * LINE_HEIGHT;
const digits = (fret: number) => (fret > 9 ? 16 : 9);

const BEND_NAMES: Record<number, string> = { 1: "½", 2: "full", 3: "1½", 4: "2" };

function arrowHead(x: number, y: number, up: boolean) {
  const d = up ? 6 : -6;
  return `M${x - 3.5} ${y + d}L${x} ${y}L${x + 3.5} ${y + d}Z`;
}

/** Up to the pitch it's bent to and, if it comes back, down again. */
function Bend({ note, xOf }: { note: GuitarNote; xOf: XOf }) {
  const points = note.bend!;
  const y = yOf(note.string);
  const peak = Math.max(...points.map(([, s]) => s));
  const top = points.findIndex(([, s]) => s === peak);
  const x0 = xOf(note.start) + digits(note.fret) + 2;
  const x1 = Math.max(x0 + 10, xOf(points[top][0]));
  const last = points[points.length - 1];
  const x2 = last[1] === 0 && top < points.length - 1 ? Math.max(x1 + 12, xOf(last[0])) : null;
  return (
    <g>
      <path className="tab-mark" d={`M${x0} ${y}Q${x1} ${y} ${x1} ${BEND_TOP + 5}`} />
      <path className="tab-mark-fill" d={arrowHead(x1, BEND_TOP, true)} />
      <text className="tab-mark-text" x={x1} y={BEND_TOP - 4}>{BEND_NAMES[peak] ?? peak / 2}</text>
      {x2 !== null && (
        <>
          <path className="tab-mark" d={`M${x1} ${BEND_TOP}Q${x2} ${BEND_TOP} ${x2} ${y - 14}`} />
          <path className="tab-mark-fill" d={arrowHead(x2, y - 9, false)} />
          <text className="tab-mark-text tab-mark-text--fret" x={x2} y={y + 4}>({note.fret})</text>
        </>
      )}
    </g>
  );
}

/** Hammer-on arcs from a long note would sweep across everything above it. */
const arcStart = (note: GuitarNote, xOf: XOf) =>
  Math.max(xOf(note.from!.start) + digits(note.from!.fret) / 2, xOf(note.start) - 70);

function Link({ note, xOf }: { note: GuitarNote; xOf: XOf }) {
  const from = note.from!;
  const y = yOf(note.string);
  const left = xOf(from.start);
  const right = xOf(note.start);
  if (note.link === "slide") {
    const rise = note.midi > from.midi ? 5 : -5;
    // Beside the note it arrives at, however long the first one was held
    const x1 = right - 2;
    const x0 = Math.max(left + digits(from.fret) + 1, x1 - 22);
    return <path className="tab-mark tab-mark--slide" d={`M${x0} ${y + rise}L${x1} ${y - rise}`} />;
  }
  const a = arcStart(note, xOf);
  const b = right + digits(note.fret) / 2;
  return <path className="tab-mark" d={`M${a} ${y - 8}Q${(a + b) / 2} ${y - 17} ${b} ${y - 8}`} />;
}

function wave(x0: number, x1: number) {
  let d = `M${x0} ${VIBRATO_Y}`;
  for (let x = x0, up = true; x + 5 <= x1; x += 5, up = !up)
    d += `q2.5 ${up ? -5 : 5} 5 0`;
  return d;
}

type Props = {
  /** The part of the tab to draw. */
  notes: GuitarNote[];
  bars: Bar[];
  beats: number[];
  xOf: XOf;
};

/** The music itself: fret numbers, technique marks and bar lines. */
export default memo(function TabNotation({ notes, bars, beats, xOf }: Props) {
  // One letter per chord, however many of its notes are hammered on
  const letters = new Map<number, GuitarNote>();
  for (const n of notes)
    if (n.link === "hammer" || n.link === "pull") letters.set(n.start, n);

  return (
    <>
      <svg className="tab-notation" width="1" height="1" aria-hidden>
        {beats.map((t) => (
          <path key={t} className="tab-beat" d={`M${xOf(t)} ${STAFF_BOTTOM + 3}v6`} />
        ))}
        {bars.map(({ time: t, number }) => (
          <g key={t}>
            {/* A little early, so it doesn't run through the first note */}
            <path className="tab-bar" d={`M${xOf(t) - 6} ${STAFF_TOP + LINE_HEIGHT / 2}V${STAFF_BOTTOM - LINE_HEIGHT / 2}`} />
            <text className="tab-bar-number" x={xOf(t) - 6} y={STAFF_TOP + 4}>{number}</text>
          </g>
        ))}
        {notes.map((n) => n.vibrato && (
          <path
            key={`${n.start}-${n.string}`}
            className="tab-mark tab-mark--vibrato"
            d={wave(xOf(n.start), Math.max(xOf(n.start) + 20, xOf(n.end)))}
          />
        ))}
      </svg>
      {notes.map((n) => (
        <button
          key={`${n.start}-${n.string}`}
          type="button"
          tabIndex={-1}
          data-start={n.start}
          className="tab-note"
          style={{
            left: xOf(n.start),
            top: yOf(n.string) - LINE_HEIGHT / 2,
            height: LINE_HEIGHT,
            minWidth: Math.max(12, xOf(n.end) - xOf(n.start) - 2),
          }}
        >
          <span>{n.fret}</span>
        </button>
      ))}
      <svg className="tab-notation" width="1" height="1" aria-hidden>
        {notes.map((n) => (
          <g key={`${n.start}-${n.string}`}>
            {n.link && n.from && <Link note={n} xOf={xOf} />}
            {n.bend && <Bend note={n} xOf={xOf} />}
          </g>
        ))}
        {[...letters.values()].map((n) => (
          <text
            key={n.start}
            className="tab-mark-text"
            x={(arcStart(n, xOf) + xOf(n.start) + digits(n.fret) / 2) / 2}
            y={LETTER_Y}
          >
            {n.link === "hammer" ? "H" : "P"}
          </text>
        ))}
      </svg>
    </>
  );
});
