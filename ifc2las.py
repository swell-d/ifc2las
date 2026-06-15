#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ifc2las — standalone IFC -> point cloud (LAZ) converter.

What it does:
  * finds every *.ifc next to the program (or in the paths given on argv);
  * for each file, collects walls (IfcWall), slabs (IfcSlab) and columns (IfcColumn);
  * takes the surface of their solids and uniformly samples every planar face
    with points on a 10 mm grid (door/window openings are excluded automatically);
  * colours points with the element colour from the IFC (grey if no style);
  * writes a sibling *.laz next to the input.

Georeferencing (CRS):
  * IfcMapConversion (+IfcProjectedCRS) -> precise E/N/H + EPSG embedded in LAZ;
  * otherwise, or with --local          -> local model metres, no CRS.

Output format:
  * LAZ by default; --e57 writes E57 instead (requires the pye57 package).

Dependencies: ifcopenshell, laspy[lazrs], numpy, pyproj; pye57 for --e57.
"""

from __future__ import annotations

import argparse
import glob
import math
import os
import sys
import time
import traceback

import numpy as np

import ifcopenshell
import ifcopenshell.geom
import laspy

try:
    import pyproj
    _HAVE_PYPROJ = True
except Exception:                       # pragma: no cover
    _HAVE_PYPROJ = False

try:
    import pye57
    _HAVE_PYE57 = True
except Exception:                       # pragma: no cover
    _HAVE_PYE57 = False


# --------------------------------------------------------------------------- #
# Default parameters
# --------------------------------------------------------------------------- #
DEFAULT_STEP_M = 0.010                  # 10 mm grid step (ifcopenshell geometry is in metres)
LAS_SCALE = 0.001                       # LAS coordinate precision = 1 mm
FALLBACK_RGB = (160, 160, 160)          # grey for elements without a style
INCLUDE_TYPES = ("IfcWall", "IfcSlab", "IfcColumn")

# Grouping coplanar triangles into planes
NORMAL_DECIMALS = 3                     # rounding of normal components
OFFSET_DECIMALS = 3                     # rounding of plane offset (m) -> 1 mm
BARY_EPS = 1e-7                         # point-in-triangle tolerance
MAX_GRID_BLOCK = 2_000_000             # cell cap per rasterization block (memory)


# --------------------------------------------------------------------------- #
# Colour
# --------------------------------------------------------------------------- #
def style_to_rgb(materials, mid):
    """Return (r, g, b) uint8 for material index `mid`, or the grey fallback."""
    if mid is None or mid < 0 or mid >= len(materials):
        return FALLBACK_RGB
    try:
        st = materials[mid]
        col = st.surface if getattr(st, "use_surface_color", False) else st.get_color()
        r, g, b = col.r(), col.g(), col.b()
        if not all(math.isfinite(v) and v >= 0.0 for v in (r, g, b)):
            return FALLBACK_RGB
        clamp = lambda v: int(round(min(1.0, max(0.0, v)) * 255))
        return (clamp(r), clamp(g), clamp(b))
    except Exception:
        return FALLBACK_RGB


# --------------------------------------------------------------------------- #
# Geometry: sampling planes with points
# --------------------------------------------------------------------------- #
def _plane_basis(n):
    """Orthonormal basis (u, v) in the plane with normal n."""
    ref = np.array([1.0, 0.0, 0.0]) if abs(n[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    u = np.cross(n, ref)
    u /= np.linalg.norm(u)
    v = np.cross(n, u)
    return u, v


def _plane_groups(nn, d, valid):
    """Group triangle indices by plane (rounded normal + offset)."""
    idx = np.nonzero(valid)[0]
    if len(idx) == 0:
        return []
    keys = np.empty((len(idx), 4), dtype=np.float64)
    keys[:, :3] = np.round(nn[idx], NORMAL_DECIMALS)
    keys[:, 3] = np.round(d[idx], OFFSET_DECIMALS)
    uniq, inv = np.unique(keys, axis=0, return_inverse=True)
    inv = np.asarray(inv).reshape(-1)
    order = np.argsort(inv, kind="stable")
    inv_s = inv[order]
    idx_s = idx[order]
    bnd = np.searchsorted(inv_s, np.arange(len(uniq)))
    bnd = np.append(bnd, len(inv_s))
    return [idx_s[bnd[g]:bnd[g + 1]] for g in range(len(uniq))]


def _triangle_cells(a, b, step):
    """Integer grid-node indices (i, j) inside the triangle (2D, step `step`).

    a, b are the in-plane coordinates of the three vertices. Rasterized in row
    blocks to bound memory on large faces.
    """
    a0, a1, a2 = a
    b0, b1, b2 = b
    det = (b1 - b2) * (a0 - a2) + (a2 - a1) * (b0 - b2)
    if abs(det) < 1e-15:
        return None
    inv_det = 1.0 / det

    ai0 = int(math.floor(min(a) / step)); ai1 = int(math.ceil(max(a) / step))
    bj0 = int(math.floor(min(b) / step)); bj1 = int(math.ceil(max(b) / step))
    nj = bj1 - bj0 + 1
    if nj <= 0 or ai1 < ai0:
        return None

    gj = np.arange(bj0, bj1 + 1)
    gjv = gj * step
    rows_per_block = max(1, MAX_GRID_BLOCK // nj)

    out_i, out_j = [], []
    for blk in range(ai0, ai1 + 1, rows_per_block):
        gi = np.arange(blk, min(blk + rows_per_block - 1, ai1) + 1)
        GA = (gi * step)[:, None]
        GB = gjv[None, :]
        l1 = ((b1 - b2) * (GA - a2) + (a2 - a1) * (GB - b2)) * inv_det
        l2 = ((b2 - b0) * (GA - a2) + (a0 - a2) * (GB - b2)) * inv_det
        l3 = 1.0 - l1 - l2
        inside = (l1 >= -BARY_EPS) & (l2 >= -BARY_EPS) & (l3 >= -BARY_EPS)
        ri, ci = np.nonzero(inside)
        if len(ri):
            out_i.append(gi[ri])
            out_j.append(gj[ci])
    if not out_i:
        return None
    return np.concatenate(out_i), np.concatenate(out_j)


def sample_element(geometry, step):
    """Sample the element surface with points. Returns (xyz float64, rgb uint8) or None."""
    verts = np.asarray(geometry.verts, dtype=np.float64).reshape(-1, 3)
    faces = np.asarray(geometry.faces, dtype=np.int64).reshape(-1, 3)
    if len(faces) == 0:
        return None
    mat_ids = np.asarray(geometry.material_ids, dtype=np.int64)
    materials = geometry.materials

    rgb_cache = {}
    def tri_rgb(t):
        mid = int(mat_ids[t]) if t < len(mat_ids) else -1
        if mid not in rgb_cache:
            rgb_cache[mid] = np.array(style_to_rgb(materials, mid), dtype=np.uint8)
        return rgb_cache[mid]

    v0 = verts[faces[:, 0]]
    v1 = verts[faces[:, 1]]
    v2 = verts[faces[:, 2]]
    n = np.cross(v1 - v0, v2 - v0)
    nlen = np.linalg.norm(n, axis=1)
    valid = nlen > 1e-12
    nn = np.zeros_like(n)
    nn[valid] = n[valid] / nlen[valid][:, None]
    d = np.einsum("ij,ij->i", nn, v0)

    out_xyz, out_rgb = [], []
    for tris in _plane_groups(nn, d, valid):
        normal = nn[tris[0]]
        u, vv = _plane_basis(normal)
        O = verts[faces[tris[0], 0]]

        cells_i, cells_j, cells_c = [], [], []
        for t in tris:
            P = verts[faces[t]] - O                 # (3,3)
            a = P @ u
            b = P @ vv
            res = _triangle_cells(a, b, step)
            if res is None:
                continue
            ci, cj = res
            cells_i.append(ci)
            cells_j.append(cj)
            cells_c.append(np.broadcast_to(tri_rgb(t), (len(ci), 3)))
        if not cells_i:
            continue

        ij = np.column_stack([np.concatenate(cells_i), np.concatenate(cells_j)])
        cols = np.concatenate(cells_c)
        # dedup plane cells (first colour wins)
        _, keep = np.unique(ij, axis=0, return_index=True)
        ij = ij[keep]
        cols = cols[keep]

        a_coord = ij[:, 0] * step
        b_coord = ij[:, 1] * step
        pts = O[None, :] + a_coord[:, None] * u[None, :] + b_coord[:, None] * vv[None, :]
        out_xyz.append(pts)
        out_rgb.append(cols)

    if not out_xyz:
        return None
    return np.concatenate(out_xyz, axis=0), np.concatenate(out_rgb, axis=0)


# --------------------------------------------------------------------------- #
# Georeferencing (CRS)
# --------------------------------------------------------------------------- #
class Geo:
    def __init__(self, to_world, crs, offset, desc):
        self._to_world = to_world
        self.crs = crs                  # pyproj.CRS | None
        self.offset = offset            # (x, y, z) | None (auto from first vertex)
        self._desc = desc

    def to_world(self, xyz):
        return self._to_world(xyz)

    def describe(self):
        return self._desc


def _identity(xyz):
    return xyz


def _local_geo():
    return Geo(_identity, None, None, "local metres (no CRS)")


def _crs_from_projected(f):
    if not _HAVE_PYPROJ:
        return None
    pcrs = f.by_type("IfcProjectedCRS")
    if not pcrs or not pcrs[0].Name:
        return None
    try:
        return pyproj.CRS.from_user_input(pcrs[0].Name)
    except Exception:
        return None


def _geo_from_map_conversion(f, mc):
    e = float(mc.Eastings or 0.0)
    n = float(mc.Northings or 0.0)
    h = float(mc.OrthogonalHeight or 0.0)
    xa = float(mc.XAxisAbscissa) if mc.XAxisAbscissa is not None else 1.0
    xo = float(mc.XAxisOrdinate) if mc.XAxisOrdinate is not None else 0.0
    scale = float(mc.Scale) if mc.Scale is not None else 1.0
    theta = math.atan2(xo, xa)
    c, s = math.cos(theta), math.sin(theta)

    def to_world(xyz):
        x, y, z = xyz[:, 0], xyz[:, 1], xyz[:, 2]
        return np.column_stack([e + scale * (x * c - y * s),
                                n + scale * (x * s + y * c),
                                h + scale * z])

    crs = _crs_from_projected(f)
    desc = "IfcMapConversion" + (f" / {crs.to_string()}" if crs else " (no EPSG)")
    return Geo(to_world, crs, (e, n, h), desc)


def _schema_has(f, entity):
    """True if the file's schema declares `entity` (IfcMapConversion is IFC4+)."""
    try:
        schema = ifcopenshell.ifcopenshell_wrapper.schema_by_name(f.schema)
        schema.declaration_by_name(entity)
        return True
    except Exception:
        return False


