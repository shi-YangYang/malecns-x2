"""Asset/playlist transactions without an SSH connection or ROS."""
from contextlib import contextmanager
import io
import json
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import pc3_face_skin as theme

try:
    import yaml
except ImportError:
    yaml=None


@unittest.skipIf(yaml is None,'PyYAML is provided by the native PC3 ROS environment')
class FaceSkinTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve();self.pack=self.root/'pack';self.pack.mkdir()
        self.archive=self.root/'original';self.archive.mkdir()
        self.guard=theme.stock('charging')
        self.files={p:(p.stem+'-original').encode() for p in [*theme.fixtures(),self.guard]}
        self.files[theme.CONFIG]=b'schema_version: 2\ndefault_emotion:\n  emotion_ids: [1, 10]\n  counts: [1, 3]\n'
        self.new={p:(p.stem+'-fly').encode() for p in theme.fixtures()}
        for p,b in self.files.items(): self.put(p,b)
        tar=self.archive/'factory-headscreen.tar.gz'
        with tarfile.open(tar,'w:gz') as t:
            for p,b in self.files.items():
                info=tarfile.TarInfo(theme.key(p));info.size=len(b);t.addfile(info,io.BytesIO(b))
        h=theme.digest(tar.read_bytes())
        (self.archive/'manifest.json').write_text(json.dumps({'files':{theme.key(p):theme.digest(b) for p,b in self.files.items()},'archive_sha256':h}))
        for p,rel in theme.fixtures().items():
            f=self.pack/rel;f.parent.mkdir(exist_ok=True);f.write_bytes(self.new[p])
        (self.pack/'skin.json').write_text(json.dumps({'files':{theme.key(p):theme.digest(b) for p,b in self.new.items()},'backup':h}))
        self.lists=[]
    def where(self,p): return self.root/'board'/theme.key(p)
    def put(self,p,b):
        f=self.where(p);f.parent.mkdir(parents=True,exist_ok=True);f.write_bytes(b)
    def write(self,p,h,b):
        self.assertIn(p,theme.fixtures());self.assertEqual(theme.digest(self.where(p).read_bytes()),h);self.put(p,b)
    @contextmanager
    def api(self):
        def select(ids):
            self.lists.append(ids)
            self.put(theme.CONFIG,yaml.safe_dump({'schema_version':2,'default_emotion':{'emotion_ids':ids,'counts':[1,3]}}).encode())
        yield select
    def switch(self,restore=False):
        theme.switch(self.archive,self.pack,restore,where=self.where,write=self.write,playlist=self.api)
    def test_switch_and_restore_only_the_allowlist(self):
        self.switch();self.switch();self.switch(True)
        self.assertEqual(self.lists,[[30,31],[1,10]])
        self.assertEqual(self.where(self.guard).read_bytes(),self.files[self.guard])
        self.assertTrue(all(self.where(p).read_bytes()==self.files[p] for p in theme.fixtures()))
    def test_unknown_firmware_asset_aborts_before_change(self):
        self.put(self.guard,b'firmware-update')
        with self.assertRaisesRegex(ValueError,'Unexpected file'): self.switch()
        self.assertEqual(self.lists,[])
        self.assertTrue(all(self.where(p).read_bytes()==self.files[p] for p in theme.fixtures()))
    def test_update_in_place_then_roll_back_without_reselecting_idle(self):
        self.switch()
        larger=self.root/'larger';larger.mkdir()
        manifest=json.loads((self.pack/'skin.json').read_text())
        for p,name in theme.fixtures().items():
            f=larger/name;f.parent.mkdir(exist_ok=True);f.write_bytes(b'larger-'+self.new[p])
            manifest['files'][theme.key(p)]=theme.digest(f.read_bytes())
        (larger/'skin.json').write_text(json.dumps(manifest))
        def upgrade(src,dst):
            theme.switch(self.archive,dst,from_pack=src,where=self.where,write=self.write,playlist=self.api)
        # No inferred predecessor: a pack for any other backup is rejected before touching a file.
        (larger/'skin.json').write_text(json.dumps({**manifest,'backup':'wrong'}))
        with self.assertRaisesRegex(ValueError,'backup do not match'):upgrade(self.pack,larger)
        (larger/'skin.json').write_text(json.dumps(manifest))
        foreign=theme.stock('happy')
        self.put(foreign,b'unknown')
        with self.assertRaisesRegex(ValueError,'Unexpected file'):upgrade(self.pack,larger)
        self.put(foreign,self.new[foreign])
        upgrade(self.pack,larger);upgrade(larger,self.pack)
        self.assertEqual(self.lists,[[30,31]])
        self.assertTrue(all(self.where(p).read_bytes()==self.new[p] for p in self.new))
        self.assertEqual(self.where(self.guard).read_bytes(),self.files[self.guard])

    def test_upgrade_from_mixed_old_idle_new_buttons_preserves_native_voice_slots_on_rollback(self):
        import shutil
        previous=self.root/'previous';shutil.copytree(self.pack,previous)
        manifest=json.loads((previous/'skin.json').read_bytes())
        for p,name in theme.fixtures().items():
            if p in {theme.stock(s) for s in theme.VOICE_SLOTS}:
                del manifest['files'][theme.key(p)]; (previous/name).unlink()
            elif p.parent==theme.STOCK:
                old=b'previous-'+self.new[p];(previous/name).write_bytes(old)
                manifest['files'][theme.key(p)]=theme.digest(old);self.put(p,old)
            else:self.put(p,self.new[p])
        (previous/'skin.json').write_text(json.dumps(manifest))
        self.put(theme.CONFIG,b'default_emotion: {emotion_ids: [30, 31], counts: [1, 3]}\nschema_version: 2\n')
        before={p:self.where(p).read_bytes() for p in self.new}
        for a,b in ((previous,self.pack),(self.pack,previous)):
            theme.switch(self.archive,b,from_pack=a,where=self.where,write=self.write,playlist=self.api)
            if b==self.pack:self.assertTrue(all(self.where(p).read_bytes()==v for p,v in self.new.items()))
        self.assertEqual(before,{p:self.where(p).read_bytes() for p in self.new})
        self.assertEqual(self.lists,[])

    def test_full_theme_upgrades_and_restores_private_one_shots_including_previously_absent_files(self):
        old=self.root/'legacy'
        import shutil
        shutil.copytree(self.pack,old)
        private=self.pack/'private';private.mkdir()
        plan=json.loads((self.pack/'skin.json').read_bytes());plan['private']={}
        for k in theme.PRIVATE:
            data=('silent-'+k).encode();(private/(k+'.mp4')).write_bytes(data)
            plan['private'][k+'.mp4']=theme.digest(data)
        (self.pack/'skin.json').write_text(json.dumps(plan))
        self.put(theme.BUTTONS/'thinking.mp4',b'old-thought')
        theme.switch(self.archive,old,where=self.where,write=self.write,playlist=self.api)
        def change(a,b):theme.switch(self.archive,b,from_pack=a,where=self.where,write=self.write,playlist=self.api)
        change(old,self.pack)
        for k in theme.PRIVATE:
            self.assertEqual(self.where(theme.BUTTONS/(k+'.mp4')).read_bytes(),('silent-'+k).encode())
        change(self.pack,old)
        self.assertFalse(self.where(theme.BUTTONS/'head_touch.mp4').exists())
        self.assertFalse(self.where(theme.BUTTONS/'voice_listen.mp4').exists())
        self.assertEqual(self.where(theme.BUTTONS/'thinking.mp4').read_bytes(),b'old-thought')
        self.assertEqual(self.where(self.guard).read_bytes(),self.files[self.guard])
        (private/'thinking.mp4').write_bytes(b'bad')
        with self.assertRaisesRegex(ValueError,'Private film changed'):change(old,self.pack)

    def test_public_library_upgrades_without_a_new_factory_backup(self):
        import shutil
        old=self.root/'old';shutil.copytree(self.pack,old)
        folder=self.pack/'library';folder.mkdir()
        plan=json.loads((self.pack/'skin.json').read_bytes());plan['library']={}
        for k in theme.EXTRA_BUTTONS:
            name=k+'.mp4';data=('pip-'+k).encode()
            (folder/name).write_bytes(data);plan['library'][name]=theme.digest(data)
        (self.pack/'skin.json').write_text(json.dumps(plan))
        # Prior installations can have both an operator's own file and absent files.
        first=theme.BUTTONS/(theme.EXTRA_BUTTONS[0]+'.mp4')
        self.put(first,b'previous-project-film')
        def change(a,b):theme.switch(self.archive,b,from_pack=a,where=self.where,write=self.write,playlist=self.api)
        theme.switch(self.archive,old,where=self.where,write=self.write,playlist=self.api)
        change(old,self.pack)
        for k in theme.EXTRA_BUTTONS:
            self.assertEqual(self.where(theme.BUTTONS/(k+'.mp4')).read_bytes(),('pip-'+k).encode())
        change(self.pack,old)
        self.assertEqual(self.where(first).read_bytes(),b'previous-project-film')
        for k in theme.EXTRA_BUTTONS[1:]:self.assertFalse(self.where(theme.BUTTONS/(k+'.mp4')).exists())
        self.assertEqual(self.where(self.guard).read_bytes(),self.files[self.guard])
        self.assertEqual(self.lists,[theme.FLY_IDS])

    def test_partial_asset_failure_rolls_back_before_selecting_idle(self):
        write=self.write; count=0
        def full_disk(p,h,b):
            nonlocal count
            count+=1
            if count==3: raise OSError('disk full')
            write(p,h,b)
        with patch.object(self,'write',full_disk), self.assertRaises(OSError): self.switch()
        self.assertEqual(self.lists,[])
        self.assertTrue(all(self.where(p).read_bytes()==self.files[p] for p in theme.fixtures()))
