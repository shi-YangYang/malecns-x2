"""Chrome multi-touch and keyboard on the real control page; no SDK, robot, or simulator."""
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import Mock, patch
from uuid import uuid4
import time

from malecns_backend.api.server import Server
from malecns_lab.exhibit.live import LiveExhibit
from malecns_lab.exhibit.codec import symbols_for

base=runpy.run_path(str(Path(__file__).with_name('chat-reload-browser.py')))
until=base["until"]


class OfflineDeck(LiveExhibit):
    def _load_brain(self): pass
    def arena_frame(self,sid):
        return {"session":sid,"pose":{"forward_m":0,"left_m":0,"yaw_deg":0,"ttl_ms":500}}
    def _monitor(self):
        while not self.closing.wait(.03):
            with self.cv:
                self._expire_drive()
                self._expire_face()
    def release_drive(self,rid,key,cause=None):
        reply=super().release_drive(rid,key,cause)
        if rid==getattr(self,"delayed_up_id",None):
            self.up_entered.set()
            self.up_ack.wait(2)
        return reply
    def _await_feedback(self,rid,case,root,decoded):
        if not self.grip:
            self.gesture_ack.wait(5)
            with self.cv: self._finish(rid,"accepted","fixture gesture acknowledged; playback still active",end="preset_accepted",stopped=False)
            return
        with self.cv:
            self.cv.wait_for(lambda:self.grip.ended or self.closing.is_set(),5)
            self._finish(rid,"released","direction input ended",end="release",stopped=False)


def readout(brain,decoder,cue,**kw):
    s=list(symbols_for(cue))
    return cue,{"symbols":s,"window_votes":[[v,v] for v in s]},[]


