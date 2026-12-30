"""Isolated STEP uniform scaling for valid single solids."""
import math
from pathlib import Path
import sys

import build123d


def main():
    source, output, value = sys.argv[1:]
    factor = float(value)
    if not math.isfinite(factor) or not 0.1 <= factor <= 10:
        raise ValueError("Invalid scale")
    solids = build123d.import_step(source).solids()
    if len(solids) != 1 or not solids[0].is_valid:
        raise ValueError("STEP must contain one valid solid")
    original = solids[0]
    transformed = original.scale(factor)
    if len(transformed.solids()) != 1 or not transformed.is_valid:
        raise ValueError("Scaled STEP is not one valid solid")
    if not math.isclose(transformed.volume, original.volume * factor**3, rel_tol=1e-6):
        raise ValueError("Scaled STEP volume did not match")
    build123d.export_step(transformed, Path(output))


if __name__ == "__main__":
    main()
