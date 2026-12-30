import base64
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest

from gateway.review.workspace import attach, brief, makerworld_url, prepare_regeneration, reform
from workers.cad.design import ROOT
from workers.cad.storage import FactoryError


class ProductWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(dir=ROOT / "var/verification")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "var").mkdir()

    def test_prompt_keeps_unresolved_inputs_and_proposes_wall_variant(self):
        result = brief(self.root, "designer", {
            "prompt": "뚜껑 없는 상자, 가로 80 mm, 세로 60 mm, 높이 40 mm, 벽 2 mm, 바닥 3 mm, 재질 PLA, 용도: 문구 정리",
            "category": "데스크·사무",
        })
        self.assertEqual(result["state"], "READY_FOR_CAD_REVIEW")
        self.assertEqual(result["specification_draft"]["variations"], [{"variation_id":"REINFORCED","wall_mm":2.4}])
        uncertain = brief(self.root, "designer", {"prompt":"소품 수납함", "category":"수납·정리"})
        self.assertEqual(uncertain["state"], "NEEDS_INPUT")

    def test_korean_dollhouse_dimensions_and_material_reuse_existing_request(self):
        row = brief(self.root, "designer", {
            "prompt": "2층짜리 인형의 집, 가로200 x 세로120 x 높이240, 재료는 PLA Basic",
            "category": "취미",
        })
        spec = row["specification_draft"]
        self.assertEqual(spec["product_type"], "dollhouse")
        self.assertEqual([spec[k] for k in ("width_mm","depth_mm","height_mm")], [200,120,240])
        queued = prepare_regeneration(self.root, "designer", {"id":row["id"],"specification":{
            **spec, "material":spec["metadata"]["material"],
        }})
        self.assertEqual(queued["id"], row["id"])
        self.assertEqual(queued["state"], "CAD_QUEUED")

    def test_external_origin_and_source_preserved_across_reform(self):
        row = brief(self.root, "designer", {
            "prompt":"두 배 확대", "category":"기타", "rights":"원본 제작자 허락",
            "url":"https://makerworld.com/en/models/123-test?ignored=yes",
        })
        self.assertEqual(row["state"], "NEEDS_SOURCE_DOWNLOAD")
        with self.assertRaises(FactoryError):
            makerworld_url("https://makerworld.com@127.0.0.1/en/models/123")
        payload = bytes(80) + struct.pack("<I12fH", 1, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0)
        result = attach(self.root, {"id":row["id"], "source":{
            "filename":"source.stl", "content":base64.b64encode(payload).decode(),
        }})
        self.assertEqual(result["source_url"], "https://makerworld.com/en/models/123-test")
        revised, suffix = reform(self.root, "designer", {"id":row["id"], "scale":2})
        self.assertEqual(suffix, ".stl")
        self.assertEqual(struct.unpack_from("<f", revised, 108)[0], 2)
        source = self.root / "var/review/workspace/sources" / result["source"]["storage"]
        self.assertEqual(source.read_bytes(), payload)
