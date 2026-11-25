"""Native Xvfb startup: observe the simulated body after each bounded, held UI shortcut."""
import ctypes as C
import time
from malecns_lab.experiments import x2_sim_startup as api

class NativeWindow(api.SimulatorWindow):
    def press(self, name):
        self.check_cancelled()
        api.require(name in ('space','BackSpace') and self.find()==(self.window,self.pid),'Unverified X11 target')
        self.x.XSetInputFocus(self.display,self.window,1,0)
        self.x.XSync(self.display,0)
        focus,revert=C.c_ulong(),C.c_int()
        self.x.XGetInputFocus(self.display,C.byref(focus),C.byref(revert))
        api.require(focus.value==self.window,'Official window not focused')
        key=self.x.XKeysymToKeycode(self.display,0x20 if name=='space' else 0xff08)
        api.require(key,'Key unavailable')
        try:
            api.require(self.xt.XTestFakeKeyEvent(self.display,key,1,0),'Keypress failed')
            self.x.XSync(self.display,0)
            time.sleep(.18)
        finally:
            self.xt.XTestFakeKeyEvent(self.display,key,0,0); self.x.XSync(self.display,0)

def guarded_prepare(win,feed,record,check):
    check()
    obs=feed.observe(); record('initial',obs)
    def transition(key,label,predicate):
        # Do not toggle again on transient/queued feedback. Wait for fresh samples first.
        for n in (1,2):
            check(); win.press(key)
            for k in range(3):
                check(); state=feed.observe()
                if predicate(state):
                    record(label,state); return state
                record(f'{label}_waiting_{n}_{k+1}',state)
        raise RuntimeError('Native startup did not verify '+label)
    if not obs['frozen']:
        transition('space','paused',lambda s:s['frozen'])
    else:
        second=feed.observe(); record('paused',second);api.require(second['frozen'],'Initial pause not sustained')
    transition('BackSpace','reset',lambda s:s['frozen'] and api.reset_upright(s['last']))
    transition('space','resumed',lambda s:not s['frozen'])
    check()

api.SimulatorWindow=NativeWindow
api.prepare=guarded_prepare
raise SystemExit(api.main())
