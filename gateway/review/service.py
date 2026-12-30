"""Read verified factory data and delegate decisions to the existing workflow."""
import base64
import binascii
import hashlib
from html import escape
from io import BytesIO
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile, ZipFile

from gateway.releases.assets import Assets
from gateway.releases.design import Requests, digest, event
from gateway.releases.manager import LICENSE_CHOICES, PUBLIC_FIELDS, ReleaseManager
from workers.cad.design import ID, ROOT
from workers.cad.storage import (FactoryError, directory, open_file, parse_json, path_parts, read_json,
                                 revision_lock, write_json)

HASH = re.compile(r"[a-f0-9]{64}")
SKU = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)*")
MAX_PHOTO = 8 * 1024 * 1024
MODEL_LIMIT = 128 * 1024 * 1024


class Denied(FactoryError):
    pass


def require_role(principal, role):
    if role not in principal[1]:
        raise Denied("이 작업에는 별도 승인 권한이 필요합니다.")


def audit(items):
    return [{key: item[key] for key in ("actor", "action", "at", "scope", "url", "replacement_release_id") if key in item}
            for item in items]


def clean_text(value, limit=4096, required=True):
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise FactoryError("입력값을 확인하세요.")
    return value.strip()


class ReviewService:
    def __init__(self, root=ROOT, requests=None, assets=None, manager=None):
        self.root = root
        self.requests = requests or Requests(root)
        self.cad = self.requests.cad
        self.assets = assets or Assets(root)
        self.releases = manager or ReleaseManager(root, self.requests, self.assets)
        self.work = directory(self.cad.runtime.parent / "review")

    def trials(self):
        from gateway.trials.manager import TrialManager
        return TrialManager(self.root, self.requests, self.assets, self.releases)

    def trial_list(self, args):
        from gateway.trials.quality import FAILURES, NUMERIC, PHOTO_ROLES, VISUAL
        _, manifest, model = self.model(args)
        manager = self.trials()
        with manager.queue.store.transaction() as db:
            from gateway.registry import printers
            devices = [{"id": item["printer_id"], "model": item["printer_model"]} for item in printers(db)]
        return {"trials": manager.list(manifest["design_id"], manifest["version"], model["sku"]),
                "devices": devices, "failures": FAILURES, "numeric": NUMERIC, "visual": VISUAL, "photos": PHOTO_ROLES}

    def trial_action(self, action, body, principal):
        roles = {"create": "trial", "prepare": "trial", "start": "trial", "finish": "trial",
                 "photo": "qa", "qa-policy": "qa", "inspect": "qa", "correction": "qa",
                 "approve": "print", "qualify": "production"}
        if action not in roles:
            raise FactoryError("Unknown trial action")
        require_role(principal, roles[action])
        manager = self.trials()
        if action == "create":
            return manager.create(body, principal[0])
        trial_id = body["trial_id"]
        data = body["data"]
        if action == "photo":
            data = {**data, "contents": base64.b64decode(data["content"], validate=True)}
        return manager.apply(trial_id, action, data, principal[0])

    def trial_photo(self, trial_id, role):
        from gateway.trials.quality import MAX_PHOTO
        manager = self.trials()
        item = manager.record(trial_id)["photos"][role]
        payload = self.verified_bytes(manager.folder, {**item, "path": f'photos/{trial_id}/{item["path"]}'}, MAX_PHOTO)
        return ("image/png" if item["extension"] == "png" else "image/jpeg"), payload

    def design_key(self, args):
        key, version = args["design"], int(args["version"])
        if not isinstance(key, str):
            raise FactoryError("Invalid design ID")
        self.cad.lock_path(key, version)
        return key, version

    def versions(self, key):
        parent = self.cad.registry / key
        if parent.is_symlink() or not parent.is_dir():
            return []
        return sorted(int(p.name) for p in parent.iterdir()
                      if re.fullmatch(r"[1-9][0-9]{0,8}", p.name) and not p.is_symlink()
                      and p.is_dir() and (p / "manifest.json").is_file())

    def design_record(self, key, version):
        try:
            versions = self.requests.load(key)["versions"]
            return versions, self.requests.revision(versions, version)
        except (FileNotFoundError, FactoryError):
            return [], None

    def model(self, args):
        key, version = self.design_key(args)
        sku = args["sku"]
        if not isinstance(sku, str) or not SKU.fullmatch(sku) or len(sku) > 64:
            raise FactoryError("Invalid SKU")
        folder = self.cad.folder(key, version)
        receipt = self.cad.receipt(key, version)
        self.cad.check_sources(folder, receipt)
        manifest = self.cad.manifest(folder, receipt)
        model = next((m for m in manifest["models"] if m["sku"] == sku), None)
        if model is None:
            raise FactoryError("SKU is unavailable")
        return folder, manifest, model

    def model_list(self):
        rows = []
        for parent in sorted(self.cad.registry.iterdir()):
            key = parent.name
            if parent.is_symlink() or not ID.fullmatch(key) or len(key) > 24:
                continue
            for version in reversed(self.versions(key)):
                try:
                    folder = self.cad.folder(key, version)
                    receipt = self.cad.receipt(key, version)
                    self.cad.check_sources(folder, receipt)
                    manifest = self.cad.manifest(folder, receipt)
                    versions, request = self.design_record(key, version)
                    approved = bool(request and self.requests.approval(versions, version))
                except (FactoryError, OSError, KeyError):
                    rows.append({"design": key, "version": version, "cad": "BLOCKED", "sku": None})
                    continue
                category = receipt["submission"].get("metadata", {}).get("category")
                if category is None and key == "DESK-PEN-HOLDER-001":
                    category = "데스크·사무"
                for model in manifest["models"]:
                    try:
                        count = sum(1 for _ in self.assets.slices(manifest, model))
                    except (FactoryError, OSError, KeyError, BadZipFile):
                        count = None
                    try:
                        render = "GPU_RENDER" if self.assets.preview(manifest, model) else "CAD_RENDER"
                    except (FactoryError, OSError, KeyError):
                        render = "VERIFY_RENDER_ARTIFACT"
                    rows.append({"design": key, "version": version, "sku": model["sku"],
                                 "variation": model["variation_id"], "cad": "VERIFIED", "category": category or "기타",
                                 "subcategory": receipt["submission"].get("metadata", {}).get("subcategory") or manifest["product_type"],
                                 "candidate_count": count, "render": render,
                                 "approval": "DESIGN_APPROVED" if approved else "PENDING_DESIGN_REVIEW"})
        return rows

    def publication_drafts(self, design, version, sku):
        results = []
        for kind in ("print", "makerworld"):
            parent = self.cad.runtime.parent / "releases" / kind
            if parent.is_symlink() or not parent.is_dir():
                continue
            for path in sorted(parent.iterdir()):
                if path.is_symlink() or not HASH.fullmatch(path.name):
                    continue
                try:
                    with open_file(path, ["manifest.json"]) as stream:
                        data = parse_json(stream)
                    identity = data["identity"]
                    if (identity["design_id"], identity["version"], identity["sku"]) != (design, version, sku):
                        continue
                    item = {"kind": kind, "id": path.name,
                            "files": {name: {k: f[k] for k in ("sha256", "bytes", "role")}
                                      for name, f in data["files"].items()},
                            "listing": data["listing"],
                            "project": data["project_3mf"]["state"],
                            "profile_id": data["selected_profile"],
                            "has_photo": bool(data["physical_print"]),
                            "trial_evidence": data.get("trial_evidence"),
                            "history": audit(self.releases.audit(path)["history"])}
                    try:
                        view = self.releases.operate(kind, path.name, "validate")
                        item.update({key: view[key] for key in ("state", "readiness", "blockers",
                                                               "approval_active", "review_sha256")})
                        if kind == "print" and data["project_3mf"]["state"] == "COMPATIBILITY_ATTESTED":
                            item["project_studio_version"] = data["project_3mf"]["studio_version"]
                        item["url"] = view["publication"]["url"] if view["publication"] else None
                    except (FactoryError, OSError, KeyError, BadZipFile):
                        item.update(state="BLOCKED", readiness="BLOCKED", blockers=["VERIFY_MANIFEST_AND_ARTIFACTS"],
                                    approval_active=False)
                    results.append(item)
                except (FactoryError, OSError, KeyError, TypeError):
                    continue
        return results

    def candidates(self, manifest, model):
        key, version, sku = manifest["design_id"], manifest["version"], model["sku"]
        try:
            profiles = list(self.assets.slices(manifest, model))
        except (ValueError, OSError, KeyError, BadZipFile):
            return [{"profile_id": profile_id, "printer_model": self.assets.slicer.profiles.definition(profile_id)["printer_model"],
                     "status": "VERIFY_SLICE_ARTIFACTS"} for profile_id in self.assets.slicer.profiles.select()]
        found = {}
        for _, row, profile in profiles:
            found[row["profile_id"]] = {
                **self.releases.profile_metadata(row, profile),
                "status": row["slicing_status"],
                "archive_validation": row["archive_validation"],
                "profile": profile["machine_profile"],
            }
            found[row["profile_id"]].pop("render_reference", None)
        # The local QA report is supplemental. Match its archive digest to each verified candidate.
        qa = self.cad.runtime.parent / "production" / key / str(version) / "printability-review.json"
        if qa.is_file() and not qa.is_symlink():
            for item in read_json(qa).get("candidates", []):
                row = item["result"]
                candidate = found.get(row["profile_id"])
                if candidate and row["sku"] == sku and row["sliced_3mf_sha256"] == candidate["sliced_3mf_sha256"]:
                    numeric = item["numeric_review"]
                    candidate["warnings"] = numeric.get("warnings", []) + list(numeric.get("features", {}))
        reviews = self.gui_history()
        result = []
        for profile_id in self.assets.slicer.profiles.select():
            if profile_id in found:
                candidate = found[profile_id]
                scope = self.gui_scope(manifest, sku, candidate)
                candidate["review_sha256"] = digest(scope)
                entries = [e for e in reviews if e["scope"] == scope][-5:]
                candidate["gui"] = [{**public, **{k: stored[k] for k in ("result", "studio_version", "note")}}
                                    for public, stored in zip(audit(entries), entries, strict=True)]
                result.append(candidate)
            else:
                result.append({"profile_id": profile_id,
                               "printer_model": self.assets.slicer.profiles.definition(profile_id)["printer_model"],
                               "status": "NOT_SUBMITTED"})
        return result

    def detail(self, args):
        _, manifest, model = self.model(args)
        key, version = manifest["design_id"], manifest["version"]
        versions, request = self.design_record(key, version)
        prior = []
        for older in reversed([item for item in self.versions(key) if item < version]):
            folder = self.cad.folder(key, older)
            try:
                prev = self.cad.manifest(folder, self.cad.receipt(key, older))
            except (FactoryError, OSError, KeyError):
                continue
            match = next((m for m in prev["models"] if m["variation_id"] == model["variation_id"]), None)
            if match:
                prior.append({"version": older, "sku": match["sku"], "spec": match["specification_mm"],
                              "parameters": match.get("parameters", {})})
        try:
            gpu = self.assets.preview(manifest, model)
            render = "GPU_RENDER" if gpu else "CAD_RENDER"
        except (ValueError, OSError, KeyError):
            render = "VERIFY_RENDER_ARTIFACT"
        return {"design": key, "version": version, "sku": model["sku"], "cad": "VERIFIED", "render": render,
                "files": {name: item["sha256"] for name, item in model["artifacts"].items()},
                "spec": model["specification_mm"], "parameters": model.get("parameters", {}),
                "validation": model["validation"], "previous": prior,
                "design_state": ("DESIGN_APPROVED" if request and self.requests.approval(versions, version)
                                 else "PENDING_DESIGN_REVIEW"),
                "request_state": request["state"] if request else "UNLINKED",
                "latest": not versions or request is versions[-1],
                "design_history": audit(request["history"]) if request else [],
                "review_sha256": digest(self.requests.scope(request)) if request and request.get("manifest_sha256") else None,
                "candidates": self.candidates(manifest, model),
                "releases": self.publication_drafts(key, version, model["sku"]),
                "licenses": LICENSE_CHOICES}

    @staticmethod
    def verified_bytes(folder, record, limit=MODEL_LIMIT):
        if not 0 < record["bytes"] <= limit:
            raise FactoryError("File exceeds review limit")
        with open_file(folder, path_parts(record["path"])) as stream:
            contents = stream.read(record["bytes"] + 1)
        if len(contents) != record["bytes"] or hashlib.sha256(contents).hexdigest() != record["sha256"]:
            raise FactoryError("File integrity check failed")
        return contents

    def asset(self, args):
        folder, manifest, model = self.model(args)
        kind = args["asset"]
        if kind == "PNG":
            preview = self.assets.preview(manifest, model)
            if preview:
                path, record = preview
                return "image/png", self.verified_bytes(self.root, {**record, "path": str(path.relative_to(self.root))})
        if kind not in {"PNG", "STL"}:
            raise Denied("미리보기는 PNG와 STL에 한해 제공됩니다.")
        return ("image/png" if kind == "PNG" else "model/stl"), self.verified_bytes(folder, model["artifacts"][kind])

    def model_download(self, args, principal):
        kind = args["asset"]
        if kind not in {"STL", "STEP"}:
            raise Denied("STL과 STEP 모델을 다운로드할 수 있습니다.")
        if kind == "STEP" and not principal[1].intersection({"designer", "print"}):
            raise Denied("STEP 다운로드에는 디자인 또는 출력 역할이 필요합니다.")
        folder, _, model = self.model(args)
        name = f'{model["sku"]}.{kind.lower()}'
        return name, self.verified_bytes(folder, model["artifacts"][kind])

    def presentation_download(self, args):
        folder, manifest, _ = self.model(args)
        title = f'{manifest["design_id"]} · v{manifest["version"]}'
        total = 0
        cards = []
        output = BytesIO()
        with ZipFile(output, "w") as bundle:
            for model in manifest["models"]:
                file = model["artifacts"]["PNG"]
                total += file["bytes"]
                if total > MODEL_LIMIT:
                    raise FactoryError("Product presentation exceeds download limit")
                name = model["sku"] + ".png"
                bundle.writestr(name, self.verified_bytes(folder, file))
                dimensions = model["specification_mm"]
                size = " × ".join(str(dimensions[k]) for k in ("width_mm", "depth_mm", "height_mm"))
                cards.append(f'<article><img src="{escape(name)}" alt="{escape(model["sku"])}">'
                             f'<h2>{escape(model["variation_id"])}</h2><p>{escape(size)} mm</p></article>')
            html = ('<!doctype html><html lang="ko"><meta charset="utf-8">'
                    '<meta name="viewport" content="width=device-width,initial-scale=1">'
                    f'<title>{escape(title)}</title><style>'
                    'body{font:1rem system-ui;margin:clamp(1rem,5vw,4rem);background:#f5f5f4;color:#1c1917}'
                    'main{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,16rem),1fr));gap:1rem}'
                    'article{background:white;padding:1rem;border-radius:.8rem}img{width:100%;height:auto}'
                    f'</style><h1>{escape(title)}</h1><main>{"".join(cards)}</main></html>')
            bundle.writestr("index.html", html.encode())
        return f'{manifest["design_id"]}-v{manifest["version"]}-presentation.zip', output.getvalue()

    def release_image(self, release_id, image):
        if not HASH.fullmatch(release_id) or image not in {"preview", "photo"}:
            raise FactoryError("Invalid release image")
        data = self.releases.operate("makerworld", release_id, "validate")["manifest"]
        name = "preview.png" if image == "preview" else (data["physical_print"] or {}).get("file")
        if not name or name not in data["files"]:
            raise FileNotFoundError("Release image unavailable")
        content_type = "image/png" if name.endswith(".png") else "image/jpeg"
        return content_type, self.verified_bytes(self.releases.location("makerworld", release_id),
                                                {**data["files"][name], "path": name}, MAX_PHOTO)

    def design_action(self, action, data, principal):
        require_role(principal, "designer")
        key, version = self.design_key(data)
        actor = principal[0]
        if action == "review":
            updated = self.requests.review(key, version, actor)
            return {"state": updated["state"], "review_sha256": updated["review_sha256"]}
        if action not in {"approve", "revoke"}:
            raise FactoryError("Invalid design action")
        updated = self.requests.approve(key, version, actor, data.get("review_sha256"), revoke=action == "revoke")
        return {"state": updated["state"]}

    @staticmethod
    def gui_scope(manifest, sku, candidate):
        return {"manifest_sha256": digest(manifest), "sku": sku, "profile_id": candidate["profile_id"],
                "gcode_sha256": candidate["sliced_3mf_sha256"], "config_sha256": candidate["config_sha256"]}

    def gui_history(self):
        try:
            with open_file(self.work, ["studio-gui.json"]) as source:
                return parse_json(source)["history"]
        except FileNotFoundError:
            return []

    def gui_review(self, data, principal):
        require_role(principal, "print")
        _, manifest, model = self.model(data)
        candidate = next((p for p in self.candidates(manifest, model)
                          if p["profile_id"] == data["profile_id"] and p.get("review_sha256")), None)
        if not candidate or candidate["review_sha256"] != data.get("review_sha256"):
            raise FactoryError("후보 파일이 바뀌었습니다. 검토 화면을 갱신하세요.")
        if data["result"] not in {"PASSED", "ISSUES_FOUND"}:
            raise FactoryError("Invalid GUI review result")
        scope = self.gui_scope(manifest, model["sku"], candidate)
        version = clean_text(data["studio_version"], 64)
        note = clean_text(data.get("note", ""), 1500, required=data["result"] == "ISSUES_FOUND")
        with revision_lock(self.work / "studio-gui.lock"):
            record = {"history": self.gui_history()}
            event(record, "MAC_STUDIO_GUI_REVIEW", principal[0], scope=scope,
                  result=data["result"], studio_version=version, note=note)
            write_json(self.work / "studio-gui.json", record)
        return {"state": "RECORDED"}

    def release_action(self, action, data, principal):
        kind, key = data["kind"], data["id"]
        if kind not in {"print", "makerworld"} or not isinstance(key, str) or not HASH.fullmatch(key):
            raise FactoryError("Invalid release identity")
        require_role(principal, "print" if kind == "print" else "publisher")
        actor = principal[0]
        if action == "revise" and kind == "makerworld":
            with revision_lock(self.work / f"listing-{key}.lock"):
                return self.revise_makerworld(key, data, actor)
        if action == "download":
            result = self.releases.operate(kind, key, "package")
            return self.verified_bytes(self.root, result)
        if action not in {"approve", "revoke", "record-publication"} or (kind != "makerworld" and action == "record-publication"):
            raise FactoryError("Invalid release operation")
        result = self.releases.operate(kind, key, action, actor=actor, reviewed=data.get("review_sha256"),
                                       url=data.get("url"))
        return {field: result[field] for field in ("release_id", "state", "approval_active") if field in result}

    def save_photo(self, item, actor, project_sha256, render_hashes):
        if not isinstance(item, dict):
            raise FactoryError("실물 사진 입력을 확인하세요.")
        try:
            contents = base64.b64decode(item["content"], validate=True)
        except (ValueError, TypeError, binascii.Error):
            raise FactoryError("사진을 읽을 수 없습니다.") from None
        suffix = (".png" if contents.startswith(b"\x89PNG\r\n\x1a\n") else
                  ".jpg" if contents.startswith(b"\xff\xd8\xff") else None)
        if not suffix or not 0 < len(contents) <= MAX_PHOTO:
            raise FactoryError("8 MiB 이하 PNG 또는 JPEG 실물 사진을 선택하세요.")
        photo_hash = hashlib.sha256(contents).hexdigest()
        if photo_hash in render_hashes:
            raise FactoryError("렌더 미리보기는 실물 사진으로 등록할 수 없습니다.")
        evidence = clean_text(item.get("evidence"), 1500)
        if item.get("confirmed") is not True:
            raise FactoryError("동일 프로젝트로 실제 출력했음을 확인하세요.")
        folder = directory(self.cad.inbox / "review-photos")
        name = photo_hash + suffix
        with revision_lock(self.work / "photo.lock"):
            if not (folder / name).exists():
                with NamedTemporaryFile(dir=folder, delete=False) as upload:
                    temporary = Path(upload.name)
                    try:
                        upload.write(contents)
                        upload.flush()
                        os.replace(temporary, folder / name)
                    finally:
                        temporary.unlink(missing_ok=True)
            self.verified_bytes(folder, {"path": name, "sha256": photo_hash, "bytes": len(contents)}, MAX_PHOTO)
        return {"photo": f"review-photos/{name}", "photo_sha256": photo_hash, "verified_by": actor,
                "evidence": evidence, "project_sha256": project_sha256}

    def revise_makerworld(self, key, data, actor):
        view = self.releases.operate("makerworld", key, "validate")
        old = view["manifest"]
        if "SUPERSEDED_RELEASE" in view["blockers"] or view["publication"]:
            raise FactoryError("최신 게시 초안을 선택하세요.")
        fields = data["listing"]
        settings = {}
        selected_trial = data.get("trial_id", (old.get("trial_evidence") or {}).get("trial_id"))
        if selected_trial:
            settings["trial_id"] = clean_text(selected_trial, 64)
        for field in PUBLIC_FIELDS:
            if field in {"public_files", "tags", "license", "origin"}:
                continue
            settings[field] = clean_text(fields.get(field, ""), required=False) or None
        settings["license"] = fields.get("license") or None
        settings["origin"] = fields.get("origin") or None
        if settings["license"] not in (None, *LICENSE_CHOICES) or settings["origin"] not in (None, "ORIGINAL", "REMIX"):
            raise FactoryError("Invalid publication selection")
        settings["tags"] = [tag.strip() for tag in clean_text(fields.get("tags", ""), 512, False).split(",") if tag.strip()]
        project = old["project_3mf"]
        if project["state"] == "COMPATIBILITY_ATTESTED":
            source = old["files"]["project.3mf"]["source"]
            settings["project"] = {**project, "file": str((self.root / source).relative_to(self.cad.inbox))}
        identity = old["identity"]
        if data.get("photo"):
            if "project" not in settings:
                raise FactoryError("프로젝트 호환성 검수가 필요합니다.")
            _, _, model = self.model({"design": identity["design_id"], "version": identity["version"],
                                      "sku": identity["sku"]})
            settings["physical_print"] = self.save_photo(data["photo"], actor, project["sha256"],
                {old["files"]["preview.png"]["sha256"], model["artifacts"]["PNG"]["sha256"]})
        elif old["physical_print"]:
            physical = old["physical_print"]
            source = old["files"][physical["file"]]["source"]
            settings["physical_print"] = {**physical, "photo": str((self.root / source).relative_to(self.cad.inbox))}
        selected = fields.get("public_files")
        if not isinstance(selected, list) or set(selected) - {"model.stl", "model.step", "preview.png", "project.3mf", "photo"}:
            raise FactoryError("Invalid public file selection")
        chosen = [item for item in selected if item != "photo"]
        if "photo" in selected and "physical_print" in settings:
            chosen.append("physical-print" + Path(settings["physical_print"]["photo"]).suffix.lower())
        settings["public_files"] = sorted(set(chosen))
        draft = self.releases.create("makerworld", identity["design_id"], identity["version"], identity["sku"],
                                     settings, actor)
        if draft["release_id"] != key:
            self.releases.operate("makerworld", key, "supersede", actor=actor, url=draft["release_id"])
        return {"release_id": draft["release_id"], "state": draft["state"]}
