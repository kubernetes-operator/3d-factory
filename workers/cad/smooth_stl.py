"""Bounded mesh smoothing for one closed, consistently wound STL solid."""
from pathlib import Path
import sys

import numpy as np
import trimesh
from trimesh.smoothing import filter_taubin


source, target = (Path(x) for x in sys.argv[1:3])
radius = float(sys.argv[3])
mesh = trimesh.load_mesh(source, file_type="stl")
if (not isinstance(mesh, trimesh.Trimesh) or not mesh.is_volume or len(mesh.faces) > 100000
        or len(mesh.split(only_watertight=False)) != 1 or not np.all(np.isfinite(mesh.vertices))):
    raise ValueError("STL must contain one closed, valid solid with at most 100000 triangles")
volume = mesh.volume
if len(mesh.faces) <= 25000:
    mesh = mesh.subdivide()
vertices = mesh.vertices.copy()
filter_taubin(mesh, lamb=.5, nu=.53, iterations=10)
delta = mesh.vertices - vertices
distance = np.linalg.norm(delta, axis=1)
mesh.vertices = vertices + delta * np.minimum(1, radius / np.maximum(distance, 1e-12))[:, None]
if (not mesh.is_volume or abs(mesh.volume / volume - 1) > .08 or not np.max(distance) > 1e-9):
    raise ValueError("Smoothing exceeded the geometry tolerance or made no change")
mesh.export(target, file_type="stl")
verified = trimesh.load_mesh(target, file_type="stl")
if not verified.is_volume:
    raise ValueError("Export no longer forms a watertight solid")
