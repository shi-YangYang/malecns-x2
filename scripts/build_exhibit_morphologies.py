#!/usr/bin/env python3
"""Build the offline lens shapes from the official, non-mirrored MaleCNS v1.0 SWCs.

Only atlas edge endpoints can be opened. Fetch just those bodies, independently
of brain initialization: .venv/bin/python scripts/build_exhibit_morphologies.py --download
Subsequent builds work offline with the cache. An existing output (or --lock)
pins each original object's generation and SHA-256. Raw SWCs stay under data/.
"""
from __future__ import annotations

import argparse
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
import hashlib
import heapq
import json
import math
from pathlib import Path
import time
from urllib.request import urlopen
from urllib.error import HTTPError

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.feather as feather

ROOT = Path(__file__).resolve().parents[1]
ATLAS_DIR = ROOT / "src/malecns_lab/exhibit/atlas_data"
PREFIX = "https://storage.googleapis.com/flyem-male-cns/v1.0/segmentation/skeletons-malecns/skeletons-swc/"
ANNOTATIONS = "body-annotations-male-cns-v1.0-minconf-0.5.feather"
SCHEMA = "malecns-x2.morphologies.v1"
# Give the most prominently featured neurons more of the drawing budget.
FEATURED = {514056, 42591, 12632, 517196, 10387}
HALF_RANGE = 511
HASH = lambda data: hashlib.sha256(data).hexdigest()


def require(ok, what):
    if not ok:
        raise ValueError(what)


def read_swc(body, cache, pinned, download):
    path = cache / f"{body}.swc"
    receipt = path.with_suffix(".json")
    if path.is_file() and receipt.is_file():
        data = path.read_bytes()
        record = json.loads(receipt.read_bytes())
    else:
        if not download:
            raise FileNotFoundError(f"{path}: supply a verified cache or run with --download")
        url = PREFIX + f"{body}.swc" + (f"?generation={pinned['gen']}" if pinned else "")
        for attempt in range(3):
            try:
                with urlopen(url, timeout=30) as response:
                    data = response.read()
                    require(hashlib.md5(data).hexdigest() == response.headers["ETag"].strip('"'),
                            f"{body}: Google Storage checksum mismatch")
                    record = dict(generation=response.headers["x-goog-generation"], sha256=HASH(data))
                break
            except HTTPError as exc:
                if exc.code < 500 and exc.code != 429 or attempt == 2:
                    raise
            except OSError:
                if attempt == 2:
                    raise
            time.sleep(attempt + 1)
        require(not pinned or (record["generation"], record["sha256"]) == (pinned["gen"], pinned["sha256"]),
                f"{body}: downloaded source differs from lock")
        path.write_bytes(data)
        receipt.write_text(json.dumps(record))
    require(record["generation"].isdigit() and HASH(data) == record["sha256"], f"{body}: invalid cache")
    require(not pinned or (record["generation"], record["sha256"]) == (pinned["gen"], pinned["sha256"]),
            f"{body}: cached source differs from lock")
    return data, record


def parse(data):
    rows = [line.split() for line in data.splitlines() if line.strip() and not line.lstrip().startswith(b"#")]
    require(rows and all(len(row) == 7 for row in rows), "invalid SWC rows")
    ids = [int(r[0]) for r in rows]
    lookup = {i: row for row, i in enumerate(ids)}
    require(len(lookup) == len(rows) and min(ids) > 0, "duplicate or invalid SWC ID")
    xyz = np.array([[float(r[2]), float(r[3]), float(r[4])] for r in rows])
    radius = np.array([float(r[5]) for r in rows])
    require(np.isfinite(xyz).all() and np.isfinite(radius).all() and radius.min() >= 0, "invalid coordinates")
    kinds = [int(r[1]) for r in rows]
    parent = [lookup[int(r[6])] if int(r[6]) != -1 else -1 for r in rows]
    children = [[] for _ in rows]
    roots = []
    for i, p in enumerate(parent):
        (roots if p == -1 else children[p]).append(i)
    queue, order = deque(roots), []
    while queue:
        i = queue.popleft()
        order.append(i)
        queue.extend(children[i])
    require(len(order) == len(rows), "SWC is not a rooted forest")
    return xyz, radius, kinds, parent, children, roots, order


