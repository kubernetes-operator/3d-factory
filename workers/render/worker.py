"""Render trusted, registered Goal 02 scenes and publish verified sidecar results."""
import hashlib
from io import BytesIO
import os
from pathlib import Path
import re
import uuid

from workers.cad.design import ROOT, DesignFactory, now
from workers.cad.modeling import LEGACY
from workers.cad.storage import FactoryError, directory, json_bytes, open_file, parse_json, path_parts, read_json, revision_lock, sha256, write_json

from .kubernetes import (
    DIGEST, GPU, GPU_NAME, IMAGE, NAMESPACE, NODE, OWNER, PNG_SIGNATURE, REPOSITORY,
    Kubernetes, pod_spec, resolve_image,
)

RENDER_SCRIPT = LEGACY / "scripts/gpu_render.py"
REMOTE = "/work"
FILES = ("preview.png", "render-report.json", "render.log")
RUN_ID = re.compile(r"[a-f0-9]{32}")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def valid_png(png):
    return (
        len(png) >= 33 and png.startswith(PNG_SIGNATURE) and png[8:16] == b"\0\0\0\rIHDR"
        and int.from_bytes(png[16:20], "big") > 0 and int.from_bytes(png[20:24], "big") > 0
    )


def verify_report(report, png, samples):
    if not isinstance(report, dict):
        raise FactoryError("Render report must be a JSON object")
    if (report.get("blender_version"), report.get("render_engine"),
        report.get("render_device"), report.get("backend")) != ("5.0.1", "CYCLES", "GPU", "CUDA"):
        raise FactoryError("Expected Blender 5.0.1, Cycles, GPU and CUDA in the render report")
    devices = report.get("selected_gpu")
    if not isinstance(devices, list) or len(devices) != 1 or not isinstance(devices[0], dict):
        raise FactoryError("Render report did not identify exactly one CUDA device")
    device = devices[0]
    if device.get("type") != "CUDA" or not GPU_NAME.search(str(device.get("name", ""))):
        raise FactoryError("Render report did not identify the expected RTX 2070 SUPER Max-Q CUDA device")
    duration = report.get("duration_seconds")
    if type(duration) not in (int, float) or duration <= 0:
        raise FactoryError("Invalid render duration")
    if report.get("samples") != samples or report.get("resolution_percent") != 100:
        raise FactoryError("Render report settings differ from the request")
    if not valid_png(png) or report.get("output_size_bytes") != len(png):
        raise FactoryError("Invalid GPU PNG signature, dimensions or recorded size")


def admitted_pod(pod, spec, uid, ready=False):
    metadata = pod["metadata"]
    expected = spec["metadata"]
    run_id = expected["annotations"][OWNER]
    fields = ("nodeSelector", "affinity", "restartPolicy", "activeDeadlineSeconds", "automountServiceAccountToken")
    actual_spec = pod["spec"]
    expected_spec = spec["spec"]
    containers = actual_spec.get("containers", [])
    if (
        metadata.get("name") != expected["name"] or metadata.get("namespace") != NAMESPACE
        or metadata.get("uid") != uid or metadata.get("annotations", {}).get(OWNER) != run_id
        or any(actual_spec.get(key) != expected_spec[key] for key in fields)
        or not all(toleration in actual_spec.get("tolerations", []) for toleration in expected_spec["tolerations"])
        or actual_spec.get("nodeName") not in (None, "", NODE)
        or actual_spec.get("initContainers") or len(containers) != 1
        or any(containers[0].get(key) != expected_spec["containers"][0][key] for key in
               ("name", "image", "command", "securityContext"))
        or any(int(containers[0].get("resources", {}).get(key, {}).get(GPU, 0)) != 1
               for key in ("requests", "limits"))
    ):
        raise FactoryError("Admitted Pod does not match the owned, GPU-constrained render Pod")
    if not ready:
        return None
    status = pod.get("status", {})
    containers = status.get("containerStatuses", [])
    if actual_spec.get("nodeName") != NODE or status.get("phase") != "Running" or not any(
        condition.get("type") == "Ready" and condition.get("status") == "True"
        for condition in status.get("conditions", [])
    ):
        raise FactoryError(f"Owned Pod is not running on {NODE}")
    if len(containers) != 1 or containers[0].get("name") != "blender" or not containers[0].get("imageID"):
        raise FactoryError("Kubernetes did not report the actual Blender container image")
    return containers[0]["imageID"]


