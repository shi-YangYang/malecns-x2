"""Build strict message objects from the checked-in AimDK schemas; replace only the DDS transport."""
from concurrent.futures import Future
from functools import lru_cache
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch, Mock
from threading import Event

from malecns_lab.exhibit.media_ros import RosMedia
from malecns_lab.exhibit.media import PC3_DIR
from malecns_lab.exhibit.speech import CUES

from malecns_lab.exhibit.voice.lane import BoardAudio
from malecns_lab.exhibit.voice.aimdk import AimAudio, HeadTouch
from malecns_lab.exhibit.voice.input import pcm

SHARE=next((Path(__file__).resolve().parents[1]/'vendor').glob('*/src/aimdk_msgs/prebuilt_aarch64/share/aimdk_msgs'))


def shape(name,text):
    fields={}
    constants={}
    for line in text.splitlines():
        line=line.split('#')[0].strip()
        if not line:continue
        typ,key=line.split(None,1)
        if '=' in key:
            k,v=key.split('=',1)
            constants[k.strip()]=int(v,0) if v.strip().lstrip('-').isdigit() else v
        else:fields[key.strip()]=typ
    def init(self):
        for k,t in fields.items():
            if '[' in t:v=[]
            elif t=='bool':v=False
            elif t=='string':v=''
            elif t=='builtin_interfaces/Time':v=NS(sec=0,nanosec=0)
            elif (SHARE/'msg'/f'{t}.msg').exists():v=msg(t)()
            else:v=0
            setattr(self,k,v)
    return type(name,(),{'__slots__':tuple(fields),'__init__':init,**constants})


@lru_cache(None)
def msg(name):
    return shape(name,(SHARE/'msg'/f'{name}.msg').read_text())


def srv(name):
    req,res=(SHARE/'srv'/f'{name}.srv').read_text().split('\n---\n')
    return NS(Request=shape(name,req),Response=shape(name,res))


class Client:
    def __init__(self):self.calls=[]
    def service_is_ready(self):return True
    def call_async(self,req):
        f=Future();self.calls.append((req,f));return f


class Node:
    def __init__(self):self.sub={};self.pub=[];self.clients={}
    def create_subscription(self,typ,key,fn,qos):self.sub[key]=fn;return key
    def create_client(self,typ,key):
        self.clients[key]=Client();return self.clients[key]
    def create_publisher(self,typ,key,qos):
        return NS(publish=lambda m:self.pub.append((key,m)))
    def get_clock(self):
        return NS(now=lambda:NS(nanoseconds=10000000000,to_msg=lambda:NS(sec=10,nanosec=0)))
    def destroy_subscription(self,k):self.sub.pop(k)
    def destroy_publisher(self,p):pass
    def destroy_client(self,c):pass


class RobotSchema(unittest.TestCase):
    def test_raw_microphone_touch_focus_pcm_and_abandon_with_vendor_field_names(self):
        names=['AudioCapture','AudioPlayback','TouchState','FocusResponse','CommonState']
        msgs=NS(**{n:msg(n) for n in names})
        srvs=NS(**{n:srv(n) for n in ['RequestAudioFocus','AbandonAudioFocus']})
        node=Node();ros=RosMedia(Event(),voice_enabled=True);board=ros.audio;spoken=Event()
        display=Client();ros.ros=(node,srv('PlayVideo'),[display])
        ros.speak=Mock(side_effect=lambda _:spoken.set())
        with patch.dict(sys.modules,{'aimdk_msgs.msg':msgs,'aimdk_msgs.srv':srvs}):
            contact=HeadTouch(node,board,object(),ros._head_touch)
            adapter=AimAudio(node,board,object())
        self.addCleanup(contact.close)
        self.addCleanup(adapter.close)
        topic='/aima/hal/audio/capture';self.assertNotIn(topic,node.sub);touch=node.sub['/aima/hal/sensor/touch_head']
        t=msg('TouchState')();t.header.stamp.sec=10;t.event_type=t.TOUCH
        touch(t);touch(t)
        self.assertTrue(spoken.wait(1));ros.speak.assert_called_once_with(CUES['head_touch'])
        self.assertEqual([(r.video_path,r.mode) for r,_ in display.calls],[(PC3_DIR+'/head_touch.mp4',1)])
        self.assertNotIn(topic,node.sub)
        token='a'*32; pkg='malecns_voice_'+token
        with board.lease():
            self.assertNotIn(topic,node.sub)
            grant='b'*32;board.authorize(grant);adapter.sync_capture();mic=node.sub[topic]
            m=msg('AudioCapture')();m.mic_channels=m.ref_channels=1
            m.info.channels=2;m.info.sample_rate=16000;m.info.sample_format='S16_LE';m.info.coding_format='pcm'
            m.data.data=pcm([103,-29000]*160)
            m.stamps.sec=8;mic(m);self.assertFalse(board.step(None,b'')[1])
            m.stamps.sec=10;mic(m)
            t=msg('TouchState')();t.header.stamp.sec=10;t.event_type=t.TOUCH;touch(t)
            reply,data=board.step(token,b'');self.assertEqual(data,pcm([103]*160))
            self.assertTrue(board.latched);self.assertEqual(reply['state'],'waiting')
            req,f=node.clients['/aimdk_5Fmsgs/srv/RequestAudioFocus'].calls[0]
            self.assertEqual(req.focus_requester.pkg_name,pkg);self.assertEqual(req.focus_requester.priority,6)
            self.assertFalse(node.pub)
            answer=srvs.RequestAudioFocus.Response()
            answer.reponse.status.value=msgs.CommonState.SUCCESS
            answer.focus_response.pkg_name=pkg;answer.focus_response.focus_gain=True;f.set_result(answer)
            reply,_=board.step(token,b'\x08\0'*320);self.assertEqual(reply['state'],'ready')
            key,out=node.pub[0];self.assertEqual(key,'/aima/hal/audio/playback')
            self.assertEqual((out.info.channels,out.info.sample_rate,out.info.size,out.token_id,out.pkg_name),
                             (1,16000,640,token,pkg))
            self.assertEqual(bytes(out.data.data),b'\x08\0'*320)
            loss=msg('FocusResponse')();loss.pkg_name=pkg;loss.focus_gain=False
            node.sub['/aima/hal/audio/focus_response'](loss)
            self.assertEqual(board.step(token,b'\x09\0'*320)[0]['state'],'denied');self.assertEqual(len(node.pub),1)
            board.authorize(None);adapter.sync_capture();self.assertNotIn(topic,node.sub)
            board.authorize('c'*32);adapter.sync_capture()
            with patch('malecns_lab.exhibit.voice.aimdk.capture_pcm',side_effect=AssertionError('stale DDS callback')):
                mic(m);self.assertFalse(board.step(None,b'')[1])
        adapter.sync_capture();self.assertNotIn(topic,node.sub)
        release,_=node.clients['/aimdk_5Fmsgs/srv/AbandonAudioFocus'].calls[-1]
        self.assertEqual(release.focus_requester.pkg_name,pkg)
