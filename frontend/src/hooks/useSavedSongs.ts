import { useEffect, useState, useCallback } from "react";
import type { SavedSong } from "../services/savedSongsService";
import { savedSongsService } from "../services/savedSongsService";
import { followJob } from "../services/jobs";

export function useSavedSongs() {
  const [savedSongs, setSavedSongs] = useState<SavedSong[]>([]);
  const [loading, setLoading] = useState(true);
  const [reanalyzingId, setReanalyzingId] = useState<string | null>(null);

  const [refreshStatus, setRefreshStatus] = useState<string | null>(null);

  const fetchSongs = useCallback(async () => {
    setLoading(true);

    try {
      const data = await savedSongsService.getAll();
      setSavedSongs(data);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchSongs();
  }, [fetchSongs]);

  async function deleteSong(id: string) {
    await savedSongsService.delete(id);
    setSavedSongs((prev) => prev.filter((s) => s.id !== id));
  }

  async function startReanalyze(song: SavedSong): Promise<{ job_id: string; youtube_url: string } | null> {
    setReanalyzingId(song.id);
    try {
      return await savedSongsService.reanalyze(song.id);
    } catch {
      setReanalyzingId(null);
      return null;
    }
  }

  /** Clears the marker only if it's still this song's; another may have started. */
  function clearReanalyzingId(id: string) {
    setReanalyzingId((current) => (current === id ? null : current));
  }

  /** Redo the chords of every outdated song, listing results as it finishes. */
  async function refreshChords(onDone: () => void) {
    if (refreshStatus) return;
    setRefreshStatus("Starting...");
    const settle = () => {
      setRefreshStatus(null);
      void fetchSongs();
      onDone();
    };
    try {
      const { job_id } = await savedSongsService.refreshChords();
      followJob(job_id, {
        onProgress: (p) => setRefreshStatus(p.message),
        onDone: settle,
        onError: settle,
      });
    } catch {
      setRefreshStatus(null);
    }
  }

  return {
    refreshStatus,
    refreshChords,
    savedSongs,
    loading,
    reanalyzingId,
    deleteSong,
    startReanalyze,
    clearReanalyzingId,
    refresh: fetchSongs,
  };
}
