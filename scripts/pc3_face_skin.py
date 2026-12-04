"""Manage the X2 exhibit's visual skin. Never calls a motion, speech or playback command."""
import argparse
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import pwd
import stat
import subprocess
import sys
import tarfile
import tempfile
import time

APP = Path('/agibot/software/face_ui')
BUNDLE = APP / 'bin/app/aarch64-generic'
STOCK = BUNDLE / 'assets/mp4'
BUTTONS = Path('/var/tmp/malecns-x2/faces')
CONFIG = Path('/agibot/data/var/face_ui/app_config.yaml')
# The core four already existed when the immutable factory archive was made. New
# project-owned films use a separate snapshot which can represent absent files.
CORE_BUTTONS = ('wink', 'curious', 'starry', 'hearts')
EXTRA_BUTTONS = ('joy','giggle','cheer','proud','blush','cuddle','fond','touched',
                 'sad','teary','sympathy','grumpy','furious','serious','puzzled','startled',
                 'sleepy','nap','bored','dizzy','peek','focus','mischief','pixel')
BUTTON_KEYS = CORE_BUTTONS + EXTRA_BUTTONS
# Only verified social slots are writable. Leave the original neutral and all status clips intact.
# slot: (our silent film, original audio for this experience, duration in 25 Hz frames)
SOCIAL = {'idle_cute1': ('idle_blink', 'idle_blink', 40),
          'idle_cute2': ('idle_calm', 'idle_calm1', 35),
          'happy': ('head_touch', 'happy', 65),
          'adore': ('voice_listen', 'adore', 70),
          'thinking': ('voice_think', 'thinking', 60)}
VOICE_SLOTS = {'adore', 'thinking'}
# These silent, one-shot project clips are NOT replacements for factory state slots.
PRIVATE = {'thinking': ('frontend/public/faces/thinking.mp4', 24, 36),
           'head_touch': ('assets/head-screen/system/head_touch.mp4', 25, 65),
           'voice_listen': ('assets/head-screen/system/voice_listen.mp4', 25, 70)}
ORIGINAL_IDS, FLY_IDS, COUNTS = [1, 10], [30, 31], [1, 3]
METADATA = (BUNDLE/'AssetManifest.json', APP/'bin/app_config.default.yaml', APP/'version.json', CONFIG)


def stock(name):
    return STOCK/f'emoji_x2_{name}.mp4'


def fixtures():
    return {**{stock(slot):'native/'+slot+'.mp4' for slot in SOCIAL},
            **{BUTTONS/(k+'.mp4'):'buttons/'+k+'.mp4' for k in CORE_BUTTONS}}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def key(path):
    return path.relative_to('/').as_posix()


def backup(folder):
    clips=sorted(STOCK.glob('emoji_x2_*.mp4'))
    paths=(*clips, *METADATA, *(BUTTONS/(k+'.mp4') for k in CORE_BUTTONS))
    require(all(stock(n) in clips for n in (*SOCIAL, 'idle_blink', 'idle_calm1')), 'Unexpected factory slots')
    require(all(p.is_file() and not p.is_symlink() for p in paths), 'Unexpected file type')
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    arc=folder/'factory-headscreen.tar.gz'
    hashes={key(p):digest(p.read_bytes()) for p in paths}
    with tarfile.open(arc,'x:gz') as t:
        for p in paths: t.add(p,arcname=key(p),recursive=False)
    (folder/'manifest.json').write_text(json.dumps(dict(factory_clip_count=len(clips),files=hashes,
        archive_sha256=digest(arc.read_bytes())),indent=2)+'\n')
    read_backup(folder)
    print(f'Backed up {len(clips)} factory clips: {folder}')


def read_backup(folder):
    meta=json.loads((folder/'manifest.json').read_text())
    data=(folder/'factory-headscreen.tar.gz').read_bytes()
    require(digest(data)==meta['archive_sha256'], 'Backup archive changed')
    with tarfile.open(fileobj=io.BytesIO(data),mode='r:gz') as t:
        require(set(t.getnames())==meta['files'].keys(), 'Backup file list differs')
        originals={r:t.extractfile(r).read() for r in meta['files']}
    require(all(digest(b)==meta['files'][r] for r,b in originals.items()), 'Backup digest mismatch')
    return meta,originals


