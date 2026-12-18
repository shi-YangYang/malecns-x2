"""Two independent Chrome profiles, different viewports, one loopback exhibit. No hardware."""
from contextlib import ExitStack
import json
from pathlib import Path
import runpy
import tempfile
from threading import Event, Thread
from unittest.mock import Mock, patch
from uuid import uuid4

from pip_provider_fixture import provider, words

deck=runpy.run_path(str(Path(__file__).with_name('control-chords-browser.py')))
browser,until=deck["base"]["browser"],deck["until"]
root=Path(__file__).resolve().parents[1]
data=json.loads((root/'src/malecns_lab/exhibit/atlas_data/atlas.json').read_bytes())
fid=data['nodes'][0][0]
def readout(brain,decoder,cue,**kw):
    kw['on_frame'](dict(graph_sha256=data['graph_sha256'],end_ms=12,sample_time_ms_body_id=[[10,fid]],
                        group_spikes={"R16_L":1},group_current={"R16_L":1}))
    return deck["readout"](brain,decoder,cue)

def run():
    with tempfile.TemporaryDirectory() as tmp,patch("malecns_lab.exhibit.live.observe_action",readout):
        app=deck["OfflineDeck"]("no-model","no-prefix","no-executor",Path(tmp)/"out",auto_start=False)
        app.simroot=Path(tmp)/"fixture";(app.simroot/"requests").mkdir(parents=True)
        app.proc=Mock();app.proc.poll.return_value=None
        app.brain=Mock(graph_hash=data['graph_sha256']);app.decoder=None;app.gesture_ack=Event();app.gesture_ack.set()
        app.state.update(brain="ready",sim="ready",session=uuid4().hex)
        server=deck['Server'](0,app,agent_env='/nonexistent/fixture.env')
        Thread(target=server.serve_forever,daemon=True).start();base=f'http://127.0.0.1:{server.server_port}'
        try:
            with ExitStack() as stack:
                server.agent,_=stack.enter_context(provider([words("我是点点。")]))
                (tc,t,_),(wc,w,reload)=stack.enter_context(browser()),stack.enter_context(browser())
                for cdp,width,height,path in [(wc,1600,900,'/wall'),(tc,1024,768,'/control')]:
                    cdp('Emulation.setDeviceMetricsOverride',width=width,height=height,deviceScaleFactor=1,mobile=False)
                    cdp('Page.navigate',url=base+path)
                until(lambda:t("!!document.querySelector('.screen-nav[href=\"/display\"]')"),"control navigation")
                t("document.querySelector('.screen-nav').click()")
                until(lambda:server.wall.latest.get('scene') and w("!!atlas.dataset.graphSha256"),"wall/home boot",18)
                assert w("getComputedStyle(document.querySelector('.screen-nav')).display==='none'")
                assert w("!document.querySelector('.voice-card') && atlas.clientWidth===innerWidth && atlas.clientHeight===innerHeight")
                t("atlas.focus();atlas.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true}));atlas.dispatchEvent(new KeyboardEvent('keydown',{key:'+',bubbles:true}))")
                until(lambda:w("!atlasHome.hidden"),'overview rotation/zoom')
                t("document.querySelector('[data-region=left]').click()")
                until(lambda:w("brainLens.open && brainLens.dataset.region==='left'"),'region')
                t("lensFind.click();document.querySelector('[data-kind=edges]').click()")
                until(lambda:w("regionFinder.open && document.querySelector('[data-kind=edges]').getAttribute('aria-pressed')==='true'"),'finder')
                t("finderRows.querySelector('button').click()")
                until(lambda:w("!!document.querySelector('.lens-link-card:not([hidden]) .link-end')"),'selected connection')
                t("document.querySelector('.lens-link-card:not([hidden]) .link-end').click()")
                until(lambda:w("brainLens.dataset.bodyId") and w("brainLens.dataset.bodyId")==t("brainLens.dataset.bodyId"),'cell')
                t("document.querySelector('.lens-sheet:not([inert]) .lens-map').dispatchEvent(new KeyboardEvent('keydown',{key:'+',bubbles:true}));lensHelp.click()")
                until(lambda:w("brainGuide.open && Number(document.querySelector('.lens-sheet:not([inert]) .lens-map').dataset.zoom)>1.2"),'cell zoom + help')
                reload()
                until(lambda:w("brainGuide.open && brainLens.dataset.bodyId") == t("brainLens.dataset.bodyId"),'wall reload',15)
                print('PASS: separate profiles and resolutions; overview, region, connection, cell, zoom, help, reload')
                t("guideClose.click();lensClose.click()")
                until(lambda:w("!brainLens.open && !brainGuide.open"),'overview return')
                tc('Runtime.evaluate',expression="agentPrompt.value='secret draft';agentPrompt.dispatchEvent(new Event('input',{bubbles:true}))")
                assert 'secret draft' not in str(server.wall.latest)
                pulse = "document.querySelector('.brain-structure').getAnimations()[0]"
                for js in (t,w):
                    until(lambda:js(f"!!{pulse}"),"overview breathing")
                    js(f"window.breath={pulse};window.started=breath.currentTime")
                t("agentPrompt.value='你是谁';agentPrompt.dispatchEvent(new Event('input',{bubbles:true}));agentForm.requestSubmit()")
                until(lambda:t("chat.innerText.includes('我是点点。') && !agentPrompt.disabled"),'touch chat',12)
                for js in (t,w):
                    assert js(f"breath==={pulse} && breath.currentTime>started"),"reply restarted breathing"
                t("document.querySelector('.screen-nav').click()")
                until(lambda:t("location.pathname==='/control' && !document.querySelector('#wave')?.disabled && !!document.querySelector('#wave')"),'back to controller')
                rev=server.wall.rev
                t("document.querySelector('[data-locale-toggle]').click();wave.click()")
                until(lambda:w("atlas.dataset.mappedSpikes==='1'"),'activity missing')
                assert w(f"breath==={pulse} && breath.playState==='running'"),"activity interrupted breathing"
                assert w("atlas.getAnimations()[0].startTime===breath.startTime"),"spikes drifted from the brain"
                assert w("location.pathname==='/wall' && !brainLens.open && document.documentElement.lang==='zh-CN'")
                assert server.wall.rev==rev and "chat" not in server.wall.latest
                assert sum(e['kind']=='stimulus' for e in app.history)==1
                t("document.querySelector('.screen-nav').click()")
                until(lambda:t("document.querySelectorAll('#chat [data-request-id^=chat-]').length>=1") and w("document.documentElement.lang==='en'"),'touch context returns',15)
                print('PASS: full-viewport wall, touch-only chat, navigation, no controller projection, original SSE spike, single stimulus, touch return')
        finally:
            app.closing.set();server.shutdown();server.server_close();app.monitor.join(1);app.journal.close()

if __name__=='__main__':run()
