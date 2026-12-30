"""Private product briefs, source intake and production queue links."""
import base64
import hashlib
import math
import os
import re
import struct
import time
from pathlib import Path
from io import BytesIO
from zipfile import ZipFile
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.parse import urlsplit
from uuid import uuid4

from gateway.artifacts import Artifacts
from gateway.releases.design import OpenTopBox, Requests, digest
from gateway.queue import PrintQueue
from gateway.registry import Registry, printers
from gateway.monitor.worker import LAN_SOURCE, observation
from gateway.store import Store
from workers.cad.design import now
from workers.cad.modeling import DIMENSIONS, HERE, Modeling
from workers.cad.storage import FactoryError, json_bytes, directory, open_file, parse_json, read_json, revision_lock, write_json

CATEGORIES = ("데스크·사무", "수납·정리", "주방", "욕실", "리빙·인테리어", "공구·작업실", "취미", "기타")
DEFAULT_FILAMENTS = ("PLA Basic", "PLA Pure", "PETG Basic")
MODEL_LIMIT = 8 * 1024 * 1024


def text(value, limit):
    if not isinstance(value, str) or not 0 < len(value.strip()) <= limit:
        raise FactoryError("입력값을 확인하세요.")
    return value.strip()


def makerworld_url(value):
    value = text(value, 512)
    url = urlsplit(value)
    if (url.scheme != "https" or url.netloc not in {"makerworld.com", "www.makerworld.com"}
            or not re.fullmatch(r"/(?:[a-zA-Z-]{2,8}/)?models/[1-9][0-9]*(?:-[a-zA-Z0-9_-]+)?/?", url.path)):
        raise FactoryError("MakerWorld 모델 페이지의 HTTPS 주소를 입력하세요.")
    return url._replace(query="", fragment="").geturl()


def source_file(folder, data):
    name = text(data["filename"], 140)
    suffix = name.rsplit(".", 1)[-1].lower()
    payload = base64.b64decode(data["content"], validate=True)
    if not 0 < len(payload) <= MODEL_LIMIT:
        raise FactoryError("모델 파일은 최대 8 MiB입니다.")
    stripped = payload.strip()
    if suffix == "stl":
        binary = len(payload) >= 134 and len(payload) == 84 + 50 * struct.unpack_from("<I", payload, 80)[0]
        if not binary and not (stripped.startswith(b"solid ") and b"facet normal" in stripped and b"endsolid" in stripped[-256:]):
            raise FactoryError("STL 파일 구조를 확인하세요.")
    elif suffix in {"step", "stp"}:
        if not (stripped.startswith(b"ISO-10303-21;") and stripped.endswith(b"END-ISO-10303-21;")):
            raise FactoryError("STEP 파일 구조를 확인하세요.")
    else:
        raise FactoryError("STL 또는 STEP 모델을 선택하세요.")
    sha256 = hashlib.sha256(payload).hexdigest()
    key = f"{sha256}.{suffix}"
    with revision_lock(folder / ".sources.lock"):
        if not (folder / key).exists():
            save_bytes(folder / key, payload)
        with open_file(folder, [key]) as stream:
            if hashlib.sha256(stream.read(MODEL_LIMIT + 1)).hexdigest() != sha256:
                raise FactoryError("저장된 원본 모델의 해시가 다릅니다.")
    return {"filename": name, "sha256": sha256, "storage": key, "size": len(payload)}


