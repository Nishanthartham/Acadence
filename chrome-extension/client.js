import { backendOrigin } from './core.js';
export class ApiError extends Error {
  constructor(message, status = 0) { super(message); this.status = status; }
}
export async function request(base, path, { token, method = 'GET', body, signal } = {}) {
  base = backendOrigin(base);
  if (!path.startsWith('/api/v1/') || path.includes('..')) throw new ApiError('Invalid API route.');
  let response;
  try {
    response = await fetch(base + path, {
      method, credentials: 'omit', redirect: 'error', cache: 'no-store', signal,
      headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      ...(body === undefined ? {} : { body: JSON.stringify(body) })
    });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new ApiError('Cannot reach Acadence. Check the server URL, Chrome site permission, and whether the backend is running.');
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new ApiError(typeof data.detail === 'string' ? data.detail : `Request failed (${response.status}). Check your account and course access.`, response.status);
  return data;
}
