"""Only fake devices: real TLS + PC2 worker, plus a recording ROS client."""
from types import SimpleNamespace as NS
from unittest.mock import Mock
import time
import unittest

import test_pc2_wifi as radio
import test_venue
from malecns_backend.api.routes import control
from malecns_lab.exhibit.arena import ArenaBlocked
from malecns_lab.exhibit.codec import symbols_for
from malecns_lab.exhibit.contract import MENU, intent_for, read_robot_decision
from malecns_lab.exhibit.dances import DANCES, FactoryPlayer, check_start, installed
from malecns_lab.exhibit.live import Unavailable, atomic, load

KEY = "dance_charleston"
CENTER = (0., 0., 1., 0.)


class FactoryCatalog(unittest.TestCase):
    def test_typed_inventory_and_non_interrupting_requests(self):
        self.assertFalse(set(DANCES) & {a["key"] for a in MENU})
        entries = [NS(tag=d.tag, type=NS(value=2)) for d in DANCES.values()]
        entries += [NS(tag=k, type=NS(value=2)) for k in ("M_ROLL_FORWARD","M_HIGH_JUMP","M_BOXING","M_DINGDING")]
        response = NS(response=NS(header=NS(code=0),state=NS(value=1)), motion=entries)
        self.assertEqual(installed(response), list(DANCES))
        entries[0].type.value = 1
        self.assertEqual(installed(response), list(DANCES)[1:])
        response.response.header.code = 1
        self.assertEqual(installed(response), [])
        link = Mock()
        link.arena.sample.return_value = (CENTER, CENTER, 0., 0., .01)
        def request():
            return NS(header=NS(), input_source=NS(), motion=NS(type=NS()))
        player = FactoryPlayer(link, "/aimdk_5Fmsgs/srv/", Mock(), NS(Request=request))
        for key, dance in DANCES.items():
            player.play(key)
            req, = player.player.call_async.call_args.args
            link._source.assert_called_with(req.input_source)
            self.assertEqual((req.motion.tag,req.motion.type.value,req.interrupt,req.play_timestamp),
                             (dance.tag,2,False,0))
        self.assertEqual(player.player.call_async.call_count,5)
        link.arena.sample.return_value = (None, CENTER, 0., 0., .01)
        with self.assertRaises(ArenaBlocked):
            player.play(KEY)
        self.assertEqual(player.player.call_async.call_count,5)

    def test_reject_stale_position_off_center_rotation_and_motion(self):
        for pose,speed,age in [((.26,0.,1.,0.),0.,0.), ((0.,0.,0.,1.),0.,0.),
                                (CENTER,.25,0.), (CENTER,0.,.3)]:
            with self.assertRaises(ArenaBlocked):
                check_start(CENTER,pose,speed,0.,age)

    def test_open_panel_dance_without_center_still_needs_current_stationary_feedback(self):
        check_start(None,CENTER,0.,0.,.01,manual_open_action=True)
        for origin,speed,turn,age in [(None,.2,0.,0.), (None,0.,.3,0.), (None,0.,0.,1.),
                                      ((.5,0.,1.,0.),0.,0.,0.)]:
            with self.assertRaises(ArenaBlocked):
                check_start(origin,CENTER,speed,turn,age,manual_open_action=True)

    def test_no_completion_from_ack_and_unrelated_idle(self):
        from malecns_lab.exhibit.dances import observe
        now = [0.]
        state = NS(motion_status=NS(player_state=NS(value=0),type=NS(value=0),motion=""))
        link = NS(reason=lambda **kw:None)
        def tick():
            now[0] += .1
            link.mc=(now[0],state)
        session = NS(tick=tick, check_handset=lambda:None, end=lambda:None,
                     link=link, clock=lambda:now[0],free_body_idle=lambda _:True)
        self.assertEqual(observe(session,DANCES[KEY].tag,0.)["phase"],"accepted")

    def test_one_tap_from_panel_without_pin_or_confirmation(self):
        fixture=test_venue.VenueHandoff()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        app=fixture.app
        app.pc2_client=fixture.link
        app.state["walking_mode"]="open"
        atomic(fixture.link,{**load(fixture.link),"pc2_session":"a"*32,"dances":[KEY],"free_body_idle":True})
        server=NS(app=app)
        request=dict(cue=KEY,id=radio.uid(),session=app.state["session"])
        with self.assertRaises(Unavailable):
            app.submit(KEY,request["id"])
        with self.assertRaises(Unavailable):
            control.cue(server,dict(request,cue="dance_fan"))
        app.state["walking_mode"]="bounded"
        with self.assertRaises(Unavailable):
            control.cue(server,request)
        app.state["walking_mode"]="open"
        self.assertIsNone(app.active)
        self.assertEqual(control.cue(server,request)[0],202)
        self.assertEqual(control.cue(server,request)[1]["new"],False)
        with self.assertRaises(Unavailable):
            app.submit_from_panel(request["session"],"forward",radio.uid(),grip=radio.uid())


class FactoryRadio(radio.PairedLoopback):
    def test_same_dance_typed_from_host_to_pc2_once(self):
        host,board,_=self.host()
        link=radio.wait(lambda: l if (l:=load(host/"link.json")).get("dances") else None)
        self.assertEqual(link["dances"],[KEY])
        reg=load(host/"bridge_registration.json")
        word=list(symbols_for(KEY))
        rid=radio.uid()
        case=host/"requests"/rid
        case.mkdir()
        decision=dict(schema="malecns.live-decision.v2",session=reg["session_id"],request_id=rid,
                      graph_sha256=reg["graph_sha256"],decoded=KEY,intent=intent_for(KEY),control=None,
                      handset_generation=link["handset_generation"],pc2_session=link["pc2_session"],
                      symbols=word,window_votes=[[x,x] for x in word],created_mono=time.monotonic())
        atomic(case/"decision.json",dict(decision,autonomous=True))
        with self.assertRaises(ValueError):
            read_robot_decision(host,rid)
        self.assertTrue(link["manual_open_action"])
        atomic(case/"decision.json",dict(decision,manual_open_action=True))
        atomic(host/"next.json",dict(request_id=rid,session=reg["session_id"]))
        receipt=radio.wait(lambda:load(case/"done.json"))
        self.assertEqual(receipt["end"], "dance_played",receipt)
        self.assertTrue(load(case/"feedback.json")["dance_playing"])
        events=radio.rows(board)
        self.assertEqual([e["key"] for e in events if e["kind"]=="dance"],[KEY])
        self.assertTrue(next(e for e in events if e["kind"]=="dance")["manual_open_action"])
        self.assertFalse([e for e in events if e["kind"] in ("preset","velocity")])
