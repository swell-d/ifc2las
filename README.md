# ifc2las

Standalone **IFC → point cloud (LAZ / E57)** converter. Single executable, independent
of any other application.

## What it does

- Finds every `*.ifc` next to the program (or in the paths passed as arguments).
- In each IFC, collects **walls** (`IfcWall`), **slabs** (`IfcSlab`) and **columns** (`IfcColumn`), and uniformly
  samples the surface of their solids with points on a **10 mm** grid. Door/window
  openings are excluded automatically (no geometry there → no points).
- Colours points with the **element colour** from the IFC (grey `160,160,160` if there
  is no style).
- Writes a sibling `*.laz` (LAS 1.4, point format 7, XYZ + RGB), or `*.e57` with `--e57`.

## Usage (the built `ifc2las.exe`)

- Drop `ifc2las.exe` into a folder with `.ifc` files and double-click it → `.laz` files
  appear next to them.
- Or from a console:
  - `ifc2las.exe` — process every `.ifc` in the program's folder;
  - `ifc2las.exe file.ifc C:\models\` — specific files and/or folders;
  - `--step 5` — grid step in mm (default `10`);
  - `--local` — disable georeferencing (write local metres);
  - `--e57` — write `.e57` instead of `.laz`.

An error in one file does not stop the others.

### E57 output (`--e57`)

Writes a sibling `*.e57` (XYZ + RGB). Positions are georeferenced exactly as for
LAZ; the offset is carried in each scan's pose so single-precision E57
coordinates keep millimetre accuracy. Two caveats vs. LAZ: the EPSG/WKT label is
**not** embedded (a `pye57` limitation — only the positions are georeferenced),
and E57 is uncompressed, so files are much larger than the equivalent LAZ.

## Georeferencing (CRS)

CRS is applied **only when a precise `IfcMapConversion` is present**:

| Source | Result |
|--------|--------|
| `IfcMapConversion` (+`IfcProjectedCRS`) | precise projected coordinates + EPSG (WKT in LAZ) |
| no mapping / `--local` flag | local model metres, no CRS |

Coarse `IfcSite` `RefLatitude`/`RefLongitude` is intentionally **not used**: such
coordinates are often placeholders and would produce a wrong (though nominally
"georeferenced") position. Precise georeferencing requires `IfcMapConversion`.

## Building from source

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\pyinstaller.exe --clean --noconfirm ifc2las.spec
```

Result: `dist\ifc2las.exe` (onefile; large — tens/hundreds of MB because of the
OpenCASCADE engine inside ifcopenshell). If the onefile build fails to start due to a
DLL issue, rebuild as onedir (in `ifc2las.spec` replace the single `EXE(...)` section
with `EXE(...)` + `COLLECT(...)`).

## Performance notes

- A 10 mm step produces a very dense cloud (tens to hundreds of millions of points),
  but LAZ compresses a regular grid extremely well. Example: `test-data/Krefeld.ifc`
  (264 walls/slabs/columns) → **164 M points ≈ 18 MB, ~50 s**.
- For a quick preview, run with a larger step, e.g. `--step 50`.
- Memory is bounded: points are streamed to the LAZ one element at a time (for
  E57 they are flushed in bounded scans).

## License

ifc2las is released under the **MIT License** (see `LICENSE`).

The bundled `ifc2las.exe` includes third-party libraries that keep their own
licenses — notably **IfcOpenShell** and the **Open CASCADE** kernel it embeds,
both under the **LGPL**. Using them from MIT-licensed code is allowed; when you
redistribute the executable, keep the notices and source availability described
in [`THIRD-PARTY-LICENSES.md`](THIRD-PARTY-LICENSES.md).
