"""Install only the Chinese INT8 wake weights. Voice inference itself never downloads files."""
import argparse
import hashlib
from pathlib import Path
from shutil import copyfileobj
import tarfile
import tempfile
from urllib.request import urlopen

NAME = 'sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01'
URL = f'https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/{NAME}.tar.bz2'
SHA = 'b2f7c89690dc8ce4c6ed6afeab7cd800c36ad1421fb6b6302b4a4b194cf7f35f'
FILES = {'tokens.txt': '72316508d9119696145abc6f1f8cdc46287535c34e5ce7e595f845cb1499cf2e',
         'encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx': 'dd784973fc9d2fabb3b800d6dcd20fc3b0ca84f8e2415afe54b032878e447f4d',
         'decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx': 'ed83454004d5bd16d831eaf00adcd181ed7734886aab6ef440f3ffa5aa3cfe3b',
         'joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx': 'f79760052b87239e325f0567c752ad3130b30d92effb847d4307743c20c59a24',
         'README.md': 'dd0ec68b5d9ee736f016fc982078bd3cdbccc69057e9910bdd45580992d13367'}


def checked(directory):
    return all((directory / f).is_file() and hashlib.sha256((directory / f).read_bytes()).hexdigest() == h
               for f, h in FILES.items())


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, default=Path('data/voice/kws-zh'))
    p.add_argument('--archive', type=Path, help='use an already downloaded release (no network)')
    args = p.parse_args()
    dst = args.output.resolve()
    if dst.exists():
        if not checked(dst):
            raise SystemExit(f'Wake model does not match release; preserved existing files: {dst}')
        print(f'Wake model ready: {dst}')
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
        root = Path(tmp)
        src = args.archive
        if not src:
            src = root / 'release.tar.bz2'
            with urlopen(URL, timeout=60) as inp, src.open('wb') as out:
                copyfileobj(inp, out)
        if hashlib.sha256(src.read_bytes()).hexdigest() != SHA:
            raise SystemExit('Wake release checksum mismatch')
        stage = root / 'weights'
        stage.mkdir()
        with tarfile.open(src, 'r:bz2') as archive:
            for name in FILES:
                member = archive.getmember(f'{NAME}/{name}')
                if not member.isfile(): raise ValueError('invalid model member')
                with archive.extractfile(member) as a, (stage / name).open('wb') as b:
                    copyfileobj(a, b)
        if not checked(stage): raise SystemExit('Wake weights checksum mismatch')
        stage.rename(dst)
    print(f'Wake model ready: {dst}')


if __name__ == '__main__':
    main()
