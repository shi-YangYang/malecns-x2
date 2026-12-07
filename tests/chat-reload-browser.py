"""Real browser reloads with the actual exhibit HTTP/JS; the provider and hardware are offline fixtures."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from urllib.request import urlopen
from uuid import uuid4
import json
import os
import shutil
import subprocess
import sys
import time

from websockets.sync.client import connect
from malecns_backend.api.server import Server


def until(f, why, seconds=6):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        result = f()
        if result:
            return result
        time.sleep(.035)
    raise AssertionError(why)


class Exhibit:
    mode = "dev"
    def __init__(self):
        self.closing = Event()

    def snapshot(self):
        return {"mode":"dev","environment":"development","instance":"test","brain":"ready","seq":1,
                "current":None,"messages":[],"catalog":[],"faces":[],"session":None,"target_status":"off","halted":False}

    def events_after(self, _):
        self.closing.wait(.15)
        return []


class GatedAnswer:
    cloud = False
    def __init__(self):
        self.calls=[]; self.entered=Event(); self.prefix=Event(); self.suffix=Event(); self.finish=Event()

    def reply(self, body, state, *, on_text, memory):
        self.calls.append(dict(body)); self.entered.set()
        if not self.prefix.wait(22): raise RuntimeError("test did not release first chunk")
        on_text("第一段。")
        if not self.suffix.wait(22): raise RuntimeError("test did not release next chunk")
        on_text("第二段。")
        if not self.finish.wait(22): raise RuntimeError("test did not release completion")
        return {"text":"第一段。第二段。","topic":"left","open":"left","lang":"zh"}


@contextmanager
def browser():
    chrome = (os.environ.get("CHROME_BIN") or shutil.which("chromium") or shutil.which("google-chrome")
              or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    with TemporaryDirectory() as profile:
        p=subprocess.Popen([chrome, "--headless", "--disable-gpu","--disable-background-networking","--no-first-run",
                            "--disable-extensions","--window-size=1280,820","--user-data-dir="+profile,
                            "--remote-debugging-address=127.0.0.1","--remote-debugging-port=0","about:blank"],
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            port=Path(profile)/"DevToolsActivePort"; until(port.exists, "Chrome did not start")
            with urlopen("http://127.0.0.1:"+port.read_text().splitlines()[0]+"/json/list", timeout=3) as r:
                tab=next(t for t in json.load(r) if t["type"]=="page")
            with connect(tab["webSocketDebuggerUrl"],proxy=None) as ws:
                seq=0
                def call(method, **params):
                    nonlocal seq
                    seq+=1; ws.send(json.dumps({"id":seq,"method":method,"params":params}))
                    while True:
                        r=json.loads(ws.recv(timeout=8))
                        if r.get("id")==seq: return r
                def js(expr):
                    r=call("Runtime.evaluate",expression=expr,returnByValue=True)
                    if "error" in r: return None  # old document went away
                    return r["result"].get("result",{}).get("value")
                def reload():
                    marker=uuid4().hex
                    js(f'window.__oldDocument="{marker}"')
                    call("Page.reload",ignoreCache=True)
                    until(lambda:js(f'window.__oldDocument!=="{marker}" && document.readyState==="complete"'),
                          "document did not reload")
                yield call,js,reload
        finally:
            p.terminate(); p.wait(timeout=5)


def check():
    app=Exhibit(); agent=GatedAnswer()
    server=Server(0,app,agent_env="/nonexistent/fixture.env"); server.agent=agent
    clock = [0.]
    server.chat_contexts._clock = lambda: clock[0]
    t=Thread(target=server.serve_forever,kwargs={"poll_interval":.02},daemon=True); t.start()
    try:
        with browser() as (call, js, reload):
            url=f"http://127.0.0.1:{server.server_port}/display"
            call("Page.navigate",url=url)
            until(lambda:js("!!document.getElementById('agentPrompt') && !agentPrompt.disabled"),"display did not connect")
            js("agentPrompt.value='给我介绍左视叶';agentPrompt.dispatchEvent(new Event('input'));agentForm.requestSubmit()")
            assert agent.entered.wait(3)
            reload()
            until(lambda:js("chat.innerText.includes('思考中') && agentReset.disabled && agentSend.disabled && agentPrompt.disabled"),
                  "reload lost the accepted thinking turn")
            print("PASS reload during thinking: same question and both controls locked")
            agent.prefix.set()
            until(lambda:js("chat.innerText.includes('第一段。')"),"follower did not receive the first delta")
            reload()
            until(lambda:js("chat.innerText.includes('第一段。') && agentReset.disabled"),"partial output was not restored")
            assert js("agentPrompt.disabled && agentSend.disabled && agentReset.disabled")
            js("agentForm.requestSubmit();agentReset.click()")
            agent.suffix.set()
            until(lambda:js("chat.querySelector('.chat-ink')?.textContent==='第一段。第二段。' && agentReset.disabled"),
                  "a recovered stream duplicated or skipped a chunk before completion")
            agent.finish.set()
            until(lambda:js("chat.innerText.includes('第一段。第二段。') && !agentReset.disabled && !agentPrompt.disabled && agentSend.disabled"),
                  "terminal state did not unlock the composer")
            js("agentPrompt.value='下一个问题';agentPrompt.dispatchEvent(new Event('input'))")
            assert js("!brainLens.open && chat.childElementCount===1 && !agentSend.disabled")
            assert len(agent.calls)==1
            print("PASS reload during streaming: one answer, no duplicated prefix, one producer, no tool replay")
            clock[0] += 3600  # Leave the same display idle, then reload its history.
            reload()
            until(lambda:js("chat.querySelectorAll('[data-history-seq]').length===1 && !agentReset.disabled"),"settled history not restored")
            assert js("!brainLens.open && chat.innerText.includes('给我介绍左视叶')")
            print("PASS one hour idle then reload: original conversation restored")
            sid=agent.calls[0]["session"]
            for i in range(2,98):
                server.chat_contexts.finish(server.chat_contexts.begin(sid), f"脑图问题 {i}", "这是这一轮访客能看到的答复。"*4)
            reload()
            seqs="Array.from(chat.querySelectorAll('[data-history-seq]'),n=>Number(n.dataset.historySeq))"
            until(lambda:js(seqs)==list(range(82,98)),"first render did not load exactly the latest page")
            for low in (82,66,50,34,18,2):
                # Capture an actually visible existing message; prepending should preserve its screen Y.
                anchor=js("chat.scrollTop=0;[Number(chat.firstElementChild.dataset.historySeq),chat.firstElementChild.getBoundingClientRect().top]")
                js("chat.dispatchEvent(new WheelEvent('wheel',{deltaY:-180}))")
                expected=max(1,low-16)
                until(lambda:js(seqs+"[0]")==expected,f"older cursor stalled at {low}")
                mounted=js(seqs)
                assert len(mounted)<=48 and mounted==list(range(mounted[0],mounted[-1]+1))
                y=js(f"chat.querySelector('[data-history-seq=\"{anchor[0]}\"]').getBoundingClientRect().top")
                assert y is not None and abs(y-anchor[1])<3, (anchor,y)
            for high in (48,64,80,96):
                js("chat.scrollTop=chat.scrollHeight;chat.dispatchEvent(new WheelEvent('wheel',{deltaY:180}))")
                until(lambda:js(seqs+".at(-1)")==min(97,high+16),f"newer cursor stalled at {high}")
            assert len(agent.calls)==1
            print("PASS 97 turns: 16 on first paint, bidirectional paging, stable anchor, at most 48 historical turns")
            js("agentReset.click()")
            until(lambda:js("!chatWelcome.hidden && !chat.childElementCount"),"explicit reset did not clear the screen")
            reload()
            until(lambda:js("!agentPrompt.disabled && !chatWelcome.hidden && !chat.childElementCount"),"reset restored the old context")
            assert len(agent.calls)==1
            print("PASS panel reset clears the context across a subsequent browser reload")
    finally:
        agent.prefix.set();agent.suffix.set();agent.finish.set();app.closing.set();server.shutdown();t.join();server.server_close()


if __name__=="__main__":
    try: check()
    except AssertionError as exc:
        print("FAIL",str(exc));sys.exit(1)
