#!/usr/bin/env python3
"""Build Pip's single-voice pack from the verified local sherpa-onnx release."""
import argparse
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from malecns_lab.exhibit.speech import KOKORO_PROFILE, digest
from malecns_lab.exhibit.speech_kokoro import SOURCE_STYLES, VECTOR_SHA, VOICE_BYTES

ARCHIVE_SHA = "259c9c8bc906d6078e4e0570421885dabb68b539c2f970fcbb890a58eeaf3e9c"
RELEASE = "kokoro-int8-multi-lang-v1_1"


def single_speaker_metadata(model):
    # Project just ONNX ModelProto.metadata_props (field 14). Protobuf retains
    # unknown fields, including the unchanged graph and its quantized tensors.
    # The pack builder needs protobuf, not the training/ONNX Python stack.
    from google.protobuf import descriptor_pb2, descriptor_pool, message_factory, text_format

    schema = text_format.Parse('''name: "kokoro_metadata.proto"
      message_type { name: "Entry"
        field { name:"key" number:1 label:LABEL_OPTIONAL type:TYPE_STRING }
        field { name:"value" number:2 label:LABEL_OPTIONAL type:TYPE_STRING } }
      message_type { name:"Model"
        field { name:"metadata_props" number:14 label:LABEL_REPEATED type:TYPE_MESSAGE type_name:".Entry" } }
    ''', descriptor_pb2.FileDescriptorProto())
    desc = descriptor_pool.DescriptorPool().Add(schema).message_types_by_name["Model"]
    data = message_factory.GetMessageClass(desc).FromString(model.read_bytes())
    tags = {e.key: e for e in data.metadata_props}
    names = tags["speaker_names"].value.split(",")
    if tags["n_speakers"].value != "103" or any(names[sid] != name for sid, name, _ in SOURCE_STYLES):
        raise ValueError("ONNX 音色表与官方来源不符")
    for key, value in (("n_speakers", "1"), ("speaker_names", KOKORO_PROFILE),
                       ("speaker2id", f"{KOKORO_PROFILE}->0"), ("id2speaker", f"0->{KOKORO_PROFILE}")):
        tags[key].value = value
    model.write_bytes(data.SerializeToString())


def build(archive, dest):
    import numpy as np

    if dest.exists():
        raise SystemExit(f"输出已存在：{dest}")
    if digest(archive) != ARCHIVE_SHA:
        raise SystemExit("压缩包校验不符，请选择官方 kokoro-int8-multi-lang-v1_1.tar.bz2")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        with tarfile.open(archive, "r:bz2") as t:
            t.extractall(tmp, filter="data")
        pack = Path(tmp) / RELEASE
        bank = pack / "voices.bin"
        vector = pack / f"{KOKORO_PROFILE}.bin"
        with bank.open("rb") as stream:
            styles = []
            for sid, _, weight in SOURCE_STYLES:
                stream.seek(sid * VOICE_BYTES)
                styles.append(np.frombuffer(stream.read(VOICE_BYTES), dtype="<f4") * np.float32(weight))
        vector.write_bytes(sum(styles).astype("<f4").tobytes())
        if digest(vector) != VECTOR_SHA:
            raise SystemExit("音色向量校验不符")
        single_speaker_metadata(pack / "model.int8.onnx")
        bank.unlink()
        # sherpa-onnx 2 uses the bundled Chinese/English lexicons instead.
        for directory in ("dict", "espeak-ng-data"):
            shutil.rmtree(pack / directory)
        (pack / "lexicon-gb-en.txt").unlink()  # This exhibit uses the US English lexicon.
        pack.rename(dest)
    print(dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "data/voice/pip-toon-b-v1")
    args = parser.parse_args()
    build(args.archive, args.output)
