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
        self.root=Path(tmp.name);self.pack=self.root/'pack';self.pack.mkdir()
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
