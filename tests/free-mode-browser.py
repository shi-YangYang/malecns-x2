"""Real Chrome, two independent screens, the production SSE/HTTP/UI and a loopback tool provider."""
from contextlib import ExitStack
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import Mock
from uuid import uuid4

from malecns_backend.api.server import Server
from pip_provider_fixture import provider, tool

h=runpy.run_path(str(Path(__file__).with_name("control-chords-browser.py")))
browser,until=h["base"]["browser"],h["base"]["until"]


def check():
    with TemporaryDirectory() as tmp,provider([tool("speak",text="我想看看灯光在复眼里怎么闪。")]) as (agent,seen):
        app=h["OfflineDeck"]("no-model","no-ros","no-executor",Path(tmp)/"output",auto_start=False)
        app.simroot=Path(tmp)/"sim";(app.simroot/"requests").mkdir(parents=True)
        app.proc=Mock();app.proc.poll.return_value=None;app.brain=Mock(graph_hash="fixture");app.gesture_ack=Event()
        sid=uuid4().hex
        app.state.update(brain="ready",sim="ready",session=sid)
        app.arena_frame=lambda stamp: {"session":sid,"pose":{"forward_m":0,"left_m":0,"yaw_deg":0,"ttl_ms":580}}
        app._free_body_idle=lambda link: True  # UI fixture's simulated MC is stationary and idle.
        server=Server(0,app,agent_env="/not-a-config");server.agent=agent;server.voice=None
        Thread(target=server.serve_forever,daemon=True).start();url=f"http://127.0.0.1:{server.server_port}"
        try:
            with ExitStack() as stack:
                control,c,_=stack.enter_context(browser())
                display,d,_=stack.enter_context(browser())
                control("Page.navigate",url=url+"/control");display("Page.navigate",url=url+"/display")
                until(lambda:c("!!window.operationSwitch && !operationSwitch.disabled"),"manual switch not ready")
                until(lambda:d("!!window.agentPrompt && !agentPrompt.disabled"),"manual chat not ready")
                c("operationSwitch.click()");until(lambda:c("operationDialog.open"),"opt-in missing")
                c("operationDialog.querySelector('[data-enable]').click()")
                until(lambda:c("document.querySelector('.pilot-bank').inert && !operationSwitch.disabled && operationSwitch.innerText==='切回人工'"),"control not locked")
                until(lambda:d("document.querySelector('main').inert && agentPrompt.disabled && !operationNote.hidden"),"display not locked")
                until(lambda:d("operationNote.textContent.includes('我想看看灯光')"),"planner caption missing")
                print("Chrome /control + /display: manual → opt-in → only reclaim active; chat and main inert; same verified subtitle on both.")
                assert c("operationNote.textContent.includes('我想看看灯光')") and not app.active
                display("Page.navigate",url=url+"/wall")
                until(lambda:d("document.querySelector('main')?.inert && !document.querySelector('#operationSwitch') && !operationNote.hidden"),"wall did not adopt owner")
                print("Chrome /wall reload: free mode and subtitle restored; no mode control or visitor input.")
                c("operationSwitch.click()")
                until(lambda:c("!document.querySelector('.pilot-bank').inert && operationSwitch.innerText==='自由 Agent'"),"reclaim failed")
                display("Page.navigate",url=url+"/display")
                until(lambda:d("!!window.agentPrompt && !agentPrompt.disabled && !document.querySelector('main').inert"),"chat did not recover")
                print("Manual reclaim: both screens interactive again; no simulated or real body action sent.")
                assert len(seen)==1
        finally:
            server.autonomy.close();app.proc=None;app.close();server.shutdown();server.server_close()


if __name__=="__main__":check()
