import { memo, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { GuitarTab } from "../services/api";
import { useTabFrame } from "../hooks/useTabFrame";
import type { TabPlayer } from "../hooks/useTabPlayer";
import { STANDARD_TUNING } from "../theory/fretboard";
import { lastStarted, type Phrase } from "../theory/phrases";
import TabNotation from "./TabNotation";
import { layOutSheet, rowHeight, type System } from "./sheetLayout";
import { LINE_HEIGHT, STAFF_HEIGHT, STAFF_TOP } from "./tabLayout";

const NAMES_WIDTH = 18;

const Line = memo(function Line({ system, index, loop }: {
  system: System;
  index: number;
  loop: Phrase | null;
}) {
  const { xOf, width, trim } = system;
  const looped = loop && loop.start < system.end && loop.end > system.start;
  return (
    <div className="tab-sheet__system" data-system={index} style={{ height: rowHeight(system) }}>
      {STANDARD_TUNING.map((name, i) => (
        <span key={i} className="tab-sheet__name" style={{ top: STAFF_TOP - trim + i * LINE_HEIGHT, height: LINE_HEIGHT }} aria-hidden>
          {i === 0 ? "e" : name}
        </span>
      ))}
      <div className="tab-sheet__staff" style={{ left: NAMES_WIDTH, top: -trim, width }}>
        {STANDARD_TUNING.map((_, i) => (
          <div key={i} className="tab-strip__line" style={{ top: STAFF_TOP + (i + 0.5) * LINE_HEIGHT }} />
        ))}
        {looped && (
          <div
            className="tab-strip__loop"
            style={{
              left: xOf(loop.start),
              width: xOf(loop.end) - xOf(loop.start),
              top: STAFF_TOP,
              height: STAFF_HEIGHT,
            }}
          />
        )}
        <TabNotation {...system} />
        {system.rests.map((rest) => (
          <span key={rest.x} className="tab-sheet__rest" style={{ left: rest.x, top: STAFF_TOP + STAFF_HEIGHT / 2 }}>
            {rest.bars === 1 ? "rest" : `${rest.bars} bars`}
          </span>
        ))}
      </div>
    </div>
  );
});

/** The whole tab as a page. The music stays put and a cursor moves over it. */
export default function TabSheet({ tab, player }: { tab: GuitarTab; player: TabPlayer }) {
  const pageRef = useRef<HTMLDivElement>(null);
  const cursorRef = useRef<HTMLDivElement>(null);
  const rowRef = useRef(-1);
  const [width, setWidth] = useState(0);
  const { strokes, phrases, loop } = player;

  useLayoutEffect(() => {
    const page = pageRef.current!;
    const measure = () => setWidth(page.clientWidth - NAMES_WIDTH);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(page);
    return () => observer.disconnect();
  }, []);

  const systems = useMemo(
    () => layOutSheet(tab, strokes, phrases, width),
    [tab, strokes, phrases, width],
  );

  useTabFrame(player, (time) => {
    const page = pageRef.current;
    const cursor = cursorRef.current;
    if (!page || !cursor || !systems.length) return;
    const row = Math.max(0, lastStarted(systems, time));
    const { top, trim, xOf } = systems[row];
    cursor.style.transform = `translate(${NAMES_WIDTH + xOf(time)}px, ${top - trim}px)`;

    // Turn the page only on reaching a new line, so reading ahead is left alone
    if (row === rowRef.current) return;
    const first = rowRef.current === -1;
    rowRef.current = row;
    const next = systems[row + 1];
    const ahead = Math.min(rowHeight(systems[row]) + (next ? rowHeight(next) : 0), page.clientHeight);
    if (top >= page.scrollTop && top + ahead <= page.scrollTop + page.clientHeight) return;
    const still = first || matchMedia("(prefers-reduced-motion: reduce)").matches;
    page.scrollTo({ top, behavior: still ? "auto" : "smooth" });
  });

  return (
    <div
      ref={pageRef}
      className="tab-sheet"
      tabIndex={0}
      role="region"
      aria-label="Whole tab"
      onClick={(e) => {
        const target = e.target as HTMLElement;
        const note = target.closest<HTMLElement>("[data-start]");
        if (note) return player.seek(Number(note.dataset.start));
        const line = target.closest<HTMLElement>("[data-system]");
        const system = systems[Number(line?.dataset.system)];
        if (line && system)
          player.seek(system.timeAt(e.clientX - line.getBoundingClientRect().left - NAMES_WIDTH));
      }}
    >
      {systems.map((system, i) => <Line key={i} system={system} index={i} loop={loop} />)}
      <div
        className="tab-sheet__cursor"
        ref={cursorRef}
        style={{ top: STAFF_TOP - 6, height: STAFF_HEIGHT + 12 }}
      />
    </div>
  );
}
