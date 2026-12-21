"""Real Chrome and loopback exhibit, with a delayed atlas, scripted provider and no robot."""
import json
import base64
from contextlib import ExitStack
import os
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import Mock
from uuid import uuid4

from malecns_backend.api.server import Server
from pip_provider_fixture import provider, words

h=runpy.run_path(str(Path(__file__).with_name("control-chords-browser.py")))
browser,until=h["base"]["browser"],h["base"]["until"]
screenshots=os.environ.get("X2_TEST_SCREENSHOTS")  # The provider clears the environment to isolate any real credentials.


def capture(call, name):
    if folder:=screenshots:
        data=call("Page.captureScreenshot",format="png")["result"]["data"]
        (Path(folder)/name).write_bytes(base64.b64decode(data))


def check(calibration_only=False):
    with TemporaryDirectory() as tmp,provider([words("我的触角上有感受气味的细胞。"),words("自由模式下不能按你的指令移动。")]) as (agent,seen):
        app=h["OfflineDeck"]("no-model","no-ros","no-executor",Path(tmp)/"output",auto_start=False)
        app.simroot=Path(tmp)/"sim";(app.simroot/"requests").mkdir(parents=True)
        app.proc=Mock();app.proc.poll.return_value=None;app.brain=Mock(graph_hash="fixture");app.gesture_ack=Event()
        sid=uuid4().hex
        app.state.update(brain="ready",sim="ready",session=sid,arena_tracking="uncalibrated")
        assert app.state["walking_mode"]=="open";app.walk_stamp=app._walking_stamp({})
        location={"forward_m":0,"left_m":0,"yaw_deg":0,"ttl_ms":580}
        original_calibrate=app.calibrate_origin
        def calibrate(stamp):
            original_calibrate(stamp)
            with app.cv:
                app.state["arena_tracking"]="calibrated"
                app._event("system",arena_tracking="calibrated")
        app.calibrate_origin=calibrate
        app.arena_frame=lambda stamp: {"session":sid,"pose":location.copy() if (app.simroot/"arena-center.json").exists() else None,
                                      "needs_center":not (app.simroot/"arena-center.json").exists()}
        app._free_body_idle=lambda link: True
        config=Path(tmp)/".env";config.write_text("X2_MODE_PIN=3857\n")
        server=Server(0,app,agent_env=config);server.agent=agent;server.voice=None
        server.autonomy.planner=lambda *_:("wait",5)  # Only the visitor uses the scripted provider.
        hold,requested,release,fail_atlas,fail_transition=Event(),Event(),Event(),Event(),Event()
        transition_requested,allow_transition=Event(),Event()
        serve=server.assets.serve
        def assets(handler,path):
            if fail_transition.is_set() and path=="/static/shared/screen-transition.js":
                return handler.reply(404,{"error":"stale asset registry"})
            if hold.is_set() and path=="/static/shared/screen-transition.js":
                transition_requested.set();allow_transition.wait(6)
            if fail_atlas.is_set() and path=="/static/atlas.json":
                return handler.reply(503,{"error":"offline fixture"})
            if hold.is_set() and path=="/static/atlas.json":
                requested.set();release.wait(6)
            return serve(handler,path)
        server.assets.serve=assets
        Thread(target=server.serve_forever,daemon=True).start();url=f"http://127.0.0.1:{server.server_port}"
        try:
            with ExitStack() as stack:
                panel,p,_=stack.enter_context(browser()); wall,w,_=stack.enter_context(browser())
                panel("Page.navigate",url=url+"/control");wall("Page.navigate",url=url+"/wall")
                ready="document.documentElement.hasAttribute('data-screen-ready') && document.querySelector('#screenLoading')?.hidden===true"
                until(lambda:p(ready+" && !!window.operationSwitch && !operationSwitch.disabled"),"control not ready")
                until(lambda:w(ready+" && document.querySelector('main').inert"),"wall not read-only")
                assert p("readiness.getBoundingClientRect().right < document.querySelector('.camera-tools button').getBoundingClientRect().left && readiness.offsetLeft<30")
                p("operationSwitch.click()")
                until(lambda:p("operationDialog.open && document.activeElement.matches('[data-close]')"),"close button not focused")
                capture(panel,"modal.png")
                p("operationDialog.querySelector('[data-close]').click()")
                assert p("!operationDialog.open && document.activeElement===operationSwitch") and server.autonomy.mode=="manual"
                p("operationSwitch.click()")
                for kind in ("keyDown","keyUp"):
                    panel("Input.dispatchKeyEvent",type=kind,key="Escape",code="Escape",windowsVirtualKeyCode=27)
                until(lambda:p("!operationDialog.open"),"Escape did not dismiss")
                assert p("operationSwitch.getAttribute('aria-label')==='临时设置' && !!operationSwitch.querySelector('svg')")
                p("operationSwitch.click();operationPin.value='0000';operationForm.requestSubmit()")
                until(lambda:p("document.body.innerText.includes('模式密码不正确') && !operationPin.disabled"),"wrong PIN not rejected")
                assert p("operationDialog.open && operationPin.value==='' && manualMask.hidden")
                def connection(session, ready):
                    status="ready" if ready else "waiting"
                    with app.cv:
                        app.state.update(session=session,sim=status)
                        app._event("system",session=session,target_status=status,
                                   arena_tracking="uncalibrated" if ready else "waiting")
                    until(lambda:p("!forward.disabled" if ready else "forward.disabled"),"control connection did not change")
                p("operationPin.value='38';operationPin.focus()")
                connection(uuid4().hex,False)
                assert p("operationDialog.open && operationPin.value==='38' && document.activeElement===operationPin")
                p("operationPin.value='3857';operationForm.requestSubmit()")
                until(lambda:p("!operationDialog.querySelector('[data-settings]').hidden && operationDialog.querySelectorAll('input[name=profile]').length===3"),"settings not unlocked")
                assert p("operationDialog.open && operationDialog.querySelector('[data-center]').disabled")
                connection(sid,True)
                p("operationDialog.querySelector('[data-center]').click()")
                assert p("operationDialog.open && !operationDialog.querySelector('[data-brief]').hidden")
                connection(uuid4().hex,False)
                assert p("operationDialog.open && !operationDialog.querySelector('[data-settings]').hidden && operationDialog.querySelector('[data-enable]').disabled")
                connection(sid,True)
                assert p("operationDialog.open && !operationDialog.querySelector('[data-center]').disabled")
                print("Offline retry preserves PIN and unlocked menu; old calibration confirmation discarded on reconnect.")
                import time
                from malecns_lab.exhibit.live import atomic
                from malecns_lab.exhibit.arena_view import observation
                for value in ("manual_bounded","autonomous"):
                    p(f"operationDialog.querySelector('input[value={value}]').click()")
                    assert p("operationDialog.querySelector('input[value=manual_open]').checked && operationDialog.innerText.includes('请先在设置中标定场地中心和正前方')")
                assert p("[...baseActions.querySelectorAll('button')].every(b=>!b.disabled)")
                p("operationDialog.querySelector('[data-center]').click()")
                assert p("operationTitle.textContent==='标定场地中心和朝向？'") and not (app.simroot/"arena-center.json").exists()
                boot, pose, now=(0,0,1,0),(1,1.5,0,1),time.time()
                atomic(app.simroot/"arena-view.json",dict(session=sid,arena=observation(boot,pose,now),
                      raw_pose=pose,boot_origin=boot,body_idle_until=now+.44,raw_until=now+.44,calibration_version=2))
                p("operationDialog.querySelector('[data-enable]').click()")
                until(lambda:p("operationDialog.querySelector('[role=status]').textContent==='原点已标定'"),"calibration receipt not shown")
                center_bytes=(app.simroot/"arena-center.json").read_bytes()
                if calibration_only:
                    assert json.loads(center_bytes)["origin"]==list(pose)
                    assert p("!operationDialog.querySelector('input[value=manual_open]').disabled")
                    print("Chrome: open panel available before calibration; bounded and autonomous show a message; settings PIN + forward confirmation -> position and heading saved; walking profiles available.")
                    return
                def unlock():
                    p("operationSwitch.click();operationPin.value='3857';operationForm.requestSubmit()")
                    until(lambda:p("operationDialog.open && !operationDialog.querySelector('[data-settings]').hidden"),"settings locked")
                def choose(profile):
                    p(f"operationDialog.querySelector('input[value={profile}]').click();operationDialog.querySelector('[data-enable]').click()")
                assert p("operationDialog.querySelector('input[value=manual_open]').checked")
                choose("manual_bounded")
                until(lambda:app.state["walking_mode"]=="bounded" and p("!operationDialog.open"),"bounded manual profile not applied")
                unlock()
                choose("manual_open")
                until(lambda:app.state["walking_mode"]=="open" and p("!operationDialog.open && arenaBounds.style.display==='none'"),"manual-open not applied")
                previous=app.walk_ticket
                assert previous and (app.simroot/"arena-center.json").read_bytes()==center_bytes
                unlock();location["forward_m"]=3
                choose("autonomous")
                until(lambda:p("operationDialog.open && operationDialog.querySelector('[role=status]').textContent==='请先将机器人移回标定区'"),"missing outside-arena response")
                assert server.autonomy.mode=="manual" and app.walk_ticket==previous and not app.active
                assert (app.simroot/"arena-center.json").read_bytes()==center_bytes
                location["forward_m"]=0
                p("operationDialog.querySelector('[data-enable]').click()")
                until(lambda:p("!manualMask.hidden && document.querySelector('.pad').inert && document.querySelector('.direction-well').inert && !operationSwitch.disabled"),"controls not locked")
                assert p("""[...document.querySelectorAll('#baseActions button,#presetActions button')].every(b=>{
                  const r=b.getBoundingClientRect();return !r.width||!!document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)?.closest('#manualMask');
                }) && manualMask.textContent.includes('自由模式中，无法人工控制') && !document.querySelector('.screen-nav').closest('[inert]')""")
                assert app.state["walking_mode"]=="bounded" and app.walk_ticket is None
                assert (app.simroot/"arena-center.json").read_bytes()==center_bytes
                capture(panel,"control-free.png")
                p("document.querySelector('[data-locale-toggle]').click()")
                until(lambda:p("document.documentElement.lang==='en' && manualMask.textContent.includes('Manual controls locked')"),"mask not translated")
                assert p("readiness.getBoundingClientRect().right < document.querySelector('.camera-tools button').getBoundingClientRect().left")
                p("document.querySelector('[data-locale-toggle]').click()")
                print("Control: close × and Escape cancel without switching; badge left; mask intercepts gesture and direction keys; reclaim and navigation remain available.")
                hold.set()
                p("document.querySelector('.screen-nav').click()")
                assert p("!screenLoading.hidden && document.querySelector('main').inert")
                assert requested.wait(4) and transition_requested.wait(4),"did not navigate to atlas"
                # The new HTML must already cover the panels, even before its transition module arrives.
                assert p("location.pathname==='/display' && !!document.elementFromPoint(innerWidth/2,innerHeight/2)?.closest('#screenLoading')")
                allow_transition.set()
                until(lambda:p("document.querySelector('main').inert"),"curtain not adopted")
                assert p("location.pathname==='/display' && !screenLoading.hidden && document.querySelector('main').inert && getComputedStyle(screenLoading).opacity==='1'")
                release.set()
                until(lambda:p(ready+" && !agentPrompt.disabled && !document.querySelector('main').inert"),"chat not interactive")
                entered=server.autonomy.state()["revision"]
                def ask(q):
                    p(f"agentPrompt.value='{q}';agentPrompt.dispatchEvent(new Event('input'));agentForm.requestSubmit()")
                ask("你的触角能闻到什么？")
                until(lambda:p("chat.innerText.includes('有感受气味的细胞') && !agentPrompt.disabled"),"missing streamed response")
                ask("请向右转")
                until(lambda:p("chat.innerText.includes('不能按你的指令移动') && !agentPrompt.disabled"),"no conversational refusal")
                assert w("!document.querySelector('.voice-card') && document.querySelector('main').inert && atlas.clientWidth===innerWidth")
                assert "chat" not in server.wall.latest
                assert p("!document.querySelector('dialog[open]')") and not app.active and not app.state.get("suggestion")
                assert len(seen)==2 and "当前是自由展演中的访客问答" in seen[0]["messages"][0]["content"]
                assert not {"request_motion","play_expression"} & {t["function"]["name"] for t in seen[0].get("tools",[])}
                assert server.autonomy.state()["revision"]==entered
                print("Free-mode display: slow atlas held behind curtain; questions stream, right turn refused without a confirmation; wall shows only the read-only atlas. Navigation kept the same mode revision.")
                panel("Emulation.setEmulatedMedia",features=[{"name":"prefers-reduced-motion","value":"reduce"}])
                p("document.querySelector('.screen-nav').click()")
                assert p("getComputedStyle(screenLoading,'::before').animationName==='none'")
                until(lambda:p("location.pathname==='/control' && "+ready+" && !manualMask.hidden && !operationSwitch.disabled"),"return failed")
                p("operationSwitch.click()")
                assert p("operationDialog.open && operationPin.value==='' && !manualMask.hidden")
                p("operationPin.value='3857';operationForm.requestSubmit()")
                until(lambda:p("!operationDialog.querySelector('[data-settings]').hidden && operationDialog.querySelectorAll('input[name=profile]').length===3"),"settings not unlocked")
                assert p("operationDialog.querySelector('[data-center]').disabled")
                choose("manual_open")
                until(lambda:app.state["walking_mode"]=="open" and p("!operationDialog.open && manualMask.hidden"),"direct manual-open handoff failed")
                assert app.walk_ticket and app.walk_ticket!=previous
                unlock();choose("manual_bounded")
                until(lambda:app.state["walking_mode"]=="bounded" and p("!operationDialog.open"),"bounded manual profile not restored")
                assert (app.simroot/"arena-center.json").read_bytes()==center_bytes and not app.active
                until(lambda:p("manualMask.hidden && !document.querySelector('.pad').inert && !document.querySelector('#baseActions button').disabled"),"manual controls did not return")
                print("Return: reduced motion respected; control page reopened in free mode; Take control unlocked manual inputs.")
                unlock();choose("autonomous")
                until(lambda:p("!manualMask.hidden && !operationDialog.open"),"free mask missing")
                with app.cv: app.state["session"]=uuid4().hex  # replacement of the control session
                until(lambda:p("manualMask.hidden && operationNote.hidden && !document.querySelector('.pad').inert"),"manual mask still latched after control loss")
                assert server.autonomy.state()["mode"]=="manual" and not app.active and not p("operationDialog.open")
                print("Control connection loss exited free mode; no body command issued.")
                fail_atlas.set()
                p("document.querySelector('.screen-nav').click()")
                until(lambda:p("location.pathname==='/display' && "+ready+" && !!document.querySelector('.atlas-unavailable') && !agentPrompt.disabled && chat.innerText.includes('不能按你的指令移动')"),"failed atlas trapped the page or the saved chat was blank")
                print("Unavailable atlas: loading closed on the error view; saved chat restored, chat and navigation still usable.")
                fail_transition.set();fail_atlas.clear()
                p("document.querySelector('.screen-nav').click()")
                until(lambda:p("location.pathname==='/control' && "+ready+" && !operationSwitch.disabled && !document.querySelector('main').inert"),"animation 404 disabled control")
                p("document.querySelector('.screen-nav').click()")
                until(lambda:p("location.pathname==='/display' && "+ready+" && !agentPrompt.disabled && !!document.querySelector('#atlas[data-structural-arbors]')"),"animation 404 disabled display")
                print("Missing transition module (HTTP 404): both pages booted; navigation, controls and chat stayed available without a curtain.")
        finally:
            release.set();server.autonomy.close();app.proc=None;app.close();server.shutdown();server.server_close()


if __name__=="__main__":
    import sys
    check(calibration_only=sys.argv[1:]==["--calibration-only"])