def resolve_georef(f, local):
    """Precise georef only when IfcMapConversion exists; otherwise local metres."""
    if local:
        return _local_geo()
    if not _schema_has(f, "IfcMapConversion"):      # absent in IFC2X3 and earlier
        return _local_geo()
    try:
        mc = f.by_type("IfcMapConversion")
        if mc:
            return _geo_from_map_conversion(f, mc[0])
    except Exception as ex:
        print(f"    [warn] IfcMapConversion: {ex}")
    return _local_geo()


# --------------------------------------------------------------------------- #
# Point-cloud writers (streaming)
# --------------------------------------------------------------------------- #
class _LazWriter:
    """Streaming LAZ writer (LAS 1.4, point format 7); one batch at a time."""

    def __init__(self, out_path, crs, offset, _name):
        header = laspy.LasHeader(version="1.4", point_format=7)
        header.scales = [LAS_SCALE, LAS_SCALE, LAS_SCALE]
        header.offsets = [float(o) for o in offset]
        if crs is not None:
            try:
                header.add_crs(crs)
            except Exception as ex:
                print(f"    [warn] CRS not written to LAZ: {ex}")
        self._w = laspy.open(out_path, mode="w", header=header,
                             laz_backend=laspy.LazBackend.Lazrs)

    def append(self, xyz, rgb):
        rec = laspy.ScaleAwarePointRecord.zeros(len(xyz), header=self._w.header)
        rec.x = xyz[:, 0]
        rec.y = xyz[:, 1]
        rec.z = xyz[:, 2]
        rec.red = rgb[:, 0].astype(np.uint16) * 257
        rec.green = rgb[:, 1].astype(np.uint16) * 257
        rec.blue = rgb[:, 2].astype(np.uint16) * 257
        self._w.write_points(rec)

    def close(self):
        self._w.close()