def legacy_pack(plan):
    return set(plan['files']) == {key(p) for p in fixtures() if p not in {stock(s) for s in VOICE_SLOTS}}


def inspect_pack(pack):
    legacy = legacy_pack(json.loads((pack/'skin.json').read_text()))
    for path,name in fixtures().items():
        if legacy and path in {stock(s) for s in VOICE_SLOTS}: continue
        raw=subprocess.check_output(['ffprobe','-v','error','-select_streams','v','-show_entries',
            'stream=codec_name,pix_fmt,width,height,r_frame_rate,nb_frames','-of','json',str(pack/name)])
        streams=json.loads(raw)['streams']
        slot=path.stem.removeprefix('emoji_x2_')
        native=path.parent==STOCK
        fps,n=('25/1',SOCIAL[slot][2]) if native else ('24/1',72)
        # Keep accepting the earlier authenticated square button pack for rollback.
        sizes={(800,480)} if native else {(800,480),(512,512)}
        require(len(streams)==1,'Expected one video: '+name)
        v=streams[0]
        require((v['width'],v['height']) in sizes and (v['codec_name'],v['pix_fmt'],v['r_frame_rate'],int(v['nb_frames']))
                ==('h264','yuv420p',fps,n),'Unrecognized video format: '+name)


    for group, keys in (('private',PRIVATE),('library',EXTRA_BUTTONS)):
        for name in project_films(pack,group,keys) or {}:
            raw=subprocess.check_output(['ffprobe','-v','error','-show_entries',
                'stream=codec_name,pix_fmt,width,height,r_frame_rate,nb_frames','-of','json',str(pack/group/name)])
            streams=json.loads(raw)['streams']; fps,n=PRIVATE[name[:-4]][1:] if group=='private' else (24,72)
            require(len(streams)==1,'Expected a silent video: '+name)
            v=streams[0]
            require((v.get('width'),v.get('height'),v.get('codec_name'),v.get('pix_fmt'),v.get('r_frame_rate'),int(v.get('nb_frames',0)))
                    ==(800,480,'h264','yuv420p',f'{fps}/1',n),'Invalid project video: '+name)


def project_films(pack,group,keys):
    plan=json.loads((pack/'skin.json').read_text()).get(group)
    if plan is None:return None  # Earlier authenticated packs remain valid rollback sources.
    require(set(plan)=={k+'.mp4' for k in keys},'Incomplete '+group+' face set')
    films={n:(pack/group/n).read_bytes() for n in plan}
    require(all(digest(b)==plan[n] for n,b in films.items()),f'{group.capitalize()} film changed')
    return films


def current_film(path):
    require(not path.is_symlink() and (not path.exists() or path.is_file()),'Unexpected project film path')
    return path.read_bytes() if path.exists() else None


def project_originals(archive,where,group,keys):
    # Keep a first-install snapshot of project-only paths (including absent ones).
    # Never rewrite the immutable factory backup or add project files to it.
    folder=archive.with_name(archive.name+'-'+group+'-films')
    if not folder.exists():
        with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
            stage=Path(tmp)/'snapshot';stage.mkdir(mode=0o700)
            plan={}
            for k in keys:
                name=k+'.mp4'; data=current_film(where(BUTTONS/name))
                plan[name]=digest(data) if data is not None else None
                if data is not None:(stage/name).write_bytes(data)
            (stage/'files.json').write_text(json.dumps(plan))
            stage.rename(folder)
    plan=json.loads((folder/'files.json').read_text())
    require(set(plan)=={k+'.mp4' for k in keys},'Incomplete project film backup')
    saved={k:(folder/k).read_bytes() if sha is not None else None for k,sha in plan.items()}
    require(all(b is None or digest(b)==plan[k] for k,b in saved.items()),'Project film backup changed')
    return saved


