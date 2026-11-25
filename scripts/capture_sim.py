"""Read-only capture of the verified MuJoCo X11 window in the private Sim container."""
import ctypes as C
from contextlib import nullcontext
import json
import os
from pathlib import Path
import struct
import sys
import time
import zlib
import numpy as np


class XImage(C.Structure):
    _fields_ = [(k, C.c_int) for k in ("w", "h", "offset", "format")] + [
        ("data", C.c_void_p)] + [(k, C.c_int) for k in
        ("order", "unit", "bitorder", "pad", "depth", "stride", "bpp")]


def chunk(t, payload):
    return struct.pack("!I", len(payload)) + t + payload + struct.pack("!I", zlib.crc32(t + payload))


def capture(output, *, latest=False):
    reg = json.loads((output / "sim_startup.json").read_text())
    if (reg["status"] != "ready" or reg["run_id"] != output.name
            or os.environ.get("DISPLAY") != ":99" or output.parent != Path("/agibot/data/var")):
        raise RuntimeError("Refusing capture outside the verified official simulation")
    x = C.CDLL("libX11.so.6")
    ptr, ul, ui = C.c_void_p, C.c_ulong, C.c_uint
    x.XOpenDisplay.argtypes, x.XOpenDisplay.restype = [C.c_char_p], ptr
    x.XGetGeometry.argtypes = [ptr, ul, C.POINTER(ul), C.POINTER(C.c_int), C.POINTER(C.c_int),
                               *([C.POINTER(ui)] * 4)]
    x.XGetImage.argtypes, x.XGetImage.restype = [ptr, ul, C.c_int, C.c_int, ui, ui, ul, C.c_int], C.POINTER(XImage)
    x.XDestroyImage.argtypes = [C.POINTER(XImage)]
    x.XCloseDisplay.argtypes = [ptr]
    display = x.XOpenDisplay(b":99")
    if not display:
        raise RuntimeError("No private display")
    try:
        win, root, a, b = reg["window_id"], ul(), C.c_int(), C.c_int()
        w, h, border, depth = ui(), ui(), ui(), ui()
        if not x.XGetGeometry(display, win, *map(C.byref, (root, a, b, w, h, border, depth))):
            raise RuntimeError("Cannot read simulation window geometry")
        frames = output / "frames"
        if not latest:
            frames.mkdir()
        start = time.monotonic()
        with (nullcontext() if latest else (frames / "timeline.jsonl").open("x", buffering=1)) as timeline:
            while not (output / "capture-stop").exists() and (latest or time.monotonic() - start < 360):
                tic = time.monotonic()
                img = x.XGetImage(display, win, 0, 0, w, h, ul(-1), 2)
                if not img:
                    raise RuntimeError("Simulation window disappeared")
                try:
                    im = img.contents
                    if im.bpp != 32 or im.order != 0:
                        raise RuntimeError("Unsupported XImage format")
                    buf = C.string_at(im.data, im.stride * im.h)
                    bgra = np.frombuffer(buf, np.uint8).reshape(im.h, im.stride)[:, :im.w*4].reshape(im.h, im.w, 4)
                    step = max(1, (im.w+1279)//1280)
                    rgb = bgra[::step, ::step, 2::-1].copy()
                    if latest:
                        # Show the official viewport without the stock control panels.
                        width = rgb.shape[1]
                        rgb = rgb[:, round(.317*width):round(.684*width)]
                finally:
                    x.XDestroyImage(img)
                height, width = rgb.shape[:2]
                pixels = np.zeros((height, 1+width*3), np.uint8)
                pixels[:, 1:] = rgb.reshape(height, -1)
                file = f"{time.time_ns()}.png"
                dest = output/"frame.part" if latest else frames/file
                dest.write_bytes(b'\x89PNG\r\n\x1a\n'
                    + chunk(b'IHDR', struct.pack('!2I5B', width, height, 8, 2, 0, 0, 0))
                    + chunk(b'IDAT', zlib.compress(pixels.tobytes(), 1)) + chunk(b'IEND', b''))
                if latest:
                    dest.replace(output/"frame.png")
                else:
                    status = json.loads((output / "desktop_session.json").read_text())
                    timeline.write(json.dumps(dict(file=file, mono=tic, skill=status.get("skill"))) + "\n")
                time.sleep(max(0, (.25 if latest else .125) - (time.monotonic()-tic)))
    finally:
        x.XCloseDisplay(display)


if __name__ == "__main__":
    capture(Path(sys.argv[1]), latest=sys.argv[2:] == ["--latest"])
