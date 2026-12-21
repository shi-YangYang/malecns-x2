"""Offline two-screen locale regression. Real Chrome, actual HTTP/agent routes, no motion backend."""
import os
from base64 import b64decode
from pathlib import Path
import runpy
from threading import Thread

from malecns_backend.api.server import Server
from malecns_lab.exhibit.contract import MENU
from malecns_lab.exhibit.media import FACES

base = runpy.run_path(str(Path(__file__).with_name("chat-reload-browser.py")))
until = base["until"]


class Screens(base["Exhibit"]):
    speech_language=None

    def set_speech_language(self, language):
        self.speech_language=language
        return True

    def dev_screen(self, _):
        pass

    def snapshot(self):
        return {**super().snapshot(), "catalog": MENU, "faces": [dict(key=k,label=v) for k,v in FACES.items()]}


def check():
    app = Screens()
    server = Server(0,app,agent_env="/nonexistent/locale-fixture.env")
    server.agent.cloud = True
    server.agent._completion=lambda ctx,**_: "X fixture reply" if ctx["language"]=="en" else "X 测试答复"
    thread = Thread(target=server.serve_forever,daemon=True); thread.start()
    try:
        with base["browser"]() as (cdp, js, reload):
            origin=f"http://127.0.0.1:{server.server_port}"
            cdp("Page.navigate",url=origin+"/display")
            until(lambda:js("document.querySelectorAll('.atlas-pin').length===4 && !agentPrompt.disabled"),"display not ready",12)
            toggle="document.querySelector('[data-locale-toggle]')"
            # Two independent documents on the same origin: storage must reach the other view.
            cdp("Runtime.evaluate",expression="window.panel=window.open('/control','controls');void 0",userGesture=True)
            until(lambda:js("panel.document?.querySelectorAll('.base-choice').length===4"),"control not ready")
            js(toggle+".click()")
            until(lambda:js("panel.document.documentElement.lang==='en' && panel.document.querySelector('#forward').innerText==='Forward'"),"screens did not sync")
            assert js("voiceTitle.textContent==='X’s thoughts' && agentPrompt.placeholder==='Tap to type your question…'")
            # A literal matching a UI label must never be translated as visitor input.
            def ask(question,lang,fragment):
                js(f"agentPrompt.value='{question}';agentPrompt.dispatchEvent(new Event('input'));agentForm.requestSubmit()")
                until(lambda:js(f"chat.lastElementChild?.querySelector('.chat-verbatim')?.textContent.includes('{fragment}')"),"wrong reply: "+question)
                assert js(f"chat.lastElementChild.querySelector('[data-role=user] .chat-message').textContent==='{question}' && chat.lastElementChild.querySelector('.chat-ink').lang==='{lang}'")
            until(lambda:app.speech_language=="en","English speech preference not delivered")
            assert js("chatWelcome.querySelector('h3').textContent==='Chat with X' && agentVoice.getAttribute('aria-label')==='Talk to X'")
            ask("你是谁","en","X fixture reply")
            until(lambda:js("chat.querySelector('.guide-by').textContent==='Mysterious force · X'"),"English role label")
            js("panel.document.querySelector('[data-locale-toggle]').click()")
            until(lambda:js("document.documentElement.lang==='zh-CN' && voiceTitle.textContent==='思考过程'"),"reverse sync")
            until(lambda:app.speech_language=="zh","Chinese speech preference not restored")
            ask("Who are you?","zh-CN","X 测试答复")
            assert js("chat.lastElementChild.querySelector('.guide-by').textContent==='神秘力量 · X'")
            js("panel.close();"+toggle+".click()");reload()
            until(lambda:js("chat.children.length===2 && document.documentElement.lang==='en' && document.querySelectorAll('.atlas-pin').length===4"),"reload lost language or history")
            assert js("chat.firstElementChild.innerText.includes('你是谁') && chat.lastElementChild.innerText.includes('X 测试答复')")
            print("PASS two-screen sync, both cross-language replies, unchanged chat history and reload")
            sizes=[(1440,900),(1024,768),(390,844)]
            def visit(page):
                cdp("Page.navigate",url=origin+"/"+page)
                selector=".atlas-pin" if page=="display" else ".base-choice"
                until(lambda:js(f"document.documentElement.lang==='en' && document.querySelectorAll('{selector}').length===4 && screenLoading.hidden && !document.querySelector('main').inert"),page+" not ready")
            def fits(selector):
                return js(f"""[...document.querySelectorAll({selector!r})].every(el=>{{
                const b=el.getBoundingClientRect();return b.width===0 || (b.left>=-1 && b.right<=innerWidth+1 && el.scrollWidth<=el.clientWidth+2);
                }}) && document.documentElement.scrollWidth<=innerWidth && document.documentElement.scrollHeight<=innerHeight""")
            def capture(name):
                if directory:=os.environ.get("EXHIBIT_SCREENSHOTS"):
                    # Snapshot settled panels, not the middle of a drawer or tab transition.
                    cdp("Runtime.evaluate",expression="Promise.allSettled(document.getAnimations().filter(a=>a.effect?.getTiming().iterations!==Infinity).map(a=>a.finished))",awaitPromise=True)
                    file=Path(directory)/f"{name}.jpg"
                    file.write_bytes(b64decode(cdp("Page.captureScreenshot",format="jpeg",quality=78)["result"]["data"]))
            for w,h in sizes:
                cdp("Emulation.setDeviceMetricsOverride",width=w,height=h,deviceScaleFactor=1,mobile=False)
                visit("control")
                assert fits(".base-choice,.picker-option,.bank-switch button,.locale-toggle"), (w,"control overflow")
                assert js("readiness.getBoundingClientRect().right <= document.querySelector('[data-locale-toggle]').getBoundingClientRect().left")
                assert js("Math.abs(document.querySelector('#left .key-face>span').offsetHeight-document.querySelector('#right .key-face>span').offsetHeight)<=1"),(w,"uneven turn labels")
                for tab in range(4):
                    js(f"document.querySelectorAll('.picker-option')[{tab}].click()")
                    assert fits(".preset-choice:not([hidden])"),(w,"gesture overflow",tab)
                js("faceTab.click()")
                assert fits(".face-key"),(w,"face overflow")
                capture(f"control-en-{w}")
                visit("display")
                assert fits(".brain-tools button,.atlas-pin,.chat-reset"),(w,"display overflow")
                capture(f"display-en-{w}")
                js("document.querySelector('[data-region=central]').click()")
                until(lambda:js("brainLens.open && lensName.innerText==='Central brain'"),"region not open")
                assert fits(".lens-head button,.lens-go"),(w,"region controls overflow")
                if w<600:
                    until(lambda:js("document.querySelector('#lensFind .icon').getBoundingClientRect().width>=16"),"finder needs a visible touch icon")
                js("lensHelp.click()")
                until(lambda:js("brainGuide.open && guideTitle.textContent.includes('bearings')"),"region guide language")
                js("guideClose.click();lensFind.click()")
                until(lambda:js("regionFinder.open && finderRows.children.length>0"),"finder not open")
                js("finderQuery.value='neuron';finderQuery.dispatchEvent(new Event('input'))")
                assert js("finderRows.children.length>0 && !/[一-鿿]/u.test(finderRows.innerText)")
                capture(f"finder-en-{w}")
                print(f"PASS {w}x{h}: control, four categories, expressions, display, region guide and finder")
            cdp("Emulation.setEmulatedMedia",features=[dict(name="prefers-reduced-motion",value="reduce")])
            visit("control");js(toggle+".click()")
            assert js("document.querySelector('.locale-sweep').getAnimations().length===0")
            print("PASS reduced motion")
    finally:
        app.closing.set();server.shutdown();server.server_close();thread.join()


if __name__=="__main__":
    check()