def replace_film(path,before,data):
    require(current_film(path)==before and path.parent.resolve()==path.parent,'Project film changed concurrently')
    if before==data:return
    if data is None:
        path.unlink();return
    mode=stat.S_IMODE(path.stat().st_mode) if before is not None else 0o644
    with tempfile.NamedTemporaryFile(dir=path.parent,prefix='.pip-',delete=False) as f:
        tmp=Path(f.name)
        try:
            f.write(data);f.flush();os.fchmod(f.fileno(),mode);os.fsync(f.fileno())
            require(current_film(path)==before,'Project film changed concurrently')
            tmp.replace(path)
        finally:tmp.unlink(missing_ok=True)


def prepare(archive, project, pack, ffmpeg):
    meta,originals=read_backup(archive)
    pack.mkdir(mode=0o700,parents=True,exist_ok=False)
    (pack/'native').mkdir(); (pack/'buttons').mkdir()
    files=fixtures()
    for slot,(pose,sound,_) in SOCIAL.items():
        # Keep the original AAC packets private and local. Git only contains our silent visuals.
        source=project/'assets/head-screen/system'/(pose+'.mp4')
        with tempfile.TemporaryDirectory(dir=pack) as tmp:
            donor=Path(tmp)/'donor.mp4'; donor.write_bytes(originals[key(stock(sound))])
            dest=pack/files[stock(slot)]
            subprocess.run([ffmpeg,'-v','error','-nostdin','-i',str(source),'-i',str(donor),
                            '-map','0:v:0','-map','1:a?','-c','copy','-map_metadata','-1',
                            '-movflags','+faststart',str(dest)],check=True)
            def audio(p):
                return subprocess.check_output([ffmpeg,'-v','error','-nostdin','-i',str(p),
                    '-map','0:a?','-vn','-c','copy','-f','hash','-hash','sha256','-'])
            require(audio(donor)==audio(dest), 'Audio changed: '+slot)
    for k in CORE_BUTTONS:
        buf=(project/'frontend/public/faces'/(k+'.mp4')).read_bytes()
        (pack/files[BUTTONS/(k+'.mp4')]).write_bytes(buf)
    (pack/'private').mkdir(); private={}
    for name,(source,_,_) in PRIVATE.items():
        data=(project/source).read_bytes()
        (pack/'private'/(name+'.mp4')).write_bytes(data)
        private[name+'.mp4']=digest(data)
    (pack/'library').mkdir(); library={}
    for k in EXTRA_BUTTONS:
        name=k+'.mp4'; data=(project/'frontend/public/faces'/name).read_bytes()
        (pack/'library'/name).write_bytes(data);library[name]=digest(data)
    (pack/'skin.json').write_text(json.dumps(dict(backup=meta['archive_sha256'],private=private,library=library,
        files={key(p):digest((pack/f).read_bytes()) for p,f in files.items()}),indent=2)+'\n')
    print(f'Prepared {len(SOCIAL)} native clips, {len(BUTTON_KEYS)} button films and {len(PRIVATE)} automatic expressions; factory audio matched')


# Executed as the original media owner, not as root. Never take arbitrary target paths for a privileged write.
def swap(path, expected, data):
    allowed=fixtures()
    require(path in allowed, 'Not an exhibit visual')
    require(path.is_file() and not path.is_symlink() and path.resolve()==path,'Unexpected asset path')
    owner=pwd.getpwuid(path.stat().st_uid).pw_name
    require(owner==('run' if path.parent==STOCK else 'agi'),'Unexpected asset owner')
    if os.geteuid()!=path.stat().st_uid:
        cmd=['sudo','-n','-u',owner,'--','/usr/bin/python3','-I',str(Path(__file__).resolve()),
             '_swap',key(path),expected,digest(data)]
        subprocess.run(cmd,input=data,check=True)
        return
    require(digest(path.read_bytes())==expected, 'File changed: '+path.name)
    info=path.stat()
    with tempfile.NamedTemporaryFile(dir=path.parent,prefix='.malecns-',delete=False) as f:
        tmp=Path(f.name)
        try:
            f.write(data); f.flush(); os.fchown(f.fileno(),-1,info.st_gid)
            os.fchmod(f.fileno(),stat.S_IMODE(info.st_mode)); os.fsync(f.fileno())
            require(digest(path.read_bytes())==expected, 'Concurrent edit: '+path.name)
            os.replace(tmp,path)
        finally:
            tmp.unlink(missing_ok=True)
    parent=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
    try: os.fsync(parent)
    finally: os.close(parent)


