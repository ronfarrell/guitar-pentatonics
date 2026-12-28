// Keep in step with backend/app/services/youtube.py, which has the tests.
const HOST =
  /^(?:https?:\/\/)?(?:[\w-]+\.)*(youtu\.be|youtube(?:-nocookie)?\.com)(?=[/?&#]|$)/i;
const IN_QUERY = /[?&]v=([\w-]{11})(?![\w-])/;
const IN_PATH = /^\/(?:shorts|live|embed|v|e)\/([\w-]{11})(?![\w-])/;
const IN_SHORT_LINK = /^\/([\w-]{11})(?![\w-])/;

/**
 * Reduce any link to a YouTube video to https://www.youtube.com/watch?v=ID,
 * dropping playlist, radio and share parameters. Null when there's no video
 * in it, or it isn't a YouTube link.
 */
export function cleanYoutubeUrl(url: string): string | null {
  let text = url.trim();
  try {
    text = decodeURIComponent(text);
  } catch {
    // a stray % — match it as typed
  }
  const link = text.split(/(?=https?:\/\/)/i).at(-1)!.trim();
  const host = HOST.exec(link);
  if (!host) return null;
  const rest = link.slice(host[0].length);
  const match =
    IN_QUERY.exec(rest) ??
    IN_PATH.exec(rest) ??
    (host[1].toLowerCase() === "youtu.be" ? IN_SHORT_LINK.exec(rest) : null);
  return match ? `https://www.youtube.com/watch?v=${match[1]}` : null;
}
