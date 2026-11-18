"""Invoke the original Stage 3 catalog loader inside the worker write scope."""
import importlib.util
import json
from pathlib import Path
import sys


if __name__ == "__main__":
    source, catalog, result = map(Path, sys.argv[1:])
    spec = importlib.util.spec_from_file_location("legacy_catalog", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    try:
        products = module.load_catalog(catalog)
    except module.CatalogError as exc:
        payload = {"error": str(exc)}
    else:
        payload = {"products": products}
    result.write_text(json.dumps(payload, allow_nan=False), encoding="utf-8")
