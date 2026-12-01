#!/usr/bin/env python3
"""Explicit live development input; no saved recordings and no network service."""
import sys
import sounddevice as sd

with sd.RawInputStream(samplerate=16000,channels=1,dtype='int16',blocksize=1280) as stream:
    while True:
        buf,overflow=stream.read(1280)
        sys.stdout.buffer.write(b'\0'*2560 if overflow else buf)
        sys.stdout.buffer.flush()
