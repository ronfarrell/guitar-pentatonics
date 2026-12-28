import { useMemo, useRef, useState } from "react";
import type { GuitarTab } from "../services/api";
import { STANDARD_TUNING } from "../theory/fretboard";
import { lastStarted } from "../theory/phrases";
import { PRACTICE_SPEEDS, type TabPlayer } from "../hooks/useTabPlayer";
import { SONG_SPEEDS } from "../hooks/useMediaControls";
import { useTabFrame } from "../hooks/useTabFrame";
import TabNotation from "./TabNotation";
import TabSheet from "./TabSheet";
import { LINE_HEIGHT, PX_PER_SECOND, STAFF_HEIGHT, STAFF_TOP, VIEW_HEIGHT } from "./tabLayout";

// Only the music around the playhead is on the page, in steps of this long
const CHUNK_SECONDS = 6;
const xOf = (time: number) => time * PX_PER_SECOND;

/** One moving line, or the whole tab on a page that stays still. */
type View = "scroll" | "sheet";
const VIEW_KEY = "tab-view";

type Props = {
  status: "off" | "loading" | "on" | "error";
  tab: GuitarTab | null;
  message: string | null;
  player: TabPlayer;
};

const ICONS = {
  play: <path d="M7 4.5v15l12.5-7.5z" />,
  pause: <path d="M6 5h4v14H6zM14 5h4v14h-4z" />,
  prevPhrase: <path d="M5 5h2.5v14H5zM19 5v14L9 12z" />,
  nextPhrase: <path d="M16.5 5H19v14h-2.5zM5 5v14l10-7z" />,
  prevNote: <path d="M15.5 5.5 9 12l6.5 6.5" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />,
  nextNote: <path d="M8.5 5.5 15 12l-6.5 6.5" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />,
};

function IconButton({ icon, label, onClick, main = false }: {
  icon: keyof typeof ICONS;
  label: string;
  onClick: () => void;
  main?: boolean;
}) {
  return (
    <button
      type="button"
      className={`tab-btn tab-btn--icon${main ? " tab-btn--main" : ""}`}
      onClick={onClick}
      aria-label={label}
      title={label}
    >
      <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden>{ICONS[icon]}</svg>
    </button>
  );
}

function TabControls({ player, view, onView }: {
  player: TabPlayer;
  view: View;
  onView: (view: View) => void;
}) {
  const { practicing, playing, loop, speed } = player;
  return (
    <div className="tab-controls">
      <div className="tab-controls__modes" role="group" aria-label="What to play">
        <button
          type="button"
          className={practicing ? "active" : ""}
          aria-pressed={practicing}
          onClick={() => player.setMode("practice")}
          title="Play just the notes of the tab, without the song"
        >
          Practice
        </button>
        <button
          type="button"
          className={practicing ? "" : "active"}
          aria-pressed={!practicing}
          onClick={() => player.setMode("song")}
          title="Play the recording"
        >
          With song
        </button>
      </div>

      <div className="tab-controls__group">
        <IconButton icon="prevPhrase" label="Previous phrase" onClick={() => player.stepPhrase(-1)} />
        <IconButton icon="prevNote" label="Previous note" onClick={() => player.stepNote(-1)} />
        <IconButton main icon={playing ? "pause" : "play"} label={playing ? "Pause tab" : "Play tab"} onClick={player.togglePlay} />
        <IconButton icon="nextNote" label="Next note" onClick={() => player.stepNote(1)} />
        <IconButton icon="nextPhrase" label="Next phrase" onClick={() => player.stepPhrase(1)} />
      </div>

      <div className="tab-controls__group">
        <button
          type="button"
          className={`tab-btn${loop ? " tab-btn--on" : ""}`}
          aria-pressed={!!loop}
          onClick={player.toggleLoop}
          title={loop ? "Stop looping" : "Repeat this phrase until you have it"}
        >
          Loop phrase
        </button>
        <button type="button" className="tab-btn" onClick={() => player.setLoopEdge("start")} title="Start the loop at the playhead">
          Set start
        </button>
        <button type="button" className="tab-btn" onClick={() => player.setLoopEdge("end")} title="End the loop at the playhead">
          Set end
        </button>
      </div>

      <select
        className="tab-controls__speed"
        value={speed}
        onChange={(e) => {
          player.setSpeed(Number(e.target.value));
          e.target.blur();
        }}
        aria-label="Tab speed"
        title="Speed. The pitch stays the same."
      >
        {(practicing ? PRACTICE_SPEEDS : SONG_SPEEDS).map((s) => (
          <option key={s} value={s}>{Math.round(s * 100)}% speed</option>
        ))}
      </select>

      <div className="tab-controls__modes tab-controls__view" role="group" aria-label="Tab view">
        <button
          type="button"
          className={view === "scroll" ? "active" : ""}
          aria-pressed={view === "scroll"}
          onClick={() => onView("scroll")}
          title="One line that moves past the playhead"
        >
          Scrolling
        </button>
        <button
          type="button"
          className={view === "sheet" ? "active" : ""}
          aria-pressed={view === "sheet"}
          onClick={() => onView("sheet")}
          title="The whole tab on a page that stays still"
        >
          Full sheet
        </button>
      </div>
    </div>
  );
}

