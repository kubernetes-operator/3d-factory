"""Authenticated review application with explicit client and authority checks."""
from dataclasses import dataclass
from pathlib import Path
from ipaddress import ip_address, ip_network
import re
from threading import BoundedSemaphore, Thread
from urllib.parse import parse_qs
from zipfile import BadZipFile

from workers.cad.storage import FactoryError, json_bytes, parse_json

from .auth import Accounts, ROLES
from .service import Denied, ReviewService, require_role
from . import workspace

STATIC = Path(__file__).parent / "static"
STATIC_TYPES = {"/": ("index.html", "text/html; charset=utf-8"),
                "/app.css": ("app.css", "text/css; charset=utf-8"),
                "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                "/viewer.js": ("viewer.js", "text/javascript; charset=utf-8"),
                "/trial.js": ("trial.js", "text/javascript; charset=utf-8"),
                "/primitive-tools.py": ("primitive-tools.py", "text/plain; charset=utf-8")}
MAX_BODY = 12 * 1024 * 1024
MODEL_QUERY = {"design", "version", "sku"}


@dataclass
class Response:
    content: bytes
    content_type: str
    status: str = "200 OK"
    extra: tuple = ()

    @classmethod
    def json(cls, data, status="200 OK", extra=()):
        return cls(json_bytes(data), "application/json; charset=utf-8", status, extra)


