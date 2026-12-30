"""Authenticated web review with the existing release workflow and synthetic assets."""
import base64
from ipaddress import ip_network
from io import BytesIO
import json
from urllib.parse import urlencode
import unittest
from zipfile import ZipFile

import test_releases
from test_render import make_registered_fixture
from gateway.review.auth import Accounts
from gateway.review.http import ReviewApp
from gateway.review.service import ReviewService
from test_slicing import BASE, PRODUCT, PROFILE
from workers.cad.storage import read_json

PORT = 8765
HOST = f"127.0.0.1:{PORT}"
PASSWORD = "isolated-browser-fixture"
IDENTITY = {"design": PRODUCT, "version": 1, "sku": BASE}


class ReviewWebTests(unittest.TestCase):
    def setUp(self):
        fixture = test_releases.ReleaseTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.root = fixture.root
        self.accounts = Accounts(self.root)
        for user, role in (("reader", "viewer"), ("designer", "designer"), ("print", "print"), ("publisher", "publisher")):
            self.accounts.put(user, PASSWORD, [role])
        self.service = ReviewService(self.root, fixture.requests, fixture.manager.assets, fixture.manager)
        self.app = ReviewApp(self.root, PORT, self.service, self.accounts)

    def request(self, path, *, user="reader", body=None, query=None, origin=None, host=HOST, peer="127.0.0.1", password=PASSWORD):
        encoded = b"" if body is None else json.dumps(body).encode()
        env = {
            "REMOTE_ADDR": peer, "HTTP_HOST": host, "REQUEST_METHOD": "GET" if body is None else "POST", "PATH_INFO": path,
            "QUERY_STRING": urlencode(query or {}), "CONTENT_TYPE": "application/json",
            "CONTENT_LENGTH": str(len(encoded)), "wsgi.input": BytesIO(encoded),
            "HTTP_X_FACTORY_REVIEW": "1", "HTTP_ORIGIN": origin or f"http://{HOST}",
        }
        if user:
            env["HTTP_AUTHORIZATION"] = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
        result = []
        payload = b"".join(self.app(env, lambda status, headers: result.extend([status, dict(headers)])))
        return int(result[0].split()[0]), result[1], payload

    def detail(self):
        status, _, body = self.request("/api/model", query=IDENTITY)
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def operate(self, method, release, user):
        return self.request("/api/release/" + method, user=user,
                            body={"kind": release["kind"], "id": release["id"], "review_sha256": release.get("review_sha256")})

    def design_approve(self):
        model = self.detail()
        status, _, _ = self.request("/api/design/approve", user="designer",
                                   body={**IDENTITY, "review_sha256": model["review_sha256"], "actor": "forged"})
        self.assertEqual(status, 200)

    def test_regenerate_uses_same_brief_and_validates_required_dimensions(self):
        from threading import Event
        from unittest.mock import patch

        _, _, raw = self.request("/api/workspace", user="designer", body={
            "prompt":"부품 정리용 상자를 만들고 싶어요", "category":"수납·정리",
        })
        brief_id = json.loads(raw)["id"]
        job = {"id":brief_id, "specification":{"product_type":"open_top_box", "width_mm":70, "depth_mm":50,
               "height_mm":30, "wall_mm":2, "bottom_mm":3, "material":"PLA", "function":"부품 정리"}}
        self.assertEqual(self.request("/api/workspace/regenerate", body=job)[0], 403)
        invalid = {**job,"specification":{**job["specification"],"bottom_mm":30}}
        self.assertEqual(self.request("/api/workspace/regenerate", user="designer", body=invalid)[0], 409)
        started = Event()
        with patch("gateway.review.workspace.build", side_effect=lambda root, key: started.set()) as build:
            status, _, data = self.request("/api/workspace/regenerate", user="designer", body=job)
            self.assertEqual(status, 202)
            result = json.loads(data)
            self.assertEqual(result["id"], brief_id)
            self.assertEqual(result["state"], "CAD_QUEUED")
            self.assertEqual(result["prompt"], "부품 정리용 상자를 만들고 싶어요")
            self.assertTrue(started.wait(2))
            build.assert_called_once_with(self.root, brief_id)

    def test_archive_restore_custom_category_and_prompt_limit(self):
        self.fixture.register(approved=False)
        request = {**IDENTITY, "archived":True}
        self.assertEqual(self.request("/api/model-archive", body=request)[0], 403)
        self.assertEqual(self.request("/api/model-archive", user="designer", body=request)[0], 200)
        _, _, raw = self.request("/api/models")
        self.assertTrue(next(item for item in json.loads(raw)["models"] if item["sku"] == BASE)["archived"])
        self.assertEqual(self.request("/api/model", query=IDENTITY)[0], 200)
        self.assertEqual(self.request("/api/model-archive", user="designer", body={**request,"archived":False})[0], 200)

        self.assertEqual(self.request("/api/categories", user="designer", body={"name":"계절 소품"})[0], 200)
        body = {"prompt":"한"*5000, "category":"계절 소품"}
        self.assertEqual(self.request("/api/workspace", user="designer", body=body)[0], 200)
        self.assertEqual(self.request("/api/workspace", user="designer", body={**body,"prompt":"한"*5001})[0], 409)
        status, _, raw = self.request("/api/workspace", user="designer")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["prompt_limit"], 5000)
        self.assertIn("지원 형상 확인", json.loads(raw)["briefs"][0]["pending_fields"])

    def test_reference_image_and_fleet_observation_permissions(self):
        from PIL import Image
        from gateway.registry import Registry
        from gateway.store import Store

        image = BytesIO()
        Image.new("RGB", (4, 4), "white").save(image, "PNG")
        body = {"prompt":"원통형 펜꽂이", "category":"데스크·사무", "subcategory":"필기구",
                "reference":{"content":base64.b64encode(image.getvalue()).decode()}}
        status, _, raw = self.request("/api/workspace", user="designer", body=body)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["reference_image"]["bytes"], len(image.getvalue()))

        registry = Registry(Store(self.root))
        registry.seed()
        self.accounts.put("fleet-user", PASSWORD, ["fleet"])
        change = {"printer_id":"A1-04", "changes":{"location":"Workroom"}}
        self.assertEqual(self.request("/api/fleet-status", user="reader", body=change)[0], 403)
        self.assertEqual(self.request("/api/fleet-status", user="fleet-user", body=change)[0], 200)
        status, _, raw = self.request("/api/fleet-status", user="reader")
        self.assertEqual(status, 200)
        found = next(p for p in json.loads(raw)["printers"] if p["printer_id"] == "A1-04")
        self.assertEqual(found["location"], "Workroom")
        self.assertEqual(found["observation"]["state"], "UNKNOWN")
        self.assertNotIn("device_serial_ref", found)

    def test_admin_renames_and_adds_accounts_without_role_escalation(self):
        self.accounts.rename_admin("designer")
        self.assertEqual(self.request("/api/accounts", user="designer")[0], 401)
        self.assertEqual(self.request("/api/accounts", user="reader")[0], 403)
        status, _, raw = self.request("/api/accounts", user="admin")
        self.assertEqual(status, 200)
        self.assertNotIn(b'"hash"', raw)
        body = {"username":"new-viewer", "password":PASSWORD, "confirmation":PASSWORD, "roles":["viewer"]}
        self.assertEqual(self.request("/api/accounts", user="admin", body={**body,"roles":["admin"]})[0], 409)
        self.assertEqual(self.request("/api/accounts", user="admin", body=body)[0], 200)
        self.assertEqual(self.request("/api/accounts", user="admin", body=body)[0], 409)
        self.assertEqual(self.request("/api/models", user="new-viewer")[0], 200)
        self.assertEqual(self.request("/api/fleet-status", user="new-viewer", body={})[0], 403)

    def test_authenticated_downloads_and_standalone_presentation(self):
        self.fixture.register(approved=False)
        stl = {**IDENTITY, "asset": "STL"}
        step = {**IDENTITY, "asset": "STEP"}
        self.assertEqual(self.request("/api/model-download", user=None, query=stl)[0], 401)
        status, headers, content = self.request("/api/model-download", query=stl)
        self.assertEqual(status, 200)
        self.assertIn(BASE + ".stl", headers["Content-Disposition"])
        self.assertEqual(content, self.request("/api/asset", query=stl)[2])
        self.assertEqual(self.request("/api/model-download", query=step)[0], 403)
        self.assertEqual(self.request("/api/model-download", user="designer", query=step)[0], 200)
        self.assertEqual(self.request("/api/presentation-download", user=None, query=IDENTITY)[0], 401)
        status, _, content = self.request("/api/presentation-download", query=IDENTITY)
        self.assertEqual(status, 200)
        with ZipFile(BytesIO(content)) as bundle:
            self.assertIn(BASE + ".png", bundle.namelist())
            self.assertIn(BASE.encode(), bundle.read("index.html"))
            self.assertTrue(all(name.endswith((".html", ".png")) for name in bundle.namelist()))

    def test_workspace_roles_and_publication_hold(self):
        body = {"prompt": "주방 소품 보관함", "category": "주방"}
        self.assertEqual(self.request("/api/workspace", body=body)[0], 403)
        self.assertEqual(self.request("/api/print-request", body={})[0], 403)
        status, _, raw = self.request("/api/workspace", user="designer", body=body)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["category"], "주방")
        self.assertEqual(self.request("/api/workspace", user="designer")[0], 200)
        config = self.root / "config"
        config.mkdir(exist_ok=True)
        (config / "operator-print-report.json").write_text('{"publication":"ON_HOLD"}')
        self.assertTrue(self.fixture.manager.publication_held())
        from workers.cad.storage import FactoryError
        with self.assertRaisesRegex(FactoryError, "보류"):
            self.fixture.manager.operate("makerworld", "1"*64, "record-publication")

    def test_lan_clients_require_matching_host_origin_and_credentials(self):
        self.accounts.put("reviewer", PASSWORD, ["designer", "print"])
        host = f"review.example.test:{PORT}"
        peer = "192.0.2.10"
        self.assertEqual(self.request("/", peer=peer)[0], 403)
        self.app = ReviewApp(self.root, PORT, self.service, self.accounts,
                             hosts=("review.example.test",), networks=(ip_network("192.0.2.0/24"),))
        self.assertEqual(self.request("/", host=host, peer="198.51.100.2")[0], 403)
        self.assertEqual(self.request("/", host=f"other.test:{PORT}", peer=peer)[0], 403)
        self.assertEqual(self.request("/", host=host, peer=peer, user=None)[0], 401)
        self.assertEqual(self.request("/", host=host, peer=peer, user="reviewer", password="wrong")[0], 401)
        status, _, raw = self.request("/api/models", host=host, peer=peer, user="reviewer")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["roles"], ["designer", "print"])
        self.assertEqual(self.request("/api/design/approve", host=host, peer=peer, body={})[0], 403)
        self.assertEqual(self.request("/api/design/approve", host=host, peer=peer, body={},
                                      origin=f"http://{host}")[0], 403)  # viewer role
        self.assertEqual(self.request("/")[0], 200)

    def test_private_preview_and_approval_permissions(self):
        self.fixture.register(approved=False, sliced=True, all_profiles=True)
        request = self.fixture.requests.path(PRODUCT)
        before = request.read_bytes()
        self.assertEqual(self.request("/api/models", user=None)[0], 401)
        self.assertEqual(self.request("/", host="example.test")[0], 403)
        self.assertEqual(self.request("/api/models")[0], 200)
        self.assertEqual(self.request("/var/review/accounts.json")[0], 404)
        self.assertEqual(self.request("/api/asset", query={**IDENTITY, "asset": "STEP"})[0], 403)
        for kind, expected in (("PNG", "image/png"), ("STL", "model/stl")):
            status, headers, body = self.request("/api/asset", query={**IDENTITY, "asset": kind})
            self.assertEqual(status, 200)
            self.assertEqual(headers["Content-Type"], expected)
            self.assertTrue(body)
        self.assertEqual(request.read_bytes(), before)
        model = self.detail()
        self.assertEqual(len([item for item in model["candidates"] if item.get("review_sha256")]), 4)
        body = {**IDENTITY, "review_sha256": model["review_sha256"]}
        self.assertEqual(self.request("/api/design/approve", body=body)[0], 403)
        self.assertEqual(self.request("/api/design/approve", user="designer", body=body, origin="http://elsewhere")[0], 403)
        self.design_approve()
        self.assertEqual(read_json(request)["versions"][0]["history"][-1]["actor"], "designer")

    def test_download_requires_design_and_print_approval_and_checks_tampering_and_revocation(self):
        self.fixture.register(approved=False, sliced=True)
        self.fixture.release()
        release = self.detail()["releases"][0]
        path = self.fixture.manager.location("print", release["id"])
        self.assertEqual(self.operate("download", release, "print")[0], 409)
        self.assertFalse((path / "handoff.zip").exists())
        self.design_approve()
        release = self.detail()["releases"][0]
        self.assertEqual(self.operate("approve", release, "publisher")[0], 403)
        self.assertEqual(self.operate("download", release, "print")[0], 409)
        self.assertEqual(self.operate("approve", release, "print")[0], 200)
        self.assertEqual(self.operate("download", release, "reader")[0], 403)
        status, headers, payload = self.operate("download", release, "print")
        self.assertEqual(status, 200)
        self.assertIn(".zip", headers["Content-Disposition"])
        with ZipFile(BytesIO(payload)) as archive:
            self.assertIn("model.stl", archive.namelist())
        source = path / "model.stl"
        intact = source.read_bytes()
        source.write_bytes(b"tampered")
        self.assertEqual(self.operate("download", release, "print")[0], 409)
        source.write_bytes(intact)
        self.assertEqual(self.operate("download", release, "print")[0], 200)
        self.assertEqual(self.request("/api/design/revoke", user="designer", body=IDENTITY)[0], 200)
        self.assertEqual(self.operate("download", release, "print")[0], 409)
        self.assertEqual(self.request("/api/design/review", user="designer", body=IDENTITY)[0], 200)
        self.design_approve()
        self.assertEqual(self.operate("download", release, "print")[0], 409)
        self.assertEqual(self.operate("revoke", release, "print")[0], 200)
        self.assertEqual(self.operate("download", release, "print")[0], 409)
        self.assertEqual(read_json(path / "audit.json")["history"][-1]["action"], "REVOKED")

    def test_gui_review_attaches_to_exact_candidate(self):
        self.fixture.register(sliced=True)
        candidate = next(c for c in self.detail()["candidates"] if c["profile_id"] == PROFILE)
        record = {**IDENTITY, "profile_id": PROFILE, "review_sha256": candidate["review_sha256"],
                  "result": "ISSUES_FOUND", "studio_version": "02.09.01.70", "note": "Inspect first layer"}
        self.assertEqual(self.request("/api/gui-review", body=record)[0], 403)
        self.assertEqual(self.request("/api/gui-review", user="print", body={**record, "review_sha256": "wrong"})[0], 409)
        self.assertEqual(self.request("/api/gui-review", user="print", body=record)[0], 200)
        actual = next(c for c in self.detail()["candidates"] if c["profile_id"] == PROFILE)
        self.assertEqual(actual["gui"][-1]["actor"], "print")
        self.assertEqual(actual["gui"][-1]["result"], "ISSUES_FOUND")
        self.assertFalse(actual["approved"])
        self.assertEqual(actual["physical_print_verified"], "NO")

    def test_new_version_compares_matching_previous_variation(self):
        self.fixture.register(approved=False)
        make_registered_fixture(self.fixture.requests.cad, version=2, width=124)
        status, _, payload = self.request("/api/model", query={
            "design": PRODUCT, "version": 2, "sku": f"{PRODUCT}-V2-BASE",
        })
        self.assertEqual(status, 200)
        model = json.loads(payload)
        self.assertEqual(model["spec"]["width_mm"], 124)
        self.assertEqual(len(model["previous"]), 1)
        self.assertEqual(model["previous"][0]["sku"], BASE)
        self.assertEqual(model["previous"][0]["spec"]["width_mm"], 120)

    def test_makerworld_photo_selection_and_revision_invalidates_prior_approval(self):
        self.fixture.register(sliced=True)
        settings = self.fixture.publish_settings()
        self.fixture.release("makerworld", {**settings, "physical_print": None, "license": None, "public_files": None})
        original = self.detail()["releases"][0]
        self.assertEqual(self.operate("approve", original, "publisher")[0], 409)
        listing = {field: value for field, value in original["listing"].items() if value is not None}
        listing.update(tags="holder, desk", license="CC BY", origin="ORIGINAL", attribution="Fixture author",
                       public_files=["model.stl", "project.3mf", "photo"])
        photo = (self.fixture.requests.cad.inbox / settings["physical_print"]["photo"]).read_bytes()
        revision = {"kind": "makerworld", "id": original["id"], "listing": listing,
                    "photo": {"confirmed": True, "content": base64.b64encode(photo).decode(), "evidence": "Synthetic record"}}
        self.assertEqual(self.request("/api/release/revise", user="print", body=revision)[0], 403)
        status, _, output = self.request("/api/release/revise", user="publisher", body=revision)
        self.assertEqual(status, 200, output)
        first_id = json.loads(output)["release_id"]
        first = next(row for row in self.detail()["releases"] if row["id"] == first_id)
        self.assertTrue(first["has_photo"])
        status, headers, data = self.request("/api/release-image", query={"id": first_id, "image": "photo"})
        self.assertEqual((status, headers["Content-Type"], data), (200, "image/jpeg", photo))
        self.assertEqual(self.operate("approve", first, "publisher")[0], 200)
        self.assertEqual(self.operate("download", first, "publisher")[0], 200)
        update = {**listing, "title": "Revised title"}
        status, _, payload = self.request("/api/release/revise", user="publisher",
                                          body={**revision, "id": first_id, "listing": update, "photo": None})
        self.assertEqual(status, 200, payload)
        self.assertEqual(self.operate("download", first, "publisher")[0], 409)
        successor = next(row for row in self.detail()["releases"] if row["id"] == json.loads(payload)["release_id"])
        self.assertFalse(successor["approval_active"])
        self.assertEqual(self.operate("approve", successor, "publisher")[0], 200)
        status, _, _ = self.request("/api/release/record-publication", user="publisher",
            body={"kind":"makerworld","id":successor["id"],"url":"https://makerworld.com/en/models/42-pen-holder"})
        self.assertEqual(status, 200)
