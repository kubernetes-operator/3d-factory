"""Run the vendor CLI offline and verify its 3MF and estimate evidence."""
import os
from pathlib import Path
import re
import runpy
import shutil
import signal
import subprocess
import sys
from zipfile import ZipFile

from workers.cad.design import ROOT
from workers.cad.modeling import LEGACY
from workers.cad.storage import FactoryError, parse_json, sha256

from .profiles import numeric, values

DEFAULT_BINARY = "/bambu-studio/BambuStudio.AppImage"
VER = re.compile(r"Current BambuStudio Version\s+([0-9]+(?:\.[0-9]+){2,})")
OUTPUT = "candidate.gcode.3mf"


class Studio:
    def __init__(self):
        self.binary = Path(os.environ.get("BAMBUSTUDIO_BIN", DEFAULT_BINARY))
        self.candidate = runpy.run_path(str(LEGACY / "scripts/slice-candidate.py"))
        self.production = runpy.run_path(str(LEGACY / "scripts/collect-production.py"))

    def inspect_tools(self):
        if not self.binary.is_file() or not os.access(self.binary, os.X_OK):
            raise FactoryError(f"Bambu Studio AppImage is missing or not executable: {self.binary}")
        binaries = {name: shutil.which(name) for name in ("xvfb-run", "Xvfb", "xauth")}
        if not all(binaries.values()):
            raise FactoryError(f"Missing display dependencies: {binaries}")
        self.binary = self.binary.resolve()
        return {"appimage": str(self.binary), "appimage_sha256": sha256(self.binary), **binaries}

    def command(self, work, args, log, timeout, source=None):
        for name in ("home", "tmp", "config", "cache", "data"):
            (work / name).mkdir(exist_ok=True)
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": str(work / "home"),
            "TMPDIR": str(work / "tmp"), "XDG_CONFIG_HOME": str(work / "config"),
            "XDG_CACHE_HOME": str(work / "cache"), "XDG_DATA_HOME": str(work / "data"),
            "APPIMAGE_EXTRACT_AND_RUN": "1", "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": str(ROOT), "LIBGL_ALWAYS_SOFTWARE": "1",
        }
        command = [
            "xvfb-run", "-a", "-e", str(work / "xvfb.log"), "-s", "-screen 0 1280x1024x24 -nolisten tcp",
            sys.executable, "-B", "-m", "workers.slicing.offline", str(work), str(self.binary),
            *args,
        ]
        with log.open("wb") as stream, subprocess.Popen(
            command, cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=stream,
            stderr=subprocess.STDOUT, start_new_session=True,
        ) as process:
            try:
                code = process.wait(timeout=timeout)
            except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
                raise FactoryError(f"Bambu Studio interrupted or timed out; see {log}") from exc
        if code:
            raise FactoryError(f"Bambu Studio/Xvfb exited {code}; see {log} and {work / 'xvfb.log'}")
        if source and sha256(self.binary) != source["appimage_sha256"]:
            raise FactoryError("Bambu Studio AppImage changed during execution")

    def preflight(self, work):
        source = self.inspect_tools()
        log = work / "slicing.log"
        self.command(work, ["--help"], log, 90, source)
        text = log.read_text(errors="replace")
        if not all(flag in text for flag in ("--slice", "--export-3mf", "--load-settings")):
            raise FactoryError(f"Bambu Studio help did not report required CLI flags; see {log}")
        return source

    def slice(self, work, stl, output, log, timeout):
        source = self.inspect_tools()
        self.command(work, [
            "--debug", "3", "--arrange", "1", "--load-settings",
            f"{work / 'machine.json'};{work / 'process.json'}",
            "--load-filaments", str(work / "filament.json"), "--slice", "0",
            "--export-3mf", str(output), str(stl),
        ], log, timeout, source)
        return source["appimage_sha256"]

    def inspect_result(self, artifact, log, profile):
        try:
            integrity = self.candidate["scan_archive"](artifact)
        except self.candidate["CandidateError"] as exc:
            raise FactoryError(str(exc)) from exc
        with ZipFile(artifact) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)) or [n for n in names if n.endswith(".gcode")] != ["Metadata/plate_1.gcode"]:
                raise FactoryError("Expected a single plate and unique entries in candidate 3MF")
            with archive.open("Metadata/project_settings.config") as stream:
                settings = parse_json(stream)
        expected = {
            "printer_model": f'Bambu Lab {profile["printer_model"]}',
            "printer_settings_id": profile["machine_profile"],
            "print_settings_id": profile["process_profile"],
        }
        if any(settings.get(key) != value for key, value in expected.items()):
            raise FactoryError("3MF machine or process preset does not match the candidate")
        if not numeric(settings.get("nozzle_diameter"), profile["nozzle_diameter"]):
            raise FactoryError("3MF nozzle diameter does not match the candidate")
        if not numeric(settings.get("layer_height"), 0.20):
            raise FactoryError("3MF layer height does not match the candidate")
        if (values(settings.get("filament_settings_id")) != [profile["filament_profile"]]
            or values(settings.get("filament_type")) != [profile["filament_type"]]):
            raise FactoryError("3MF filament preset does not match the candidate")
        text = log.read_text(errors="replace")
        versions = set(VER.findall(text))
        version = settings.get("version")
        if version and (not re.fullmatch(r"[0-9]+(?:\.[0-9]+){2,}", version) or versions - {version}):
            raise FactoryError("Bambu Studio version differs between CLI and 3MF")
        if len(versions) > 1:
            raise FactoryError("Conflicting Bambu Studio versions in the CLI log")
        estimates = self.production["parse_slicer_log"](log, artifact.name)
        seconds, grams = estimates[:2] if estimates else (None, None)
        return {
            "archive_validation": {**integrity, "crc": "MATCH", "project_settings": "MATCH"},
            "estimated_print_seconds": seconds, "estimated_filament_g": grams,
            "metrics_source": "Bambu Studio CLI Slicer_Info_Report" if estimates else None,
            "slicer_version": version or next(iter(versions), None),
        }
