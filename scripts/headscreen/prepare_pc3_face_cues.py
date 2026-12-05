"""Stage the release-tracked expression WAVs with the names used by PC3 PlayAudioFile."""
from pathlib import Path
import argparse
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from malecns_lab.exhibit.speech import BUNDLED_CLIPS, LOCAL_CLIPS, available_cue
from malecns_lab.exhibit.media import FACES


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    dest = parser.parse_args().destination
    dest.mkdir(parents=True, exist_ok=True)
    for face in FACES:
        clip = available_cue(ROOT / LOCAL_CLIPS, face, bundled=ROOT / BUNDLED_CLIPS)
        shutil.copyfile(clip, dest / (face + ".wav"))


if __name__ == "__main__":
    main()
