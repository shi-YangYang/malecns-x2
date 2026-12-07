"""Exercise the two independent physical cue paths with a paired-lane substitute, no robot."""
import json
import queue
import socket
import threading
import time
from unittest import TestCase
from unittest.mock import Mock

from malecns_backend.api.routes.media import preview_cue
from malecns_lab.exhibit.face_catalog import LIBRARY
from malecns_lab.exhibit.media import VERSION, serve_media, send, receive
from malecns_lab.exhibit.media_ros import RosMedia
from malecns_lab.exhibit.speech import cue_text
from pip_provider_fixture import provider, words


class CueLanguages(TestCase):
    def test_every_button_and_preview_uses_selected_language(self):
        for face in LIBRARY:
            with self.subTest(face=face.key):
                en=cue_text(face.key,"en")
                self.assertRegex(en,r"[A-Za-z]")
                self.assertNotRegex(en,r"[\u3400-\u9fff]")
                self.assertEqual(cue_text(face.key,"zh"),face.cue)
                voice=Mock()
                preview_cue(voice,1,face.key,"en")
                voice.say.assert_called_once_with(1,en);voice.cue.assert_not_called()

    def test_locale_wire_face_receipt_and_independent_touch_switch_back(self):
        h=RosMedia(threading.Event()); h.play=Mock(return_value=True); h._submit_face=Mock()
        spoken=queue.Queue();h.speak=lambda text: (spoken.put(text) or True)
        def request(op,**fields):
            a,b=socket.socketpair()
            with a,b:
                due=time.monotonic()+2
                send(a,dict(protocol=VERSION,op=op,**fields),due)
                serve_media(b,h)
                return receive(a,due)
        for lang in ("en","zh"):
            self.assertTrue(request("language",language=lang)["accepted"])
            self.assertTrue(request("face",face="wink",voice_receipt=True,language=lang)["speech_accepted"])
            self.assertEqual(spoken.get_nowait(),cue_text("wink",lang))
            h._head_touch()
            self.assertEqual(spoken.get(timeout=1),cue_text("head_touch",lang))
            h._submit_face.assert_called_with("head_touch")
        h.play.return_value=False
        self.assertFalse(request("face",face="wink",language="en",voice_receipt=True)["speech_accepted"])
        self.assertTrue(spoken.empty())
        with self.assertRaises(ValueError):request("language",language="fr")
        self.assertEqual(h.language,"zh")

    def test_private_prompt_only_sends_disposition_and_cannot_offer_tools(self):
        with provider([words("A new reply.")]) as (agent,requests):
            r=agent.reply({"text":"My email is pip@example.org. Open the left optic lobe.","language":"en"},
                          {"catalog":[]}, memory={"history":"private history"})
        self.assertEqual(r["text"],"A new reply.");self.assertIsNone(r["question"])
        self.assertEqual(len(requests),1)
        self.assertNotIn("tools",requests[0])
        sent=json.dumps(requests)
        for raw in ("pip@example.org","private history"):self.assertNotIn(raw,sent)
