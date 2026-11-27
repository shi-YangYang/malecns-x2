"""Check the SDK allowlist without ROS; X2_SIM_PACKAGES optionally verifies the private assets."""
import csv
import hashlib
import html
import json
import os
from pathlib import Path
import re
import unittest
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
CATALOG = json.loads((ROOT / "src/malecns_lab/exhibit/catalog.json").read_text(encoding="utf-8"))


def document_rows(path):
    # Only this specific table is a supported motion+area list. Header enums are not.
    text = path.read_text(encoding="utf-8")
    table = re.search(r'<table\b[^>]*id="tbl-preset-motion".*?</table>', text, re.S)[0]
    for row in re.findall(r'<tr\b[^>]*>.*?</tr>', table, re.S):
        cells = [html.unescape(re.sub(r"<[^>]+>", "", c)).strip()
                 for c in re.findall(r'<td\b[^>]*>(.*?)</td>', row, re.S)]
        if cells:
            yield cells[0], int(cells[1]), int(cells[2])


class PresetCatalog(unittest.TestCase):
    def test_list_matches_the_bundled_sdk_table_exactly(self):
        source, base, presets = (CATALOG[k] for k in ("source", "base", "presets"))
        manual = ROOT / source["sdk_document"]
        self.assertEqual(hashlib.sha256(manual.read_bytes()).hexdigest(), source["document_versions"]["1.0.0"])
        self.assertEqual([(p["label"], p["motion"], p["area"]) for p in presets], list(document_rows(manual)))
        self.assertEqual([p["key"] for p in base if not p.get("diagnostic")], ["forward", "left", "right", "backward"])
        self.assertEqual([p["key"] for p in base if p.get("diagnostic")], ["idle"])
        self.assertEqual(len({p["key"] for p in base + presets}), len(base) + len(presets))
        self.assertEqual([(p["motion"], p["area"]) for p in presets if p["key"] == "wave"], [(1002, 2)])
        for p in presets:
            with self.subTest(action=p["label"]):
                self.assertRegex(p["asset"], r"^[A-Za-z0-9_]+\.csv$")
                self.assertRegex(p["sha256"], r"^[0-9a-f]{64}$")
                self.assertGreater(p["duration_ms"], 0)
                self.assertTrue(p["feedback"])

    @unittest.skipUnless(os.environ.get("X2_SIM_PACKAGES"), "no local official MC/MuJoCo package tree")
    def test_assets_and_joint_references(self):
        packages = Path(os.environ["X2_SIM_PACKAGES"])
        source = CATALOG["source"]
        def local(key):
            return packages / Path(source[key]).relative_to("/workspace")

        manual = packages / "aimdk/docs/cn/_build/html/zh-cn/dev/Interface/control_mod/preset_motion.html"
        self.assertEqual(hashlib.sha256(manual.read_bytes()).hexdigest(), source["document_versions"]["1.1.0"])
        self.assertEqual(list(document_rows(manual)), list(document_rows(ROOT / source["sdk_document"])))
        for key in ("mc_table", "sim_model"):
            self.assertEqual(hashlib.sha256(local(key).read_bytes()).hexdigest(), source[key + "_sha256"])
        yaml = local("mc_table").read_text(encoding="utf-8").split("ani_table:\n", 1)[1]
        model = ET.parse(local("sim_model"))
        sensors = {s.get("joint") for s in model.findall(".//sensor/jointpos")}
        limits = {j.get("name"): list(map(float, j.get("range").split()))
                  for j in model.findall(".//worldbody//joint") if j.get("range")}
        for p in CATALOG["presets"]:
            with self.subTest(action=p["label"]):
                block = re.search(rf'^  - animation: {p["motion"]}\b.*?(?=^  - animation:|\Z)', yaml, re.M | re.S)[0]
                paths = dict(re.findall(r'^      - area: (\d+)\b[^\n]*\n        path: "\./classic/animation/([^/"]+)"', block, re.M))
                self.assertEqual(paths[str(p["area"])], p["asset"])
                asset = local("asset_directory") / p["asset"]
                self.assertEqual(hashlib.sha256(asset.read_bytes()).hexdigest(), p["sha256"])
                with asset.open(encoding="utf-8-sig", newline="") as f:
                    samples = list(csv.DictReader(f))
                times = [float(s["timeMS"]) for s in samples]
                self.assertEqual(times[-1] - times[0], p["duration_ms"])
                for marker in p["feedback"]:
                    joint = marker["joint"]
                    self.assertIn(joint, sensors)
                    positions = [float(s["command_pos::" + joint]) for s in samples]
                    start = positions[0]
                    lo, hi = min(positions), max(positions)
                    peak = lo if start - lo > hi - start else hi
                    self.assertEqual((start, peak, times[positions.index(peak)], positions[-1]),
                                     tuple(marker[k] for k in ("start_rad", "peak_rad", "peak_ms", "end_rad")))
                    self.assertAlmostEqual(hi - lo, marker["range_rad"], places=5)
                    lower, upper = limits[joint]
                    self.assertEqual(marker.get("sim_limits_rad"), None if lower <= peak <= upper else [lower, upper])
