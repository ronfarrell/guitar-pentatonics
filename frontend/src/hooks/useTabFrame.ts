import { useEffect, useRef } from "react";
import { SmoothClock } from "../theory/smoothClock";
import type { TabPlayer } from "./useTabPlayer";

/** Calls back on every screen refresh with a steady version of the tab's time. */
export function useTabFrame(player: TabPlayer, onFrame: (time: number) => void) {
  const latest = useRef({ player, onFrame });
  useEffect(() => { latest.current = { player, onFrame }; });

  useEffect(() => {
    const clock = new SmoothClock();
    let frame = requestAnimationFrame(function tick(now) {
      const { player: p, onFrame: draw } = latest.current;
      draw(clock.read(now, p.getTime(), p.playing, p.speed));
      frame = requestAnimationFrame(tick);
    });
    return () => cancelAnimationFrame(frame);
  }, []);
}
