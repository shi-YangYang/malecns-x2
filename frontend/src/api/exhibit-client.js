import { AgentContextResetError, consumeAgentStream } from './agent-stream.js';

// Face requests are single-shot. An uncertain receipt does not mean the screen did not play it.
export class FaceRequestError extends Error {
  constructor(message = '没收到播放回执，请先看一下机器人头屏。') { super(message); }
}

async function faceFailure(response) {
  if (response?.status === 409) {
    const body = await response.json().catch(() => ({}));
    if (typeof body?.error === 'string' && body.error.length > 0 && body.error.length <= 100)
      return new FaceRequestError(body.error);
  }
  if (response?.status === 403)
    return new FaceRequestError('控制页连接已更新，请刷新页面后再选表情。');
  return new FaceRequestError();
}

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
      if (route === 'face') throw new FaceRequestError();
      throw new Error('未收到展台回执，请先确认当前状态。');
    }
    if (!response.ok && route === 'face') throw await faceFailure(response);
    if (!response.ok)
      throw new Error(
        response.status === 409
          ? payload.suggestion
            ? '这条建议已失效，请重新选择动作。'
            : '当前还不能执行，请查看控制页状态。'
          : '操作未获确认，请先查看当前状态。',
      );
    try {
      return await response.json();
    } catch {
      if (route === 'face') throw new FaceRequestError();
      throw new Error('未收到展台回执，请先确认当前状态。');
    }
  }
  function events(since, control) {
    return new EventSource('/api/events?since=' + since + (control ? '&view=control' : ''));
  }
  function guideRequest(route, payload, accept, signal) {
    return fetch('/api/agent/' + route, {
      method: 'POST', signal, cache: 'no-store',
      headers: { 'Content-Type': 'application/json', Accept: accept, 'X-Exhibit-Token': token },
      body: JSON.stringify(payload),
    });
  }
  const readStream = route => async (payload, receive, signal) =>
    consumeAgentStream(await guideRequest(route, payload, 'application/x-ndjson', signal), receive);
  async function history(payload, signal) {
    const r = await guideRequest('history', payload, 'application/json', signal);
    if (r.status === 409) throw new AgentContextResetError();
    if (!r.ok) throw new Error('chat_history');
    return r.json();
  }
  return { snapshot, events, post, chat:readStream('chat'), follow:readStream('follow'), history };
}

export function cameraFrame(real, session, signal) {
  const url = real ? '/api/camera.jpg?session=' + encodeURIComponent(session) : '/api/frame.png';
  return fetch(url, { cache: 'no-store', signal });
}