def keep_arbor(xyz, parent, children, roots, order, soma, budget):
    """Retain longest genuine terminal arbors, then corners of their original paths.

    Contract degree-two runs using the largest spatial deviation from a chord.
    Every output edge spans a single path of parents in the source forest.
    Distinct source components are never connected.
    """
    n = len(parent)
    if n <= budget:
        return set(order)
    length = np.linalg.norm(xyz - xyz[np.maximum(parent, 0)], axis=1)
    distal, heavy = [0.] * n, [-1] * n
    for i in reversed(order):
        if children[i]:
            c = max(children[i], key=lambda j: distal[j] + length[j])
            heavy[i] = c
            distal[i] = distal[c] + length[c]
    subtree = set()
    def include_path(i):
        # Retain the longest continuation from this attachment and its ancestors.
        while heavy[i] >= 0:
            i = heavy[i]
        while i >= 0 and i not in subtree:
            subtree.add(i)
            i = parent[i]
    for i in roots:
        include_path(i)
    if soma is not None:
        include_path(soma)
    secondary = [i for i in order if parent[i] >= 0 and heavy[parent[i]] != i]
    secondary.sort(key=lambda j: -(distal[j] + length[j]))
    for i in secondary[:max(0, int(.37 * budget) - len(roots) - int(soma is not None))]:
        include_path(i)
    kept = {i for i in subtree if parent[i] < 0 or sum(c in subtree for c in children[i]) != 1}
    if soma is not None:
        kept.add(soma)

    chains = []
    for end in sorted(kept):
        if parent[end] < 0:
            continue
        chain = [end]
        while (p := parent[chain[-1]]) not in kept:
            chain.append(p)
        chain.append(p)
        if len(chain) > 2:
            chains.append(np.array(chain[::-1]))
    # Add bend samples until all remaining segments are visually straight or
    # this cell's vertex budget is met. Use original 3-D, not screen coordinates.
    heap = []
    tol2 = max(.0018 * np.ptp(xyz, axis=0).max(), 1.) ** 2
    def offer(c, lo, hi):
        if hi <= lo + 1:
            return
        path = chains[c]
        p = xyz[path[lo]]
        d = xyz[path[hi]] - p
        pts = xyz[path[lo+1:hi]] - p
        denom = d @ d
        if denom > 0:
            pts = pts - np.clip((pts @ d) / denom, 0., 1.)[:, None] * d
        ds = np.einsum("ij,ij->i", pts, pts)
        ix = int(ds.argmax())
        if ds[ix] > tol2:
            heapq.heappush(heap, (-ds[ix], c, lo, hi, lo+1+ix))
    for i, ch in enumerate(chains):
        offer(i, 0, len(ch)-1)
    while heap and len(kept) < budget:
        _, c, lo, hi, ix = heapq.heappop(heap)
        kept.add(int(chains[c][ix]))
        offer(c, lo, ix)
        offer(c, ix, hi)
    return kept


