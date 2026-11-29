#!/usr/bin/env python3
"""Build the offline CNS overview from MaleCNS major-compartment meshes and real VNC cells.

Run after building the base atlas/morphologies. First run: --download; subsequent
runs use the verified ROI/SWC cache. This changes display assets only.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
from urllib.request import urlopen

import numpy as np
import pyarrow.feather as feather

from build_exhibit_morphologies import ANNOTATIONS, compact, read_swc, require
from malecns_lab.brain.reference import load_reference

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://storage.googleapis.com/flyem-male-cns/rois/malecns-major-compartments-v2/mesh/"
SHELLS = {  # properties of segments 1–5 in the official v1.0 Neuroglancer scene
    "central": ("CentralBrain", "1758224769291539", "b8607e77e907284661cd422d11e9c8c1be777c4871f987ce9e24c4c2856738fb"),
    "left": ("Optic(L)", "1758224769302004", "5d5994f520d2efc52a61a88fa90a48884d3dc370dcb50e2460a2841ee70e4abd"),
    "right": ("Optic(R)", "1758224769294697", "b6e9e3265ed08db6633c6285f1b3ced53919b6dfb874d32d330f07d70560f2a6"),
    "neck": ("CV", "1758224769295192", "56b151961b2f1472636314d6bd70f217a71b86a39873aa224d4526ace19042b1"),
    "vnc": ("VNC", "1758224769300146", "0c8d98fac2b214c299944a76e72f3ecff056988aa99602663ebda1271a12dd35"),
}
NEUROPILS = {
    "central": ("fullbrain-major-shells", "CB", "1758224604453663", "65cb8de1176b699d292dd60628bee2fe4365af9640e0876dca3d172134ceb5f4"),
    "left": ("fullbrain-major-shells", "OL(L)", "1758224604442675", "32734b5d6c7f86eeef1c1d13bbc454b28ad8c827af94fd50421aca631789b58e"),
    "right": ("fullbrain-major-shells", "OL(R)", "1758224604455273", "9732a316bbdb528d23be0db8afd677d7b8c80e3a1bc700c41325896646c80390"),
    "vnc": ("vnc-neuropil-shell-v2", "vnc-neuropil-shell", "1774299606815582", "bed9861f456bf747ef7e93c38c756ac42c9c11f0a10b30b646d78512edb5e56e"),
}
SEED = 21083
digest = lambda data: hashlib.sha256(data).hexdigest()


def clustered(vertices, faces, spacing):
    """Collapse vertices in the same spatial bin; never manufacture bridging faces."""
    bins = np.floor((vertices - vertices.min(axis=0)) / spacing).astype(np.int64)
    keys = (bins[:, 0] * (bins[:, 1].max() + 1) + bins[:, 1]) * (bins[:, 2].max() + 1) + bins[:, 2]
    _, index, count = np.unique(keys, return_inverse=True, return_counts=True)
    v = np.column_stack([np.bincount(index, weights=vertices[:, k]) / count for k in range(3)])
    f = index[faces]
    f = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 2] != f[:, 0])]
    _, unique = np.unique(np.sort(f, axis=1), axis=0, return_index=True)
    f = f[unique]
    used, flat = np.unique(f, return_inverse=True)
    v, f = np.rint(v[used]).astype(np.int32), flat.reshape(-1, 3)
    require(len(v) >= 4 and len(f) >= 4, "empty ROI mesh")
    return {"v": v.ravel().tolist(), "f": f.ravel().tolist()}


def shell(name, cache, download, *, neuropil=False):
    if neuropil:
        source, label, gen, sha = NEUROPILS[name]
        prefix = "https://storage.googleapis.com/flyem-male-cns/rois/" + source + "/mesh/"
    else:
        label, gen, sha = SHELLS[name]
        prefix = BASE
    url = prefix + label + ".ngmesh?generation=" + gen
    file = cache / (("" if neuropil else "major-") + name + ".ngmesh")
    if file.is_file():
        raw = file.read_bytes()
    else:
        require(download, f"Missing {file}; use --download")
        with urlopen(url, timeout=45) as r:
            raw = r.read()
            require(r.headers.get("x-goog-generation") == gen and digest(raw) == sha, "ROI source mismatch")
        file.write_bytes(raw)
    require(digest(raw) == sha, f"{name}: corrupt ROI source")
    n = int(np.frombuffer(raw, "<u4", 1)[0])
    # Legacy ngmesh vertices are nanometres. SWCs, somata and atlas points use 8 nm voxels.
    v = np.frombuffer(raw, "<f4", 3*n, 4).reshape(-1, 3) / 8
    f = np.frombuffer(raw, "<u4", offset=4 + 12*n).reshape(-1, 3)
    require(np.isfinite(v).all() and f.max() < n, "bad ROI indices")
    step = {"neck": 580, "vnc": 1050, "central": 960}.get(name, 950)
    return dict(**clustered(v, f, step*(1.9 if not neuropil and name!="neck" else 1)), low=clustered(v, f, step*4.2), source=dict(
        segment=label, url=url, sha256=sha, vertices=n, faces=len(f)))


def vnc_sample(graph, table):
    """Stratify real somata along the cord; select actual edges across its length."""
    anns = {r["bodyId"]:r for r in table.to_pylist() if r["superclass"] in ("vnc_intrinsic","vnc_motor") and r["somaLocation"] is not None}
    rng = np.random.default_rng(SEED)
    cells = sorted(set(anns).intersection(map(int,graph.body_ids)), key=lambda i:(anns[i]["somaLocation"][2], i))
    ids = sorted(int(i) for block in np.array_split(cells, 8) for i in rng.choice(block, min(112,len(block)),replace=False))
    ix = np.searchsorted(graph.body_ids, ids)
    # The reference is CSC: column = presynaptic neuron, row = postsynaptic.
    pairs = graph.weights[ix,:][:,ix].tocoo()
    real = sorted(([int(a),int(b),int(w)] for a,b,w in zip(pairs.col,pairs.row,pairs.data) if a!=b and abs(int(w))>=3),
                  key=lambda e:(-abs(e[2]),ids[e[0]],ids[e[1]]))
    z = np.array([anns[i]["somaLocation"][2] for i in ids])
    bins = np.quantile(z, np.linspace(0,1,9)[1:-1])
    chosen = set()
    for band in range(8):
        edges = [e for e in real if int(np.searchsorted(bins, (z[e[0]]+z[e[1]])/2))==band]
        for a,b,_ in edges[:5]: chosen.update((a,b))
    edges = [e for e in real if e[0] in chosen and e[1] in chosen]
    endpoints = sorted(ids[k] for k in chosen)
    require(len(edges) >= 16 and len(endpoints)>=12, "insufficient connected VNC cells")
    return [[i,*anns[i]["somaLocation"],7] for i in ids], edges, {i:anns[i] for i in endpoints}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="initialized project with the pinned reference and annotations")
    parser.add_argument("--output", type=Path, help="existing morphology package to extend")
    parser.add_argument("--download", action="store_true", help="fetch missing, versioned ROI meshes and selected SWCs")
    args=parser.parse_args()
    root=args.root.resolve(); atlas_dir=root/"src/malecns_lab/exhibit/atlas_data"; dst=args.output or atlas_dir/"morphologies.json"
    data=root/"data/malecns_v1"; cache=data/"exhibit-cns-shells";cache.mkdir(exist_ok=True)
    swc=cache/"swc";swc.mkdir(exist_ok=True)
    atlasbytes=(atlas_dir/"atlas.json").read_bytes(); atlas=json.loads(atlasbytes); pack=json.loads(dst.read_bytes())
    graph=load_reference(root/"data/malecns_v2/full_reference.npz")
    require(graph.meta["provenance"]["graph_sha256"]==pack["graph_sha256"]==atlas["graph_sha256"] and
            pack["source"]["atlas_sha256"]==digest(atlasbytes), "mismatched atlas/reference")
    require(digest((data/ANNOTATIONS).read_bytes())==atlas["sampling"]["annotation"]["sha256"],"annotation version mismatch")
    table=feather.read_table(data/ANNOTATIONS,columns=["bodyId","type","superclass","class","somaLocation"])
    nodes,edges,anns=vnc_sample(graph,table)
    require(not set(r[0] for r in nodes).intersection(r[0] for r in atlas["nodes"]),"duplicate atlas neuron")
    old=pack.get("overview",{}).get("cells",{})
    require(not old or set(old)==set(map(str,anns)), "VNC SWC source lock no longer matches selection")
    def form(i):
        raw,rec=read_swc(i,swc,old.get(str(i)),args.download)
        return str(i),dict(**compact(raw,anns[i],False),gen=rec["generation"],sha256=rec["sha256"])
    with ThreadPoolExecutor(max_workers=8) as t: cells=dict(t.map(form, sorted(anns)))
    shells={k:shell(k,cache,args.download) for k in SHELLS}
    for k in NEUROPILS:
        # Inner neuropil shows lobes and segmental structure. Outer tissue is
        # contextual only; both official meshes use the same unwarped specimen.
        shells[k]["neuropil"]=shell(k,cache,args.download,neuropil=True)
    pack["overview"] = dict(schema="malecns-x2.cns-overview.v1",graph_sha256=atlas["graph_sha256"],
        atlas_sha256=digest(atlasbytes),source=dict(scene="https://male-cns.janelia.org/explore/",
        license=atlas["attribution"]["license"],creators=atlas["attribution"]["creators"],seed=SEED,
        coordinates="8 nm specimen voxels; no atlas warping. ROI surfaces spatially clustered at two display resolutions.",
        nodes="Sample of VNC intrinsic and motor neuron somata; group 7. Local directed edge indices, signed reference weights.",
        skeletons=pack["source"]["swc_prefix"]),shells=shells,nodes=nodes,edges=edges,cells=cells,
        vnc_spike_ids=graph.body_ids[np.isin(graph.superclass,("vnc_intrinsic","vnc_motor"))].tolist())
    tmp=dst.with_suffix(".json.tmp");tmp.write_text(json.dumps(pack,ensure_ascii=False,allow_nan=False,separators=(",",":"))+"\n");tmp.replace(dst)
    print(f"{len(shells)} compartments + {len(NEUROPILS)} neuropil surfaces; "
          f"{len(nodes)} VNC somata, {len(edges)} real directed edges, {len(cells)} SWC skeletons.")


if __name__ == "__main__":
    main()