def check():
    with TemporaryDirectory() as tmp, patch("malecns_lab.exhibit.live.observe_action",readout):
        app=OfflineDeck("no-model","no-prefix","no-executor",Path(tmp)/"out",auto_start=False)
        app.simroot=Path(tmp)/"fixture";(app.simroot/"requests").mkdir(parents=True)
        app.proc=Mock();app.proc.poll.return_value=None
        app.brain=Mock(graph_hash="fixture");app.decoder=None;app.gesture_ack=Event()
        app.state.update(brain="ready",sim="ready",walking_mode="bounded",arena_tracking="calibrated",session=uuid4().hex)
        server=Server(0,app,agent_env="/nonexistent/fixture.env");Thread(target=server.serve_forever,daemon=True).start()
        try:
            with base["browser"]() as (cdp,js,reload):
                cdp("Emulation.setDeviceMetricsOverride",width=1512,height=860,deviceScaleFactor=1,mobile=False)
                cdp("Emulation.setTouchEmulationEnabled",enabled=True,maxTouchPoints=5)
                cdp("Page.navigate",url=f"http://127.0.0.1:{server.server_port}/control")
                until(lambda:js("document.querySelector('#screenLoading')?.hidden && !document.querySelector('main').inert && document.querySelector('#forward')?.disabled===false"),"pad not ready")
                js("window.inputs=[];for(const kind of ['pointerdown','pointerup','pointercancel','lostpointercapture'])document.addEventListener(kind,e=>inputs.push([kind,e.pointerId,e.target.id]),true)")
                xy={}
                for i,k in enumerate(("forward","left","backward","right"),1):
                    x,y,w=js(f"(()=>{{const r=document.getElementById('{k}').getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2,r.width]}})()")
                    xy[k]=dict(x=x,y=y,id=i)
                assert js("gestureTab.getBoundingClientRect().bottom < forward.getBoundingClientRect().top")
                assert js("""(()=>{
                    const [f,l,b,r]=['forward','left','backward','right'].map(id=>document.getElementById(id).getBoundingClientRect());
                    return f.bottom<=b.top && Math.abs(f.left-b.left)<1 && l.right<=b.left && b.right<=r.left
                        && Math.abs(l.top-b.top)<1 && Math.abs(b.top-r.top)<1;
                })()"""), "D-pad must show forward above left / backward / right without overlap"
                print(f"layout: gestures above D-pad, key width {w:.0f} CSS px at 1512x860")
                def touch(typ,*keys):
                    result=cdp("Input.dispatchTouchEvent",type=typ,touchPoints=[xy[k] for k in keys])
                    assert "error" not in result,result
                def sent(cue):
                    try: until(lambda:app.state['current'] and app.state['current']['cue']==cue and app.state['current']['phase']=='sent',f"not sent: {cue}; {app.state['current']}")
                    except AssertionError:
                        print('input',js('inputs'),'held',js("[...document.querySelectorAll('[data-held]')].map(b=>b.id)"),
                              'events',[(e["kind"],e["data"].get("cue") or e["data"].get("reason")) for e in app.history])
                        raise
                def idle():
                    until(lambda:not app.active and not app.change and js("!forward.hasAttribute('aria-disabled')"),"keys stayed locked")
                # The displayed map snapshot can lag the executor's calibrated pose.
                with app.cv: app._event("system",arena_tracking="uncalibrated")
                touch("touchStart","forward");sent("forward")
                touch("touchStart","forward","left");sent("forward_left")
                assert js("document.querySelectorAll('#baseActions [data-held]').length===2 && backward.getAttribute('aria-disabled')==='true' && right.getAttribute('aria-disabled')==='true'")
                assert js("!wave.hasAttribute('aria-disabled') && !wave.disabled && !faceActions.firstElementChild.disabled")
                touch("touchEnd","forward");sent("left")
                touch("touchEnd");idle()
                print("touch: forward → forward+left → left → released; opposite directions blocked, action and face controls available")
                def key(typ,k): cdp("Input.dispatchKeyEvent",type=typ,key=k,code=k)
                js("forward.focus()")
                key("keyDown","ArrowDown");sent("backward")
                key("keyDown","ArrowUp");key("keyUp","ArrowUp")
                key("keyDown","ArrowRight");sent("backward_right")
                key("keyUp","ArrowRight");sent("backward")
                key("keyUp","ArrowDown");idle()
                print("keyboard: backward → opposite ignored → backward+right → backward → released")
                touch("touchStart","forward");sent("forward")
                app.delayed_up_id=app.active;app.up_entered=Event();app.up_ack=Event()
                js("""faceTab.click();window.addEventListener('pointerup',()=>{
                  window.faceEnabledAtLift=!faceActions.firstElementChild.disabled;
                  faceActions.firstElementChild.click();
                },{once:true})""")
                touch("touchEnd")
                assert app.up_entered.wait(.5) and js("window.faceEnabledAtLift")
                assert not app.state["face_busy"]
                time.sleep(.82)  # Above the old global 750 ms release cutoff.
                app.up_ack.set()
                print("release → face: clickable on UP; the following click does not overtake the release request")
                until(lambda:js("!facePreview.hidden && !forward.hasAttribute('aria-disabled')"),"face blocked pad")
                touch("touchStart","forward");sent("forward")
                assert app.state["face_busy"]
                touch("touchEnd");idle()
                js("closePreview.click();gestureTab.click()")
                assert app.state["face_busy"]
                print("face → direction: direction dispatched while face playback remains active")
                js("wave.click()");sent("wave")
                assert js("!forward.hasAttribute('aria-disabled') && !wave.hasAttribute('aria-disabled') && !faceActions.firstElementChild.disabled")
                # Touch another expression before either the clip ends or the gesture receipt arrives.
                js("faceTab.click();faceActions.children[1].click()")
                until(lambda:js("!facePreview.hidden"),"gesture or previous clip disabled the next face")
                js("closePreview.click();gestureTab.click()")
                print("face → gesture → second face: all delivered before prior clip ends")
                touch("touchStart","forward")
                until(lambda:js("forward.hasAttribute('data-held')"),"direction press ignored during gesture")
                app.gesture_ack.set();sent("forward")
                touch("touchEnd");idle()
                print("gesture → direction: press during gesture dispatch; direction delivered without waiting for playback")
                with app.cv: app._event("system",mode="real",target_status="waiting",wireless_connected=True,real_presets_ready=False)
                until(lambda:js("readiness.innerText.includes('已连接')"),"missing wireless update")
                assert js("!forward.disabled && !wave.disabled && !faceActions.firstElementChild.disabled")
                with app.cv: app._event("system",target_status="off",wireless_connected=False)
                until(lambda:js("forward.disabled && wave.disabled && faceActions.firstElementChild.disabled"),"lost session still live")
                print("wireless connected: no stale readiness or map lock; disconnect still revokes control")
        finally:
            app.closing.set();server.shutdown();server.server_close();app.monitor.join(1);app.journal.close()


if __name__=="__main__": check()
