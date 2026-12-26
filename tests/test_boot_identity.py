"""An enrolled robot may change both writer IDs; a plain live graph can never enroll itself."""
import json
import os
import io
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from deploy import soc0_readonly_probe as probe
from scripts import pc2_verify_publishers as verifier
from malecns_lab.exhibit.boot_identity import BootWireProfile, FIRMWARE, PROFILE, TTL
from malecns_lab.exhibit.handoff import PhysicalFeedback
from malecns_lab.exhibit.mc_profile import MC, ODOM, TYPES


def pair(pid, prefix):
    return {k:dict(name=f"mc_ros2_node{pid}", ns="/", type=t, gid=prefix*12+f"{i:08x}"+"00"*8)
            for i,(k,t) in enumerate(zip(("mc","odom"),TYPES),start=1)}


class BootIdentity(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.dir=Path(temp.name).resolve()
        self.now=20
        self.pin=dict(robot="a"*64,board="b"*64,pc2="d"*64,build="c"*64,firmware=FIRMWARE,
                      host_key="e"*64,profile=PROFILE)
        self.write("enrollment.json",self.pin)
        self.w=BootWireProfile(self.dir,pin_root=self.dir,host_boot="pc2-boot",clock=lambda:self.now)
        self.proof={k:self.pin[k] for k in ("robot","board","build","firmware")}
        self.proof.update(boot="01234567-abcd-abcd-abcd-012345678901",pid=10,ticks=100,
                          log="log_20261129_160900",**pair(10,'01'))
        self.rec=dict(pc2_boot="pc2-boot",expires=self.now+TTL,stream="c"*32,proof=self.proof)
        self.graph(self.proof)

    def graph(self, data):
        self.rows={t:[NS(node_name=data[k]["name"],node_namespace="/",topic_type=data[k]["type"],
                         endpoint_gid=bytes.fromhex(data[k]["gid"]))] for t,k in ((MC,"mc"),(ODOM,"odom"))}
        self.node=NS(count_publishers=lambda t:len(self.rows[t]),get_publishers_info_by_topic=self.rows.get)

    def write(self,name,obj):
        path=self.dir/name;path.write_text(json.dumps(obj));path.chmod(0o600)

    def test_area_startup_only_with_recent_authenticated_robot_and_writer(self):
        for boot,writer,expected in ((42.,9.,True),(200.,9.,False),(80.,48.,False),(5.,9.,False),(60.,None,False)):
            self.proof.update(boot_age_s=boot,writer_age_s=writer)
            self.write("current.json",self.rec)
            self.assertTrue(self.w.matches(self.node))
            self.assertEqual(self.w.arena_startup,expected)
        ident=self.w.arena_identity
        self.rec["stream"]="9"*32;self.write("current.json",self.rec)
        self.assertTrue(self.w.matches(self.node));self.assertEqual(self.w.arena_identity,ident)
        self.rec["expires"]=self.now-1;self.write("current.json",self.rec)
        self.assertFalse(self.w.matches(self.node));self.assertIsNone(self.w.arena_identity)

    def test_reboot_replacement_fences_cached_state_and_old_grip_even_without_a_gap(self):
        self.write("current.json",self.rec)
        fb=PhysicalFeedback(wire_profile=self.w);fb.sample_graph(self.node);self.assertTrue(fb.profile_ok)
        before=fb.rc.epoch;fb.mc=fb.odom=(0,None);fb.stand_since=1
        self.proof.update(pid=12,ticks=200,boot="01234567-abcd-abcd-abcd-012345678902",**pair(12,'03'))
        self.graph(self.proof);self.write("current.json",self.rec);fb.sample_graph(self.node)
        self.assertTrue(fb.profile_ok);self.assertGreater(fb.rc.epoch,before)
        self.assertIsNone(fb.mc);self.assertIsNone(fb.odom);self.assertIsNone(fb.stand_since)
        self.assertEqual(json.loads((self.dir/"enrollment.json").read_text()),self.pin)

    def test_changed_runtime_hash_accepts_existing_enrollment_without_rewriting_it(self):
        self.proof["build"] = "f"*64
        self.write("current.json", self.rec)
        with patch.object(verifier, "local_ids", return_value=(self.pin["robot"], self.pin["pc2"])), \
             patch.object(verifier, "host_key", return_value=bytes.fromhex(self.pin["host_key"])):
            current = verifier.stable(self.proof)
        self.assertEqual(self.w.pin, current)
        self.assertTrue(self.w.matches(self.node))
        self.assertEqual(json.loads((self.dir/"enrollment.json").read_text()), self.pin)
        # A fresh enrollment works as well as the older shape containing "build".
        self.write("enrollment.json", current)
        self.assertEqual(verifier.enrollment(self.dir), self.w.pin)

    def test_no_receipt_never_falls_back_to_legacy_or_unique_graph(self):
        self.write(".x2-mc-wire.json",dict(profile=PROFILE,**pair(10,'01')))
        self.assertFalse(self.w.matches(self.node))

    def test_foreign_stale_future_or_incomplete_receipt(self):
        cases=[("pc2_boot","last-boot"),("expires",self.now),("expires",self.now+TTL+1),
               ("stream",""),("expires",float("nan"))]
        for key,value in cases:
            with self.subTest(key=key,value=value):
                self.write("current.json",{**self.rec,key:value});self.assertFalse(self.w.matches(self.node))
        for key,value in (("robot","e"*64),("board","e"*64),("build","malformed"),("firmware","new"),
                          ("pid",11),("odom",None)):
            with self.subTest(key=key):
                self.write("current.json",{**self.rec,"proof":{**self.proof,key:value}})
                self.assertFalse(self.w.matches(self.node))

    def test_unique_exact_pair_required_at_each_sample(self):
        self.write("current.json",self.rec);self.assertTrue(self.w.matches(self.node))
        for topic in (MC,ODOM):
            self.graph(self.proof); self.rows[topic]*=2;self.assertFalse(self.w.matches(self.node))
            self.graph(self.proof);self.rows[topic][0].endpoint_gid=b"\x01"*24;self.assertFalse(self.w.matches(self.node))
        self.graph(self.proof);self.now+=TTL;self.assertFalse(self.w.matches(self.node))

    def test_corrupt_world_writable_and_symlink_receipts(self):
        p=self.dir/"current.json";self.write(p.name,self.rec);p.chmod(0o644)
        self.assertFalse(self.w.matches(self.node));p.chmod(0o600)
        p.rename(self.dir/"elsewhere");p.symlink_to(self.dir/"elsewhere");self.assertFalse(self.w.matches(self.node))
        p.unlink();p.write_bytes(b"{");p.chmod(0o600);self.assertFalse(self.w.matches(self.node))


class FactoryLog(unittest.TestCase):
    def setUp(self):
        self.meta="robot_name: lx2501_3_t2d5\n"+"\n".join(
            f"| {t} | ros2:{ty} | MotionControlModule | ros2 |" for t,ty in probe.TOPICS.values())
        self.stamp=time.mktime(time.strptime("2026-11-29 16:09:14","%Y-%m-%d %H:%M:%S"))
        start="2026-11-29 16:09:14.000 [Warning] [123] "
        self.log=start+'RTPSParticipant "mc_ros2_node123" with guidPrefix: 01.0f.30.28.78.0d.2e.73.00.00.00.00 (RTPS)\n'
        self.log+="\n".join(start+f"Adding 0.0.{e}.3 in topic rt{topic} (EDP) -> newLocalWriterProxyData"
                         for e,(topic,_) in zip(("1b","1c"),probe.TOPICS.values()))

    def test_startup_declarations_survive_rotation_only_for_the_same_writer(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            live = folder / "mc.log"
            text = "[2026-11-29 16:09:14.100][Info][123][aimrt_core.cc:47]\n" + self.meta
            live.write_text(text)
            def read(pid=123, born=self.stamp):
                return probe.startup_header(probe.metadata_files(folder), pid, born)
            self.assertEqual(read(), text)
            live.rename(folder / "mc.log_1_20261129_164900")
            (folder / "mc.log_2_20261129_174900").write_text("regular status")
            live.write_text("more status")
            self.assertEqual(read(), text)
            for pid, born in ((321, self.stamp), (123, self.stamp-300)):
                with self.assertRaises(ValueError):
                    read(pid, born)
            (folder / "mc.log_3_20261129_184900").write_text(text)
            with self.assertRaises(ValueError):
                read()
            live.write_text("robot_name: other")
            with self.assertRaises(ValueError):
                probe.writers(123, self.stamp, read(), self.log)

    def test_oem_local_writers_and_runtime_window(self):
        w=probe.writers(123,self.stamp-1,self.meta,self.log)
        self.assertEqual(w["mc"]["gid"],"010f3028780d2e730000000000001b03"+"00"*8)
        for desc,delta,meta,log in (("reused pid",1000,self.meta,self.log),
                ("remote discovery",0,self.meta,self.log.replace("newLocalWriterProxyData","remoteDiscovery")),
                ("duplicate",0,self.meta,self.log+"\n"+self.log.replace("0.0.1b.3","0.0.7d.3")),
                ("wrong type",0,self.meta.replace("McCommonState","Unknown"),self.log),
                ("different process",0,self.meta,self.log.replace("node123","node124"))):
            with self.subTest(desc=desc),self.assertRaises(ValueError):probe.writers(123,self.stamp-delta,meta,log)


class WitnessChallenge(unittest.TestCase):
    def test_delayed_answer_from_previous_challenge_is_not_accepted(self):
        read, write = os.pipe()
        with os.fdopen(read, "rb", buffering=0) as receiver, os.fdopen(write, "wb", buffering=0) as sender:
            sender.write(b'{"nonce":"previous","proof":null}\n')
            proc=NS(stdin=io.BytesIO(), stdout=receiver)
            with patch.object(verifier,"boottime",return_value=100), self.assertRaisesRegex(ValueError,"过期应答"):
                verifier.challenge(proc)
            self.assertRegex(proc.stdin.getvalue(),rb"^[0-9a-f]{32}\n$")

    def test_known_hosts_entry_for_another_peer_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            known=Path(tmp)/"known_hosts";known.write_text("other-board ssh-ed25519 AAAA\n")
            with patch.object(verifier,"CONF",Path(tmp)), self.assertRaisesRegex(ValueError,"主机公钥"):
                verifier.host_key()
