"""Render the four original compound-eye head-screen films (Pillow + FFmpeg)."""
import argparse
from pathlib import Path
import subprocess
import tempfile

if __package__:
    from . import headscreen_eyes as eyes
else:
    import headscreen_eyes as eyes

DEST = Path(__file__).resolve().parents[1]/"src/malecns_lab/exhibit/web/faces"
IDS = ("wink", "curious", "starry", "hearts")
FPS, COUNT = 24, 72


def render(key, options):
    preview = []
    video = DEST/(key+".mp4")
    poster = DEST/(key+".png")
    # An interrupted export must not truncate a film that the control page is serving.
    with tempfile.TemporaryDirectory(dir=DEST) as folder:
        work = Path(folder)
        cmd = [options.ffmpeg,"-loglevel","error","-y","-f","rawvideo","-pix_fmt","rgb24",
               "-s","512x512","-r",str(FPS),"-i","pipe:0","-an","-c:v",options.encoder,
               "-pix_fmt","yuv420p","-b:v","650k","-movflags","+faststart",str(work/video.name)]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as enc:
            for i in range(COUNT):
                frame = eyes.frame(key, i/FPS)
                enc.stdin.write(frame.tobytes())
                if i == eyes.POSTER_FRAME:
                    frame.resize((192,192), eyes.LANCZOS).save(work/poster.name)
                if options.study_dir: preview.append(frame)
            enc.stdin.close()
            if enc.wait(): raise SystemExit("H.264 编码失败")
        (work/video.name).replace(video)
        (work/poster.name).replace(poster)
    if options.study_dir:
        eyes.animated_preview(preview,options.study_dir/(key+"-preview.gif"))
    print(key,video.stat().st_size,flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ffmpeg",default="ffmpeg");p.add_argument("--encoder",default="libx264")
    p.add_argument("--only",choices=IDS,nargs="+",help="Render only the named films and their button posters.")
    p.add_argument("--study-dir",type=Path,help="Also export matching GIFs; include Curious to export the full pose sheet.")
    p.add_argument("--study-font",type=Path,help="Chinese font for the optional design sheet only.")
    a=p.parse_args();DEST.mkdir(parents=True,exist_ok=True)
    selected=tuple(dict.fromkeys(a.only or IDS))
    for key in selected: render(key,a)
    if a.study_dir and "curious" in selected:
        eyes.study_sheet(a.study_dir/"expression-poses.png",a.study_font)


if __name__=="__main__": main()