class _E57Writer:
    """Streaming E57 writer.

    pye57 stores cartesian coordinates as single precision, so points are kept
    relative to `offset` -- the offset goes into the scan pose translation
    (double precision), preserving millimetre accuracy even at large map
    coordinates (the same trick LAS uses with header offsets). Points are
    buffered and flushed as bounded scans so memory stays in check on huge
    clouds. A constant cartesianInvalidState (all valid) is added for reader
    compatibility; being constant it costs no extra storage.
    """

    FLUSH_POINTS = 5_000_000

    def __init__(self, out_path, crs, offset, name):
        self._e = pye57.E57(out_path, mode="w")
        self._offset = np.asarray(offset, dtype=np.float64)
        self._name = name
        self._xyz, self._rgb, self._n, self._scan = [], [], 0, 0
        if crs is not None:
            # pye57 pre-populates (and locks) root coordinateMetadata, so the
            # EPSG/WKT label can't be embedded; positions stay georeferenced.
            print("    [note] E57: positions georeferenced, EPSG label not embedded")

    def append(self, xyz, rgb):
        self._xyz.append(xyz)
        self._rgb.append(rgb)
        self._n += len(xyz)
        if self._n >= self.FLUSH_POINTS:
            self._flush()

    def _flush(self):
        if self._n == 0:
            return
        xyz = np.concatenate(self._xyz)
        xyz -= self._offset                     # local coords -> float32-safe
        rgb = np.concatenate(self._rgb)
        n = len(xyz)
        data = {
            "cartesianX": xyz[:, 0],
            "cartesianY": xyz[:, 1],
            "cartesianZ": xyz[:, 2],
            "colorRed": rgb[:, 0],
            "colorGreen": rgb[:, 1],
            "colorBlue": rgb[:, 2],
            "cartesianInvalidState": np.zeros(n, dtype=np.int8),
        }
        self._e.write_scan_raw(data, name=f"{self._name} [{self._scan}]",
                               translation=self._offset)
        self._scan += 1
        self._xyz, self._rgb, self._n = [], [], 0

    def close(self):
        try:
            self._flush()
        finally:
            self._e.close()


