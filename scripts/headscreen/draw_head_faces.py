"""Render the button and ambient compound-eye head-screen films (Pillow + FFmpeg)."""
import argparse
from pathlib import Path
import subprocess
import tempfile

if __package__:
    from . import headscreen_eyes as eyes
else:
    import headscreen_eyes as eyes

ROOT = Path(__file__).resolve().parents[2]
DEST = ROOT/"frontend/public/faces"
SYSTEM = ROOT/"assets/head-screen/system"
IDS = ("wink", "curious", "starry", "hearts", *eyes.repertoire.POSES)
AUTO = {"thinking":36}  # Silent, bounded 1.5 s state film; never a visitor button.
# Ambient/touch timing matches the measured factory blink, calm and happy slots.
NATIVE_FRAMES = {"idle_blink":40, "idle_calm":35, "head_touch":65, "voice_listen":70, "voice_think":60}


def render(key, options):
    preview = []
    native=key in NATIVE_FRAMES
    dest=SYSTEM if native else DEST
    dest.mkdir(parents=True,exist_ok=True)
    canvas=eyes.SCREEN
    fps,count=(25,NATIVE_FRAMES[key]) if native else (24,AUTO.get(key,72))
    video=dest/(key+".mp4")
    poster=dest/(key+".png")
    # An interrupted export must not truncate a film that the control page is serving.
    with tempfile.TemporaryDirectory(dir=dest) as folder:
        work = Path(folder)
        cmd = [options.ffmpeg,"-loglevel","error","-y","-f","rawvideo","-pix_fmt","rgb24",
               "-s",f"{canvas[0]}x{canvas[1]}","-r",str(fps),"-i","pipe:0","-an","-c:v",options.encoder,
               "-pix_fmt","yuv420p","-b:v","650k","-movflags","+faststart",str(work/video.name)]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as enc:
            for i in range(count):
                pose = {"voice_listen":"curious", "voice_think":"idle_calm"}.get(key,key)
                # Factory slot 170 can play on ambient audio, without a Pip wake. Only the
                # session-owned thinking.mp4 may show the three-dot thought bubble.
                seconds = (i/(count-1)*{"voice_listen":3., "voice_think":1.4}[key]
                           if key in ("voice_listen","voice_think") else i/fps)
                frame = eyes.frame(pose,seconds,canvas)
                enc.stdin.write(frame.tobytes())
                if key in IDS and i == eyes.POSTER_FRAME:
                    frame.resize((320,192), eyes.LANCZOS).save(work/poster.name)
                if options.study_dir and not native: preview.append(frame)
            enc.stdin.close()
            if enc.wait(): raise SystemExit("H.264 编码失败")
        (work/video.name).replace(video)
        if key in IDS: (work/poster.name).replace(poster)
    if preview:
        eyes.animated_preview(preview,options.study_dir/(key+"-preview.gif"))
    print(key,video.stat().st_size,flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ffmpeg",default="ffmpeg");p.add_argument("--encoder",default="libx264")
    p.add_argument("--only",choices=(*IDS,*AUTO,*NATIVE_FRAMES),nargs="+",help="Render only the named films and their button posters.")
    p.add_argument("--study-dir",type=Path,help="Also export matching GIFs; include Curious to export the full pose sheet.")
    p.add_argument("--study-font",type=Path,help="Chinese font for the optional design sheet only.")
    a=p.parse_args();DEST.mkdir(parents=True,exist_ok=True)
    selected=tuple(dict.fromkeys(a.only or (*IDS,*AUTO,*NATIVE_FRAMES)))
    for key in selected: render(key,a)
    if a.study_dir and "curious" in selected:
        eyes.study_sheet(a.study_dir/"expression-poses.png",a.study_font)


if __name__=="__main__": main()