def save_bytes(path, data):
    with NamedTemporaryFile(dir=path.parent, prefix=".upload-", delete=False) as stream:
        staging = path.parent / os.path.basename(stream.name)
    try:
        with staging.open("wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


PROMPT_LIMIT = 5000


def catalog_settings(root):
    folder = directory(root / "var" / "review")
    try:
        with open_file(folder, ["catalog.json"]) as stream:
            return parse_json(stream)
    except FileNotFoundError:
        return {"categories": {}, "archived": {}}


def update_catalog(root, change):
    path = root / "var" / "review" / "catalog.json"
    with revision_lock(path.with_suffix(".lock")):
        settings = catalog_settings(root)
        change(settings)
        write_json(path, settings)
    return settings


def categories(root):
    custom = catalog_settings(root)["categories"]
    return [*CATEGORIES, *(name for name in custom if name not in CATEGORIES)]


def add_category(root, actor, data):
    name = text(data["name"], 60)
    if any(ord(char) < 32 or ord(char) == 127 for char in name) or name == "전체":
        raise FactoryError("카테고리 이름을 확인하세요.")
    def change(settings):
        if name not in CATEGORIES:
            settings["categories"].setdefault(name, {"actor": actor, "at": now()})
    return update_catalog(root, change)["categories"]


def set_archive(root, actor, model, archived):
    if type(archived) is not bool:
        raise FactoryError("보관 여부가 필요합니다.")
    def change(settings):
        settings["archived"][model["sku"]] = {"archived": archived, "actor": actor, "at": now()}
    update_catalog(root, change)
    return {"sku": model["sku"], "archived": archived}


def dollhouse_spec(prompt):
    if not re.search(r"인형(?:의)?\s*집|dollhouse", prompt, re.I):
        return None
    match = re.search(r"가로\s*(\d+(?:\.\d+)?)\s*(?:mm)?\s*[x×*]\s*세로\s*(\d+(?:\.\d+)?)\s*(?:mm)?\s*[x×*]\s*높이\s*(\d+(?:\.\d+)?)", prompt, re.I)
    spec = {"product_type": "dollhouse", "metadata": {"material": "PLA Basic" if "pla basic" in prompt.lower() else ""}}
    if match:
        spec.update(zip(("width_mm", "depth_mm", "height_mm"), map(float, match.groups())))
    return spec


def valid_kit(fields):
    bounds = {"width_mm": (160, 240), "depth_mm": (100, 155), "height_mm": (200, 280)}
    spec = {"product_type": "dollhouse", "metadata": {"material": text(fields["material"], 80)}}
    for key, (minimum, maximum) in bounds.items():
        value = fields[key]
        if type(value) not in (int, float) or not minimum <= value <= maximum:
            raise FactoryError(f"{key}: {minimum}~{maximum} mm 범위에서 입력하세요.")
        spec[key] = value
    return spec


def kit_package(path, record):
    kits = directory(path.parent / "kits")
    spec = record["specification_draft"]
    with TemporaryDirectory(dir=kits) as scratch:
        work = Path(scratch)
        target = directory(work / "parts")
        source = work / "spec.json"
        write_json(source, spec)
        engine = Modeling()
        engine.run(work, work / "build.log", [
            engine.python, "-B", str(HERE / "dollhouse.py"), str(source), str(target),
        ])
        checks = read_json(target / "geometry.json")
        files = sorted(f for f in target.iterdir() if f.suffix in {".stl", ".step"})
        if len(files) != 26:
            raise FactoryError("인형의 집 구성품 파일이 누락되었습니다.")
        manifest = {"specification": spec, "parts": checks, "publication": "PRIVATE_REVIEW",
                    "files": {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in files}}
        output = BytesIO()
        with ZipFile(output, "w") as bundle:
            for file in files:
                bundle.write(file, file.name)
            bundle.writestr("manifest.json", json_bytes(manifest))
            bundle.writestr("README.txt", "Stack the two separate open-front floor shells. "
                            "Print the room divider twice, one for each floor. Place the circular floor in the shared front space and the decorative fireplace against a wall. Includes eight "
                            "loose furniture pieces. Check fit and finish edges before use. Prototype; no toy certification.")
        payload = output.getvalue()
    sha256 = hashlib.sha256(payload).hexdigest()
    save_bytes(kits / f"{sha256}.zip", payload)
    return {"sha256": sha256, "bytes": len(payload), "parts": len(checks)}


def download_kit(root, key):
    path = record_path(root, key)
    with open_file(path.parent, [path.name]) as stream:
        record = parse_json(stream)
    package = record.get("kit")
    if not package:
        raise FactoryError("완성된 인형의 집 패키지가 없습니다.")
    with open_file(path.parent / "kits", [f'{package["sha256"]}.zip']) as stream:
        payload = stream.read(package["bytes"] + 1)
    if len(payload) != package["bytes"] or hashlib.sha256(payload).hexdigest() != package["sha256"]:
        raise FactoryError("다운로드 해시 검증에 실패했습니다.")
    return payload


def brief(root, actor, data):
    if not isinstance(data["prompt"], str) or len(data["prompt"]) > PROMPT_LIMIT:
        raise FactoryError(f"디자인 요청은 최대 {PROMPT_LIMIT}자입니다.")
    prompt = text(data["prompt"], PROMPT_LIMIT)
    category = data["category"]
    if category not in categories(root):
        raise FactoryError("생활 카테고리를 선택하세요.")
    url = makerworld_url(data["url"]) if data.get("url") else None
    license_note = text(data["rights"], 500) if url or data.get("source") else None
    work = directory(directory(root / "var" / "review") / "workspace")
    source = source_file(directory(work / "sources"), data["source"]) if data.get("source") else None
    reference = None
    if data.get("reference"):
        from gateway.trials.quality import image_record
        image = base64.b64decode(data["reference"]["content"], validate=True)
        reference = image_record(image)
        references = directory(work / "references")
        with revision_lock(references / ".lock"):
            target = references / f'{reference["sha256"]}.{reference["extension"]}'
            if not target.exists():
                save_bytes(target, image)
    identity = uuid4().hex
    options = [
        {"name": "기본형", "surface": "표준", "wall_delta_mm": 0, "color": "화이트", "edge": "기존 모서리"},
        {"name": "보강형", "surface": "표준", "wall_delta_mm": 0.4, "color": "차콜", "edge": "기존 모서리"},
        {"name": "부드러운 마감", "surface": "무광 후보", "wall_delta_mm": 0, "color": "웜 그레이", "edge": "라운딩 강화"},
    ]
    state = "NEEDS_SOURCE_DOWNLOAD" if url and not source else "NEEDS_REFORM_REVIEW" if source else "NEEDS_INPUT"
    specification = (dollhouse_spec(prompt) or OpenTopBox().text(prompt, None)) if not (url or source) else None
    if specification and specification.get("product_type") == "open_top_box" and specification.get("wall_mm"):
        specification["variations"] = [{"variation_id": "REINFORCED",
                                        "wall_mm": round(specification["wall_mm"] + 0.4, 3)}]
    if (specification and specification.get("product_type") == "open_top_box"
            and not specification.get("_unresolved") and all(specification.get(key) for key in DIMENSIONS)
            and all(specification.get("metadata", {}).get(key) for key in ("material", "function"))):
        state = "READY_FOR_CAD_REVIEW"
    record = {"id": identity, "category": category, "prompt": prompt, "actor": actor, "created_at": now(),
              "state": state, "source_url": url, "rights": license_note, "source": source, "reference_image": reference, "subcategory": text(data["subcategory"], 60) if data.get("subcategory") else None, "variants": options, "specification_draft": specification}
    write_json(work / f"{identity}.json", record)
    return record


def record_path(root, key):
    if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{32}", key):
        raise FactoryError("Invalid brief ID")
    work = directory(directory(root / "var" / "review") / "workspace")
    return work / f"{key}.json"


def attach(root, data):
    path = record_path(root, data["id"])
    with revision_lock(path.with_suffix(".lock")):
        with open_file(path.parent, [path.name]) as stream:
            record = parse_json(stream)
        if record["state"] != "NEEDS_SOURCE_DOWNLOAD":
            raise FactoryError("이 요청은 원본 파일 대기 상태가 아닙니다.")
        record["source"] = source_file(directory(path.parent / "sources"), data["source"])
        record.update(state="NEEDS_REFORM_REVIEW", updated_at=now())
        write_json(path, record)
    return record


def prepare_regeneration(root, actor, data):
    path = record_path(root, data["id"])
    fields = data["specification"]
    if fields["product_type"] == "dollhouse":
        draft = valid_kit(fields)
    else:
        if fields["product_type"] != "open_top_box":
            raise FactoryError("웹 생성에서 지원하는 형상을 선택하세요.")
        dimensions = {key: fields[key] for key in DIMENSIONS}
        if any(type(value) not in (int, float) or not 0 < value <= 10000 for value in dimensions.values()):
            raise FactoryError("치수와 두께를 양수(mm)로 입력하세요.")
        if (min(dimensions["width_mm"], dimensions["depth_mm"]) <= 2 * dimensions["wall_mm"]
                or dimensions["height_mm"] <= dimensions["bottom_mm"]):
            raise FactoryError("벽 또는 바닥 두께가 외형 치수에 맞지 않습니다.")
        draft = {"product_type": "open_top_box", **dimensions,
                 "metadata": {key: text(fields[key], 500) for key in ("material", "function")},
                 "variations": []}
        reinforced = round(dimensions["wall_mm"] + 0.4, 3)
        if min(dimensions["width_mm"], dimensions["depth_mm"]) > 2 * reinforced:
            draft["variations"] = [{"variation_id": "REINFORCED", "wall_mm": reinforced}]
    with revision_lock(path.with_suffix(".lock")):
        with open_file(path.parent, [path.name]) as stream:
            record = parse_json(stream)
        if record["state"] not in {"NEEDS_INPUT", "READY_FOR_CAD_REVIEW", "CAD_FAILED",
                                  "CAD_GENERATING", "CAD_QUEUED", "GENERATED"} or record.get("source") or record.get("source_url"):
            raise FactoryError("이 요청에서는 새 CAD 생성 조건을 입력할 수 없습니다.")
        record.update(state="CAD_QUEUED", specification_draft=draft, updated_at=now(), updated_by=actor)
        record.pop("build_error", None)
        write_json(path, record)
    return record


def build(root, key):
    """Generate a reviewed brief locally, with repeatable request and CAD identities."""
    path = record_path(root, key)
    with revision_lock(path.with_suffix(".lock")):
        with open_file(path.parent, [path.name]) as stream:
            record = parse_json(stream)
        if record["state"] not in {"READY_FOR_CAD_REVIEW", "CAD_GENERATING", "CAD_QUEUED", "CAD_FAILED", "GENERATED"}:
            raise FactoryError("완성된 설계 명세가 필요합니다.")

        def save(state, **details):
            record.update(state=state, updated_at=now(), **details)
            write_json(path, record)
            if os.geteuid() == 0:
                owner = path.parent.stat()
                os.chown(path, owner.st_uid, owner.st_gid, follow_symlinks=False)

        if record["specification_draft"]["product_type"] == "dollhouse":
            save("CAD_GENERATING")
            try:
                package = kit_package(path, record)
            except (OSError, ValueError, KeyError):
                save("CAD_FAILED", build_error="인형의 집 형상 검증에 실패했습니다. 치수와 형상을 확인하세요.")
                raise
            save("GENERATED", kit=package)
            return record

        design_id = "WEB-" + key[:20].upper()
        if record["state"] != "GENERATED":
            save("CAD_GENERATING", design_id=design_id)
        try:
            requests = Requests(root)
            structured = record["specification_draft"]
            spec = {**structured, "metadata": {**structured["metadata"], "category": record["category"],
                                                "subcategory": record.get("subcategory")}}
            signature = digest(spec)
            try:
                latest = requests.load(design_id)["versions"][-1]
            except FileNotFoundError:
                latest = None
            if latest is None:
                draft = requests.request(design_id, record["prompt"])
            elif record.get("build_spec_sha256", signature) != signature and latest["state"] != "DRAFT":
                draft = requests.request(design_id, record["prompt"], previous=latest["version"])
            else:
                draft = latest
            save("CAD_GENERATING", build_spec_sha256=signature)
            if draft["state"] in {"DRAFT", "NEEDS_INPUT"}:
                draft = requests.parse(design_id, draft["version"], spec)
            result = requests.generate(design_id, draft["version"])
        except (OSError, ValueError, KeyError) as exc:
            error = str(exc)[:300] if isinstance(exc, FactoryError) else "CAD 작업 실행 또는 파일 접근 실패"
            save("CAD_FAILED", build_error=error)
            raise
        save("GENERATED", design_id=design_id, design_version=result["version"])
    return record


def reform(root, actor, data):
    key = data["id"]
    factor = data["scale"]
    path = record_path(root, key)
    if type(factor) not in (int, float) or not 0.1 <= factor <= 10:
        raise FactoryError("균일 배율 범위는 0.1~10입니다.")
    work = path.parent
    with open_file(work, [path.name]) as stream:
        source = parse_json(stream)["source"]
    if not source:
        raise FactoryError("원본 모델을 먼저 첨부하세요.")
    with open_file(work / "sources", [source["storage"]]) as stream:
        payload = stream.read(MODEL_LIMIT + 1)
    if hashlib.sha256(payload).hexdigest() != source["sha256"]:
        raise FactoryError("원본 모델의 해시가 다릅니다.")
    suffix = Path(source["storage"]).suffix
    if suffix in {".step", ".stp"}:
        revised = scale_step(work, payload, factor)
        suffix = ".step"
    else:
        smoothing = data.get("smoothing_mm", 0)
        if type(smoothing) not in (int, float) or not 0 <= smoothing <= 2:
            raise FactoryError("STL 스무딩은 0~2 mm 범위에서 지정하세요.")
        revised = scale_stl(payload, factor)
        if smoothing:
            with TemporaryDirectory(dir=work) as scratch:
                folder = Path(scratch)
                source_path, target = folder / "source.stl", folder / "smoothed.stl"
                source_path.write_bytes(revised)
                engine = Modeling()
                try:
                    engine.run(folder, folder / "smooth.log", [
                        engine.python, "-B", str(HERE / "smooth_stl.py"), str(source_path), str(target), str(smoothing),
                    ])
                except FactoryError as exc:
                    raise FactoryError("스무딩에 실패했습니다. 닫힌 단일 STL 솔리드인지 확인하고 이동량을 줄여 다시 시도하세요.") from exc
                with open_file(folder, [target.name]) as stream:
                    revised = stream.read(MODEL_LIMIT + 1)
                if len(revised) > MODEL_LIMIT:
                    raise FactoryError("스무딩 결과가 파일 크기 제한을 초과했습니다.")
    result = {"brief": key, "actor": actor, "source_sha256": source["sha256"], "scale": factor, "smoothing_mm": data.get("smoothing_mm", 0),
              "sha256": hashlib.sha256(revised).hexdigest(), "geometry_state": "NEEDS_DESIGN_REVIEW"}
    revisions = directory(work / "reforms")
    with revision_lock(revisions / ".lock"):
        target = revisions / f'{result["sha256"]}{suffix}'
        if not target.exists():
            save_bytes(target, revised)
        write_json(revisions / f"{digest(result)}.json", result)
    return bytes(revised), suffix


def scale_stl(payload, factor):
    if len(payload) >= 134 and len(payload) == 84 + 50 * struct.unpack_from("<I", payload, 80)[0]:
        revised = bytearray(payload)
        for offset in range(84, len(payload), 50):
            coordinates = struct.unpack_from("<12f", payload, offset)
            if any(not math.isfinite(value) for value in coordinates):
                raise FactoryError("STL에 유효하지 않은 좌표가 있습니다.")
            struct.pack_into("<9f", revised, offset + 12, *(value * factor for value in coordinates[3:]))
        return revised

    def vertex(match):
        coordinates = tuple(float(value) * factor for value in match.groups())
        if any(not math.isfinite(value) for value in coordinates):
            raise FactoryError("STL에 유효하지 않은 좌표가 있습니다.")
        return ("vertex " + " ".join(format(value, ".10g") for value in coordinates)).encode("ascii")

    pattern = rb"(?m)\bvertex[ \t]+([^\s]+)[ \t]+([^\s]+)[ \t]+([^\s]+)[ \t]*(?=\r?$)"
    revised, count = re.subn(pattern, vertex, payload)
    if count < 3 or count % 3 or count != len(re.findall(rb"\bvertex\b", payload)):
        raise FactoryError("ASCII STL의 정점 구조를 확인하세요.")
    return revised


def scale_step(work, payload, factor):
    with TemporaryDirectory(dir=work) as scratch:
        folder = Path(scratch)
        source, output = folder / "source.step", folder / "reformed.step"
        source.write_bytes(payload)
        engine = Modeling()
        engine.run(folder, folder / "reform.log", [
            engine.python, "-B", str(HERE / "reform_step.py"), str(source), str(output), str(factor),
        ])
        with open_file(folder, [output.name]) as stream:
            revised = stream.read(MODEL_LIMIT + 1)
        if not 0 < len(revised) <= MODEL_LIMIT:
            raise FactoryError("리폼한 STEP 파일의 크기 제한을 초과했습니다.")
        return revised


def workspace(root):
    folder = directory(directory(root / "var" / "review") / "workspace")
    briefs = []
    for path in sorted(folder.glob("*.json")):
        with open_file(folder, [path.name]) as stream:
            record = parse_json(stream)
        if record["state"] == "NEEDS_INPUT":
            specification = record.get("specification_draft") or {}
            kit = dollhouse_spec(record["prompt"]) if not record.get("source") else None
            if kit:
                record["specification_draft"] = specification = kit
            metadata = specification.get("metadata", {})
            record["pending_fields"] = (["층·공간 배치와 크기 확인"] if kit else [
                *([] if specification.get("product_type") == "open_top_box" else ["지원 형상 확인"]),
                *(key for key in DIMENSIONS if not specification.get(key)),
                *(key for key in ("material", "function") if not metadata.get(key)),
                *(["해석되지 않은 조건 검토"] if specification.get("_unresolved") else []),
            ])
        briefs.append(record)
    return {"categories": categories(root), "prompt_limit": PROMPT_LIMIT, "filament_defaults": DEFAULT_FILAMENTS, "briefs": briefs,
            "operator_report": operator_report(root)}


def operator_report(root):
    path = root / "config" / "operator-print-report.json"
    return read_json(path) if path.is_file() else None


def filament_catalog(root):
    path = root / "config" / "bambu-filament-catalog.json"
    if path.is_file():
        return read_json(path)["products"]
    return [{"product": name, "family": "PETG" if name == "PETG Basic" else "PLA"} for name in DEFAULT_FILAMENTS]


def fleet(root):
    return [{k: item[k] for k in ("printer_id", "printer_model", "display_name", "location")}
            for item in Registry(Store(root)).list()]


FLEET_EDITABLE = {"display_name", "location", "nozzle_diameter_mm", "nozzle_material"}


def fleet_status(root):
    with Store(root).transaction() as db:
        result = []
        for device in printers(db):
            stamp = time.time()
            reports = [observation(db, device, stamp, source) for source in ("LIVE_HTTPS_READ_ONLY", LAN_SOURCE)]
            observed = max(reports, key=lambda item: (item["state"] == "FRESH", item["state"] != "UNKNOWN",
                                                       item["last_success_at"] if item["last_success_at"] != "UNKNOWN" else ""))
            result.append({**{key: device[key] for key in FLEET_EDITABLE | {"printer_id", "printer_model"}},
                           "observation": {key: observed[key] for key in
                                           ("state", "data_source", "observed_at", "printer_status", "connection_status", "firmware_version", "nozzle_diameter", "ams_attached") if key in observed}})
        return result


def edit_printer(root, actor, body):
    changes = body["changes"]
    if not isinstance(changes, dict) or not changes or set(changes) - FLEET_EDITABLE:
        raise FactoryError("수정 가능한 프린터 항목을 확인하세요.")
    for key, value in changes.items():
        if key != "nozzle_diameter_mm":
            changes[key] = text(value, 80)
    Registry(Store(root)).update(body["printer_id"], changes, actor)
    return {"state": "UPDATED"}


def enqueue(root, actor, data):
    product = text(data["filament_product"], 80)
    family = text(data["filament_family"], 30)
    known = next((row["family"] for row in filament_catalog(root) if row["product"] == product), None)
    if known and family != known:
        raise FactoryError("필라멘트 제품과 소재 계열이 다릅니다.")
    request = {**data["request"], "requested_filament": family, "requested_filament_product": product}
    choice = {"product": product, "request": request}
    key = "web-" + digest(choice)
    job = PrintQueue(Store(root), Artifacts(root)).create(request, key, actor)
    return {"queue": job, "filament_product": product, "transport": "STUDIO_MANUAL_HANDOFF",
            "transport_state": "PENDING_APPROVALS" if product == "PLA Basic" else "NEEDS_EXACT_FILAMENT_PRESET"}
