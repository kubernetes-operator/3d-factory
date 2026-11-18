"""Read-only discovery and lifecycle operations for a single owned render Pod."""
import hashlib
import json
import re
import subprocess
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from workers.cad.storage import FactoryError, json_bytes

NODE = "playcekubewrk03"
NAMESPACE = "model-factory"
GPU = "nvidia.com/gpu"
IMAGE = "registry.local.cloud:5000/3d/blender-gpu:5.0.1"
REPOSITORY, TAG = IMAGE.rsplit(":", 1)
TAINT = {"key": GPU, "value": "rtx2070", "effect": "NoSchedule"}
OWNER = "3d-factory.local/render-run"
GPU_NAME = re.compile(r"\bRTX 2070 SUPER(?: with)? Max-Q(?: Design)?\b", re.IGNORECASE)
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def pod_spec(run_id, image, deadline):
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {
            "name": f"factory-render-{run_id}",
            "namespace": NAMESPACE,
            "labels": {"app.kubernetes.io/name": "factory-gpu-render"},
            "annotations": {OWNER: run_id},
        },
        "spec": {
            "nodeSelector": {"kubernetes.io/hostname": NODE},
            "affinity": {"nodeAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": {
                "nodeSelectorTerms": [{"matchFields": [
                    {"key": "metadata.name", "operator": "In", "values": [NODE]},
                ]}],
            }}},
            "tolerations": [{**TAINT, "operator": "Equal"}],
            "restartPolicy": "Never",
            "activeDeadlineSeconds": deadline,
            "terminationGracePeriodSeconds": 5,
            "automountServiceAccountToken": False,
            "containers": [{
                "name": "blender",
                "image": image,
                "imagePullPolicy": "IfNotPresent",
                "command": ["sleep", str(deadline)],
                "resources": {
                    "requests": {"cpu": "500m", "memory": "2Gi", GPU: 1},
                    "limits": {"cpu": "4", "memory": "8Gi", GPU: 1},
                },
                "securityContext": {
                    "runAsNonRoot": True, "runAsUser": 10001, "runAsGroup": 10001,
                    "allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]},
                    "seccompProfile": {"type": "RuntimeDefault"},
                },
            }],
        },
    }


def validate_node(node, assigned):
    spec, status = node["spec"], node["status"]
    if node["metadata"]["name"] != NODE or node["metadata"]["labels"].get("kubernetes.io/hostname") != NODE:
        raise FactoryError(f"Unexpected node identity; expected {NODE}")
    if spec.get("unschedulable") or not any(
        c.get("type") == "Ready" and c.get("status") == "True" for c in status.get("conditions", [])
    ):
        raise FactoryError(f"{NODE} is unavailable for scheduling")
    allocatable = int(status.get("allocatable", {}).get(GPU, 0))
    if allocatable < 1:
        raise FactoryError(f"{NODE} has no allocatable {GPU}")
    taints = spec.get("taints", [])
    if not any(all(taint.get(key) == value for key, value in TAINT.items()) for taint in taints):
        raise FactoryError(f"{NODE} is missing the expected GPU taint")
    if any(
        taint.get("effect") in {"NoSchedule", "NoExecute"}
        and not all(taint.get(key) == value for key, value in TAINT.items())
        for taint in taints
    ):
        raise FactoryError(f"{NODE} has an additional scheduling taint")

    for pod in assigned["items"]:
        pod_specification = pod["spec"]
        if pod_specification.get("nodeName") != NODE:
            raise FactoryError("Kubernetes returned a Pod outside the node field selector")
        if pod.get("status", {}).get("phase") in {"Succeeded", "Failed"}:
            continue
        containers = pod_specification.get("containers", []) + pod_specification.get("initContainers", [])
        claims_gpu = any(
            int(container.get("resources", {}).get(key, {}).get(GPU, 0)) > 0
            for container in containers for key in ("requests", "limits")
        )
        if claims_gpu or int(pod_specification.get("overhead", {}).get(GPU, 0)) > 0:
            raise FactoryError(f"{NODE} GPU is already requested by an active Pod")
    cached = {
        name.split("@", 1)[1] for image in status.get("images", []) for name in image.get("names", [])
        if name.startswith(f"{REPOSITORY}@") and DIGEST.fullmatch(name.split("@", 1)[1])
    }
    return {
        "node": NODE, "allocatable_gpu": allocatable, "active_gpu_claims": 0, "taint": TAINT,
        "cached_candidate_digests": sorted(cached),
    }


