#!/usr/bin/env python3
"""Build the small, offline exhibit atlas from an initialized MaleCNS v1.0 checkout.

Background = actual somata of a deterministic sample of brain neurons. Each
visual input/readout neuron gets an actual soma coordinate, or (if absent)
one observed synaptic site in a bounded sample of the pinned syn-points table.
No neuron is assigned an invented location. Full CNS dynamics are unaffected.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.feather as feather
import pyarrow.ipc as ipc

from malecns_lab.brain.reference import load_reference

ROOT = Path(__file__).resolve().parents[1]
ATLAS_DIR = ROOT / "src/malecns_lab/exhibit/atlas_data"
ANN = "body-annotations-male-cns-v1.0-minconf-0.5.feather"
SYN = "syn-points-male-cns-v1.0-minconf-0.5.feather"
GROUPS = ["central", "optic", "projection", "R16_L", "R16_R", "L1L2_L", "L1L2_R"]
SEED = 7919
BATCHES = 97


def read(path):
    return json.loads(path.read_text())


def demand(condition, text):
    if not condition:
        raise ValueError(text)


def releases(manifest):
    return {Path(r["name"]).name: r for r in manifest["files"]}


def sample_sites(path, targets):
    """One reproducible, real site per matching ID; read only four numeric columns."""
    best = {}
    sample_hash = hashlib.sha256()
    rng = np.random.default_rng(SEED)
    target = np.asarray(sorted(targets), dtype=np.int64)
    with pa.memory_map(str(path)) as fd:
        schema = ipc.open_file(fd).schema
        columns = ("body", "x", "y", "z")
        included = [schema.get_field_index(name) for name in columns]
        demand(min(included) >= 0, "Missing synaptic point or body column")
        file = ipc.open_file(fd, options=ipc.IpcReadOptions(included_fields=included))
        # Midpoint of each equal-width stratum. Sample across the whole volume,
        # not the first pages of a spatially sorted file.
        n = file.num_record_batches
        batches = (((np.arange(BATCHES)*2+1) * n) // (BATCHES*2)).tolist()
        for index in batches:
            batch = file.get_batch(index)
            # Bind precisely the bytes we actually used; not a new 13-GB full-file hash.
            sample_hash.update(np.asarray([index, len(batch)], dtype="<i8").tobytes())
            body, x, y, z = [batch[name].to_numpy(zero_copy_only=False) for name in columns]
            for values, dtype in zip((body, x, y, z), ("<i8", "<i4", "<i4", "<i4")):
                sample_hash.update(np.asarray(values, dtype=dtype).tobytes())
            selected = np.flatnonzero(np.isin(body, target, kind="sort"))
            if not len(selected):
                continue
            # A random ordering with a fixed seed spreads the selected anchors
            # across the sampled sections. Store row addresses for independent lookup.
            ids = body[selected]
            rank = rng.random(len(selected))
            ordered = np.lexsort((rank, ids))
            first = ordered[np.r_[True, np.diff(ids[ordered]) != 0]]
            for k in first:
                i, key, score = int(selected[k]), int(ids[k]), float(rank[k])
                if key not in best or score < best[key][0]:
                    best[key] = (score, [int(x[i]), int(y[i]), int(z[i])], index, i)
    return best, {"ipc_record_batches": n, "selected": batches, "columns": list(columns),
                  "selected_columns_sha256": sample_hash.hexdigest()}


def build(reference, data_dir, manifest_path):
    graph = load_reference(reference)
    refs = graph.meta["provenance"]
    manifest = read(manifest_path)
    pins = releases(manifest)
    receipt = read(data_dir/"download_manifest.json")
    demand(receipt.get("download_complete") and receipt["dataset"] == manifest["dataset"],
           "Initialize the pinned MaleCNS release before exporting")
    local = releases(receipt)
    for name in (ANN, SYN):
        source = refs["sources"][name]
        demand(all(pins[name][k] == local[name][k] == source[k] for k in ("md5Hash", "generation", "size"))
               and local[name].get("verified_md5") == pins[name]["md5Hash"]
               and (data_dir/name).stat().st_size == pins[name]["size"], f"Unverified release file: {name}")
    digest = hashlib.sha256((data_dir/ANN).read_bytes()).hexdigest()
    demand(digest == refs["sources"][ANN]["sha256"], "Annotation file differs from the graph provenance")
    a = feather.read_table(data_dir/ANN, columns=["bodyId", "somaLocation"])
    somas = dict(zip(a["bodyId"].to_pylist(), a["somaLocation"].to_pylist()))
    ids = graph.body_ids
    demand(all(int(k) in somas for k in ids) and int(ids.max()) < 2**53, "Invalid/unmappable reference ID")
    rng = np.random.default_rng(SEED)
    group = {}
    for name in ("R16_L", "R16_R"):
        group.update({int(i): GROUPS.index(name) for i in ids[graph.group(name)]})
    readout = np.isin(graph.types, ("L1", "L2"))
    for side in ("L", "R"):
        indices = np.flatnonzero(readout & (graph.annotations["somaSide"] == side))
        group.update({int(i): GROUPS.index("L1L2_"+side) for i in ids[indices]})
    need = [i for i in group if somas[i] is None]
    sites, sample_info = sample_sites(data_dir/SYN, need)

    # rows: [bodyId, x, y, z, group]; a synaptic anchor additionally has [batch,row].
    by_body = {}
    totals = {}
    for i,g in group.items():
        totals[GROUPS[g]] = totals.get(GROUPS[g], 0)+1
        if somas[i] is not None:
            by_body[i] = [i, *somas[i], g]
        elif i in sites:
            _, xyz, batch, row = sites[i]
            by_body[i] = [i, *xyz, g, batch, row]
    # Brain somata only; deliberate even coverage of central brain and optic lobes.
    # Omitted VNC/other classes remain in the full model and in whole-network counts.
    background = [(("cb_intrinsic",), 0, 2200), (("ol_intrinsic",), 1, 3200),
                  (("visual_projection", "visual_centrifugal"), 2, 420)]
    for superclasses, g, size in background:
        available = [int(i) for i in ids[np.isin(graph.superclass, superclasses)]
                     if int(i) not in group and somas[int(i)] is not None]
        for value in rng.choice(available, min(size,len(available)), replace=False):
            i = int(value); by_body[i] = [i, *somas[i], g]
    nodes = [by_body[i] for i in sorted(by_body)]
    sample_ids = np.asarray([p[0] for p in nodes])
    local_id = np.full(graph.n, -1, dtype=np.int32)
    node_indices = np.searchsorted(ids,sample_ids)
    local_id[node_indices] = np.arange(len(nodes))
    pool = [[], []]
    weights = graph.weights
    for p,i in enumerate(node_indices):
        lo, hi = weights.indptr[i:i+2]
        target = local_id[weights.indices[lo:hi]]; values = weights.data[lo:hi]
        k = np.flatnonzero((target >= 0) & (target != p) & (np.abs(values) >= 3))
        if not len(k):
            continue
        # At most two real outgoing pairs per visible neuron before sampling.
        for pos in rng.choice(k, min(2,len(k)), replace=False):
            j = int(target[pos])
            sensory = (nodes[p][4],nodes[j][4]) in {(3,5),(4,6)}
            pool[int(sensory)].append([p,j,int(values[pos])])
    edges = [a[int(i)] for a,limit in zip(pool,(720,180)) for i in rng.choice(len(a), min(len(a),limit), replace=False)]
    xyz = np.asarray([row[1:4] for row in nodes],dtype=np.int32)
    elem = lambda name: {k:pins[name][k] for k in ("url","generation","size","md5Hash")}
    return {
        "schema":"malecns-x2.live-atlas.v1", "graph_sha256":refs["graph_sha256"],
        "source_id":graph.meta["source_id"], "reference_neurons":graph.n, "groups":GROUPS,
        "group_sizes":totals, "group_located":{g:sum(1 for p in nodes if GROUPS[p[4]]==g) for g in totals},
        "bounds":[xyz.min(axis=0).tolist(),xyz.max(axis=0).tolist()],
        "row_fields":["bodyId","source_x","source_y","source_z","group_index","optional_syn_batch","optional_syn_row"],
        "edge_fields":["display_pre_index","display_post_index","signed_reference_weight"],
        "geometry":"Downsampled brain somata and one anchored location per located visual-group neuron. Rows with no syn address use somaLocation. Structural edges are straight representative links, not measured signal paths or reconstructed axons.",
        "attribution":{"dataset":"MaleCNS v1.0","creators":"HHMI Janelia FlyEM, University of Cambridge, MRC Laboratory of Molecular Biology, Google Research and collaborators",
                       "source":manifest["source_page"],"license":"CC BY 4.0","license_url":"https://creativecommons.org/licenses/by/4.0/",
                       "changes":"Selected brain and visual neuron coordinates and model edges; projected, colored and downsampled for display."},
        "sampling":{"seed":SEED,"annotation":{**elem(ANN),"sha256":digest},"syn_points":{**elem(SYN),**sample_info},
                    "background":"Reference cb_intrinsic, ol_intrinsic, visual_projection and visual_centrifugal neurons with official somaLocation. Visual groups selected separately."},
        "nodes":nodes,"edges":edges,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--reference", type=Path, default=ROOT/"data/malecns_v2/full_reference.npz")
    p.add_argument("--data-dir", type=Path, default=ROOT/"data/malecns_v1")
    p.add_argument("--manifest", type=Path, default=ROOT/"assets/malecns-v1/upstream-manifest.json")
    p.add_argument("--output", type=Path, default=ATLAS_DIR/"atlas.json")
    args = p.parse_args()
    atlas = build(args.reference, args.data_dir, args.manifest)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(atlas, ensure_ascii=False, separators=(",",":"),allow_nan=False)+"\n")
    print(f"{len(atlas['nodes']):,} anchored cells / {len(atlas['edges'])} structural pairs. Visual coverage:",atlas['group_located'])


if __name__ == "__main__":
    main()