def compact(data, ann, featured):
    xyz, radius, kinds, parent, children, roots, order = parse(data)
    explicit = [i for i, k in enumerate(kinds) if k == 1]  # SWC soma designation, not the root label
    soma = max(explicit, key=radius.__getitem__) if explicit else None
    if soma is None and ann["somaLocation"] is not None:
        distances = np.linalg.norm(xyz - ann["somaLocation"], axis=1)
        nearest = int(distances.argmin())
        if distances[nearest] <= radius[nearest]:
            soma = nearest
    lo, hi = xyz.min(axis=0), xyz.max(axis=0)
    origin = (lo + hi) * .5
    step = max(float((hi-lo).max()) / (2 * HALF_RANGE), 1e-6)
    budget = 2600 if featured else min(450, round(42 + 3.85 * math.sqrt(len(order))))
    kept = keep_arbor(xyz, parent, children, roots, order, soma, budget)
    selected = [i for i in order if i in kept]
    new = {i: j for j, i in enumerate(selected)}
    # nearest previously selected ancestor, preserving a forest's topology
    ancestor, out = [-1]*len(parent), []
    coord = np.rint((xyz[selected]-origin) / step).astype(int).tolist()
    for i in order:
        p = ancestor[parent[i]] if parent[i] >= 0 else -1
        if i in new:
            out.extend((*coord[new[i]], p))
            ancestor[i] = new[i]
        else:
            ancestor[i] = p
    result = dict(p=out, r=np.rint(radius[selected] / step).astype(int).tolist(), origin=origin.tolist(),
                  step=step, source_nodes=len(order))
    if soma is not None:
        result["s"] = new[soma]
    for field in ("type", "superclass", "class"):
        if ann[field]:
            result[field] = ann[field]
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--atlas", type=Path, default=ATLAS_DIR / "atlas.json")
    ap.add_argument("--annotations", type=Path, default=ROOT / "data/malecns_v1" / ANNOTATIONS)
    ap.add_argument("--cache-dir", type=Path, default=ROOT / "data/malecns_v1/exhibit-swc-v1.0")
    ap.add_argument("--out", type=Path, default=ATLAS_DIR / "morphologies.json")
    ap.add_argument("--lock", type=Path, help="prior morphologies.json; otherwise reuse --out if it exists")
    ap.add_argument("--download", action="store_true", help="fetch only missing SWCs for selectable atlas bodies")
    a = ap.parse_args()
    atlasbytes = a.atlas.read_bytes()
    atlas = json.loads(atlasbytes)
    lock_path = a.lock or (a.out if a.out.exists() else None)
    lock = json.loads(lock_path.read_bytes()) if lock_path else {}
    require(not lock or (lock["schema"] == SCHEMA and lock["graph_sha256"] == atlas["graph_sha256"] and
                         lock["source"]["atlas_sha256"] == HASH(atlasbytes)), "source lock is for another atlas")
    rows = atlas["nodes"]
    degree = Counter(rows[i][0] for e in atlas["edges"] for i in e[:2])
    ids = sorted(degree)
    annotations = atlas["sampling"]["annotation"]
    require(HASH(a.annotations.read_bytes()) == annotations["sha256"], "wrong annotation version")
    cols = ["bodyId", "type", "superclass", "class", "somaLocation"]
    table = feather.read_table(a.annotations, columns=cols)
    lookup = set(ids)
    table = table.filter(pc.is_in(table["bodyId"], pa.array(ids)))
    anns = {row["bodyId"]: row for row in table.to_pylist()}
    require(lookup == set(anns) and (not lock or set(lock["cells"]) == set(map(str, ids))), "missing body IDs")
    a.cache_dir.mkdir(parents=True, exist_ok=True)
    def read(i):
        return read_swc(i, a.cache_dir, lock.get("cells", {}).get(str(i)), a.download)
    featured = FEATURED | set(sorted(ids, key=lambda i: (-degree[i], i))[:6])
    cells = {}
    # Threads only do I/O. Geometry and dictionary order are deterministic.
    with ThreadPoolExecutor(max_workers=12) as pool:
        for i, (data, record) in zip(ids, pool.map(read, ids)):
            try:
                shape = compact(data, anns[i], i in featured)
            except (KeyError, ValueError) as e:
                raise ValueError(f"invalid SWC for body {i}: {e}") from e
            cells[str(i)] = dict(**shape, gen=record["generation"], sha256=record["sha256"])
    package = dict(schema=SCHEMA, graph_sha256=atlas["graph_sha256"],
                   source=dict(dataset="MaleCNS v1.0", landing="https://male-cns.janelia.org/download/",
                               creators=atlas["attribution"]["creators"], license="CC BY 4.0",
                               license_url="https://creativecommons.org/licenses/by/4.0/",
                               swc_prefix=PREFIX, swc_filename="{bodyId}.swc?generation={gen}",
                               atlas_sha256=HASH(atlasbytes), annotation_url=annotations["url"],
                               annotation_sha256=annotations["sha256"],
                               coordinates="Original non-mirrored EM voxels (8 nm isotropic), raw = origin + step * xyz.",
                               fields="p: [x,y,z,parentIndex] in local quantized units; parent -1 means SWC root, not soma. "
                                      "r: source SWC radii in the same units. s (optional): SWC type 1 or nearest source "
                                      "node whose reported radius contains the official somaLocation. "
                                      "type/superclass/class: original annotations for the same bodyId.",
                               changes="Quantized centerlines and radii; smaller branches pruned and paths simplified for display. "
                                       "Every edge follows a parent chain from the original SWC. This is structure, not measured activity."),
                   cells=cells)
    # The optional whole-CNS extension has its own locked sources and is bound
    # to these exact atlas bytes. Rebuilding base portraits must not drop it.
    if "overview" in lock:
        overview = lock["overview"]
        require(overview["graph_sha256"] == atlas["graph_sha256"] and
                overview["atlas_sha256"] == HASH(atlasbytes), "CNS overview is for another atlas")
        package["overview"] = overview
    a.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = a.out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(package, separators=(",", ":"), ensure_ascii=False, allow_nan=False)+"\n")
    tmp.replace(a.out)
    print(f"{len(cells)}/{len(ids)} bodies; {sum(len(x['r']) for x in cells.values()):,} display nodes; {a.out.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
