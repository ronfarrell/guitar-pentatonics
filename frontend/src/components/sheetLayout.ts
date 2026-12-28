import type { GuitarNote, GuitarTab } from "../services/api";
import type { Phrase, Stroke } from "../theory/phrases";
import { BEND_ROOM, VIEW_HEIGHT } from "./tabLayout";

/** One line of the page: a few whole bars, spread to fill the width. */
export type System = {
  start: number;
  end: number;
  notes: GuitarNote[];
  bars: Bar[];
  beats: number[];
  rests: { x: number; bars: number }[];
  /** How far the strings run; the last line may stop short. */
  width: number;
  /** Where the line sits on the page, and the unused room above its strings. */
  top: number;
  trim: number;
  xOf: (time: number) => number;
  timeAt: (x: number) => number;
};
export type Bar = { time: number; number: number };

type Knot = { time: number; width: number };
type Measure = {
  start: number;
  end: number;
  /** Room each moment takes up to the next one. */
  knots: Knot[];
  width: number;
  number?: number;
  restBars: number;
};

const MARGIN = 16;
const ROW_GAP = 14;
const REST_WIDTH = 84;
const MAX_STRETCH = 1.6;
// A note this little ahead of a bar line belongs after it
const EARLY = 0.07;

/** Longer notes get more room, though not in proportion: like printed music. */
const roomFor = (seconds: number) => 14 + 46 * Math.sqrt(Math.max(0, seconds));

function measure(start: number, end: number, strokes: Stroke[], number?: number): Measure {
  if (!strokes.length)
    return { start, end, knots: [{ time: start, width: REST_WIDTH }], width: REST_WIDTH, number, restBars: number ? 1 : 0 };
  const knots: Knot[] = [];
  const lead = strokes[0].start - start;
  if (lead > 0.001) knots.push({ time: start, width: Math.min(40, 6 + lead * 60) });
  strokes.forEach((s, i) => {
    knots.push({ time: s.start, width: roomFor(Math.min(4, (strokes[i + 1]?.start ?? end) - s.start)) });
  });
  return { start, end, knots, width: knots.reduce((sum, k) => sum + k.width, 0), number, restBars: 0 };
}

/** Cut a bar that would never fit on one line. */
function fit(m: Measure, room: number): Measure[] {
  if (m.width <= room || m.knots.length < 2) return [m];
  const parts: Measure[] = [];
  let knots: Knot[] = [];
  let width = 0;
  const close = (end: number) => {
    parts.push({ ...m, start: knots[0].time, end, knots, width, number: parts.length ? undefined : m.number });
    knots = [];
    width = 0;
  };
  for (const k of m.knots) {
    if (knots.length && width + k.width > room) close(k.time);
    knots.push(k);
    width += k.width;
  }
  close(m.end);
  return parts;
}

/** Whole bars, or phrases when the song has no steady beat to count. */
function measures(tab: GuitarTab, strokes: Stroke[], phrases: Phrase[]): Measure[] {
  const last = strokes[strokes.length - 1];
  const finish = last.end + 0.05;
  const cuts: { time: number; number?: number }[] = [];
  let s = 0;
  for (const [i, bar] of tab.bars.entries()) {
    while (s < strokes.length && strokes[s].start < bar - EARLY) s++;
    const early = strokes[s]?.start < bar ? strokes[s].start : bar;
    cuts.push({ time: early, number: i + 1 });
  }
  if (!cuts.length) cuts.push(...phrases.map((p) => ({ time: p.start })));
  if (!cuts.length || strokes[0].start < cuts[0].time) cuts.unshift({ time: strokes[0].start });

  const result: Measure[] = [];
  let next = 0;
  cuts.forEach((cut, i) => {
    if (cut.time >= finish) return;
    const end = Math.max(cut.time + 0.01, Math.min(cuts[i + 1]?.time ?? finish, finish));
    const from = next;
    while (next < strokes.length && strokes[next].start < end) next++;
    const m = measure(cut.time, end, strokes.slice(from, next), cut.number);
    const before = result[result.length - 1];
    // Several empty bars in a row are one rest, as in an orchestra part
    if (m.restBars && before?.restBars) {
      before.end = m.end;
      before.restBars++;
    } else result.push(m);
  });
  return result;
}

function system(row: Measure[], room: number, isLast: boolean, tab: GuitarTab, strokes: Stroke[], top: number): System {
  const natural = row.reduce((sum, m) => sum + m.width, 0);
  const stretch = Math.min(room / natural, isLast ? 1 : MAX_STRETCH);
  const times: number[] = [];
  const xs: number[] = [];
  const rests: System["rests"] = [];
  let x = MARGIN;
  for (const m of row) {
    if (m.restBars) rests.push({ x: x + (m.width * stretch) / 2 - 6, bars: m.restBars });
    for (const k of m.knots) {
      times.push(k.time);
      xs.push(x);
      x += k.width * stretch;
    }
  }
  const start = row[0].start;
  const end = row[row.length - 1].end;
  times.push(end);
  xs.push(x);

  const map = (from: number[], to: number[]) => (value: number) => {
    if (value <= from[0]) return to[0];
    for (let i = 1; i < from.length; i++)
      if (value < from[i])
        return to[i - 1] + ((value - from[i - 1]) / (from[i] - from[i - 1])) * (to[i] - to[i - 1]);
    return to[to.length - 1];
  };
  const inRow = (time: number) => time >= start && time < end;
  const notes = strokes.filter((s) => inRow(s.start)).flatMap((s) => s.notes);
  return {
    start,
    end,
    notes,
    top,
    trim: notes.some((n) => n.bend || n.vibrato) ? 0 : BEND_ROOM,
    bars: row.flatMap((m) => (m.number ? [{ time: m.start, number: m.number }] : [])),
    // Beats inside a squeezed rest would only be clutter
    beats: tab.beats.filter((t) => inRow(t) && !row.some((m) => m.restBars && t >= m.start && t < m.end)),
    rests,
    width: x,
    xOf: map(times, xs),
    timeAt: map(xs, times),
  };
}

export const rowHeight = (s: System) => VIEW_HEIGHT - s.trim + ROW_GAP;

/** Lay the whole tab out as lines on a page `width` pixels wide. */
export function layOutSheet(tab: GuitarTab, strokes: Stroke[], phrases: Phrase[], width: number): System[] {
  const room = width - MARGIN - 2;
  if (!strokes.length || room < 100) return [];
  const rows: Measure[][] = [];
  let used = Infinity;
  for (const m of measures(tab, strokes, phrases).flatMap((m) => fit(m, room))) {
    if (used + m.width > room) {
      rows.push([]);
      used = 0;
    }
    rows[rows.length - 1].push(m);
    used += m.width;
  }
  const systems: System[] = [];
  let top = 0;
  rows.forEach((row, i) => {
    const next = system(row, room, i === rows.length - 1, tab, strokes, top);
    systems.push(next);
    top += rowHeight(next);
  });
  return systems;
}
