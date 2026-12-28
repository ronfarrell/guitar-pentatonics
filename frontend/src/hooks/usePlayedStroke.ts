import { useEffect, useState } from "react";
import { lastStarted, type Stroke } from "../theory/phrases";

/**
 * The notes under the playhead. Checked every frame, since timeupdate only
 * fires about four times a second, but re-renders only when it changes.
 */
export function usePlayedStroke(
  strokes: Stroke[] | null,
  getTime: (() => number) | undefined,
): { index: number; sounding: boolean } {
  const [played, setPlayed] = useState({ index: -1, sounding: false });

  useEffect(() => {
    if (!strokes || !getTime) return;
    let frame = 0;
    const tick = () => {
      const time = getTime();
      const index = lastStarted(strokes, time);
      const sounding = index >= 0 && time < strokes[index].end;
      setPlayed((p) => (p.index === index && p.sounding === sounding ? p : { index, sounding }));
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [strokes, getTime]);

  return played;
}
