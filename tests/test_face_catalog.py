"""The public menu, Agent and stand-alone PC3 kit refer to exactly the same films."""
from pathlib import Path
import unittest

from malecns_lab.exhibit import agent_tools
from malecns_lab.exhibit.contract import MENU
from malecns_lab.exhibit.face_catalog import FACES, LIBRARY
from malecns_lab.exhibit.speech import BUNDLED_CLIPS, cue_path, wav_info
from scripts import pc3_face_skin as skin

ROOT = Path(__file__).resolve().parents[1]


class FaceCatalog(unittest.TestCase):
    def test_all_selectable_faces_have_a_distinct_film_poster_and_fixed_line(self):
        self.assertEqual(tuple(FACES), skin.BUTTON_KEYS)
        self.assertFalse(set(FACES) & (set(skin.PRIVATE) | {r['key'] for r in MENU}))
        self.assertEqual(len({f.cue for f in LIBRARY}),len(FACES))
        for ext in ('mp4','png'):
            files=[(ROOT/'frontend/public/faces'/f'{k}.{ext}').read_bytes() for k in FACES]
            self.assertEqual(len(files),len(set(files)))
        for f in LIBRARY:
            with self.subTest(f.key):
                self.assertGreater(wav_info(cue_path(ROOT/BUNDLED_CLIPS,f.key)),.1)

    def test_explicit_bilingual_requests_use_the_expression_tool_only(self):
        for f in LIBRARY:
            for question in (f'播放{f.zh}表情',f'show the {f.en} expression'):
                with self.subTest(question):
                    self.assertEqual(agent_tools.local_call(question,None,None),('play_expression',{'face':f.key}))
        self.assertEqual(agent_tools.local_call('来个犯困的表情',None,None),('play_expression',{'face':'sleepy'}))
        for text in ('今天我有点难过','不要播放犯困了表情','播放待机','play the thinking expression'):
            self.assertNotEqual((agent_tools.local_call(text,None,None) or (None,))[0],'play_expression')
