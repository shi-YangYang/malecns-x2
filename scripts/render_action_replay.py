#!/usr/bin/env python3
"""Render verified, timestamped X11 footage; does not animate or replay robot poses."""
import argparse
from bisect import bisect_left
import hashlib
import json
import math
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont


def read(path):
    return json.loads(path.read_text())


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def session(pointer, digest):
    path = Path(read(pointer)["official_run"])
    host = read(path/"host_summary.json")
    startup = read(path/"sim_startup.json")
    if (read(path/"bridge_registration.json")["brain_sha256"] != digest or startup["status"] != "ready"
            or host["state"] != "completed" or not host["resources_stopped"] or host["errors"]):
        raise ValueError("Incomplete or unrelated official run: " + str(path))
    return path


def render(args):
    digest = hashlib.sha256(args.brain.read_bytes()).hexdigest()
    base, wave = (session(p, digest) for p in (args.base, args.wave))
    b = read(base/"base-feedback.json")
    w = read(next(wave.glob("probe-*-wave_right/summary.json")))
    if b["failure"] or not b["final_stop"] or not w["success"] or not w["wave_return_confirmed"]:
        raise ValueError("Missing terminal body feedback")
    titles = dict(ADVANCE="前进", TURN_LEFT="左转", TURN_RIGHT="右转", HOLD="保持静止")
    clips = []
    for r in b["actions"]:
        if not (r["stopped"] and r["passed"]):
            raise ValueError("Unverified base skill")
        action = r["skill"]
        if action == "ADVANCE":
            metric = f'前向位移 {r["forward_m"]:.3f} m'
        elif action == "HOLD":
            metric = f'平面漂移 {1000*math.hypot(r["forward_m"],r["lateral_m"]):.1f} mm'
        else:
            metric = f'机身偏航 {math.degrees(r["yaw_rad"]):+.1f}°'
        clips.append((base, r["start"], r["end"], titles[action], metric, "里程计与运控状态确认停稳"))
    clips.append((wave, w["events"][0]["received_monotonic"], w["events"][-1]["received_monotonic"],
                  "右手挥手", f'关节最大偏移 {w["joint_excursion_rad"]:.2f} rad',
                  f'归位最大误差 {w["joint_return_rad"]:.3f} rad'))
    timelines = {p: lines(p/"frames/timeline.jsonl") for p in (base, wave)}
    fonts = {size: ImageFont.truetype(str(args.font), size) for size in (16, 21, 25, 36, 48)}
    if args.output.exists():
        raise FileExistsError(args.output)
    writer = cv2.VideoWriter(str(args.output), cv2.VideoWriter_fourcc(*"avc1"), 8, (864, 560))
    if not writer.isOpened():
        raise RuntimeError("H.264 encoder unavailable")
    frame_count = 0
    try:
        for i,(p,start,end,title,metric,detail) in enumerate(clips):
            entries = timelines[p]
            times = [r["mono"] for r in entries]
            if not times or start < times[0]-.3 or end > times[-1]+.3:
                raise ValueError("Camera did not cover action: " + title)
            for t in np.arange(start,end,1/8):
                k = min(len(entries)-1,bisect_left(times,t))
                if k and abs(t-times[k-1]) < abs(t-times[k]):
                    k -= 1
                if abs(t-times[k])>.4:
                    raise ValueError("Gap in the camera recording")
                with Image.open(p/"frames"/entries[k]["file"]) as frame:
                    # Remove the stock MuJoCo UI sidebars, keep the recorded camera view.
                    raw = frame.crop((round(frame.width*.317),0,round(frame.width*.684),frame.height))
                    raw.thumbnail((330,490), Image.Resampling.LANCZOS)
                    scene = Image.new("RGB", (864,560), "#14212C")
                    scene.paste(raw, (26+(330-raw.width)//2,54+(490-raw.height)//2))
                draw = ImageDraw.Draw(scene)
                def label(x,y,text,size,colour):
                    draw.text((x,y),text,font=fonts[size],fill=colour)
                label(26,15,"MaleCNS  ×  灵犀 X2",21,"#F1F5F8")
                label(399,78,"官方 MuJoCo  /  仿真窗口实录",21,"#77DFBA")
                label(399,144,f"{i+1:02d}   {title}",48,"#F5F6F7")
                label(399,250,"本段实测结果",16,"#A1B2C0")
                label(399,287,metric,25,"#FFFFFF")
                label(399,342,detail,21,"#CCD9E3")
                label(399,436,"底盘连续场次" if p==base else "预设动作独立场次",16,"#A1B2C0")
                label(399,467,f"{max(0,t-start):.1f} / {end-start:.1f} s   ·   原速",16,"#A1B2C0")
                writer.write(cv2.cvtColor(np.asarray(scene),cv2.COLOR_RGB2BGR))
                frame_count += 1
    finally:
        writer.release()
    replay = cv2.VideoCapture(str(args.output))
    try:
        if int(replay.get(cv2.CAP_PROP_FRAME_COUNT)) != frame_count or not replay.read()[0]:
            raise RuntimeError("Encoded video verification failed")
    finally:
        replay.release()
    print(f"{frame_count} frames at 8 fps; {args.output}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("brain","base","wave","font","output"):
        p.add_argument("--"+name, type=Path, required=True)
    render(p.parse_args())
