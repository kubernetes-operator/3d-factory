"""Design CLI and the canonical DesignSubmission and unsupported request paths."""
import hashlib
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from gateway.releases.design import Requests
from workers.cad.design import DesignFactory, ROOT
from workers.cad.storage import FactoryError, json_bytes, read_json, write_json


class IntakePathTests(unittest.TestCase):
    def setUp(self):
        scratch = ROOT / "var/verification"
        scratch.mkdir(parents=True, exist_ok=True)
        temp = TemporaryDirectory(dir=scratch)
        self.addCleanup(temp.cleanup)
        self.cad = DesignFactory(Path(temp.name))
        self.spec = read_json(ROOT / "examples/mac-open-top-box/design.json")

    def test_cli_is_executable_and_inbox_is_under_var_design(self):
        cli = ROOT / "design"
        original = hashlib.sha256(cli.read_bytes()).digest()
        result = subprocess.run([str(cli), "validate", "--help"], capture_output=True, text=True, check=True)
        self.assertIn("var/design/inbox", result.stdout)
        self.assertEqual(original, hashlib.sha256(cli.read_bytes()).digest())
        self.assertEqual(self.cad.inbox.relative_to(self.cad.inbox.parents[2]).as_posix(), "var/design/inbox")
        write_json(self.cad.inbox / "compatible.json", self.spec)
        received = self.cad.intake("compatible.json", register=True)
        self.assertEqual(received["state"], "REGISTERED")
        self.assertEqual(self.cad.intake("compatible.json", register=True)["state"], "DUPLICATE")

    def test_pen_holder_request_without_parameters_is_blocked(self):
        requests = Requests(self.cad.runtime.parents[1], self.cad)
        spec = {**self.spec, "design_id": "DESK-PEN-HOLDER-001", "product_type": "partitioned_pen_holder"}
        raw = json_bytes(spec).decode()
        name = "design_request_desk_pen_holder_v1.json"
        (self.cad.inbox / name).write_text(raw)
        requests.request(spec["design_id"], raw, source=name)
        result = requests.parse(spec["design_id"], 1)
        self.assertEqual(result["state"], "NEEDS_INPUT")
        self.assertEqual(result["missing"], ["parameters"])
        self.assertEqual(result["raw"], raw)
        with self.assertRaisesRegex(FactoryError, "Validated specification required"):
            requests.generate(spec["design_id"], 1)
        self.assertFalse((self.cad.registry / spec["design_id"]).exists())