class RenderWorker:
    def __init__(self, root=ROOT, context=None, kube_factory=Kubernetes, image_resolver=resolve_image):
        self.designs = DesignFactory(root)
        self.runtime = directory(self.designs.runtime.parent / "render")
        self.context = context if context is not None else os.environ.get("FACTORY_KUBE_CONTEXT")
        self.kube_factory = kube_factory
        self.image_resolver = image_resolver
        self.approved_digest = os.environ.get("FACTORY_RENDER_IMAGE_DIGEST")
        if self.approved_digest is not None and not DIGEST.fullmatch(self.approved_digest):
            raise FactoryError("FACTORY_RENDER_IMAGE_DIGEST must be a sha256 digest")

    def preflight(self):
        result = self.kube_factory(self.context).preflight()
        image, evidence = self.image(result)
        return {"state": "AVAILABLE", **result, "image_candidate": IMAGE, "image": image, "image_evidence": evidence}

    def image(self, preflight):
        if self.approved_digest and self.approved_digest in preflight["cached_candidate_digests"]:
            return f"{REPOSITORY}@{self.approved_digest}", "APPROVED_DIGEST_ON_NODE"
        image = self.image_resolver()
        repo, sep, value = image.partition("@")
        if not sep or repo != REPOSITORY or not DIGEST.fullmatch(value):
            raise FactoryError("Image is not a pinned Blender 5.0.1 candidate digest")
        if self.approved_digest and value != self.approved_digest:
            raise FactoryError("Registry tag digest differs from the approved image digest")
        return image, "REGISTRY_TLS"

    def revision(self, design_id, version):
        folder = self.designs.folder(design_id, version)
        receipt = self.designs.receipt(design_id, version)
        self.designs.check_sources(folder, receipt)
        # Applies the Goal 02 schema and validates the registered model paths and hashes.
        manifest = self.designs.manifest(folder, receipt)
        return folder, manifest

    def identity(self, manifest, model):
        return {
            "design_id": manifest["design_id"], "version": manifest["version"],
            "submission_sha256": manifest["submission_sha256"],
            "artifact_manifest_sha256": digest(json_bytes(manifest)),
            "sku": model["sku"], "model_version": model["model_version"],
            "source_blend": model["artifacts"]["BLEND"],
        }

    def models(self, manifest, sku):
        models = [model for model in manifest["models"] if sku is None or model["sku"] == sku]
        if not models:
            raise FactoryError(f"SKU is not registered in this manifest: {sku}")
        return models

    def model_directory(self, source, create=False):
        path = self.runtime
        for component in (source["design_id"], str(source["version"]), source["sku"]):
            path = path / component
            if create:
                directory(path)
            elif path.is_symlink():
                raise FactoryError(f"Unsafe render directory: {path}")
        return path

    def walk(self, design_id, version, sku, action, samples=32, wait_seconds=120, render_seconds=600):
        folder, manifest = self.revision(design_id, version)
        results = []
        for model in self.models(manifest, sku):
            source = self.identity(manifest, model)
            out = self.model_directory(source, create=action == "submit")
            if action == "submit":
                result = self.submit(folder, out, source, samples, wait_seconds, render_seconds)
            else:
                result = self.status(out, source, verify=action == "verify")
            results.append(result)
        return {"design_approval_status": manifest["approval_status"], "renders": results}

    def submit(self, folder, out, source, samples, wait_seconds, render_seconds):
        # Serialize GPU claims from this workspace, including different SKUs.
        with revision_lock(self.runtime / f"{NODE}.lock"):
            result = out / "result.json"
            if result.exists() or result.is_symlink():
                saved = self.verify(out, source)
                if saved["samples"] != samples:
                    raise FactoryError("Committed render uses a different sample count")
                return {**saved, "state": "REUSED"}

            self.reconcile(out)
            blend = source["source_blend"]
            with open_file(folder, path_parts(blend["path"])) as stream:
                scene = stream.read()
            if len(scene) != blend["bytes"] or digest(scene) != blend["sha256"]:
                raise FactoryError("Registered BLEND changed before upload")
            script = RENDER_SCRIPT.read_bytes()

            run_id = uuid.uuid4().hex
            run = directory(out / "runs") / run_id
            run.mkdir(mode=0o700)
            name = f"factory-render-{run_id}"
            state = {
                "state": "RUNNING", "pod": name, "run_id": run_id, "started_at": now(),
                "cleanup": "NOT_CREATED",
            }
            write_json(run / "state.json", state)
            write_json(out / "latest.json", {"run_id": run_id})
            log = run / "render.log"
            log.touch()
            kube = self.kube_factory(self.context, run / "kubernetes.log")
            uid = None
            error = None
            try:
                preflight = kube.preflight()
                image, image_evidence = self.image(preflight)
                spec = pod_spec(run_id, image, wait_seconds + render_seconds + 300)
                state.update({"context": preflight["context"], "image": image, "cleanup": "PENDING"})
                write_json(run / "state.json", state)
                pod = kube.create(spec)
                uid = pod["metadata"]["uid"]
                state["pod_uid"] = uid
                write_json(run / "state.json", state)
                admitted_pod(pod, spec, uid)
                kube.wait(name, wait_seconds)
                ready = kube.get(name)
                if ready is None:
                    raise FactoryError("Render Pod disappeared before execution")
                image_id = admitted_pod(ready, spec, uid, ready=True)
                gpu = self.render(kube, run, name, scene, script, samples, render_seconds)
                result_data = {
                    "schema_version": 1, "state": "COMPLETED", "source": source,
                    "run_id": run_id, "node": NODE, "namespace": NAMESPACE, "pod": name, "pod_uid": uid,
                    "image": image, "image_evidence": image_evidence, "image_id": image_id, "gpu": gpu,
                    "script_sha256": digest(script), "samples": samples,
                    "started_at": state["started_at"],
                    "artifacts": {
                        filename: {"sha256": sha256(run / filename), "bytes": (run / filename).stat().st_size}
                        for filename in FILES
                    },
                }
            except (Exception, KeyboardInterrupt) as exc:
                error = exc
            finally:
                if state["cleanup"] == "PENDING":
                    try:
                        state["cleanup"] = kube.cleanup(name, run_id, uid)
                    except (Exception, KeyboardInterrupt) as exc:
                        state["cleanup_error"] = str(exc)
                        if error is None:
                            error = exc
                if error is None and state["cleanup"] not in {"ABSENT", "DELETED"}:
                    error = FactoryError(f"Cleanup could not establish a completed render for {name}")
                state["finished_at"] = now()
                state["state"] = "FAILED" if error is not None else "VERIFIED"
                if error is not None:
                    state["error"] = str(error) or type(error).__name__
                write_json(run / "state.json", state)
            if error is not None:
                raise FactoryError(f"{source['sku']}: {state['error']}. See {run}") from error
            result_data.update({"cleanup": state["cleanup"], "finished_at": state["finished_at"]})
            write_json(result, result_data)
            return result_data

    def render(self, kube, run, name, scene, script, samples, render_seconds):
        report_gpu = kube.exec(name, "nvidia-smi", "--query-gpu=name,uuid", "--format=csv,noheader").decode().strip()
        entries = report_gpu.splitlines()
        if len(entries) != 1:
            raise FactoryError("Expected exactly one GPU visible to the container")
        gpu_name, _, gpu_uuid = entries[0].rpartition(",")
        if not GPU_NAME.search(gpu_name) or not re.fullmatch(r"GPU-[0-9a-fA-F-]{36}", gpu_uuid.strip()):
            raise FactoryError("nvidia-smi did not report the expected RTX 2070 SUPER Max-Q GPU")
        uploaded = {"scene.blend": scene, "gpu_render.py": script}
        for filename, contents in uploaded.items():
            remote = f"{REMOTE}/{filename}"
            kube.exec(name, "sh", "-c", 'cat > "$1"', "upload", remote, data=contents, timeout=120)
            self.remote_hash(kube, name, remote, contents)
        kube.exec(
            name, "blender", "--disable-autoexec", "-b", f"{REMOTE}/scene.blend",
            "--python-exit-code", "42", "--python", f"{REMOTE}/gpu_render.py", "--",
            "--output", f"{REMOTE}/preview.png", "--report", f"{REMOTE}/render-report.json",
            "--backend", "CUDA", "--samples", str(samples), timeout=render_seconds,
            transcript=run / "render.log",
        )
        retrieved = {}
        for filename in FILES[:2]:
            remote = f"{REMOTE}/{filename}"
            data = kube.exec(name, "cat", remote, timeout=120)
            self.remote_hash(kube, name, remote, data)
            (run / filename).write_bytes(data)
            retrieved[filename] = data
        report = read_json(run / "render-report.json")
        verify_report(report, retrieved["preview.png"], samples)
        return {"name": gpu_name.strip(), "uuid": gpu_uuid.strip(), "report": report}

    def remote_hash(self, kube, name, remote, contents):
        checksum = kube.exec(name, "sha256sum", remote).decode().split()
        if checksum != [digest(contents), remote]:
            raise FactoryError(f"Transferred bytes failed SHA-256 check: {Path(remote).name}")

    def latest_run(self, out):
        latest = out / "latest.json"
        if not latest.exists():
            return None
        run_id = read_json(latest)["run_id"]
        if not RUN_ID.fullmatch(run_id):
            raise FactoryError("Invalid render attempt ID")
        return out / "runs" / run_id

    def reconcile(self, out):
        run = self.latest_run(out)
        if run is None:
            return
        path = run / "state.json"
        state = read_json(path)
        if state["cleanup"] == "PENDING":
            kube = self.kube_factory(state["context"], run / "kubernetes.log")
            state["cleanup"] = kube.cleanup(f"factory-render-{run.name}", run.name, state.get("pod_uid"))
            state.pop("cleanup_error", None)
            if state["state"] == "RUNNING":
                state.update({"state": "INTERRUPTED", "finished_at": now()})
            write_json(path, state)

    def status(self, out, source, verify):
        path = out / "result.json"
        if path.exists() or path.is_symlink():
            return self.verify(out, source) if verify else read_json(path)
        if verify:
            raise FactoryError(f"No completed GPU render for {source['sku']}")
        run = self.latest_run(out)
        return {"source": source, **(read_json(run / "state.json") if run else {"state": "NOT_SUBMITTED"})}

    def verify(self, out, source):
        with open_file(out, ["result.json"]) as stream:
            result = parse_json(stream)
        if not isinstance(result, dict):
            raise FactoryError("GPU result must be a JSON object")
        repo, sep, image_digest = str(result.get("image", "")).partition("@")
        if (
            not sep or repo != REPOSITORY or not DIGEST.fullmatch(image_digest)
            or not result.get("image_id") or result.get("schema_version") != 1 or result.get("state") != "COMPLETED"
            or result.get("source") != source or result.get("node") != NODE or result.get("namespace") != NAMESPACE
            or result.get("cleanup") not in {"DELETED", "ABSENT"}
            or not RUN_ID.fullmatch(result.get("run_id", ""))
            or result.get("pod") != f"factory-render-{result['run_id']}"
            or set(result.get("artifacts", {})) != set(FILES)
        ):
            raise FactoryError("GPU result does not match the registered design or owned run")
        for filename, item in result["artifacts"].items():
            with open_file(out, ["runs", result["run_id"], filename]) as stream:
                data = stream.read()
            if len(data) != item["bytes"] or digest(data) != item["sha256"]:
                raise FactoryError(f"GPU result SHA-256 or size mismatch: {filename}")
            if filename == "preview.png":
                png = data
            elif filename == "render-report.json":
                report = parse_json(BytesIO(data))
        verify_report(report, png, result["samples"])
        if result["gpu"]["report"] != report:
            raise FactoryError("GPU result embedded report differs from the hashed report")
        return result