@contextmanager
def locked_skin():
    import fcntl
    state=Path.home()/'.local/state/malecns-x2'
    state.mkdir(parents=True,exist_ok=True)
    with (state/'headscreen.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX|fcntl.LOCK_NB); yield


@contextmanager
def factory_playlist():
    # Use the on-board service definitions, not the older development SDK snapshot.
    import rclpy
    from aimdk_msgs.srv import GetEmotionResources, SetDefaultEmotion
    from rclpy.node import Node
    rclpy.init(args=['--ros-args','--disable-rosout-logs','--disable-external-lib-logs'])
    node=Node('malecns_head_skin',enable_rosout=False,start_parameter_services=False)
    def call(typ,req):
        name='/aimdk_5Fmsgs/srv/'+typ.__name__
        client=node.create_client(typ,name)
        try:
            require(client.wait_for_service(timeout_sec=5),'Head service unavailable: '+name)
            req.header.header.stamp=node.get_clock().now().to_msg()
            f=client.call_async(req); rclpy.spin_until_future_complete(node,f,timeout_sec=5)
            require(f.done() and f.result() is not None,'No head service receipt; do not retry blindly: '+name)
            return f.result()
        finally: node.destroy_client(client)
    try:
        res=call(GetEmotionResources,GetEmotionResources.Request())
        mapped={r.id:r.path for r in res.resources}
        for i,n in ((1,'idle_blink'),(10,'idle_calm1'),(30,'idle_cute1'),(31,'idle_cute2'),(90,'happy'),(170,'thinking'),(200,'adore')):
            require(mapped.get(i)==str(stock(n)),'Factory emotion mapping changed')
        def select(ids):
            require(ids in (ORIGINAL_IDS,FLY_IDS),'Unexpected playlist')
            req=SetDefaultEmotion.Request();req.emotion_ids=ids;req.counts=COUNTS
            res=call(SetDefaultEmotion,req)
            require(res.success is True,'Factory declined the idle playlist')
        yield select
    finally:
        node.destroy_node();rclpy.shutdown()


def verified_skin(pack,backup_hash,originals):
    plan=json.loads((pack/'skin.json').read_text())
    paths=fixtures()
    legacy = legacy_pack(plan)
    require(backup_hash==plan['backup'] and (legacy or set(plan['files'])=={key(p) for p in paths}),
            'Pack and backup do not match')
    skin={p:(pack/name).read_bytes() for p,name in paths.items() if key(p) in plan['files']}
    require(all(digest(buf)==plan['files'][key(p)] for p,buf in skin.items()),'Skin pack changed')
    if legacy: skin.update({stock(s):originals[key(stock(s))] for s in VOICE_SLOTS})
    return skin


def switch(archive,pack,restore=False,*,from_pack=None,where=lambda p:p,write=swap,playlist=factory_playlist):
    import yaml
    require(not (restore and from_pack), 'Use --from-pack only to switch between installed themes')
    meta,originals=read_backup(archive)
    skin=verified_skin(pack,meta['archive_sha256'],originals)
    previous=verified_skin(from_pack,meta['archive_sha256'],originals) if from_pack else {}
    factory_cfg=yaml.safe_load(originals[key(CONFIG)])
    require(factory_cfg['default_emotion']=={'emotion_ids':ORIGINAL_IDS,'counts':COUNTS},'Different original playlist')
    def ids():
        cfg=yaml.safe_load(where(CONFIG).read_bytes()); copy=dict(cfg); copy['default_emotion']=factory_cfg['default_emotion']
        require(copy==factory_cfg and cfg['default_emotion']['counts']==COUNTS,'Unrecognized configuration')
        return cfg['default_emotion']['emotion_ids']
    def set_list(selected,select):
        if ids()==selected:return
        select(selected)  # One call. Never restart the vendor stack or loop a high-priority video.
        for _ in range(20):
            if ids()==selected:return
            time.sleep(.1)
        raise RuntimeError('Idle playlist not confirmed on disk; keep bundle for recovery')
    # Check *all* original hashes, including warnings and charging, before changing anything.
    checked={}
    for r,h in meta['files'].items():
        p=Path('/')/r
        if p==CONFIG:continue
        current=digest(where(p).read_bytes())
        if p in skin:
            base=digest(previous[p]) if previous else h
            require(current in {base,digest(skin[p])},'Unexpected file: '+r)
            checked[p]=current
        else:
            require(current==h,'Unexpected file: '+r)
    require(checked.keys()==skin.keys(),'Original backup is missing media')
    require(ids() in ([FLY_IDS] if previous else [ORIGINAL_IDS,FLY_IDS]),'Default playlist changed outside the exhibit')
    plan={}
    for group,keys in (('private',PRIVATE),('library',EXTRA_BUTTONS)):
        new_private=project_films(pack,group,keys)
        old_private=project_films(from_pack,group,keys) if from_pack else None
        if new_private is None and old_private is None:continue
        saved=project_originals(archive,where,group,keys)
        for n,base in saved.items():
            path=where(BUTTONS/n); actual=current_film(path)
            installed=(old_private or (new_private if restore else None) or saved)[n]
            target=(saved if restore else (new_private or saved))[n]
            require(actual in (installed,target),'Unexpected project film: '+n)
            plan[path]=(actual,target)
    with playlist() as select:
        if restore:set_list(ORIGINAL_IDS,select)
        changed=[];private_changed=[]
        try:
            for path,(before,target) in plan.items():
                if before!=target:
                    replace_film(path,before,target);private_changed.append((path,before,target))
            for p,data in skin.items():
                target=originals[key(p)] if restore else data
                before=where(p).read_bytes()
                require(digest(before)==checked[p],'Concurrent edit: '+p.name)
                if before!=target:
                    write(p,checked[p],target); changed.append((p,before,target))
            if not restore:set_list(FLY_IDS,select)
        except Exception:
            for p,before,target in reversed(changed): write(p,digest(target),before)
            for path,before,target in reversed(private_changed):replace_film(path,target,before)
            raise
    require(all(current_film(p)==b for p,(_,b) in plan.items()),'Project film verification failed')
    require(all(where(p).read_bytes()==(originals[key(p)] if restore else skin[p]) for p in skin),'Post-write verification failed')
    print(f'{"Restored" if restore else "Installed"}: {len(skin)+len(plan)} visuals; default IDs {ids()}; counts {COUNTS}')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['backup','prepare','apply','restore']);p.add_argument('backup',type=Path)
    p.add_argument('--pack',type=Path);p.add_argument('--project',type=Path,default=Path(__file__).resolve().parents[1])
    p.add_argument('--from-pack',type=Path,help='Verified currently installed theme, for a media-only upgrade')
    p.add_argument('--ffmpeg',default='ffmpeg');a=p.parse_args()
    if a.from_pack and a.action!='apply':p.error('--from-pack is only valid for apply')
    os.umask(0o077)
    if a.action=='backup':backup(a.backup);return
    if not a.pack:p.error('--pack is required')
    if a.action=='prepare':prepare(a.backup,a.project,a.pack,a.ffmpeg);return
    if a.action=='apply':inspect_pack(a.pack)
    with locked_skin():switch(a.backup,a.pack,a.action=='restore',from_pack=a.from_pack)


if __name__=='__main__':
    if len(sys.argv)==5 and sys.argv[1]=='_swap':
        path=Path('/')/sys.argv[2]
        require(path in fixtures() and path.stat().st_uid==os.geteuid() and os.geteuid()!=0,'Wrong visual owner')
        data=sys.stdin.buffer.read(16*1024*1024+1)
        require(0<len(data)<=16*1024*1024 and digest(data)==sys.argv[4],'Invalid visual payload')
        swap(path,sys.argv[3],data)
    else:main()