def _open_writer(out_path, crs, offset, e57):
    name = os.path.splitext(os.path.basename(out_path))[0]
    if e57:
        return _E57Writer(out_path, crs, offset, name)
    return _LazWriter(out_path, crs, offset, name)


# --------------------------------------------------------------------------- #
# Convert a single file
# --------------------------------------------------------------------------- #
def convert_ifc(path, step, local, e57=False, log=print):
    f = ifcopenshell.open(path)
    geo = resolve_georef(f, local)
    log(f"  CRS: {geo.describe()}")

    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    settings.set("weld-vertices", True)

    include = []
    for t in INCLUDE_TYPES:
        include += f.by_type(t)
    log(f"  elements: {len(include)}")
    if not include:
        log("  skip: no matching elements")
        return 0, 0

    out_path = os.path.splitext(path)[0] + (".e57" if e57 else ".laz")
    it = ifcopenshell.geom.iterator(settings, f, max(1, os.cpu_count() or 1), include=include)

    writer = None
    offset = geo.offset
    total_pts = 0
    n_elems = 0
    try:
        if not it.initialize():
            log("  skip: geometry could not be built")
            return 0, 0
        while True:
            res = sample_element(it.get().geometry, step)
            n_elems += 1
            if res is not None and len(res[0]):
                xyz, rgb = res
                xyz = geo.to_world(xyz)
                if writer is None:
                    if offset is None:
                        offset = np.floor(xyz.min(axis=0)).tolist()
                    writer = _open_writer(out_path, geo.crs, offset, e57)
                writer.append(xyz, rgb)
                total_pts += len(xyz)
            if not it.next():
                break
    finally:
        if writer is not None:
            writer.close()

    if total_pts == 0:
        log("  0 points - no file written")
        return n_elems, 0
    log(f"  -> {os.path.basename(out_path)}: {total_pts:,} points")
    return n_elems, total_pts


