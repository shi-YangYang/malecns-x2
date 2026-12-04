"""Read-only arena HUD in both control modes. Real Chrome, local fixture odometry, no robot."""
from base64 import b64decode
import os
from pathlib import Path
import runpy
from threading import Thread

from malecns_backend.api.server import Server
from malecns_lab.exhibit.contract import MENU
from malecns_lab.exhibit.arena_view import layout
from malecns_lab.exhibit.media import FACES

helper = runpy.run_path(str(Path(__file__).with_name("chat-reload-browser.py")))
until = helper["until"]


class Exhibit(helper["Exhibit"]):
    pose = None
    def dev_screen(self, _): pass
    def camera(self): return None
    def real_camera(self, _): return None

    def snapshot(self):
        return {**super().snapshot(), "mode":self.mode,
                "environment":"development" if self.mode=="dev" else "production",
                "session":"a"*32, "sim":"ready","target_status":"ready", "wireless_connected":True,
                "catalog":MENU, "faces":[{"key":k,"label":v} for k,v in FACES.items()],
                "play_area":layout()}

    def arena_frame(self,sid):
        return {"session":sid, "pose":self.pose}


def main():
    app=Exhibit()
    server=Server(0,app,agent_env="/nonexistent/arena-map.env")
    server.agent.cloud=False
    Thread(target=server.serve_forever,daemon=True).start()
    measured=dict(forward_m=1.,left_m=1.5,yaw_deg=90.,ttl_ms=880)
    def rectangle(js):
        return js("""(()=>{const m=arenaMap.getBoundingClientRect(),v=arenaMap.parentElement.getBoundingClientRect();
           return m.width>85&&m.width<v.width/2&&m.top>=v.top&&m.bottom<=v.bottom&&m.left>=v.left&&m.right<=v.right
             && m.bottom>v.top+v.height/2 && m.left<v.left+v.width/2
             && getComputedStyle(arenaMap).pointerEvents==='none';})()""")
    try:
        with helper["browser"]() as (cdp,js,reload):
            for mode,w,h in [("dev",1440,900),("real",390,844)]:
                app.mode=mode;app.pose=None
                cdp("Emulation.setDeviceMetricsOverride",width=w,height=h,deviceScaleFactor=1,mobile=False)
                cdp("Page.navigate",url=f"http://127.0.0.1:{server.server_port}/control")
                until(lambda:js("!!document.querySelector('#arenaMap') && document.body.dataset.cameraKind")==
                      ("real" if mode=="real" else "sim"),"control startup")
                assert js("arenaMarker.hasAttribute('hidden') && arenaMap.dataset.state==='waiting'")
                assert rectangle(js),(mode,"map outside/over camera frame or intercepting touches")
                assert js("arenaSize.getBoundingClientRect().height < 18 && arenaMap.querySelector('header').scrollWidth<=arenaMap.querySelector('header').clientWidth+1"), "header wrap/overflow"
                assert js("arenaSize.innerText==='6 × 4 m'")
                app.pose=measured
                until(lambda:js("arenaMap.dataset.state==='live'"),"valid pose")
                assert js("arenaMarker.getAttribute('transform')")== "translate(-1.5 -1) rotate(-90)"
                app.pose=dict(measured,forward_m=2.05,left_m=3.15)
                until(lambda:js("arenaMap.dataset.state==='buffer' && !arenaMarker.hasAttribute('hidden')"),"buffer retains true location")
                assert js("arenaMarker.getAttribute('transform')")=="translate(-3.15 -2.05) rotate(-90)"
                app.pose=measured
                until(lambda:js("arenaMap.dataset.state==='live'"),"back on marks")
                out=os.environ.get("ARENA_PREVIEW_DIR")
                if out:
                    Path(out,f"{mode}-control.jpg").write_bytes(b64decode(cdp("Page.captureScreenshot",format="jpeg",quality=84)["result"]["data"]))
                if mode=="dev":
                    js("document.querySelector('[data-locale-toggle]').click()")
                    until(lambda:js("arenaMap.querySelector('strong').textContent==='Play area' && arenaStatus.textContent==='Tracking'"),
                          "English map legend")
                app.pose=dict(measured,left_m=3.5)
                until(lambda:js("arenaMap.dataset.state==='outside'"),"out of bounds")
                assert js("!arenaMarker.hasAttribute('hidden') && arenaEdge.hasAttribute('hidden')")
                app.pose=dict(measured,left_m=4.2)
                until(lambda:js("arenaMarker.hasAttribute('hidden') && !arenaEdge.hasAttribute('hidden')"),"off physical site")
                app.pose=None
                until(lambda:js("arenaMap.dataset.state==='waiting' && arenaMarker.hasAttribute('hidden') && arenaEdge.hasAttribute('hidden')"),"lost pose")
                print(f"{mode} {w}x{h}: inside video, noninteractive; waiting → measured → buffer → outside → lost")
    finally:
        app.closing.set();server.shutdown();server.server_close()


if __name__=="__main__": main()
