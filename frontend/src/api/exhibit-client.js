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

// Read-only projection. A missing pose is not a failed control connection.
export async function arenaFrame(session, signal) {
  const response = await fetch('/api/arena?session=' + encodeURIComponent(session), {cache:'no-store', signal});
  if (!response.ok) throw new Error('Arena observation unavailable');
  return response.json();
}

export function createExhibitClient() {
  let token, revision;
  const revisionHeader = () => revision ? {'X-Operation-Revision':revision} : {};
  async function snapshot(display) {
    const response = await fetch(display === 'wall' ? '/api/state?view=wall' : display ? '/api/state?view=display' : '/api/state', {signal: AbortSignal.timeout(6500)});
    if (!response.ok) throw new Error('控制服务未连接');
    const { token: viewToken, ...state } = await response.json();
    token = viewToken;
    revision = state.operation?.revision;
    return state;
  }
  async function post(route, payload = {}, keepalive = false) {
    let response;
    try {
      response = await fetch('/api/' + route, {
        method: 'POST',
        keepalive,
        // Bound a lost HTTP response, not a robot lease. Never retry a command here.
        signal: AbortSignal.timeout((route === 'connect' || route === 'agent/connect') ? 6500 : route === 'renew' ? 750 : 4500),
        headers: { 'Content-Type': 'application/json', 'X-Exhibit-Token': token, ...revisionHeader() },
        body: JSON.stringify(payload),
      });
    } catch {
      if (route === 'face') throw new FaceRequestError();
      throw new Error('未收到展台回执，请先确认当前状态。');
    }
    if (!response.ok && route === 'operation-mode') {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.error || '无法切换模式');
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
    return new EventSource('/api/events?sync=1&since=' + since + (control ? '&view=control' : ''));
  }
  function guideRequest(route, payload, accept, signal) {
    return fetch('/api/agent/' + route, {
      method: 'POST', signal, cache: 'no-store',
      headers: { 'Content-Type': 'application/json', Accept: accept, 'X-Exhibit-Token': token, ...revisionHeader() },
      body: JSON.stringify(payload),
    });
  }
  const readStream = route => async (payload, receive, signal) =>
    consumeAgentStream(await guideRequest(route, payload, 'application/x-ndjson', signal), receive);
  async function history(payload, signal) {
    const deadline = AbortSignal.timeout(8000);
    const r = await guideRequest('history', payload, 'application/json',
      signal ? AbortSignal.any([signal, deadline]) : deadline);
    if (r.status === 409) throw new AgentContextResetError();
    if (!r.ok) throw new Error('chat_history');
    return r.json();
  }
  async function projection(since,signal) {
    const res=await fetch('/api/projection?since='+since,{signal:AbortSignal.any([signal,AbortSignal.timeout(12000)]),cache:'no-store'});
    if(!res.ok)throw Error('projection');return res.json();
  }
  function project(body,signal){
    return fetch('/api/projection',{method:'POST',headers:{'Content-Type':'application/json','X-Exhibit-Token':token,...revisionHeader()},
      body:JSON.stringify(body),signal:AbortSignal.any([signal,AbortSignal.timeout(4500)])});
  }
  return { setRevision:value=>{revision=value;}, projection, project, snapshot, events, post, chat:readStream('chat'), follow:readStream('follow'), history };
}

export function cameraFrame(real, session, signal) {
  const url = real ? '/api/camera.jpg?session=' + encodeURIComponent(session) : '/api/frame.png';
  return fetch(url, { cache: 'no-store', signal });
}