class ReviewApp:
    def __init__(self, root, port, service=None, accounts=None, *, hosts=(), networks=()):
        self.hosts = {f"{host}:{port}" for host in ("127.0.0.1", *hosts)}
        self.networks = (ip_network("127.0.0.1/32"), *networks)
        self.service = service or ReviewService(root)
        self.accounts = accounts or Accounts(root)
        self.cad_slot = BoundedSemaphore(1)

    def __call__(self, env, start):
        try:
            response = self.dispatch(env)
        except Denied as exc:
            response = Response.json({"error": str(exc)}, "403 Forbidden")
        except (FactoryError, OSError, KeyError, TypeError, ValueError, AttributeError, OverflowError, BadZipFile):
            response = Response.json({"error": "요청을 처리할 수 없습니다. 검토 해시, 승인 상태, 입력 또는 파일 무결성을 확인하세요."},
                                     "409 Conflict")
        start(response.status, [
            ("Content-Type", response.content_type),
            ("Content-Length", str(len(response.content))),
            ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"),
            ("X-Frame-Options", "DENY"),
            ("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; "
                                        "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"),
            *response.extra,
        ])
        return [response.content]

    def dispatch(self, env):
        host = env.get("HTTP_HOST")
        try:
            peer = ip_address(env.get("REMOTE_ADDR", ""))
        except ValueError:
            return Response.json({"error": "Invalid review client"}, "403 Forbidden")
        if host not in self.hosts or not any(peer in network for network in self.networks):
            return Response.json({"error": "Invalid review client or host"}, "403 Forbidden")
        principal = self.accounts.authenticate(env.get("HTTP_AUTHORIZATION", ""))
        if principal is None:
            return Response.json({"error": "Review sign-in required"}, "401 Unauthorized",
                                 (("WWW-Authenticate", 'Basic realm="Factory Review", charset="UTF-8"'),))
        path, method = env["PATH_INFO"], env["REQUEST_METHOD"]
        if method == "GET":
            return self.get(path, env.get("QUERY_STRING", ""), principal)
        if method == "POST":
            if (env.get("HTTP_ORIGIN") != f"http://{host}" or env.get("HTTP_X_FACTORY_REVIEW") != "1"
                    or env.get("CONTENT_TYPE", "").split(";", 1)[0] != "application/json"):
                return Response.json({"error": "Invalid review origin"}, "403 Forbidden")
            count = int(env.get("CONTENT_LENGTH") or 0)
            if not 0 < count <= MAX_BODY:
                return Response.json({"error": "Invalid request size"}, "413 Payload Too Large")
            from io import BytesIO
            body = parse_json(BytesIO(env["wsgi.input"].read(count)))
            if not isinstance(body, dict):
                raise FactoryError("Expected JSON object")
            return self.post(path, body, principal)
        return Response.json({"error": "Method not allowed"}, "405 Method Not Allowed")

    def get(self, path, query, principal):
        if path in STATIC_TYPES:
            filename, kind = STATIC_TYPES[path]
            return Response((STATIC / filename).read_bytes(), kind)
        if path == "/api/workspace":
            require_role(principal, "designer")
            available = self.cad_slot.acquire(blocking=False)
            if available:
                self.cad_slot.release()
            return Response.json({**workspace.workspace(self.service.root), "cad_worker_busy": not available})
        if path == "/api/workspace/kit":
            require_role(principal, "designer")
            fields = parse_qs(query, strict_parsing=True, max_num_fields=1)
            if set(fields) != {"id"} or len(fields["id"]) != 1:
                raise FactoryError("Invalid kit query")
            return Response(workspace.download_kit(self.service.root, fields["id"][0]), "application/zip",
                            extra=(("Content-Disposition", 'attachment; filename="dollhouse-kit.zip"'),))
        if path == "/api/fleet-status":
            return Response.json({"printers": workspace.fleet_status(self.service.root)})
        if path == "/api/accounts":
            require_role(principal, "admin")
            return Response.json({"accounts": [{"username": name, "roles": value["roles"]}
                                               for name, value in sorted(self.accounts.load().items())],
                                  "roles": sorted(ROLES - {"admin"})})
        if path == "/api/fleet":
            require_role(principal, "print")
            return Response.json({"printers": workspace.fleet(self.service.root),
                                  "filaments": workspace.filament_catalog(self.service.root)})
        if path == "/api/models":
            settings = workspace.catalog_settings(self.service.root)
            models = self.service.model_list()
            for model in models:
                model["archived"] = settings["archived"].get(model["sku"], {}).get("archived", False)
            return Response.json({"models": models, "categories": workspace.categories(self.service.root),
                                  "user": principal[0], "roles": sorted(principal[1])})
        if path == "/api/release-image":
            fields = parse_qs(query, strict_parsing=True, max_num_fields=2)
            if set(fields) != {"id", "image"} or any(len(values) != 1 for values in fields.values()):
                raise FactoryError("Invalid release image query")
            content_type, payload = self.service.release_image(fields["id"][0], fields["image"][0])
            return Response(payload, content_type)
        if path == "/api/trial-photo":
            fields = parse_qs(query, strict_parsing=True, max_num_fields=2)
            if set(fields) != {"id", "role"} or any(len(values) != 1 for values in fields.values()):
                raise FactoryError("Invalid trial photo query")
            content_type, payload = self.service.trial_photo(fields["id"][0], fields["role"][0])
            return Response(payload, content_type)
        if path in {"/api/model", "/api/asset", "/api/trials", "/api/model-download", "/api/presentation-download"}:
            fields = parse_qs(query, strict_parsing=True, max_num_fields=5)
            expected = MODEL_QUERY | ({"asset"} if path in {"/api/asset", "/api/model-download"} else set())
            if set(fields) != expected or any(len(values) != 1 for values in fields.values()):
                raise FactoryError("Invalid model query")
            args = {field: values[0] for field, values in fields.items()}
            if path == "/api/model":
                detail = self.service.detail(args)
                report = workspace.operator_report(self.service.root)
                if report and (report["design_id"], report["version"], report["sku"]) == (
                        detail["design"], detail["version"], detail["sku"]):
                    detail["operator_report"] = report
                return Response.json(detail)
            if path == "/api/trials":
                return Response.json(self.service.trial_list(args))
            if path in {"/api/model-download", "/api/presentation-download"}:
                if path == "/api/model-download":
                    name, payload = self.service.model_download(args, principal)
                    content_type = "application/octet-stream"
                else:
                    name, payload = self.service.presentation_download(args)
                    content_type = "application/zip"
                return Response(payload, content_type, extra=(("Content-Disposition", f'attachment; filename="{name}"'),))
            content_type, payload = self.service.asset(args)
            return Response(payload, content_type)
        return Response.json({"error": "Not found"}, "404 Not Found")

    def post(self, path, body, principal):
        if path == "/api/accounts":
            require_role(principal, "admin")
            roles = body["roles"]
            if (not isinstance(roles, list) or "admin" in roles or body["username"].lower() == "admin"
                    or body["password"] != body["confirmation"]):
                raise FactoryError("계정과 권한을 확인하세요.")
            self.accounts.put(body["username"], body["password"], roles, create=True)
            return Response.json({"state": "CREATED"})
        if path == "/api/fleet-status":
            require_role(principal, "fleet")
            return Response.json(workspace.edit_printer(self.service.root, principal[0], body))
        if path == "/api/categories":
            require_role(principal, "designer")
            workspace.add_category(self.service.root, principal[0], body)
            return Response.json({"categories": workspace.categories(self.service.root)})
        if path == "/api/model-archive":
            require_role(principal, "designer")
            _, _, model = self.service.model(body)
            return Response.json(workspace.set_archive(self.service.root, principal[0], model, body["archived"]))
        if path == "/api/workspace":
            require_role(principal, "designer")
            return Response.json(workspace.brief(self.service.root, principal[0], body))
        if path == "/api/workspace/regenerate":
            require_role(principal, "designer")
            if not self.cad_slot.acquire(blocking=False):
                return Response.json({"error": "다른 모델을 생성 중입니다. 완료 후 다시 시도하세요."}, "409 Conflict")

            def generate():
                try:
                    workspace.build(self.service.root, body["id"])
                except (ValueError, OSError, KeyError):
                    # The build persists the failure on the request card.
                    pass
                finally:
                    self.cad_slot.release()

            try:
                queued = workspace.prepare_regeneration(self.service.root, principal[0], body)
                Thread(target=generate, daemon=True).start()
            except FactoryError as exc:
                self.cad_slot.release()
                return Response.json({"error": str(exc)}, "409 Conflict")
            except (ValueError, OSError, KeyError, TypeError, RuntimeError):
                self.cad_slot.release()
                raise
            return Response.json(queued, "202 Accepted")
        if path == "/api/workspace/attach":
            require_role(principal, "designer")
            return Response.json(workspace.attach(self.service.root, body))
        if path == "/api/workspace/reform":
            require_role(principal, "designer")
            try:
                content, suffix = workspace.reform(self.service.root, principal[0], body)
            except FactoryError as exc:
                return Response.json({"error": str(exc)}, "409 Conflict")
            return Response(content, "application/octet-stream",
                            extra=(("Content-Disposition", f'attachment; filename="reformed{suffix}"'),))
        if path == "/api/print-request":
            require_role(principal, "print")
            return Response.json(workspace.enqueue(self.service.root, principal[0], body))
        if path == "/api/gui-review":
            return Response.json(self.service.gui_review(body, principal))
        trial = re.fullmatch(r"/api/trial/([a-z-]+)", path)
        if trial:
            return Response.json(self.service.trial_action(trial[1], body, principal))
        match = re.fullmatch(r"/api/(design|release)/([a-z-]+)", path)
        if match:
            group, action = match.groups()
            if group == "design":
                return Response.json(self.service.design_action(action, body, principal))
            result = self.service.release_action(action, body, principal)
            if action == "download":
                return Response(result, "application/zip",
                                extra=(("Content-Disposition", f'attachment; filename="{body["id"]}.zip"'),))
            return Response.json(result)
        return Response.json({"error": "Not found"}, "404 Not Found")
