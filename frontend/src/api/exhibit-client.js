import { consumeAgentStream } from './agent-stream.js';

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
    let response;
    try {
      response = await fetch('/api/' + route, {
        method: 'POST',
        keepalive,
        ...(route === 'connect' ? { signal: AbortSignal.timeout(6500) } : {}),
        headers: { 'Content-Type': 'application/json', 'X-Exhibit-Token': token },
        body: JSON.stringify(payload),
      });
    } catch {
      throw new Error('未收到展台回执，请先确认当前状态。');
    }
    if (!response.ok)
      throw new Error(
        response.status === 409
          ? payload.suggestion
            ? '这条建议已失效，请重新选择动作。'
            : '请等当前动作结束，或先恢复互动。'
          : '操作未获确认，请先查看当前状态。',
      );
    try {
      return await response.json();
    } catch {
      throw new Error('未收到展台回执，请先确认当前状态。');
    }
  }
  function events(since, control) {
    return new EventSource('/api/events?since=' + since + (control ? '&view=control' : ''));
  }
  async function chat(payload, receive, signal) {
    const response = await fetch('/api/agent/chat', {
      method: 'POST', signal, cache: 'no-store',
      headers: { 'Content-Type': 'application/json', Accept: 'application/x-ndjson', 'X-Exhibit-Token': token },
      body: JSON.stringify(payload),
    });
    return consumeAgentStream(response, receive);
  }
  return { snapshot, events, post, chat };
}

export function cameraFrame(real, session, signal) {
  const url = real ? '/api/camera.jpg?session=' + encodeURIComponent(session) : '/api/frame.png';
  return fetch(url, { cache: 'no-store', signal });
}
