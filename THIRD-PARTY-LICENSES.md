# Third-party licenses

ifc2las itself is licensed under the **MIT License** (see `LICENSE`).

The source repository contains only ifc2las's own code and does **not**
redistribute any third-party library — dependencies are installed via `pip`.

The standalone executable produced by PyInstaller (`dist/ifc2las.exe`) bundles the
third-party components listed below; each keeps its own license. Two of them —
**IfcOpenShell** and the **Open CASCADE** geometry kernel statically embedded in
it — are **LGPL (weak copyleft)**. LGPL permits use from MIT-licensed code, but
when you **distribute the executable** you must:

1. keep these license texts and copyright notices;
2. make the libraries' source code available (a link is sufficient — all are
   public and unmodified here);
3. allow the LGPL components to be replaced/relinked.

ifc2las satisfies (2) and (3): every dependency is an unmodified, publicly
available package, and `README.md` documents how to rebuild the executable from
source, so a user can substitute a modified IfcOpenShell/Open CASCADE and rebuild.

| Component | Version | License | Source |
|-----------|---------|---------|--------|
| IfcOpenShell | 0.8.5 | LGPL-3.0-or-later | https://pypi.org/project/ifcopenshell/ · https://ifcopenshell.org/ |
| Open CASCADE Technology (bundled in IfcOpenShell) | — | LGPL-2.1 with the Open CASCADE exception | https://dev.opencascade.org/ |
| laspy | 2.7.0 | BSD-2-Clause | https://pypi.org/project/laspy/ |
| lazrs | 0.8.1 | MIT | https://pypi.org/project/lazrs/ |
| NumPy | 2.4.3 | BSD-3-Clause (with 0BSD, MIT, Zlib, CC0-1.0 parts) | https://pypi.org/project/numpy/ |
| pyproj | 3.7.2 | MIT | https://pypi.org/project/pyproj/ |
| PROJ (bundled in pyproj) | — | MIT/X11 | https://proj.org/ |
| PyInstaller | 6.20.0 (build only) | GPL-2.0-or-later WITH the PyInstaller bootloader exception | https://pypi.org/project/pyinstaller/ |

Notes:

- PyInstaller is used only to build the executable. Its bootloader exception
  explicitly permits distributing the frozen application under ifc2las's own
  (MIT) terms, so it imposes no copyleft on this project.
- No dependency has been modified.
- When publishing the executable (e.g. as a GitHub Release asset), include this
  file alongside it.
