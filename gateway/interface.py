"""Network-free gateway boundary and synthetic demonstration."""
from pathlib import Path
import tempfile
from typing import Protocol

from workers.cad.design import ROOT
from workers.cad.storage import FactoryError, directory
from .queue import GATES, PrintQueue
from .registry import Registry
from .store import Store


class Gateway(Protocol):
    def status(self) -> dict: ...
    def reserve(self, job_id: str, printer_id: str) -> dict: ...


class MockGateway:
    def __init__(self, queue):
        if not queue.store.mock:
            raise FactoryError("Mock Gateway requires isolated storage")
        self.queue = queue

    def status(self):
        return {"mode": "MOCK", "dispatch_enabled": False, "external_transmissions": 0}

    def reserve(self, job_id, printer_id):
        return self.queue.reserve_mock(job_id, printer_id)


def offline_status():
    return {
        "mode": "OFFLINE", "dispatch_enabled": False, "external_transmissions": 0,
        "transport": "DISABLED", "printer_status_collection": "MANUAL_ONLY",
    }


class MockArtifacts:
    def read(self, request):
        return {
            "artifact_manifest": {"path": "mock:manifest", "sha256": "1" * 64},
            "design_approved": True, "stl_sha256": "2" * 64, "dimensions_mm": [120, 80, 45],
            "production_comparison": None, "profiles": {"A1": {
                "profile_id": "MOCK-A1", "profile_version": 1, "verified": True, "approved": True,
                "nozzle_diameter": 0.4, "nozzle_material": "STEEL", "filament_type": "PLA",
                "filament_profile": "MOCK-PLA", "process_profile": "0.20mm Standard Mock",
                "config_sha256": {"machine": "3" * 64}, "sliced_3mf_sha256": "4" * 64,
                "estimated_print_seconds": 500, "estimated_filament_g": 20,
                "render_reference": None, "internal_settings_verified": True,
            }},
        }


def mock_setup(store, printer_id="MOCK-A1"):
    registry = Registry(store)
    registry.register({
        "printer_id": printer_id, "printer_model": "A1", "connection_mode": "MOCK",
        "connection_status": "ONLINE", "printer_status": "IDLE", "nozzle_diameter_mm": 0.4,
        "nozzle_material": "STEEL", "ams_attached": False, "ams_slots": [],
        "build_volume_mm": [250, 250, 250], "reserved_work_seconds": 0, "utilization_ratio": 0.2,
    }, "mock-operator")
    registry.update(printer_id, {}, "mock-operator", verify=True)
    registry.put_material(printer_id, {
        "ams_id": "EXTERNAL", "slot_id": "SPOOL", "filament_type": "PLA", "filament_brand": "Mock",
        "filament_color": "WHITE", "filament_profile_id": "MOCK-PLA", "estimated_remaining_g": 100,
        "remaining_is_verified": True, "nozzle_compatibility": [{"diameter_mm": 0.4, "material": "STEEL"}],
    }, "mock-operator")
    return registry


def mock_request(quantity=1):
    return {
        "design_id": "MOCK-BOX", "design_version": 1, "sku": "MOCK-BOX-V1-BASE",
        "requested_quantity": quantity, "requested_filament": "PLA", "requested_color": "WHITE",
        "requested_nozzle": 0.4, "quality_profile": "STANDARD_020", "target_printer": None,
    }


def mock_demo():
    parent = directory(ROOT / "var" / "gateway")
    with tempfile.TemporaryDirectory(dir=parent) as path:
        store = Store(Path(path), mock=True)
        mock_setup(store)
        queue = PrintQueue(store, MockArtifacts())
        job = queue.create(mock_request(), "mock-request", "mock-operator")["job_id"]
        for gate, role in GATES.items():
            queue.approve(job, "MOCK-A1", gate, f"mock-{role}", role, "Synthetic attestation")
        gateway = MockGateway(queue)
        reserved = gateway.reserve(job, "MOCK-A1")
        return {**gateway.status(), "job": reserved, "audit": queue.history(job)}
