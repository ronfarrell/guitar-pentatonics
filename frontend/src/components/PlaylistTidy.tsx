import { usePlaylistTidy } from "../hooks/usePlaylistTidy";

type Props = {
  looseCount: number;
  onChanged: () => Promise<unknown>;
};

const songs = (n: number) => `${n} song${n === 1 ? "" : "s"}`;

/** Sorts loose songs into playlists, says what went where, and can undo it. */
export default function PlaylistTidy({ looseCount, onChanged }: Props) {
  const tidy = usePlaylistTidy(onChanged);
  const { run, progress } = tidy;
  const moved = run?.playlists.reduce((n, p) => n + p.songs.length, 0) ?? 0;
  const created = run?.playlists.filter((p) => p.created).length ?? 0;

  return (
    <>
      {(progress || looseCount > 0) && (
        <button
          className="refresh-chords-btn"
          onClick={tidy.start}
          disabled={!!progress}
          title="Sorts songs that aren't in a playlist yet, making new playlists if needed. Songs you've already filed stay put, and nothing is deleted."
        >
          {progress ?? `🪄 Tidy up ${looseCount} loose song${looseCount === 1 ? "" : "s"}`}
        </button>
      )}

      {tidy.notice && (
        <div className="tidy-panel tidy-panel__row" role="status">
          <span>{tidy.notice}</span>
          <button className="tidy-btn" onClick={tidy.clearNotice} aria-label="Dismiss message">✕</button>
        </div>
      )}

      {run && !progress && (tidy.open ? (
        <div className="tidy-panel" role="status">
          <div className="tidy-panel__row">
            <span>
              Sorted {songs(moved)}
              {created > 0 && `, made ${created} new playlist${created === 1 ? "" : "s"}`}
            </span>
            <button className="tidy-btn tidy-btn--undo" onClick={tidy.undo}>↶ Undo</button>
            <button className="tidy-btn" onClick={tidy.dismiss} aria-label="Hide summary">✕</button>
          </div>
          <details>
            <summary>What went where</summary>
            {run.playlists.map((p) => (
              <div key={p.id} className="tidy-group">
                <strong>{p.name}</strong>{p.created && " (new)"}
                <ul>{p.songs.map((s) => <li key={s.id}>{s.title}</li>)}</ul>
              </div>
            ))}
          </details>
        </div>
      ) : (
        <button className="tidy-btn tidy-reopen" onClick={tidy.reopen}>↶ Undo last tidy-up…</button>
      ))}
    </>
  );
}
