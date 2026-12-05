// Read-only projection. A missing pose is not a failed control connection.
export async function arenaFrame(session, signal) {
  const response = await fetch('/api/arena?session=' + encodeURIComponent(session), {cache:'no-store', signal});
  if (!response.ok) throw new Error('Arena observation unavailable');
  return response.json();
}

export function cameraFrame(real, session, signal) {
  const url = real ? '/api/camera.jpg?session=' + encodeURIComponent(session) : '/api/frame.png';
  return fetch(url, { cache: 'no-store', signal });
}