# --------------------------------------------------------------------------- #
# File discovery and CLI
# --------------------------------------------------------------------------- #
def _base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _gather_ifc(paths):
    if not paths:
        paths = [_base_dir()]
    found = []
    for p in paths:
        if os.path.isdir(p):
            found += sorted(glob.glob(os.path.join(p, "*.ifc")))
        elif os.path.isfile(p) and p.lower().endswith(".ifc"):
            found.append(p)
    seen, res = set(), []
    for p in found:
        ap = os.path.abspath(p)
        if ap not in seen:
            seen.add(ap)
            res.append(p)
    return res


def _pause_if_frozen():
    if getattr(sys, "frozen", False) and len(sys.argv) <= 1:
        try:
            input("\nPress Enter to exit...")
        except EOFError:
            pass


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser(
        description="IFC -> LAZ/E57 point cloud converter (walls, slabs, columns; 10 mm grid).")
    parser.add_argument("paths", nargs="*",
                        help="IFC files or folders (default: the program's folder)")
    parser.add_argument("--step", type=float, default=DEFAULT_STEP_M * 1000.0,
                        help="grid step in mm (default 10)")
    parser.add_argument("--local", action="store_true",
                        help="disable georeferencing (local metres)")
    parser.add_argument("--e57", action="store_true",
                        help="export E57 instead of LAZ (requires pye57)")
    args = parser.parse_args(argv)

    if args.e57 and not _HAVE_PYE57:
        print("E57 export requires the 'pye57' package (pip install pye57).")
        _pause_if_frozen()
        return

    step = max(1e-6, args.step / 1000.0)
    files = _gather_ifc(args.paths)
    if not files:
        print("No .ifc files found.")
        _pause_if_frozen()
        return

    print(f"IFC files: {len(files)} | step {args.step:g} mm | "
          f"georef: {'off' if args.local else 'auto'} | "
          f"format: {'E57' if args.e57 else 'LAZ'}")

    ok = fail = 0
    t_all = time.time()
    for path in files:
        print(f"\n[{os.path.basename(path)}]")
        t0 = time.time()
        try:
            convert_ifc(path, step, args.local, args.e57)
            ok += 1
        except Exception:
            fail += 1
            print("  ERROR:")
            traceback.print_exc()
        print(f"  time: {time.time() - t0:.1f} s")

    print(f"\nDone: ok {ok}, failed {fail}, total {time.time() - t_all:.1f} s")
    _pause_if_frozen()


if __name__ == "__main__":
    main()
