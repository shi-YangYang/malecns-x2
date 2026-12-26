"""Stage complete project-owned receiver and face payloads for the venue host kit."""
import argparse
import hashlib
from pathlib import Path
import shutil

from pc3_face_skin import BUTTON_KEYS, PRIVATE, SOCIAL

ROOT = Path(__file__).resolve().parents[1]


def stage(destination):
    dest = Path(destination)
    dest.mkdir(parents=True, exist_ok=False)
    def copy(role, path):
        target = dest/role/path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT/path, target)

    # The existing PC2 service mounts these sources read-only. No SDK, registration,
    # passwords, state directory or pairing certificates travel with an update.
    for path in sorted((ROOT/'src/malecns_lab').rglob('*')):
        if path.suffix in ('.py','.json','.txt') and path.is_file() and '__pycache__' not in path.parts:
            copy('pc2', path.relative_to(ROOT))
    for path in ('scripts/pc2_service.py','scripts/pc2_verify_publishers.py','scripts/real_x2.py',
                 'deploy/pc2-receiver-entrypoint.sh','deploy/install-pc2-autostart.sh',
                 'deploy/malecns-pc2-receiver.service','deploy/install-pc2-witness.sh',
                 'deploy/pc2_link_watch.py','deploy/malecns-pc2-link-watch.service','deploy/install-pc2-link-watch.sh',
                 'deploy/malecns-pc2-witness.service','deploy/soc0_readonly_probe.py','scripts/commission_pc2_witness.py'):
        copy('pc2',path)
    for path in ('deploy/pc3-face-theme','scripts/pc3_face_skin.py'):
        copy('pc3',path)
    # Explicit requirements: a missing asset must fail the build, not yield a half-working kit.
    films={f'assets/head-screen/system/{pose}.mp4' for pose,_,_ in SOCIAL.values()}
    films.update(f'frontend/public/faces/{name}.mp4' for name in BUTTON_KEYS)
    films.update(source for source,_,_ in PRIVATE.values())
    for path in sorted(films): copy('pc3',path)
    for name in BUTTON_KEYS:
        if not (ROOT/'frontend/public/faces'/f'{name}.png').is_file():
            raise FileNotFoundError(f'Missing control preview: {name}')
    files=sorted(p for p in dest.rglob('*') if p.is_file())
    (dest/'SHA256SUMS').write_text(''.join(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(dest).as_posix()}\n' for p in files))
    return dest


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination',type=Path)
    print(stage(parser.parse_args().destination))
