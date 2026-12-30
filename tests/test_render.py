"""GPU adapter tests using a local fake Kubernetes command transport."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zlib

from test_design import legacy_snapshot
from workers.cad.design import ROOT
from workers.cad.storage import FactoryError, json_bytes, read_json, write_json
from workers.render.kubernetes import GPU, NODE, NAMESPACE, OWNER, PNG_SIGNATURE, REPOSITORY, TAINT, Kubernetes, pod_spec
from workers.render.worker import FILES, RENDER_SCRIPT, RenderWorker

ID = "MAC-DESK-BOX"
SKU = f"{ID}-V1-BASE"
EXPECTED_IMAGE = f"{REPOSITORY}@sha256:" + "a" * 64
GPU_NAME = "NVIDIA GeForce RTX 2070 Super with Max-Q Design"
GPU_UUID = "GPU-01234567-89ab-cdef-0123-456789abcdef"


def chunk(name, content):
    return struct.pack(">I", len(content)) + name + content + struct.pack(">I", zlib.crc32(name + content))


PNG = PNG_SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)) + (
    chunk(b"IDAT", zlib.compress(b"\0\0\0\0")) + chunk(b"IEND", b"")
)


class FakeCluster:
    def __init__(self):
        self.node = {
            "metadata": {"name": NODE, "labels": {"kubernetes.io/hostname": NODE}},
            "spec": {"taints": [TAINT.copy()]},
            "status": {"allocatable": {GPU: "1"}, "conditions": [{"type": "Ready", "status": "True"}]},
        }
        self.pods = {}
        self.remote = {}
        self.created = []
        self.deleted = []
        self.uploads = []
        self.fail = None
        self.delete_failure = False

    def factory(self, context=None, log=None):
        cluster = self

        class Client(Kubernetes):
            def command(self, *args, **kwargs):
                return cluster.command(args, **kwargs)

        return Client(context, log)

    def command(self, args, data=None, transcript=None, timeout=30):
        verb, subject, *rest = args
        if (verb, subject) == ("config", "current-context"):
            return b"test-context\n"
        if (verb, subject) == ("auth", "can-i"):
            return b"no\n" if self.fail == "rbac" else b"yes\n"
        if (verb, subject) == ("get", "node"):
            if rest[0] != NODE:
                raise AssertionError("Requested the wrong node")
            return json_bytes(self.node)
        if (verb, subject) == ("get", "pods"):
            if f"spec.nodeName={NODE}" not in rest or "-A" not in rest:
                raise AssertionError("Active GPU claims must be visible across namespaces")
            return json_bytes({"items": [pod for pod in self.pods.values() if pod["spec"]["nodeName"] == NODE]})
        if verb == "create":
            pod = json.loads(data)
            name = pod["metadata"]["name"]
            if self.fail == "foreign":
                pod["metadata"]["annotations"] = {}
            if self.fail == "wrong-node":
                pod["spec"]["nodeName"] = "playcekubewrk02"
            else:
                pod["spec"]["nodeName"] = NODE
            pod["metadata"]["uid"] = f"uid-{name}"
            pod["status"] = {
                "phase": "Running", "conditions": [{"type": "Ready", "status": "True"}],
                "containerStatuses": [{"name": "blender", "imageID": EXPECTED_IMAGE}],
            }
            if self.pods:
                raise AssertionError("Attempt to create simultaneously with a GPU claimant")
            self.pods[name] = pod
            self.remote[name] = {}
            self.created.append(deepcopy(pod))
            if self.fail in {"lost-create", "foreign"}:
                raise FactoryError("create response unavailable")
            return json_bytes(pod)
        if (verb, subject) == ("get", "pod"):
            pod = self.pods.get(rest[0])
            return json_bytes(pod) if pod else b""
        if verb == "wait":
            if self.fail == "wait-timeout":
                raise FactoryError("wait timed out")
            return b"ready"
        if (verb, subject) == ("delete", "--raw"):
            namespace, kind, name = rest[0].split("/")[-3:]
            if (namespace, kind, rest[1:]) != (NAMESPACE, "pods", ["-f", "-"]):
                raise AssertionError("Delete issued outside the owned Pod endpoint")
            pod = self.pods[name]
            expected = pod["metadata"]["uid"]
            if (json.loads(data)["preconditions"]["uid"] != expected
                or OWNER not in pod["metadata"]["annotations"]):
                raise AssertionError("Delete omitted UID or ownership")
            if self.delete_failure:
                raise FactoryError("delete unavailable")
            del self.pods[name]
            self.deleted.append(name)
            return b""
        if verb == "exec":
            name = args[3]
            command, *parameters = args[args.index("--") + 1:]
            files = self.remote[name]
            if command == "nvidia-smi":
                if self.fail == "no-visible-device":
                    return b""
                return f"{GPU_NAME}, {GPU_UUID}\n".encode()
            if command == "sh":
                files[parameters[-1]] = data
                self.uploads.append((name, parameters[-1], data))
                return b""
            if command == "sha256sum":
                remote = parameters[0]
                digest = hashlib.sha256(files[remote]).hexdigest()
                if self.fail == "checksum":
                    digest = "0" * 64
                return f"{digest}  {remote}\n".encode()
            if command == "blender":
                transcript.write_text("Blender CUDA test log\n")
                if self.fail == "render-timeout":
                    raise FactoryError("exec timed out")
                if self.fail == "render-error":
                    raise FactoryError("Blender render failed")
                if "--disable-autoexec" not in parameters or parameters[parameters.index("--backend") + 1] != "CUDA":
                    raise AssertionError("Missing remote render guards")
                files["/work/preview.png"] = PNG
                files["/work/render-report.json"] = json_bytes({
                    "blender_version": "5.0.1", "render_engine": "CYCLES", "render_device": "GPU",
                    "backend": "CUDA", "selected_gpu": [] if self.fail == "cuda-missing" else [
                        {"name": GPU_NAME, "type": "CUDA"},
                    ],
                    "samples": int(parameters[parameters.index("--samples") + 1]),
                    "resolution_percent": 100, "duration_seconds": 3.5, "output_size_bytes": len(PNG),
                })
                return None
            if command == "cat":
                return files[parameters[0]]
        raise AssertionError(f"Unexpected Kubernetes command: {args}")


def make_registered_fixture(factory, version=1, width=None):
    example = ROOT / "examples/mac-open-top-box/design.json"
    submission = read_json(example)
    submission["version"] = version
    if width is not None:
        submission["width_mm"] = width
    write_json(factory.inbox / "design.json", submission)
    receipt = factory.intake("design.json", register=True)
    revision = factory.folder(ID, version)
    run_id = "1" * 32
    run = revision / "runs" / run_id
    models = []
    for model in receipt["models"]:
        sku = model["sku"]
        folder = run / sku
        folder.mkdir(parents=True)
        artifacts = {}
        for artifact, suffix in {
            "STEP": ".step", "STL": ".stl", "BLEND": ".blend", "PNG": "-preview.png",
        }.items():
            file = folder / f"{sku}{suffix}"
            file.write_bytes(f"{sku} mock {artifact}".encode())
            artifacts[artifact] = factory.file_record(revision, file.relative_to(revision).as_posix())
        models.append({
            **model, "artifacts": artifacts, "validation": {
                "status": "PASSED", "step_dimensions_mm": [120, 80, 45], "stl_dimensions_mm": [120, 80, 45],
                "step_solid_count": 1, "stl_watertight": True, "step_volume_mm3": 500, "stl_volume_mm3": 500,
                "step_wall_mm": [2.4] * 4, "stl_wall_mm": [2.4] * 4, "step_bottom_mm": 2.4, "stl_bottom_mm": 2.4,
            },
        })
    generator = {"entrypoint": "fixture", "script_sha256": "0" * 64, "version": "fixture"}
    manifest = revision / "manifest.json"
    write_json(manifest, {
        "schema_version": 1, "design_id": ID, "version": version, "submission_sha256": receipt["submission_sha256"],
        "product_type": "open_top_box", "units": "mm", "approval_status": "PENDING_DESIGN_REVIEW",
        "run": {
            "id": run_id, "started_at": "2026-11-18T00:00:00Z", "completed_at": "2026-11-18T00:00:01Z",
            "generators": {"cad": generator, "blender": generator},
        },
        "models": models,
    })
    return revision, manifest


class RenderTests(unittest.TestCase):
    def setUp(self):
        base = ROOT / "var/verification"
        base.mkdir(parents=True, exist_ok=True)
        fixture = tempfile.TemporaryDirectory(dir=base)
        self.addCleanup(fixture.cleanup)
        root = Path(fixture.name)
        self.cluster = FakeCluster()
        self.worker = RenderWorker(root, kube_factory=self.cluster.factory, image_resolver=lambda: EXPECTED_IMAGE)
        factory = self.worker.designs
        self.revision, self.manifest = make_registered_fixture(factory)

    def call(self, action, sku=SKU):
        return self.worker.walk(ID, 1, sku, action)["renders"]

    def test_cli_manifest_and_other_nodes_rejected(self):
        for node in ("playcekubewrk02", "elsewhere"):
            for command in (["preflight", "--manifest-only"], ["submit", ID, "1", SKU], ["batch", ID, "1"]):
                result = subprocess.run([ROOT / "render", *command, "--node", node], capture_output=True)
                self.assertEqual(result.returncode, 2)
        pod = pod_spec("0" * 32, EXPECTED_IMAGE, 1000)
        spec = pod["spec"]
        self.assertEqual(spec["nodeSelector"], {"kubernetes.io/hostname": NODE})
        self.assertEqual(spec["tolerations"], [{**TAINT, "operator": "Equal"}])
        self.assertEqual(spec["containers"][0]["resources"]["requests"][GPU], 1)
        self.assertEqual(spec["containers"][0]["resources"]["limits"][GPU], 1)

    def test_busy_no_gpu_wrong_taint_and_denied_rbac(self):
        self.cluster.node["status"]["allocatable"] = {}
        with self.assertRaisesRegex(FactoryError, "no allocatable"):
            self.call("submit")
        self.cluster.node["status"]["allocatable"] = {GPU: "1"}
        self.cluster.node["spec"]["taints"] = []
        with self.assertRaisesRegex(FactoryError, "missing the expected GPU taint"):
            self.call("submit")
        self.cluster.node["spec"]["taints"] = [TAINT]
        self.cluster.pods["other"] = {
            "metadata": {"name": "other", "namespace": "another-namespace"},
            "spec": {"nodeName": NODE, "containers": [{"resources": {"limits": {GPU: "1"}}}]},
            "status": {"phase": "Running"},
        }
        with self.assertRaisesRegex(FactoryError, "already requested"):
            self.call("submit")
        self.cluster.fail = "rbac"
        with self.assertRaisesRegex(FactoryError, "RBAC denied"):
            self.call("submit")
        self.assertFalse(self.cluster.created)
        self.assertFalse(self.cluster.deleted)

    def test_approved_digest_requires_cache_or_matching_registry(self):
        approved = EXPECTED_IMAGE.split("@", 1)[1]
        self.worker.approved_digest = approved
        self.assertEqual(self.worker.preflight()["image_evidence"], "REGISTRY_TLS")
        self.worker.image_resolver = lambda: f"{REPOSITORY}@sha256:" + "b" * 64
        with self.assertRaisesRegex(FactoryError, "differs from the approved"):
            self.worker.preflight()
        self.cluster.node["status"]["images"] = [{"names": [EXPECTED_IMAGE]}]
        report = self.worker.preflight()
        self.assertEqual(report["image"], EXPECTED_IMAGE)
        self.assertEqual(report["image_evidence"], "APPROVED_DIGEST_ON_NODE")

    def test_manifest_or_source_hash_invalid(self):
        manifest = read_json(self.manifest)
        model = manifest["models"][0]
        blend = self.revision / model["artifacts"]["BLEND"]["path"]
        original = blend.read_bytes()
        blend.write_bytes(b"changed scene")
        with self.assertRaisesRegex(FactoryError, "SHA-256"):
            self.call("submit")
        blend.write_bytes(original)
        model["artifacts"]["BLEND"]["path"] = "../../secret.blend"
        write_json(self.manifest, manifest)
        with self.assertRaisesRegex(FactoryError, "artifact-manifest"):
            self.call("submit")
        self.assertFalse(self.cluster.created)

    def test_batch_verify_and_reuse_without_kubernetes(self):
        before = legacy_snapshot()
        manifest = self.manifest.read_bytes()
        self.addCleanup(lambda: self.assertEqual(legacy_snapshot(), before))
        result = self.call("submit", sku=None)
        self.assertEqual(len(result), 3)
        self.assertEqual([item["pod"] for item in result], self.cluster.deleted)
        self.assertEqual(self.manifest.read_bytes(), manifest)
        self.assertEqual(self.worker.walk(ID, 1, None, "verify")["design_approval_status"], "PENDING_DESIGN_REVIEW")
        scripts = [data for _, path, data in self.cluster.uploads if path.endswith(".py")]
        self.assertEqual(scripts, [RENDER_SCRIPT.read_bytes()] * 3)
        blends = [data for _, path, data in self.cluster.uploads if path.endswith(".blend")]
        self.assertCountEqual(blends, [
            (self.revision / model["artifacts"]["BLEND"]["path"]).read_bytes()
            for model in json.loads(manifest)["models"]
        ])
        self.cluster.fail = "rbac"
        self.assertEqual([item["state"] for item in self.call("submit", sku=None)], ["REUSED"] * 3)
        self.assertEqual(len(self.cluster.created), 3)
        out = self.worker.model_directory(result[0]["source"])
        for filename in FILES:
            artifact = out / "runs" / result[0]["run_id"] / filename
            original = artifact.read_bytes()
            artifact.write_bytes(original + b"tamper")
            with self.assertRaisesRegex(FactoryError, "SHA-256"):
                self.call("verify")
            artifact.write_bytes(original)

    def test_cuda_absent_transfer_error_wrong_node_and_timeout_cleanup(self):
        failure_messages = {
            "wrong-node": "does not match", "no-visible-device": "exactly one GPU",
            "cuda-missing": "exactly one CUDA", "checksum": "SHA-256",
            "wait-timeout": "timed out", "render-timeout": "timed out", "render-error": "Blender render failed",
            "lost-create": "create response unavailable",
        }
        for fail, message in failure_messages.items():
            with self.subTest(fail=fail):
                self.cluster.fail = fail
                with self.assertRaisesRegex(FactoryError, message):
                    self.call("submit")
                status = self.call("status")[0]
                self.assertEqual(status["state"], "FAILED")
                self.assertEqual(status["cleanup"], "DELETED")
                self.assertFalse(self.cluster.pods)
        self.cluster.fail = None
        self.assertEqual(self.call("submit")[0]["state"], "COMPLETED")

    def test_cleanup_retries_uid_and_leaves_foreign_pod(self):
        self.cluster.delete_failure = True
        with self.assertRaisesRegex(FactoryError, "delete unavailable"):
            self.call("submit")
        status = self.call("status")[0]
        self.assertEqual(status["cleanup"], "PENDING")
        self.assertIn("delete unavailable", status["cleanup_error"])
        self.assertEqual(len(self.cluster.pods), 1)
        self.cluster.delete_failure = False
        self.assertEqual(self.call("submit")[0]["cleanup"], "DELETED")
        self.assertEqual(len(self.cluster.deleted), 2)

        alternate = f"{ID}-V1-WIDE"
        self.cluster.fail = "foreign"
        with self.assertRaisesRegex(FactoryError, "create response unavailable"):
            self.call("submit", alternate)
        self.assertEqual(self.call("status", alternate)[0]["cleanup"], "NOT_OWNED")
        self.assertEqual(len(self.cluster.pods), 1)
        self.assertEqual(len(self.cluster.deleted), 2)

    def test_legacy_render_script_refuses_cpu_without_cuda(self):
        cpu = SimpleNamespace(type="CPU", name="CPU", use=True)
        preferences = SimpleNamespace(devices=[cpu], get_devices=lambda: None)
        bpy = SimpleNamespace(context=SimpleNamespace(
            scene=SimpleNamespace(render=SimpleNamespace()), preferences=SimpleNamespace(addons={"cycles": SimpleNamespace(preferences=preferences)}),
        ))
        with patch.dict(sys.modules, {"bpy": bpy}), patch.object(sys, "argv", [str(RENDER_SCRIPT)]):
            with self.assertRaisesRegex(RuntimeError, "No CUDA GPU detected"):
                runpy.run_path(str(RENDER_SCRIPT), run_name="__main__")
        self.assertFalse(cpu.use)


if __name__ == "__main__":
    unittest.main()
