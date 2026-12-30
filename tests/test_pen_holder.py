"""Actual CAD and mesh verification for an isolated, synthetic pen-holder submission."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from gateway.releases.design import Requests
from test_design import legacy_snapshot
from workers.cad.design import DesignFactory, ROOT
from workers.cad.storage import FactoryError, json_bytes, write_json


class PenHolderTests(unittest.TestCase):
    def setUp(self):
        scratch = ROOT / "var/verification"
        scratch.mkdir(parents=True, exist_ok=True)
        temp = TemporaryDirectory(dir=scratch)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cad = DesignFactory(self.root)
        self.raw = {
            "design_id": "TEST-PEN-HOLDER", "version": 1, "product_type": "partitioned_pen_holder", "units": "mm",
            "width_mm": 120, "depth_mm": 80, "height_mm": 100, "wall_mm": 2.4, "bottom_mm": 3,
            "source_files": [], "variations": [{"variation_id": "WIDE", "width_mm": 132}],
            "metadata": {"geometry": {
                "open_top": True, "one_piece_print": True, "corner_style": "rounded_vertical_corners",
                "divider_distribution": "equal_spacing_across_x", "divider_orientation": "parallel_to_y_axis",
                "outer_corner_radius_mm": 8, "divider_count": 3, "compartment_count": 4,
                "divider_thickness_mm": 2.4, "divider_top_inset_mm": 1.5,
            }},
        }

    def test_actual_geometry_variation_hashes_and_draft_approval(self):
        before = legacy_snapshot()
        path = self.cad.inbox / "synthetic.json"
        write_json(path, self.raw)
        requests = Requests(self.root, self.cad)
        design_id = self.raw["design_id"]
        raw = path.read_text()
        requests.request(design_id, raw, source=path.name)
        self.assertEqual(requests.parse(design_id, 1)["state"], "VALIDATED")
        request = requests.generate(design_id, 1)
        self.assertEqual(request["raw"], raw)
        self.assertEqual(request["design_parameter_status"], "DRAFT")
        manifest = requests.manifest(request)
        self.assertEqual(hashlib.sha256(json_bytes(manifest)).hexdigest(), request["manifest_sha256"])
        self.assertEqual(manifest["approval_status"], "PENDING_DESIGN_REVIEW")
        self.assertEqual(manifest["design_parameter_status"], "DRAFT")
        folder = self.cad.folder(design_id, 1)
        for model, expected_width in zip(manifest["models"], (120, 132), strict=True):
            report = model["validation"]
            self.assertEqual(report["step_solid_count"], 1)
            self.assertTrue(report["stl_watertight"])
            self.assertEqual(set(model["artifacts"]), {"STEP", "STL", "BLEND", "PNG"})
            for name in ("step", "stl"):
                geometry = report["pen_holder"][name]
                for observed, expected in zip(report[f"{name}_dimensions_mm"], (expected_width, 80, 100), strict=True):
                    self.assertAlmostEqual(observed, expected, places=3)
                self.assertEqual(len(geometry["bay_widths_mm"]), 4)
                self.assertEqual(len(geometry["divider_thicknesses_mm"]), 3)
                self.assertTrue(all(abs(value - 2.4) < 0.01 for value in report[f"{name}_wall_mm"]))
                self.assertAlmostEqual(report[f"{name}_bottom_mm"], 3, places=3)
                self.assertTrue(all(abs(r - 8) < 0.01 for r in geometry["outer_corner_radii_mm"]))
                self.assertTrue(all(abs(r - 0.35) < 0.02 for pair in geometry["divider_top_fillets_mm"] for r in pair))
                self.assertAlmostEqual(geometry["outer_rim_fillet_mm"], 0.35, delta=0.02)
                self.assertGreater(geometry["planar_base_area_mm2"], expected_width * 80 * 0.8)
            for artifact in model["artifacts"].values():
                self.cad.check_file(folder, artifact)
        self.assertEqual(self.cad.generate(design_id, 1)["state"], "REUSED")
        artifact = folder / manifest["models"][0]["artifacts"]["STL"]["path"]
        artifact.write_bytes(b"modified mesh")
        with self.assertRaisesRegex(FactoryError, "SHA-256"):
            requests.manifest(request)
        self.assertEqual(legacy_snapshot(), before)

    def test_invalid_draft_and_invalid_variation_are_rejected(self):
        for update in ({"variations": [{"variation_id": "TINY", "width_mm": 18}]},
                       {"width_mm": 25}, {"wall_mm": 9}, {"height_mm": 4}):
            with self.subTest(update=update):
                write_json(self.cad.inbox / "invalid.json", {**self.raw, **update})
                with self.assertRaisesRegex(FactoryError, "cannot form"):
                    self.cad.intake("invalid.json", register=True)
        self.assertFalse((self.cad.registry / self.raw["design_id"]).exists())