/** The tab as one line sliding past a fixed playhead. */
function TabLane({ tab, player }: { tab: GuitarTab; player: TabPlayer }) {
  const laneRef = useRef<HTMLDivElement>(null);
  const [chunk, setChunk] = useState(0);
  const { loop } = player;

  // Written straight to the page: this runs every frame
  useTabFrame(player, (time) => {
    setChunk(Math.floor(time / CHUNK_SECONDS));
    // On whole screen pixels, or the numbers go soft while they move
    const dpr = window.devicePixelRatio || 1;
    const x = Math.round(-xOf(time) * dpr) / dpr;
    if (laneRef.current) laneRef.current.style.transform = `translate3d(${x}px, 0, 0)`;
  });

  const visible = useMemo(() => {
    const from = (chunk - 1) * CHUNK_SECONDS;
    const to = (chunk + 3) * CHUNK_SECONDS;
    return {
      notes: tab.notes.filter((n) => n.end > from && n.start < to),
      bars: tab.bars.map((time, i) => ({ time, number: i + 1 })).filter((b) => b.time >= from && b.time < to),
      beats: tab.beats.filter((t) => t >= from && t < to),
    };
  }, [tab, chunk]);

  return (
    <div className="tab-strip__body">
      <div className="tab-strip__names" style={{ paddingTop: STAFF_TOP }} aria-hidden>
        {STANDARD_TUNING.map((name, i) => (
          <span key={i} style={{ height: LINE_HEIGHT }}>{i === 0 ? "e" : name}</span>
        ))}
      </div>
      <div
        className="tab-strip__view"
        style={{ height: VIEW_HEIGHT }}
        onClick={(e) => {
          const note = (e.target as HTMLElement).closest<HTMLElement>("[data-start]");
          if (note) player.seek(Number(note.dataset.start));
        }}
      >
        {STANDARD_TUNING.map((_, i) => (
          <div key={i} className="tab-strip__line" style={{ top: STAFF_TOP + (i + 0.5) * LINE_HEIGHT }} />
        ))}
        <div className="tab-strip__lane" ref={laneRef}>
          {loop && (
            <div
              className="tab-strip__loop"
              style={{
                left: xOf(loop.start),
                width: xOf(loop.end - loop.start),
                top: STAFF_TOP,
                height: STAFF_HEIGHT,
              }}
            />
          )}
          <TabNotation {...visible} xOf={xOf} />
        </div>
        <div className="tab-strip__playhead" />
      </div>
    </div>
  );
}

function SeekBar({ player, length }: { player: TabPlayer; length: number }) {
  const seekRef = useRef<HTMLInputElement>(null);
  const placeRef = useRef<HTMLSpanElement>(null);
  const shownRef = useRef(-1);
  const { phrases, formatTime } = player;

  useTabFrame(player, (time) => {
    // Moving the slider repaints it; ten times a second looks the same
    if (Math.abs(time - shownRef.current) < 0.1) return;
    shownRef.current = time;
    if (seekRef.current) seekRef.current.value = String(time);
    if (placeRef.current) {
      const phrase = Math.max(0, lastStarted(phrases, time + 0.002)) + 1;
      const text = `${formatTime(time)} · Phrase ${phrase} of ${phrases.length}`;
      if (placeRef.current.textContent !== text) placeRef.current.textContent = text;
    }
  });

  return (
    <div className="tab-strip__seek">
      <input
        ref={seekRef}
        type="range"
        min={0}
        max={length}
        step={0.01}
        defaultValue={0}
        onChange={(e) => player.seek(Number(e.target.value))}
        aria-label="Position in the tab"
      />
      <span className="tab-strip__place" ref={placeRef} />
    </div>
  );
}

/** Beta: guitar tab, scrolling or as a full sheet, with its own transport. */
export default function TabStrip({ status, tab, message, player }: Props) {
  const [view, setView] = useState<View>(
    () => (localStorage.getItem(VIEW_KEY) === "sheet" ? "sheet" : "scroll"),
  );
  const changeView = (next: View) => {
    localStorage.setItem(VIEW_KEY, next);
    setView(next);
  };
  const length = player.strokes[player.strokes.length - 1]?.end ?? 0;

  return (
    <section className="tab-strip" aria-label="Guitar tab">
      <div className="tab-strip__header">
        <span className="fretboard-label">Tab</span>
        <span className="stem-beta-tag">Beta</span>
        {length > 0 && (
          <span className="tab-strip__hint">
            H hammer-on · P pull-off · / slide · ½ bend · ~ vibrato. Clear ones only, and positions are a suggestion.
          </span>
        )}
      </div>

      {status === "loading" && <p className="tab-strip__message" role="status">{message}</p>}
      {status === "error" && <p className="error" role="alert">{message}</p>}
      {status === "on" && tab?.notes.length === 0 && (
        <p className="tab-strip__message">No clear guitar line found in this song.</p>
      )}

      {tab && length > 0 && (
        <>
          <TabControls player={player} view={view} onView={changeView} />
          {view === "sheet" ? <TabSheet tab={tab} player={player} /> : <TabLane tab={tab} player={player} />}
          <SeekBar player={player} length={length} />
        </>
      )}
    </section>
  );
}
