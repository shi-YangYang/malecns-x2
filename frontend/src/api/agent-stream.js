// A retired session is distinct from a transport failure; callers must never retry its turn.
export class AgentContextResetError extends Error {
  constructor() { super('context_reset'); this.name = 'AgentContextResetError'; }
}
export class AgentBusyError extends Error {
  constructor() { super('chat_busy'); this.name = 'AgentBusyError'; }
}

// Decode the private POST response incrementally; a TCP EOF is not a successful turn.
export async function consumeAgentStream(response, receive) {
  if (!response.ok || !response.headers.get('Content-Type')?.startsWith('application/x-ndjson') || !response.body)
    throw new Error('chat_transport');
  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8', {fatal: true});
  let line = '', terminal = false;
  try {
    for (;;) {
      const {done, value} = await reader.read();
      line += decoder.decode(value, {stream: !done});
      let end;
      while ((end = line.indexOf('\n')) !== -1) {
        const frame = JSON.parse(line.slice(0, end));
        line = line.slice(end + 1);
        if (frame.type === 'error') {
          if (frame.code === 'context_reset') throw new AgentContextResetError();
          if (frame.code === 'chat_busy') throw new AgentBusyError();
          throw new Error('chat_error');
        }
        if (frame.type === 'done' && typeof frame.reply?.text === 'string') {
          terminal = true;
          return frame.reply;
        }
        if ((frame.type === 'status' && ['thinking', 'working'].includes(frame.state))
            || (frame.type === 'delta' && typeof frame.text === 'string')) receive(frame);
        else throw new Error('invalid_frame');
      }
      if (done) throw new Error('incomplete_chat');
    }
  } finally {
    if (!terminal) await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
