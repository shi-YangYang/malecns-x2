export function createExhibitClient() {
  let token;
  async function snapshot(display) {
    const response = await fetch(display ? '/api/state?view=display' : '/api/state');
    if (!response.ok) throw new Error('控制服务未连接');
    const { token: viewToken, ...state } = await response.json();
    token = viewToken;
    return state;
  }
  async function post(route, payload = {}, keepalive = false) {
    const response = await fetch('/api/' + route, {
      method: 'POST',
      keepalive,
      ...(route === 'connect' ? { signal: AbortSignal.timeout(6500) } : {}),
      headers: { 'Content-Type': 'application/json', 'X-Exhibit-Token': token },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok)
      throw new Error(
        response.status === 409
          ? payload.suggestion
            ? '这条建议已失效，请重新选择动作。'
            : '请等当前动作结束，或先恢复互动。'
          : '操作未送达，请稍后再试。',
      );
    return data;
  }
  function events(since, control) {
    return new EventSource('/api/events?since=' + since + (control ? '&view=control' : ''));
  }
  return { snapshot, events, post };
}

export function cameraFrame(real, session, signal) {
  const url = real ? '/api/camera.jpg?session=' + encodeURIComponent(session) : '/api/frame.png';
  return fetch(url, { cache: 'no-store', signal });
}
