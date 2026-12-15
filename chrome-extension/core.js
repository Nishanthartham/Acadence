export const CANVAS_HOSTS = new Set(['canvas.umn.edu', 'umn.instructure.com']);
export function canvasContext(raw) {
  try {
    const url = new URL(raw);
    if (url.protocol !== 'https:' || !CANVAS_HOSTS.has(url.hostname) || url.port || url.username || url.password) return null;
    const match = url.pathname.match(/^\/courses\/([1-9]\d*)(?:\/|$)/);
    const courseId = match ? Number(match[1]) : null;
    return { origin: url.origin, courseId: Number.isSafeInteger(courseId) ? courseId : null };
  } catch { return null; }
}
export function backendOrigin(raw) {
  let url;
  try { url = new URL(raw.trim()); } catch { throw Error('Enter a valid Acadence server URL.'); }
  if (url.username || url.password || url.search || url.hash || url.pathname !== '/') throw Error('Use only the server origin, without a path, credentials, or query.');
  if (url.protocol !== 'https:' && !(url.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(url.hostname))) throw Error('Use HTTPS, or HTTP on localhost for development.');
  return url.origin;
}
export function safeSourceUrl(raw, origin) {
  try {
    const url = new URL(raw);
    return url.protocol === 'https:' && url.origin === origin && !url.username && !url.password ? url.href : null;
  } catch { return null; }
}
