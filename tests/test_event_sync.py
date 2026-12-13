"""The kiosk must get current state, not enable play from an old HTTP snapshot."""
from collections import deque
from io import BytesIO
import json
from threading import Condition, Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from malecns_backend.api.routes.state import events
from malecns_lab.exhibit.live import LiveExhibit


class EventSync(TestCase):
    def test_resume_barrier_skips_old_events_and_heartbeats_do_not_advance_cursor(self):
        app=Mock(mode="real", closing=Event())
        snap={"instance":"fresh","seq":50,"halted":True}
        app.snapshot.return_value=snap
        def tick(cursor):
            app.closing.set()
            return []
        app.events_after.side_effect=tick
        handler=Mock(headers={"Last-Event-ID":"8"}, wfile=BytesIO(), server=SimpleNamespace(app=app))
        events(handler,{"sync":["1"],"since":["5"]})
        rows=[json.loads(line[6:]) for line in handler.wfile.getvalue().splitlines() if line.startswith(b"data: ")]
        self.assertEqual([x["kind"] for x in rows], ["snapshot","heartbeat"])
        self.assertEqual(rows[0]["data"],snap)
        self.assertEqual(handler.wfile.getvalue().count(b"id: 50\n"),1)
        app.events_after.assert_called_once_with(50)

    def test_real_panel_reconciles_the_whole_deck_once_after_a_link_transition(self):
        app=Mock(mode="real", closing=Event())
        waiting=dict(instance="host", seq=9, target_status="waiting", wireless_connected=False)
        ready=dict(target_status="ready", session="new", wireless_connected=True, real_presets_ready=True)
        app.snapshot.side_effect=[waiting, {**waiting, **ready, "seq":10, "arena_tracking":"calibrated"}]
        guard=SimpleNamespace(lock=Condition(),state=lambda:{"mode":"manual","revision":"r1"})
        handler=Mock(headers={}, wfile=BytesIO(), server=SimpleNamespace(app=app,autonomy=guard))
        def tick(cursor):
            if cursor==9:
                return [{"kind":"system","instance":"host","seq":10,"data":ready}]
            if app.events_after.call_count==3:
                app.closing.set()
            return []
        app.events_after.side_effect=tick
        events(handler,{"sync":["1"],"view":["control"]})
        rows=[json.loads(line[6:]) for line in handler.wfile.getvalue().splitlines() if line.startswith(b"data: ")]
        self.assertEqual([row["kind"] for row in rows],["snapshot","system","snapshot","heartbeat"])
        self.assertEqual(rows[2]["seq"],10)
        self.assertEqual(rows[2]["data"],{**waiting,**ready,"seq":10,"arena_tracking":"calibrated","operation":guard.state()})

    def test_overrun_during_wait_requires_snapshot_not_partial_deltas(self):
        app=object.__new__(LiveExhibit)
        app.cv=Condition();app.closing=Event();app.history=deque(maxlen=2);app.seq=0
        app.state={"sim":"ready","sim_error":None,"instance":"now"}
        def burst(*_):
            for n in range(1,5):
                app.seq=n;app.history.append({"kind":"feedback","seq":n})
        with patch.object(app.cv,"wait",side_effect=burst):
            rows=app.events_after(0)
        self.assertEqual([(r["kind"],r["seq"]) for r in rows],[("snapshot",4)])
