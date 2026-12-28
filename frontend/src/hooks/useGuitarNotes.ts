import { useEffect, useRef, useState } from "react";
import { api, apiErrorMessage, type GuitarTab } from "../services/api";
import { followJob } from "../services/jobs";

type State = {
  /** The song this belongs to; for any other song the feature is off. */
  url: string | null;
  status: "off" | "loading" | "on" | "error";
  tab: GuitarTab | null;
  message: string | null;
};

const OFF: State = { url: null, status: "off", tab: null, message: null };

/**
 * Beta: the notes the guitar plays in the loaded song. Off until asked for,
 * and off again on the next song, because a song's first run can take a while.
 */
export function useGuitarNotes(loadedUrl: string | null, onFound: () => void) {
  const [state, setState] = useState<State>(OFF);
  // Bumped on every change of mind; replies to an older request are ignored
  const ticketRef = useRef(0);
  const stopRef = useRef<(() => void) | null>(null);

  const cancel = () => {
    ticketRef.current++;
    stopRef.current?.();
    stopRef.current = null;
  };
  useEffect(() => cancel, [loadedUrl]);

  async function start(url: string) {
    cancel();
    const ticket = ticketRef.current;
    const update = (next: Omit<State, "url">) => {
      if (ticketRef.current === ticket) setState({ url, ...next });
    };
    const fail = (message: string) => update({ status: "error", tab: null, message });

    const request = async (followUp: boolean) => {
      try {
        const res = await api.analysis.startNotes(url);
        if (ticketRef.current !== ticket) return;
        if (res.notes) {
          update({
            status: "on",
            tab: { notes: res.notes, bars: res.bars ?? [], beats: res.beats ?? [] },
            message: null,
          });
          if (followUp) onFound();
        } else if (res.job_id && !followUp) {
          stopRef.current = followJob(res.job_id, {
            onProgress: (p) => update({ status: "loading", tab: null, message: p.message }),
            onDone: () => void request(true),
            onError: fail,
          });
        } else {
          fail("Couldn't work out the notes for this song");
        }
      } catch (err) {
        fail(apiErrorMessage(err));
      }
    };

    update({ status: "loading", tab: null, message: "Starting..." });
    await request(false);
  }

  const current = state.url === loadedUrl ? state : OFF;

  const toggle = () => {
    if (current.status === "on" || current.status === "loading") {
      cancel();
      setState(OFF);
    } else if (loadedUrl) {
      void start(loadedUrl);
    }
  };

  return { status: current.status, tab: current.tab, message: current.message, toggle };
}