def resolve_image():
    """Confirm the designated image exists and pin the manifest bytes by digest."""
    host, repo = REPOSITORY.split("/", 1)
    url = f"https://{host}/v2/{repo}/manifests/{TAG}"
    accept = ", ".join((
        "application/vnd.oci.image.manifest.v1+json", "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
    ))
    try:
        with urlopen(Request(url, headers={"Accept": accept}), timeout=15) as response:
            if urlsplit(response.geturl()).netloc != host or urlsplit(response.geturl()).scheme != "https":
                raise FactoryError("Registry manifest redirected outside the configured endpoint")
            digest = response.headers.get("Docker-Content-Digest", "")
            data = response.read(4 * 1024 * 1024 + 1)
    except OSError as exc:
        raise FactoryError(f"Cannot inspect candidate registry image {IMAGE} ({type(exc).__name__}): {exc}") from exc
    if len(data) > 4 * 1024 * 1024 or not DIGEST.fullmatch(digest) or digest != "sha256:" + hashlib.sha256(data).hexdigest():
        raise FactoryError("Registry image manifest digest is unavailable or inconsistent")
    manifest = json.loads(data)
    if manifest.get("schemaVersion") != 2 or not (manifest.get("config") or manifest.get("manifests")):
        raise FactoryError("Expected an OCI or Docker v2 image manifest")
    return f"{REPOSITORY}@{digest}"


class Kubernetes:
    def __init__(self, context=None, log=None):
        self.context = context
        self.log = log

    def command(self, *args, timeout=30, data=None, transcript=None):
        command = ["kubectl"]
        if self.context:
            command.extend(["--context", self.context])
        command.extend(args)
        if self.log:
            with self.log.open("a", encoding="utf-8") as stream:
                stream.write(f"{args[0]} {args[1] if len(args) > 1 else ''}\n")
        destination = None
        try:
            if transcript:
                destination = transcript.open("ab")
            result = subprocess.run(
                command, input=data if data is not None else b"", timeout=timeout, check=False,
                stdout=destination or subprocess.PIPE,
                stderr=destination or subprocess.PIPE,
            )
        except subprocess.TimeoutExpired as exc:
            raise FactoryError(f"kubectl {args[0]} timed out after {timeout:g}s") from exc
        finally:
            if destination:
                destination.close()
        if result.returncode:
            details = (result.stderr or b"").decode("utf-8", "replace").strip()[-1500:]
            if transcript:
                details = f"see {transcript.name}"
            raise FactoryError(f"kubectl {args[0]} failed ({result.returncode}): {details}")
        return result.stdout

    def bound_context(self):
        if self.context is None:
            self.context = self.command("config", "current-context").decode().strip()
        if not self.context:
            raise FactoryError("Kubernetes context is unavailable")
        return self.context

    def preflight(self):
        self.bound_context()
        permissions = [
            ("get", f"nodes/{NODE}"),
            ("list", "pods", "--all-namespaces"),
            *[(verb, "pods", "-n", NAMESPACE) for verb in ("create", "get", "list", "watch", "delete")],
            ("create", "pods", "--subresource=exec", "-n", NAMESPACE),
        ]
        for verb, resource, *scope in permissions:
            try:
                allowed = self.command("auth", "can-i", verb, resource, *scope).strip()
            except FactoryError as exc:
                raise FactoryError(f"Cannot validate permission {verb} {resource}: {exc}") from exc
            if allowed != b"yes":
                raise FactoryError(f"Kubernetes RBAC denied {verb} {resource}")
        node = json.loads(self.command("get", "node", NODE, "-o", "json"))
        assigned = json.loads(self.command(
            "get", "pods", "-A", "--field-selector", f"spec.nodeName={NODE}", "-o", "json",
        ))
        return {"context": self.context, "namespace": NAMESPACE, **validate_node(node, assigned)}

    def create(self, spec):
        return json.loads(self.command("create", "-f", "-", "-o", "json", "--request-timeout=30s", data=json_bytes(spec), timeout=45))

    def get(self, name):
        data = self.command("get", "pod", name, "-n", NAMESPACE, "--ignore-not-found=true", "-o", "json")
        return json.loads(data) if data.strip() else None

    def wait(self, name, seconds):
        self.command(
            "wait", "-n", NAMESPACE, "--for=condition=Ready", f"pod/{name}",
            f"--timeout={seconds}s", timeout=seconds + 5,
        )

    def exec(self, name, *remote, data=None, timeout=30, transcript=None):
        stdin = ["-i"] if data is not None else []
        return self.command(
            "exec", "-n", NAMESPACE, name, "-c", "blender", *stdin, "--", *remote,
            data=data, timeout=timeout, transcript=transcript,
        )

    def cleanup(self, name, run_id, uid):
        pod = self.get(name)
        if pod is None:
            return "ABSENT"
        metadata = pod["metadata"]
        if metadata.get("annotations", {}).get(OWNER) != run_id or (uid and metadata.get("uid") != uid):
            return "NOT_OWNED"
        uid = metadata["uid"]
        if not metadata.get("deletionTimestamp"):
            options = {"apiVersion": "v1", "kind": "DeleteOptions", "preconditions": {"uid": uid}}
            self.command(
                "delete", "--raw", f"/api/v1/namespaces/{NAMESPACE}/pods/{name}", "-f", "-",
                data=json_bytes(options),
            )
        until = time.monotonic() + 45
        while time.monotonic() < until:
            remaining = self.get(name)
            if remaining is None or remaining["metadata"].get("uid") != uid:
                return "DELETED"
            time.sleep(1)
        raise FactoryError(f"Pod cleanup could not be confirmed for {name}")
