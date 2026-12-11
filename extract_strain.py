#!/usr/bin/env python3
"""
extract_strain.py
=================

Read the solved static steps from a running FieldCraft session and extract the
stress/strain state at a list of strain-gauge locations.

The script talks to FieldCraft's control port (newline-delimited JSON-RPC on
TCP, default 127.0.0.1:7070), probes the nearest mesh node to every gauge point
for every step, computes the full isotropic-elastic strain tensor from the
nodal stress, and writes one self-contained JSON file.

It uses only the Python standard library.

Typical use
-----------
    python extract_strain.py

    python extract_strain.py --steps Fx,Fy,Fz,Mx,My,Mz ^
        --gauges gauges.json --output strain_results.json

The gauge file may be the simple name -> [x, y, z] form used in this repo, or a
richer form:

    {
      "G1": {
        "xyz": [0, 0, 0],
        "axis": [1, 0, 0],
        "normal": [0, 0, 1]
      }
    }

`axis` is the strain-gauge direction and `normal` is the surface normal. When
they are omitted the script infers them from names such as `Spoke2B1` and
`Lateral3LeftA2`, and from the point coordinates.

Strain convention
-----------------
The six stress components returned by `solve.probe` are interpreted in the
order detected from the probe's principal stresses. For FieldCraft 0.10.x this
is:

    [xx, yy, zz, xy, xz, yz]  (MPa)

The strain tensor is obtained with isotropic Hooke's law:

    eps = (1/E) * ((1 + nu) * sigma - nu * trace(sigma) * I)

Reported shear strains are tensor components. Engineering shear strains are
reported separately as gamma_ij = 2 * eps_ij. Strains are dimensionless;
microstrain values (1e-6) are included for convenience.

The results are linear-static, unit-load results. Separate steps can be
superposed for combined loads.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import math
import os
import re
import socket
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any, Iterable, Sequence

# ---------------------------------------------------------------------------
# Defaults (match the Al6061-T6 frame in this repository)
# ---------------------------------------------------------------------------

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 7070
DEFAULT_TIMEOUT = 300.0

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_GAUGES = SCRIPT_DIR / "gauges.json"
DEFAULT_OUTPUT = SCRIPT_DIR / "strain_results.json"

DEFAULT_STEPS = ["Fx", "Fy", "Fz", "Mx", "My", "Mz"]
DEFAULT_MATERIAL_NAME = "Al6061-T6"
DEFAULT_YOUNG_MPA = 68947.57293168361  # 68.94757293168361 GPa
DEFAULT_POISSON = 0.33

EXPECTED_STRESS_ORDER = ["xx", "yy", "zz", "xy", "xz", "yz"]
STRESS_ORDER_CANDIDATES = [
    ["xx", "yy", "zz", "xy", "xz", "yz"],  # FieldCraft 0.10.x probe order
    ["xx", "yy", "zz", "xy", "yz", "xz"],  # VTK/Abaqus-style order
    ["xx", "yy", "zz", "yz", "xz", "xy"],  # alternate Voigt order
]

GAUGE_RE = re.compile(
    r"^(Spoke|Lateral)(\d+)(?:(Left|Right))?([AB])(\d+)$", re.IGNORECASE
)

PROBE_CHUNK = 10000  # solve.probe accepts at most 10000 points per call


# ---------------------------------------------------------------------------
# Errors and small helpers
# ---------------------------------------------------------------------------


class FieldCraftError(RuntimeError):
    """An error returned by the FieldCraft control port."""


class ConfigError(RuntimeError):
    """Bad local configuration (gauge file, material, etc.)."""


def _warn(message: str) -> None:
    print(f"warning: {message}", file=sys.stderr)


def _log(message: str, quiet: bool = False) -> None:
    if not quiet:
        print(message, file=sys.stderr)


def _finite(value: Any) -> Any:
    """Replace non-finite floats by None so json.dump(allow_nan=False) works."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: _finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(v) for v in value]
    return value


def _chunks(values: Sequence[Any], size: int) -> Iterable[Sequence[Any]]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


# ---------------------------------------------------------------------------
# Tiny vector / matrix helpers (no numpy dependency)
# ---------------------------------------------------------------------------


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(a: Sequence[float], b: Sequence[float]) -> list[float]:
    return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]


def _scale(a: Sequence[float], s: float) -> list[float]:
    return [a[0] * s, a[1] * s, a[2] * s]


def _cross(a: Sequence[float], b: Sequence[float]) -> list[float]:
    return [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]


def _norm(a: Sequence[float]) -> float:
    return math.sqrt(_dot(a, a))


def _normalize(a: Sequence[float], tol: float = 1e-12) -> list[float] | None:
    n = _norm(a)
    if n <= tol:
        return None
    return [a[0] / n, a[1] / n, a[2] / n]


def _mean(points: Sequence[Sequence[float]]) -> list[float]:
    if not points:
        return [0.0, 0.0, 0.0]
    return [
        sum(p[0] for p in points) / len(points),
        sum(p[1] for p in points) / len(points),
        sum(p[2] for p in points) / len(points),
    ]


def _mat_vec(m: Sequence[Sequence[float]], v: Sequence[float]) -> list[float]:
    return [
        m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
        m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
        m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
    ]


def _quad_form(m: Sequence[Sequence[float]], v: Sequence[float]) -> float:
    return _dot(v, _mat_vec(m, v))


def _eigvalsh3(m: Sequence[Sequence[float]]) -> list[float]:
    """Eigenvalues of a real symmetric 3x3 matrix, largest first.

    Uses the standard closed-form symmetric 3x3 solution. This is stable for
    the small, well-scaled matrices produced by stress/strain tensors.
    """
    a00, a01, a02 = m[0]
    a11, a12 = m[1][1], m[1][2]
    a22 = m[2][2]

    p1 = a01 * a01 + a02 * a02 + a12 * a12
    q = (a00 + a11 + a22) / 3.0

    if p1 <= 1e-300:
        values = [a00, a11, a22]
    else:
        p2 = (
            (a00 - q) ** 2
            + (a11 - q) ** 2
            + (a22 - q) ** 2
            + 2.0 * p1
        )
        p = math.sqrt(max(0.0, p2 / 6.0))
        if p <= 1e-300:
            values = [q, q, q]
        else:
            b00 = (a00 - q) / p
            b01 = a01 / p
            b02 = a02 / p
            b11 = (a11 - q) / p
            b12 = a12 / p
            b22 = (a22 - q) / p

            det_b = (
                b00 * (b11 * b22 - b12 * b12)
                - b01 * (b01 * b22 - b12 * b02)
                + b02 * (b01 * b12 - b11 * b02)
            )
            r = max(-1.0, min(1.0, det_b / 2.0))
            phi = math.acos(r) / 3.0

            eig1 = q + 2.0 * p * math.cos(phi)
            eig3 = q + 2.0 * p * math.cos(phi + 2.0 * math.pi / 3.0)
            eig2 = 3.0 * q - eig1 - eig3
            values = [eig1, eig2, eig3]

    values.sort(reverse=True)
    return values


def _eigvalsh2(m: Sequence[Sequence[float]]) -> list[float]:
    """Eigenvalues of a real symmetric 2x2 matrix, largest first."""
    a, b = m[0]
    c = m[1][1]
    trace = a + c
    det = a * c - b * b
    disc = math.sqrt(max(0.0, trace * trace / 4.0 - det))
    return [trace / 2.0 + disc, trace / 2.0 - disc]


def _cholesky(a: Sequence[Sequence[float]]) -> list[list[float]]:
    """Lower-triangular Cholesky factor of a symmetric positive-definite matrix."""
    n = len(a)
    lower = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1):
            value = a[i][j] - sum(
                lower[i][k] * lower[j][k] for k in range(j)
            )
            if i == j:
                if value <= 0.0:
                    raise ConfigError(
                        "normal-equation matrix is not positive definite"
                    )
                lower[i][j] = math.sqrt(value)
            else:
                lower[i][j] = value / lower[j][j]
    return lower


def _cholesky_solve(
    lower: Sequence[Sequence[float]], b: Sequence[float]
) -> list[float]:
    """Solve L L^T x = b for a Cholesky factor L."""
    n = len(b)
    y = [0.0] * n
    for i in range(n):
        y[i] = (b[i] - sum(lower[i][k] * y[k] for k in range(i))) / lower[i][i]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        x[i] = (
            y[i] - sum(lower[k][i] * x[k] for k in range(i + 1, n))
        ) / lower[i][i]
    return x


def _cholesky_inverse_diagonal(
    lower: Sequence[Sequence[float]],
) -> list[float]:
    """Diagonal of the inverse of L L^T, one solve per column."""
    n = len(lower)
    diagonal: list[float] = []
    for j in range(n):
        unit = [0.0] * n
        unit[j] = 1.0
        column = _cholesky_solve(lower, unit)
        diagonal.append(column[j])
    return diagonal


def _eigvalsh_symmetric(m: Sequence[Sequence[float]]) -> list[float]:
    """Eigenvalues of a real symmetric matrix, largest first (Jacobi method)."""
    a = [list(row) for row in m]
    n = len(a)
    for _ in range(100):
        p, q = 0, 1 if n > 1 else 0
        max_off = 0.0
        for i in range(n):
            for j in range(i + 1, n):
                if abs(a[i][j]) > max_off:
                    max_off = abs(a[i][j])
                    p, q = i, j
        scale = max(1.0, max(abs(a[i][i]) for i in range(n)))
        if max_off <= 1.0e-14 * scale:
            break
        theta = 0.5 * math.atan2(2.0 * a[p][q], a[q][q] - a[p][p])
        cosine = math.cos(theta)
        sine = math.sin(theta)
        app, aqq, apq = a[p][p], a[q][q], a[p][q]
        a[p][p] = (
            cosine * cosine * app
            - 2.0 * sine * cosine * apq
            + sine * sine * aqq
        )
        a[q][q] = (
            sine * sine * app
            + 2.0 * sine * cosine * apq
            + cosine * cosine * aqq
        )
        a[p][q] = a[q][p] = 0.0
        for k in range(n):
            if k == p or k == q:
                continue
            akp, akq = a[k][p], a[k][q]
            a[k][p] = a[p][k] = cosine * akp - sine * akq
            a[k][q] = a[q][k] = sine * akp + cosine * akq
    return sorted((a[i][i] for i in range(n)), reverse=True)


# ---------------------------------------------------------------------------
# Stress / strain tensor helpers
# ---------------------------------------------------------------------------


def _stress_dict(vector: Sequence[float], order: Sequence[str]) -> dict[str, float]:
    return {name: float(value) for name, value in zip(order, vector)}


def _stress_matrix(stress: dict[str, float]) -> list[list[float]]:
    return [
        [stress["xx"], stress["xy"], stress["xz"]],
        [stress["xy"], stress["yy"], stress["yz"]],
        [stress["xz"], stress["yz"], stress["zz"]],
    ]


def _strain_matrix(strain: dict[str, float]) -> list[list[float]]:
    return [
        [strain["xx"], strain["xy"], strain["xz"]],
        [strain["xy"], strain["yy"], strain["yz"]],
        [strain["xz"], strain["yz"], strain["zz"]],
    ]


def _strain_from_stress(
    stress: dict[str, float], young_mpa: float, poisson: float
) -> dict[str, float]:
    """Isotropic Hooke's law: eps = (1/E)[(1+nu)sigma - nu tr(sigma) I]."""
    if young_mpa <= 0.0:
        raise ConfigError("Young's modulus must be positive")
    if not (-1.0 < poisson < 0.5):
        raise ConfigError("Poisson's ratio must be between -1 and 0.5")

    sxx, syy, szz = stress["xx"], stress["yy"], stress["zz"]
    sxy, sxz, syz = stress["xy"], stress["xz"], stress["yz"]

    factor = (1.0 + poisson) / young_mpa
    return {
        "xx": (sxx - poisson * (syy + szz)) / young_mpa,
        "yy": (syy - poisson * (sxx + szz)) / young_mpa,
        "zz": (szz - poisson * (sxx + syy)) / young_mpa,
        "xy": factor * sxy,
        "xz": factor * sxz,
        "yz": factor * syz,
    }


def _von_mises(stress: dict[str, float]) -> float:
    sxx, syy, szz = stress["xx"], stress["yy"], stress["zz"]
    sxy, sxz, syz = stress["xy"], stress["xz"], stress["yz"]
    return math.sqrt(
        0.5
        * ((sxx - syy) ** 2 + (syy - szz) ** 2 + (szz - sxx) ** 2)
        + 3.0 * (sxy * sxy + sxz * sxz + syz * syz)
    )


def _principal_strain(strain: dict[str, float]) -> list[float]:
    return _eigvalsh3(_strain_matrix(strain))


def _equivalent_strain(principal: Sequence[float]) -> float:
    e1, e2, e3 = principal
    return (math.sqrt(2.0) / 3.0) * math.sqrt(
        (e1 - e2) ** 2 + (e2 - e3) ** 2 + (e3 - e1) ** 2
    )


def _engineering_shear(strain: dict[str, float]) -> dict[str, float]:
    return {
        "xy": 2.0 * strain["xy"],
        "xz": 2.0 * strain["xz"],
        "yz": 2.0 * strain["yz"],
    }


def _surface_strain(
    strain: dict[str, float],
    axis: Sequence[float],
    normal: Sequence[float],
    transverse: Sequence[float] | None,
) -> dict[str, Any] | None:
    """Strain in the local gauge basis e1=axis, e2=transverse, e3=normal."""
    if transverse is None:
        transverse = _normalize(_cross(normal, axis))
    if transverse is None:
        return None

    matrix = _strain_matrix(strain)
    e1, e2, e3 = list(axis), list(transverse), list(normal)

    e11 = _quad_form(matrix, e1)
    e22 = _quad_form(matrix, e2)
    e33 = _quad_form(matrix, e3)
    e12 = _dot(e1, _mat_vec(matrix, e2))
    e13 = _dot(e1, _mat_vec(matrix, e3))
    e23 = _dot(e2, _mat_vec(matrix, e3))

    principal = _eigvalsh2([[e11, e12], [e12, e22]])
    rosette_45 = 0.5 * (e11 + e22) + e12
    rosette_m45 = 0.5 * (e11 + e22) - e12

    micro = 1.0e6
    return {
        "basis": {
            "e1_axis": e1,
            "e2_transverse": e2,
            "e3_normal": e3,
        },
        "tensor": {
            "11": e11,
            "22": e22,
            "33": e33,
            "12": e12,
            "13": e13,
            "23": e23,
        },
        "engineering_shear": {
            "12": 2.0 * e12,
            "13": 2.0 * e13,
            "23": 2.0 * e23,
        },
        "strain_axial": e11,
        "strain_transverse": e22,
        "strain_normal": e33,
        "shear_in_plane": e12,
        "shear_axial_normal": e13,
        "shear_transverse_normal": e23,
        "rosette_0": e11,
        "rosette_45": rosette_45,
        "rosette_90": e22,
        "rosette_minus_45": rosette_m45,
        "principal": principal,
        "max_shear": 0.5 * (principal[0] - principal[1]),
        "microstrain": {
            "axial": e11 * micro,
            "transverse": e22 * micro,
            "normal": e33 * micro,
            "rosette_0": e11 * micro,
            "rosette_45": rosette_45 * micro,
            "rosette_90": e22 * micro,
            "rosette_minus_45": rosette_m45 * micro,
            "principal": [value * micro for value in principal],
        },
    }


# ---------------------------------------------------------------------------
# FieldCraft control-port client
# ---------------------------------------------------------------------------


class FieldCraftClient:
    """Minimal newline-delimited JSON-RPC client for FieldCraft's control port."""

    def __init__(self, host: str, port: int, timeout: float = DEFAULT_TIMEOUT):
        self.host = host
        self.port = port
        self.timeout = timeout
        self._next_id = 0

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        self._next_id += 1
        request_id = self._next_id

        request: dict[str, Any] = {"id": request_id, "method": method}
        if params is not None:
            request["params"] = params
        payload = json.dumps(request, separators=(",", ":")).encode("utf-8") + b"\n"

        try:
            with socket.create_connection(
                (self.host, self.port), timeout=self.timeout
            ) as sock:
                sock.settimeout(self.timeout)
                stream = sock.makefile("rwb")
                stream.write(payload)
                stream.flush()

                deadline = time.monotonic() + self.timeout
                while time.monotonic() < deadline:
                    line = stream.readline()
                    if not line:
                        raise FieldCraftError(
                            "FieldCraft closed the control connection without a reply"
                        )
                    try:
                        message = json.loads(line)
                    except json.JSONDecodeError:
                        # Ignore non-JSON progress/noise lines.
                        continue

                    if message.get("id") not in (
                        None,
                        request_id,
                        str(request_id),
                    ):
                        continue
                    if message.get("ok") is False or "error" in message:
                        error = message.get("error")
                        if isinstance(error, (dict, list)):
                            error = json.dumps(error)
                        raise FieldCraftError(str(error))
                    if "result" in message:
                        return message["result"]

                raise FieldCraftError(
                    f"timed out waiting for FieldCraft reply to {method!r}"
                )
        except (ConnectionRefusedError, OSError) as exc:
            raise FieldCraftError(
                f"cannot connect to FieldCraft at {self.host}:{self.port}: {exc}"
            ) from exc

    def execute(self, command: str, params: dict[str, Any] | None = None) -> Any:
        return self.call(
            "engine.execute",
            {"command": command, "params": params if params is not None else {}},
        )


# ---------------------------------------------------------------------------
# Project file, material and step metadata
# ---------------------------------------------------------------------------


def _find_project_file(explicit: str | None) -> Path | None:
    if explicit:
        path = Path(explicit).expanduser().resolve()
        if not path.is_file():
            raise ConfigError(f"project file not found: {path}")
        return path

    candidates = sorted(Path.cwd().glob("*.fieldcraft"))
    if not candidates:
        return None
    if len(candidates) > 1:
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        _warn(
            "multiple .fieldcraft files found; using the most recently modified: "
            f"{candidates[0].name}"
        )
    return candidates[0]


def _read_project(path: Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    try:
        with zipfile.ZipFile(path) as archive:
            model = json.loads(archive.read("model.json").decode("utf-8"))
        return model
    except (OSError, zipfile.BadZipFile, KeyError, json.JSONDecodeError) as exc:
        _warn(f"could not read {path.name}: {exc}")
        return None


def _read_project_generator(path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        with zipfile.ZipFile(path) as archive:
            data = json.loads(archive.read("fieldcraft.json").decode("utf-8"))
        return data.get("generator")
    except (OSError, zipfile.BadZipFile, KeyError, json.JSONDecodeError):
        return None


def _material_from_project(
    model: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, list[str]]:
    if not model:
        return None, []

    warnings: list[str] = []
    materials = model.get("materials") or {}
    sections = model.get("sections") or {}

    material_name = None
    for section in sections.values():
        candidate = section.get("material")
        if candidate in materials:
            material_name = candidate
            break
    if material_name is None and materials:
        material_name = next(iter(materials))

    if material_name is None:
        return None, warnings

    material = materials.get(material_name) or {}
    elastic = material.get("elastic") or {}
    elastic_type = elastic.get("type")

    if elastic_type not in (None, "isotropic"):
        warnings.append(
            f"material {material_name!r} is {elastic_type!r}, not isotropic; "
            "the isotropic Hooke's-law strain conversion is not valid"
        )

    young_pa = elastic.get("young")
    poisson = elastic.get("poisson")
    if young_pa is None or poisson is None:
        warnings.append(
            f"material {material_name!r} has no complete isotropic elastic data"
        )
        return None, warnings

    if material.get("plastic") or material.get("plasticity"):
        warnings.append(
            f"material {material_name!r} defines plasticity; linear Hooke's law "
            "will not reproduce the elastic-plastic strain"
        )

    return (
        {
            "name": material_name,
            "youngs_modulus_mpa": float(young_pa) / 1.0e6,
            "poisson_ratio": float(poisson),
            "source": "project file model.json",
            "available_materials": sorted(materials),
        },
        warnings,
    )


def _material_from_live_deck(
    client: FieldCraftClient,
    step: str,
    timeout: float,
    quiet: bool,
) -> dict[str, Any] | None:
    """Ask FieldCraft to write one small Abaqus deck and read *ELASTIC from it."""
    fd, path = tempfile.mkstemp(prefix="fieldcraft-material-", suffix=".inp")
    os.close(fd)
    try:
        _log("Reading the live material from a temporary solver deck...", quiet)
        result = client.execute(
            "deck.write",
            {
                "format": "abaqus",
                "path": path,
                "steps": [step],
            },
        )
        units = result.get("units") if isinstance(result, dict) else None
        if units not in (None, "mm-t-s-N-MPa"):
            _warn(
                f"live deck units are {units!r}; expected mm-t-s-N-MPa, "
                "material conversion skipped"
            )
            return None

        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            lines = handle.readlines()

        for index, line in enumerate(lines):
            if not line.strip().upper().startswith("*ELASTIC"):
                continue
            for candidate in lines[index + 1 : index + 6]:
                text = candidate.strip()
                if not text or text.startswith("*"):
                    continue
                fields = [field.strip() for field in text.split(",")]
                if len(fields) < 2:
                    continue
                young_mpa = float(fields[0])
                poisson = float(fields[1])
                return {
                    "name": "live deck material",
                    "youngs_modulus_mpa": young_mpa,
                    "poisson_ratio": poisson,
                    "source": "temporary Abaqus deck written by the live session",
                }
    except (FieldCraftError, OSError, ValueError) as exc:
        _warn(f"could not read material from the live deck: {exc}")
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    return None


def _resolve_material(
    args: argparse.Namespace,
    project_model: dict[str, Any] | None,
    client: FieldCraftClient,
    first_step: str,
) -> tuple[dict[str, Any], list[str]]:
    warnings: list[str] = []

    manual_young = args.young_mpa
    manual_poisson = args.poisson

    if manual_young is not None or manual_poisson is not None:
        young = manual_young if manual_young is not None else DEFAULT_YOUNG_MPA
        poisson = (
            manual_poisson if manual_poisson is not None else DEFAULT_POISSON
        )
        return (
            {
                "name": args.material_name or "manual",
                "youngs_modulus_mpa": float(young),
                "poisson_ratio": float(poisson),
                "source": "command line",
            },
            warnings,
        )

    if not args.material_from_deck:
        project_material, project_warnings = _material_from_project(project_model)
        warnings.extend(project_warnings)
        if project_material is not None:
            return project_material, warnings

    live_material = _material_from_live_deck(
        client, first_step, args.timeout, args.quiet
    )
    if live_material is not None:
        return live_material, warnings

    if args.material_from_deck:
        project_material, project_warnings = _material_from_project(project_model)
        warnings.extend(project_warnings)
        if project_material is not None:
            return project_material, warnings

    warnings.append(
        "using the built-in Al6061-T6 material constants "
        f"(E={DEFAULT_YOUNG_MPA:.6f} MPa, nu={DEFAULT_POISSON}); "
        "use --young-mpa/--poisson to override"
    )
    return (
        {
            "name": DEFAULT_MATERIAL_NAME,
            "youngs_modulus_mpa": DEFAULT_YOUNG_MPA,
            "poisson_ratio": DEFAULT_POISSON,
            "source": "built-in default",
        },
        warnings,
    )


def _step_procedure(step: dict[str, Any] | None) -> str | None:
    if not step:
        return None
    procedure = step.get("procedure")
    if isinstance(procedure, dict):
        return procedure.get("type")
    if isinstance(procedure, str):
        return procedure
    return None


def _live_step_map(activity: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not activity:
        return {}
    result: dict[str, dict[str, Any]] = {}
    for step in activity.get("steps") or []:
        name = step.get("name")
        if name:
            result[name] = {"name": name, "procedure": step.get("procedure")}
    return result


def _invert_activity_map(mapping: dict[str, Any] | None) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    if not mapping:
        return result
    for name, steps in mapping.items():
        for step in steps or []:
            result.setdefault(step, []).append(name)
    return result


def _step_load_kind(
    step_name: str,
    metadata: dict[str, Any],
    project_loads: dict[str, Any],
) -> str:
    """Classify a step's primary load as force, moment, traction, or unknown."""
    kinds: set[str] = set()
    for load_name in metadata.get("loads") or []:
        load = project_loads.get(load_name)
        if not isinstance(load, dict):
            continue
        load_type = load.get("type")
        if load_type == "force":
            kinds.add("force")
        elif load_type == "moment":
            kinds.add("moment")
        elif load_type in ("traction", "pressure"):
            kinds.add("traction")
    if len(kinds) == 1:
        return kinds.pop()
    name = step_name.strip().lower()
    if name.startswith("m"):
        return "moment"
    if name.startswith("f"):
        return "force"
    return "unknown"


def _summarize_load(name: str, load: dict[str, Any]) -> dict[str, Any]:
    load_type = load.get("type")
    vector = load.get("vector")
    target = load.get("target")
    if target is None and load.get("set"):
        target = {"set": load["set"]}

    summary: dict[str, Any] = {
        "name": name,
        "type": load_type,
        "target": target,
    }
    if load.get("distribution"):
        summary["distribution"] = load["distribution"]

    if vector is None:
        summary["vector"] = None
        return summary

    vector = [float(value) for value in vector]

    if load_type == "force":
        summary["vector"] = vector
        summary["units"] = "N"
    elif load_type == "moment":
        summary["vector"] = [value * 1000.0 for value in vector]
        summary["units"] = "N*mm"
        summary["raw_si"] = {"vector": vector, "units": "N*m"}
    elif load_type in ("traction", "pressure"):
        summary["vector"] = [value / 1.0e6 for value in vector]
        summary["units"] = "MPa"
        summary["raw_si"] = {"vector": vector, "units": "Pa"}
    else:
        summary["vector"] = vector
        summary["units"] = "SI"

    return summary


def _build_steps(
    args: argparse.Namespace,
    activity: dict[str, Any] | None,
    project_model: dict[str, Any] | None,
) -> tuple[list[str], dict[str, dict[str, Any]], list[str]]:
    warnings: list[str] = []
    live = _live_step_map(activity)

    project_steps: dict[str, dict[str, Any]] = {}
    if project_model:
        for step in project_model.get("steps") or []:
            name = step.get("name")
            if name:
                project_steps[name] = step

    if args.steps:
        names = [name.strip() for name in args.steps.split(",") if name.strip()]
    elif live:
        names = list(live)
    elif project_steps:
        names = list(project_steps)
    else:
        names = list(DEFAULT_STEPS)
        warnings.append(
            "could not discover steps from FieldCraft or the project file; "
            "using the built-in list " + ", ".join(DEFAULT_STEPS)
        )

    if not names:
        raise ConfigError("no steps to probe")

    live_loads = _invert_activity_map((activity or {}).get("loads"))
    live_bcs = _invert_activity_map((activity or {}).get("boundary_conditions"))

    metadata: dict[str, dict[str, Any]] = {}
    for name in names:
        live_step = live.get(name)
        project_step = project_steps.get(name)

        procedure = _step_procedure(project_step) or _step_procedure(live_step)
        if procedure and procedure.lower() != "static":
            warnings.append(
                f"step {name!r} is {procedure!r}, not static; the probe may need "
                "mode/frame parameters"
            )

        loads = None
        boundary_conditions = None
        output = None
        source_parts: list[str] = []

        if project_step:
            loads = project_step.get("loads")
            boundary_conditions = project_step.get("boundary_conditions")
            output = project_step.get("output")
            source_parts.append("project")
        if not loads:
            loads = live_loads.get(name, [])
            if loads:
                source_parts.append("live")
        if not boundary_conditions:
            boundary_conditions = live_bcs.get(name, [])

        if live_step:
            source_parts.append("live")

        metadata[name] = {
            "name": name,
            "procedure": procedure,
            "loads": list(loads or []),
            "boundary_conditions": list(boundary_conditions or []),
            "output": list(output or []),
            "metadata_source": "+".join(dict.fromkeys(source_parts)) or "default",
            "project_definition": project_step,
        }

    return names, metadata, warnings


# ---------------------------------------------------------------------------
# Gauge definitions and local axes
# ---------------------------------------------------------------------------


def _load_gauges(path: Path) -> dict[str, dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"could not read gauge file {path}: {exc}") from exc

    if not isinstance(raw, dict) or not raw:
        raise ConfigError(f"gauge file {path} must contain a non-empty object")

    gauges: dict[str, dict[str, Any]] = {}
    for name, value in raw.items():
        if isinstance(value, dict):
            xyz = value.get("xyz")
            explicit_axis = value.get("axis")
            explicit_normal = value.get("normal")
        else:
            xyz = value
            explicit_axis = None
            explicit_normal = None

        if (
            not isinstance(xyz, (list, tuple))
            or len(xyz) != 3
            or not all(isinstance(coord, (int, float)) for coord in xyz)
        ):
            raise ConfigError(
                f"gauge {name!r} must have an xyz array of three numbers"
            )

        gauges[name] = {
            "requested_xyz_mm": [float(coord) for coord in xyz],
            "explicit_axis": explicit_axis,
            "explicit_normal": explicit_normal,
        }

    return gauges


def _parse_gauge_name(name: str) -> dict[str, Any]:
    match = GAUGE_RE.match(name)
    if not match:
        return {
            "part": None,
            "number": None,
            "side": None,
            "station": None,
            "grid": None,
            "group": None,
        }
    part, number, side, station, grid = match.groups()
    part = part.lower()
    group = f"{part.capitalize()}{number}"
    return {
        "part": part,
        "number": int(number),
        "side": side.capitalize() if side else None,
        "station": station.upper(),
        "grid": int(grid),
        "group": group,
    }


def _line_direction(points: Sequence[Sequence[float]]) -> list[float] | None:
    """Direction of the farthest pair of points (these gauge rows are straight)."""
    if len(points) < 2:
        return None
    best_distance = -1.0
    best_pair: tuple[Sequence[float], Sequence[float]] | None = None
    for i in range(len(points)):
        for j in range(i + 1, len(points)):
            distance = _norm(_sub(points[i], points[j]))
            if distance > best_distance:
                best_distance = distance
                best_pair = (points[i], points[j])
    if best_pair is None or best_distance <= 1e-12:
        return None
    return _normalize(_sub(best_pair[1], best_pair[0]))


def _orient_positive(vector: Sequence[float]) -> list[float]:
    """Deterministic sign: first clearly non-zero component positive."""
    for component in vector:
        if abs(component) > 1e-9:
            if component < 0.0:
                return [-value for value in vector]
            break
    return list(vector)


def _derive_gauge_bases(
    gauges: dict[str, dict[str, Any]]
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Fill in axis / surface normal / transverse for every gauge.

    Spoke gauges sit on the two side faces of a spoke; the gauge axis is the
    spoke's radial direction and the surface normal points away from the spoke
    centreline.

    Lateral gauges sit on the top and bottom faces of a lateral beam; the gauge
    axis is the beam's length direction and the surface normal is +/-Z.
    """
    parsed = {name: _parse_gauge_name(name) for name in gauges}
    groups: dict[str, list[str]] = {}
    for name, info in parsed.items():
        if info["group"]:
            groups.setdefault(info["group"], []).append(name)

    group_axes: dict[str, list[float] | None] = {}

    for group, names in groups.items():
        points = [gauges[name]["requested_xyz_mm"] for name in names]
        part = parsed[names[0]]["part"]

        if part == "spoke":
            a_points = [
                gauges[name]["requested_xyz_mm"]
                for name in names
                if parsed[name]["station"] == "A"
            ]
            b_points = [
                gauges[name]["requested_xyz_mm"]
                for name in names
                if parsed[name]["station"] == "B"
            ]
            if a_points and b_points:
                axis = _normalize(_sub(_mean(b_points), _mean(a_points)))
            else:
                axis = _line_direction(points)

            if axis is not None:
                center = _mean(points)
                if _dot(axis, center) < 0.0:
                    axis = [-value for value in axis]
            group_axes[group] = axis
        else:
            # Lateral gauge rows include both the top and bottom faces. The
            # farthest pair in 3D is then a diagonal through the thickness, so
            # derive the beam direction from the XY projection only. Orient it
            # from the "Left" gauges to the "Right" gauges so bending-strain
            # signs have a consistent physical meaning.
            left = [
                gauges[name]["requested_xyz_mm"]
                for name in names
                if parsed[name]["side"] == "Left"
            ]
            right = [
                gauges[name]["requested_xyz_mm"]
                for name in names
                if parsed[name]["side"] == "Right"
            ]
            if left and right:
                left_center = _mean([[p[0], p[1], 0.0] for p in left])
                right_center = _mean([[p[0], p[1], 0.0] for p in right])
                axis = _normalize(_sub(right_center, left_center))
            else:
                in_plane = [[point[0], point[1], 0.0] for point in points]
                axis = _line_direction(in_plane)
                if axis is not None:
                    axis = _orient_positive(axis)
            group_axes[group] = axis

    definitions: dict[str, dict[str, Any]] = {}
    group_info: dict[str, dict[str, Any]] = {}

    for group, names in groups.items():
        part = parsed[names[0]]["part"]
        axis = group_axes.get(group)
        points = [gauges[name]["requested_xyz_mm"] for name in names]

        if part == "lateral":
            mid_z = _mean(points)[2]
        else:
            mid_z = None

        group_info[group] = {
            "kind": part,
            "axis": axis,
            "point_count": len(names),
        }

        center = _mean(points)
        for name in names:
            info = parsed[name]
            xyz = gauges[name]["requested_xyz_mm"]

            explicit_axis = gauges[name]["explicit_axis"]
            explicit_normal = gauges[name]["explicit_normal"]

            gauge_axis = (
                _normalize([float(v) for v in explicit_axis])
                if explicit_axis is not None
                else axis
            )

            if explicit_normal is not None:
                normal = _normalize([float(v) for v in explicit_normal])
            elif part == "spoke":
                offset = _sub(xyz, center)
                if gauge_axis is not None:
                    offset = _sub(offset, _scale(gauge_axis, _dot(offset, gauge_axis)))
                normal = _normalize(offset)
            elif part == "lateral" and mid_z is not None:
                tolerance = 1e-9
                if xyz[2] > mid_z + tolerance:
                    normal = [0.0, 0.0, 1.0]
                elif xyz[2] < mid_z - tolerance:
                    normal = [0.0, 0.0, -1.0]
                else:
                    normal = None
            else:
                normal = None

            transverse = None
            if gauge_axis is not None and normal is not None:
                transverse = _normalize(_cross(normal, gauge_axis))

            definitions[name] = {
                "requested_xyz_mm": xyz,
                "part": info["part"],
                "group": info["group"],
                "number": info["number"],
                "station": info["station"],
                "side": info["side"],
                "grid": info["grid"],
                "axis": gauge_axis,
                "surface_normal": normal,
                "transverse": transverse,
                "basis_convention": (
                    "e1 = gauge axis, e3 = nominal surface normal, "
                    "e2 = e3 x e1 (right-handed)"
                ),
            }

    return definitions, group_info


# ---------------------------------------------------------------------------
# Probing
# ---------------------------------------------------------------------------


def _probe_chunk(
    client: FieldCraftClient,
    step: str,
    points: Sequence[Sequence[float]],
) -> dict[str, Any]:
    return client.execute(
        "solve.probe",
        {
            "step": step,
            "at": [[float(value) for value in point] for point in points],
        },
    )


def _probe_step(
    client: FieldCraftClient,
    step: str,
    points: Sequence[Sequence[float]],
) -> dict[str, Any]:
    """Probe all points, with a per-point fallback if the reply count differs."""
    nodes: list[dict[str, Any]] = []
    max_von_mises: dict[str, Any] | None = None
    units: dict[str, Any] | None = None
    response_step: Any = None
    fallback_used = False

    for chunk in _chunks(points, PROBE_CHUNK):
        response = _probe_chunk(client, step, chunk)
        response_nodes = response.get("nodes") or []

        if len(response_nodes) == len(chunk):
            nodes.extend(response_nodes)
        else:
            # The control API may coalesce identical snapped nodes. Probe one
            # point at a time so the result order still matches the gauge list.
            fallback_used = True
            for point in chunk:
                single = _probe_chunk(client, step, [point])
                single_nodes = single.get("nodes") or []
                if not single_nodes:
                    raise FieldCraftError(
                        f"solve.probe returned no node for step {step!r} at {point}"
                    )
                nodes.append(single_nodes[0])
                if max_von_mises is None:
                    max_von_mises = single.get("max_von_mises")
                if units is None:
                    units = single.get("units")
                if response_step is None:
                    response_step = single.get("step")

        if max_von_mises is None:
            max_von_mises = response.get("max_von_mises")
        if units is None:
            units = response.get("units")
        if response_step is None:
            response_step = response.get("step")

    return {
        "nodes": nodes,
        "max_von_mises": max_von_mises,
        "units": units or {},
        "step": response_step or step,
        "fallback_per_point": fallback_used,
    }


# ---------------------------------------------------------------------------
# Stress-order detection and validation
# ---------------------------------------------------------------------------


def _detect_stress_order(
    step_results: dict[str, dict[str, Any]],
) -> tuple[list[str], list[dict[str, Any]], float]:
    candidates: list[dict[str, Any]] = []

    for order in STRESS_ORDER_CANDIDATES:
        squared_error = 0.0
        count = 0
        max_error = 0.0

        for result in step_results.values():
            for node in result.get("_nodes", []):
                stress_vector = node.get("stress")
                principal = node.get("principal")
                if not stress_vector or not principal:
                    continue
                if len(stress_vector) < 6 or len(principal) < 3:
                    continue

                stress = _stress_dict(stress_vector[:6], order)
                computed = _eigvalsh3(_stress_matrix(stress))
                for computed_value, reported_value in zip(computed, principal[:3]):
                    error = abs(computed_value - float(reported_value))
                    squared_error += error * error
                    max_error = max(max_error, error)
                count += 1

        candidates.append(
            {
                "order": list(order),
                "component_count": count,
                "rms_error_mpa": (
                    math.sqrt(squared_error / (3.0 * count)) if count else None
                ),
                "max_error_mpa": max_error if count else None,
                "_squared_error": squared_error,
                "_count": count,
            }
        )

    usable = [candidate for candidate in candidates if candidate["_count"]]
    if not usable:
        return list(EXPECTED_STRESS_ORDER), candidates, 0.0

    best = min(usable, key=lambda candidate: candidate["_squared_error"])
    return list(best["order"]), candidates, float(best["_squared_error"])


def _validate_stress(
    stress: dict[str, float],
    reported_principal: Sequence[float] | None,
    reported_von_mises: float | None,
) -> tuple[list[float], float, float]:
    computed_principal = _eigvalsh3(_stress_matrix(stress))
    computed_von_mises = _von_mises(stress)

    principal_error = 0.0
    if reported_principal and len(reported_principal) >= 3:
        principal_error = max(
            abs(computed_principal[index] - float(reported_principal[index]))
            for index in range(3)
        )

    von_mises_error = 0.0
    if reported_von_mises is not None:
        von_mises_error = abs(computed_von_mises - float(reported_von_mises))

    return computed_principal, principal_error, von_mises_error


# ---------------------------------------------------------------------------
# Output assembly
# ---------------------------------------------------------------------------


def _gauge_result(
    gauge_def: dict[str, Any],
    node: dict[str, Any],
    stress_order: Sequence[str],
    young_mpa: float,
    poisson: float,
) -> dict[str, Any]:
    stress_vector = node.get("stress")
    result: dict[str, Any] = {
        "node": node.get("node"),
        "distance_mm": node.get("distance"),
        "node_xyz_mm": node.get("xyz"),
        "displacement_mm": node.get("displacement"),
        "rotation_rad": node.get("rotation"),
        "reaction_n": node.get("reaction"),
        "reaction_moment_nmm": node.get("reaction_moment"),
        "temperature_c": node.get("temperature"),
        "stress_vector_mpa": stress_vector,
        "stress_mpa": None,
        "principal_stress_mpa": None,
        "principal_stress_source": None,
        "von_mises_mpa": None,
        "von_mises_source": None,
        "strain": None,
        "surface": None,
    }

    if not stress_vector or len(stress_vector) < 6:
        result["warning"] = "solve.probe returned no stress tensor for this node"
        return result

    stress = _stress_dict(stress_vector[:6], stress_order)
    computed_principal, principal_error, von_mises_error = _validate_stress(
        stress, node.get("principal"), node.get("von_mises")
    )

    reported_principal = node.get("principal")
    if reported_principal and len(reported_principal) >= 3:
        principal = [float(value) for value in reported_principal[:3]]
        principal_source = "solve.probe"
    else:
        principal = computed_principal
        principal_source = "computed from stress tensor"

    reported_von_mises = node.get("von_mises")
    if reported_von_mises is not None:
        von_mises = float(reported_von_mises)
        von_mises_source = "solve.probe"
    else:
        von_mises = _von_mises(stress)
        von_mises_source = "computed from stress tensor"

    strain = _strain_from_stress(stress, young_mpa, poisson)
    principal_strain = _principal_strain(strain)
    equivalent_strain = _equivalent_strain(principal_strain)
    micro = 1.0e6

    result.update(
        {
            "stress_mpa": stress,
            "principal_stress_mpa": principal,
            "principal_stress_source": principal_source,
            "von_mises_mpa": von_mises,
            "von_mises_source": von_mises_source,
            "strain": {
                "tensor": strain,
                "engineering_shear": _engineering_shear(strain),
                "principal": principal_strain,
                "equivalent": equivalent_strain,
                "max_shear": 0.5 * (principal_strain[0] - principal_strain[2]),
                "volumetric": strain["xx"] + strain["yy"] + strain["zz"],
                "microstrain": {
                    "principal": [value * micro for value in principal_strain],
                    "equivalent": equivalent_strain * micro,
                    "volumetric": (
                        strain["xx"] + strain["yy"] + strain["zz"]
                    )
                    * micro,
                },
            },
            "surface": _surface_strain(
                strain,
                gauge_def.get("axis"),
                gauge_def.get("surface_normal"),
                gauge_def.get("transverse"),
            )
            if gauge_def.get("axis") and gauge_def.get("surface_normal")
            else None,
            "_validation": {
                "principal_error_mpa": principal_error,
                "von_mises_error_mpa": von_mises_error,
            },
        }
    )
    return result


def _inverse_validation(
    gauges: dict[str, dict[str, Any]],
    reference_steps: Sequence[str],
    validation_step: str | None,
    axial_microstrain: dict[str, dict[str, Any]],
    step_kind: dict[str, str],
    rated_force_n: float,
    rated_moment_nmm: float,
) -> dict[str, Any] | None:
    """Least-squares inversion of the validation strain field.

    Uses only the axial strains at the gauges and the sensitivity matrix from
    the reference unit-load steps. The validation step's load definitions are
    deliberately not read.
    """
    if not validation_step:
        return None

    if validation_step not in axial_microstrain:
        return {
            "available": False,
            "validation_step": validation_step,
            "reason": "the validation step was not probed or returned no strain data",
        }

    reference = [
        step
        for step in reference_steps
        if step in axial_microstrain
        and any(value is not None for value in axial_microstrain[step].values())
    ]
    if len(reference) < 6:
        return {
            "available": False,
            "validation_step": validation_step,
            "reference_steps": reference,
            "reason": "fewer than six reference unit-load steps with strain data",
        }

    used_gauges: list[str] = []
    rows: list[list[float]] = []
    target: list[float] = []
    for gauge_name in gauges:
        values = [axial_microstrain[step].get(gauge_name) for step in reference]
        measured = axial_microstrain[validation_step].get(gauge_name)
        if measured is None or any(value is None for value in values):
            continue
        used_gauges.append(gauge_name)
        rows.append([float(value) for value in values])
        target.append(float(measured))

    if len(used_gauges) < 6:
        return {
            "available": False,
            "validation_step": validation_step,
            "reference_steps": reference,
            "reason": "fewer than six complete gauge rows for the inversion",
        }

    column_count = len(reference)
    scales: list[float] = []
    for j in range(column_count):
        norm = math.sqrt(sum(row[j] * row[j] for row in rows))
        if norm <= 0.0:
            return {
                "available": False,
                "validation_step": validation_step,
                "reference_steps": reference,
                "reason": f"reference step {reference[j]!r} has zero strain at all gauges",
            }
        scales.append(norm)

    # Normal equations of the column-scaled least-squares problem.
    normal = [[0.0] * column_count for _ in range(column_count)]
    rhs = [0.0] * column_count
    for j in range(column_count):
        for k in range(column_count):
            normal[j][k] = sum(
                (row[j] / scales[j]) * (row[k] / scales[k]) for row in rows
            )
        rhs[j] = sum(
            (row[j] / scales[j]) * measured
            for row, measured in zip(rows, target)
        )

    lower = _cholesky(normal)
    scaled_loads = _cholesky_solve(lower, rhs)
    loads = [scaled_loads[j] / scales[j] for j in range(column_count)]

    predicted = [
        sum(row[j] * loads[j] for j in range(column_count)) for row in rows
    ]
    residual = [measured - value for measured, value in zip(target, predicted)]

    residual_rms = math.sqrt(
        sum(value * value for value in residual) / len(residual)
    )
    residual_max = max(abs(value) for value in residual)
    residual_max_gauge = used_gauges[
        max(range(len(residual)), key=lambda index: abs(residual[index]))
    ]
    target_norm = math.sqrt(sum(value * value for value in target))
    residual_relative = (
        math.sqrt(sum(value * value for value in residual)) / target_norm
        if target_norm > 0.0
        else 0.0
    )

    eigenvalues = _eigvalsh_symmetric(normal)
    condition_number = (
        math.sqrt(eigenvalues[0] / eigenvalues[-1])
        if eigenvalues[-1] > 0.0
        else None
    )

    inverse_diagonal = _cholesky_inverse_diagonal(lower)
    noise_sigma_ue = 1.0
    noise_std = [
        noise_sigma_ue * math.sqrt(inverse_diagonal[j]) / abs(scales[j])
        for j in range(column_count)
    ]

    # Self-test: inverting each reference unit-load strain vector must recover
    # its own unit vector. This checks the implementation, not the validation.
    self_test_errors: list[float] = []
    for expected_index in range(column_count):
        self_rhs = [
            sum(
                (row[j] / scales[j])
                * axial_microstrain[reference[expected_index]][gauge_name]
                for row, gauge_name in zip(rows, used_gauges)
            )
            for j in range(column_count)
        ]
        self_scaled = _cholesky_solve(lower, self_rhs)
        self_loads = [self_scaled[j] / scales[j] for j in range(column_count)]
        expected = [
            1.0 if j == expected_index else 0.0 for j in range(column_count)
        ]
        self_test_errors.append(
            max(abs(self_loads[j] - expected[j]) for j in range(column_count))
        )

    # Synthetic combined-load check with a fixed, clearly arbitrary wrench.
    synthetic_forces = [100.0, -50.0, 80.0]
    synthetic_moments_nmm = [3000.0, -2000.0, 1000.0]
    synthetic_load: list[float] = []
    force_index = 0
    moment_index = 0
    for step in reference:
        kind = step_kind.get(step)
        if kind == "force":
            synthetic_load.append(synthetic_forces[force_index])
            force_index += 1
        elif kind == "moment":
            synthetic_load.append(synthetic_moments_nmm[moment_index])
            moment_index += 1
        else:
            synthetic_load.append(0.0)
    synthetic_strain = [
        sum(row[j] * synthetic_load[j] for j in range(column_count))
        for row in rows
    ]
    synthetic_rhs = [
        sum(
            (row[j] / scales[j]) * measured
            for row, measured in zip(rows, synthetic_strain)
        )
        for j in range(column_count)
    ]
    synthetic_scaled = _cholesky_solve(lower, synthetic_rhs)
    synthetic_estimate = [
        synthetic_scaled[j] / scales[j] for j in range(column_count)
    ]
    synthetic_error = max(
        abs(synthetic_estimate[j] - synthetic_load[j])
        for j in range(column_count)
    )

    estimated_rows: list[dict[str, Any]] = []
    for j, step in enumerate(reference):
        kind = step_kind.get(step) or "unknown"
        if kind == "force":
            unit = "N"
            rating: float | None = rated_force_n
        elif kind == "moment":
            unit = "N*mm"
            rating = rated_moment_nmm
        else:
            unit = "step load unit"
            rating = None
        estimated_rows.append(
            {
                "step": step,
                "kind": kind,
                "unit": unit,
                "value": loads[j],
                "percent_of_reference_rating": (
                    loads[j] / rating * 100.0
                    if rating is not None and rating > 0.0
                    else None
                ),
            }
        )

    forces = {
        step: loads[j]
        for j, step in enumerate(reference)
        if step_kind.get(step) == "force"
    }
    moments_nmm = {
        step: loads[j]
        for j, step in enumerate(reference)
        if step_kind.get(step) == "moment"
    }
    moments_nm = {
        step: value / 1000.0 for step, value in moments_nmm.items()
    }

    per_gauge = [
        {
            "gauge": gauge_name,
            "measured_axial_strain_ue": measured,
            "predicted_axial_strain_ue": predicted_value,
            "residual_ue": measured - predicted_value,
        }
        for gauge_name, measured, predicted_value in zip(
            used_gauges, target, predicted
        )
    ]

    return {
        "available": True,
        "validation_step": validation_step,
        "reference_steps": list(reference),
        "reference_kinds": {step: step_kind.get(step) for step in reference},
        "reference_units": {
            row["step"]: row["unit"] for row in estimated_rows
        },
        "method": (
            "ordinary least squares inversion of the 36x6 axial-strain "
            "sensitivity matrix; validation load definitions not used"
        ),
        "estimated_loads": estimated_rows,
        "estimated_forces_n": forces,
        "estimated_moments_nmm": moments_nmm,
        "estimated_moments_nm": moments_nm,
        "conditioning": {
            "gauge_count": len(used_gauges),
            "reference_step_count": column_count,
            "condition_number": condition_number,
            "column_scaling": "Euclidean column norms",
        },
        "noise": {
            "assumed_gauge_sigma_ue": noise_sigma_ue,
            "estimated_std": {
                reference[j]: noise_std[j] for j in range(column_count)
            },
            "units": {row["step"]: row["unit"] for row in estimated_rows},
        },
        "residual": {
            "rms_ue": residual_rms,
            "max_abs_ue": residual_max,
            "max_abs_gauge": residual_max_gauge,
            "relative_l2": residual_relative,
        },
        "self_test": {
            "reference_unit_load_max_error": max(self_test_errors),
            "synthetic_load": {
                reference[j]: synthetic_load[j] for j in range(column_count)
            },
            "synthetic_max_error": synthetic_error,
        },
        "per_gauge": per_gauge,
        "note": (
            "the estimate uses only the axial strains at the gauges and the "
            "six reference unit-load sensitivities; no validation load "
            "metadata or load definitions were read"
        ),
    }


def _build_output(
    args: argparse.Namespace,
    project_path: Path | None,
    project_model: dict[str, Any] | None,
    project_generator: str | None,
    model_info: dict[str, Any] | None,
    activity: dict[str, Any] | None,
    material: dict[str, Any],
    gauges: dict[str, dict[str, Any]],
    group_info: dict[str, dict[str, Any]],
    step_names: Sequence[str],
    reference_steps: Sequence[str],
    validation_step: str | None,
    step_metadata: dict[str, dict[str, Any]],
    step_results: dict[str, dict[str, Any]],
    stress_order: Sequence[str],
    order_candidates: list[dict[str, Any]],
    warnings: list[str],
) -> dict[str, Any]:
    generated_at = _dt.datetime.now(_dt.timezone.utc).isoformat()

    # Load definitions from the project model, when available. The validation
    # step is deliberately skipped: its input must not be read.
    project_loads = (project_model or {}).get("loads") or {}
    load_definitions: dict[str, Any] = {}
    for name in step_metadata:
        if validation_step and name == validation_step:
            continue
        for load_name in step_metadata[name]["loads"]:
            if load_name not in load_definitions:
                if load_name in project_loads:
                    load_definitions[load_name] = _summarize_load(
                        load_name, project_loads[load_name]
                    )
                else:
                    load_definitions[load_name] = None

    # Summaries and validation accumulated while assembling the output.
    axial_strain: dict[str, dict[str, Any]] = {}
    axial_microstrain: dict[str, dict[str, Any]] = {}
    von_mises_map: dict[str, dict[str, Any]] = {}
    rows: list[dict[str, Any]] = []
    step_errors: dict[str, str] = {}

    max_principal_error = 0.0
    max_von_mises_error = 0.0
    max_snap_distance = 0.0
    points_with_stress = 0
    steps_succeeded = 0

    output_steps: dict[str, Any] = {}

    for step_name in step_names:
        meta = step_metadata[step_name]
        result = step_results.get(step_name)

        step_output: dict[str, Any] = {
            "step": step_name,
            "procedure": meta.get("procedure"),
            "loads": meta.get("loads"),
            "boundary_conditions": meta.get("boundary_conditions"),
            "output": meta.get("output"),
            "metadata_source": meta.get("metadata_source"),
            "load_definitions": {
                load_name: load_definitions.get(load_name)
                for load_name in meta.get("loads", [])
            },
        }

        if validation_step and step_name == validation_step:
            # The validation input is intentionally not recorded: the inverse
            # estimate must come from gauge strains only.
            step_output["loads"] = None
            step_output["load_definitions"] = None
            step_output["validation_metadata"] = (
                "redacted: validation input loads were not used by the "
                "inverse calculation"
            )

        if not result or result.get("_error"):
            step_output["error"] = (
                result.get("_error") if result else "step was not probed"
            )
            step_errors[step_name] = step_output["error"]
            output_steps[step_name] = step_output
            continue

        steps_succeeded += 1
        nodes = result.get("_nodes") or []
        step_output["response_step"] = result.get("step")
        step_output["probe_units"] = result.get("units") or {}
        step_output["fallback_per_point"] = bool(result.get("fallback_per_point"))

        max_node = None
        for node in nodes:
            if node.get("von_mises") is not None:
                if max_node is None or float(node["von_mises"]) > float(
                    max_node["von_mises"]
                ):
                    max_node = node

        if result.get("max_von_mises"):
            step_output["max_von_mises_probed_nodes"] = {
                "node": result["max_von_mises"].get("node"),
                "value_mpa": result["max_von_mises"].get("value"),
                "source": "solve.probe",
            }
        elif max_node is not None:
            step_output["max_von_mises_probed_nodes"] = {
                "node": max_node.get("node"),
                "value_mpa": max_node.get("von_mises"),
                "source": "computed from node values",
            }
        else:
            step_output["max_von_mises_probed_nodes"] = None

        step_output["gauges"] = {}
        axial_strain[step_name] = {}
        axial_microstrain[step_name] = {}
        von_mises_map[step_name] = {}

        for index, (gauge_name, gauge_def) in enumerate(gauges.items()):
            if index >= len(nodes):
                step_output["gauges"][gauge_name] = {
                    "error": "solve.probe returned fewer nodes than requested points"
                }
                axial_strain[step_name][gauge_name] = None
                axial_microstrain[step_name][gauge_name] = None
                von_mises_map[step_name][gauge_name] = None
                continue

            gauge_result = _gauge_result(
                gauge_def,
                nodes[index],
                stress_order,
                material["youngs_modulus_mpa"],
                material["poisson_ratio"],
            )
            step_output["gauges"][gauge_name] = gauge_result

            validation = gauge_result.pop("_validation", None) or {}
            max_principal_error = max(
                max_principal_error,
                float(validation.get("principal_error_mpa") or 0.0),
            )
            max_von_mises_error = max(
                max_von_mises_error,
                float(validation.get("von_mises_error_mpa") or 0.0),
            )

            distance = gauge_result.get("distance_mm")
            if distance is not None:
                max_snap_distance = max(max_snap_distance, float(distance))

            if gauge_result.get("stress_mpa"):
                points_with_stress += 1

            surface = gauge_result.get("surface")
            if surface:
                axial = surface.get("strain_axial")
                axial_ue = surface.get("microstrain", {}).get("axial")
                transverse = surface.get("strain_transverse")
                normal = surface.get("strain_normal")
                principal_surface = surface.get("principal") or [None, None]
            else:
                axial = None
                axial_ue = None
                transverse = None
                normal = None
                principal_surface = [None, None]

            axial_strain[step_name][gauge_name] = axial
            axial_microstrain[step_name][gauge_name] = axial_ue
            von_mises_map[step_name][gauge_name] = gauge_result.get("von_mises_mpa")

            rows.append(
                {
                    "step": step_name,
                    "gauge": gauge_name,
                    "node": gauge_result.get("node"),
                    "distance_mm": gauge_result.get("distance_mm"),
                    "stress_xx_mpa": (gauge_result.get("stress_mpa") or {}).get("xx"),
                    "stress_yy_mpa": (gauge_result.get("stress_mpa") or {}).get("yy"),
                    "stress_zz_mpa": (gauge_result.get("stress_mpa") or {}).get("zz"),
                    "stress_xy_mpa": (gauge_result.get("stress_mpa") or {}).get("xy"),
                    "stress_xz_mpa": (gauge_result.get("stress_mpa") or {}).get("xz"),
                    "stress_yz_mpa": (gauge_result.get("stress_mpa") or {}).get("yz"),
                    "von_mises_mpa": gauge_result.get("von_mises_mpa"),
                    "axial_strain": axial,
                    "axial_strain_ue": axial_ue,
                    "transverse_strain": transverse,
                    "normal_strain": normal,
                    "principal_surface_strain_max": principal_surface[0],
                    "principal_surface_strain_min": principal_surface[1],
                    "ok": bool(gauge_result.get("stress_mpa")),
                }
            )

        output_steps[step_name] = step_output

    # Calibration columns: the reference unit-load steps that actually have
    # strain data. Validation steps are not part of the sensitivity matrix.
    reference_columns = [
        step_name for step_name in reference_steps if step_name in axial_microstrain
    ]
    if not reference_columns:
        reference_columns = [
            step_name for step_name in step_names if step_name in axial_microstrain
        ]

    # Per-step and overall extremes of the axial gauge strain, for the
    # reference unit-load steps (validation steps are not calibration data).
    max_abs_per_step: dict[str, Any] = {}
    overall: dict[str, Any] | None = None
    for step_name in reference_columns:
        values = axial_strain[step_name]
        best_name = None
        best_value = None
        for gauge_name, value in values.items():
            if value is None:
                continue
            if best_value is None or abs(value) > abs(best_value):
                best_name = gauge_name
                best_value = value
        if best_value is not None:
            max_abs_per_step[step_name] = {
                "gauge": best_name,
                "value": best_value,
                "value_microstrain": best_value * 1.0e6,
            }
            if overall is None or abs(best_value) > abs(overall["value"]):
                overall = {
                    "step": step_name,
                    "gauge": best_name,
                    "value": best_value,
                    "value_microstrain": best_value * 1.0e6,
                }

    # Sensitivity matrix: axial strain per unit load. Because the steps are
    # linear static unit-load cases, any combined load is a linear combination
    # of these columns.
    sensitivity_rows: list[dict[str, Any]] = []
    for gauge_name in gauges:
        values = [
            axial_microstrain[step_name].get(gauge_name)
            for step_name in reference_columns
        ]
        sensitivity_rows.append({"gauge": gauge_name, "values": values})

    sensitivity_matrix = {
        "description": (
            "axial gauge strain in microstrain per unit load of each reference "
            "step; combine columns linearly for a combined load case"
        ),
        "units": (
            "mixed by column: microstrain per N for force steps, per N*mm for "
            "moment steps, per MPa for traction steps; do not compare columns "
            "1:1 across load types, use rated_load_sensitivity instead"
        ),
        "columns": list(reference_columns),
        "rows": sensitivity_rows,
    }

    # Rated-load normalization. Forces and moments have different units, so
    # their raw sensitivities cannot be compared 1:1. Scaling each column by a
    # reference rating puts all load cases on a common strain scale
    # (microstrain at rated load), which is the meaningful comparison for a
    # multi-axis sensor.
    rated_force_n = float(args.rated_force_n)
    rated_moment_nmm = float(args.rated_moment_nm) * 1000.0

    step_kind: dict[str, str] = {
        step_name: _step_load_kind(
            step_name, step_metadata[step_name], project_loads
        )
        for step_name in reference_columns
    }
    step_rated: dict[str, float | None] = {}
    for step_name in reference_columns:
        kind = step_kind.get(step_name)
        if kind == "force":
            step_rated[step_name] = rated_force_n
        elif kind == "moment":
            step_rated[step_name] = rated_moment_nmm
        else:
            step_rated[step_name] = None

    rated_section: dict[str, Any] | None = None
    if any(value is not None for value in step_rated.values()):
        rated_steps: dict[str, dict[str, Any]] = {}
        for step_name in reference_columns:
            rated = step_rated[step_name]
            values = axial_microstrain.get(step_name)
            if rated is None or not values:
                continue
            best_gauge = None
            best_value = None
            for gauge_name, value in values.items():
                if value is None:
                    continue
                if best_value is None or abs(value) > abs(best_value):
                    best_gauge = gauge_name
                    best_value = value
            if best_value is None:
                continue
            kind = step_kind[step_name]
            rated_steps[step_name] = {
                "kind": kind,
                "rated_load": rated,
                "rated_load_units": "N" if kind == "force" else "N*mm",
                "peak_sensitivity_ue_per_unit": best_value,
                "peak_axial_strain_ue": best_value * rated,
                "peak_gauge": best_gauge,
            }

        rated_rows: list[dict[str, Any]] = []
        for gauge_name in gauges:
            row: dict[str, Any] = {"gauge": gauge_name}
            for step_name in reference_columns:
                rated = step_rated.get(step_name)
                value = axial_microstrain.get(step_name, {}).get(gauge_name)
                if rated is None or value is None:
                    row[step_name] = None
                else:
                    row[step_name] = value * rated
            rated_rows.append(row)

        force_peaks = [
            entry["peak_axial_strain_ue"]
            for entry in rated_steps.values()
            if entry["kind"] == "force"
        ]
        moment_peaks = [
            entry["peak_axial_strain_ue"]
            for entry in rated_steps.values()
            if entry["kind"] == "moment"
        ]
        peak_force = max(force_peaks, key=abs) if force_peaks else None
        peak_moment = max(moment_peaks, key=abs) if moment_peaks else None

        equivalent_arms: dict[str, float] = {}
        for force_name in reference_columns:
            if step_kind.get(force_name) != "force":
                continue
            force_entry = rated_steps.get(force_name)
            if not force_entry or float(force_entry["peak_sensitivity_ue_per_unit"]) == 0.0:
                continue
            force_axis = force_name.strip().lower()[-1:]
            for moment_name in reference_columns:
                if step_kind.get(moment_name) != "moment":
                    continue
                moment_axis = moment_name.strip().lower()[-1:]
                if moment_axis == force_axis:
                    continue
                moment_entry = rated_steps.get(moment_name)
                if not moment_entry or float(moment_entry["peak_sensitivity_ue_per_unit"]) == 0.0:
                    continue
                arm = abs(
                    float(force_entry["peak_sensitivity_ue_per_unit"])
                    / float(moment_entry["peak_sensitivity_ue_per_unit"])
                )
                equivalent_arms[f"{force_name}_vs_{moment_name}"] = arm

        observations: dict[str, Any] = {
            "peak_force_channel_ue": peak_force,
            "peak_moment_channel_ue": peak_moment,
            "moment_to_force_peak_ratio": (
                abs(peak_moment / peak_force)
                if peak_force and peak_moment
                else None
            ),
            "equivalent_arms_mm": equivalent_arms,
            "equivalent_arm_definition": (
                "moment arm at which the peak force sensitivity produces the "
                "same strain as the peak moment sensitivity"
            ),
            "note": (
                "forces (N) and moments (N*mm) have different units, so their "
                "raw sensitivities cannot be compared 1:1; this section "
                "normalizes each load case to a reference rating or expected "
                "application envelope"
            ),
        }

        traction_steps = [
            step_name
            for step_name in reference_columns
            if step_kind.get(step_name) == "traction"
        ]
        if traction_steps:
            warnings.append(
                "traction step(s) "
                + ", ".join(traction_steps)
                + " are not included in the rated-load normalization; a "
                "pressure rating needs a loaded area to become a force rating"
            )

        rated_section = {
            "description": (
                "axial gauge strain at reference rated loads, putting force and "
                "moment steps on a common strain scale"
            ),
            "reference_ratings": {
                "force_n": rated_force_n,
                "moment_nm": float(args.rated_moment_nm),
                "moment_nmm": rated_moment_nmm,
                "equivalent_moment_arm_mm": rated_moment_nmm / rated_force_n,
                "source": (
                    "reference ratings supplied for comparison (default: "
                    "commercial analogue); not a property of the model"
                ),
            },
            "steps": rated_steps,
            "rows": rated_rows,
            "observations": observations,
        }

    # Opposite-face gauge pairs: mean = membrane/axial component, half the
    # difference = bending component. This is the usual half-bridge arithmetic
    # for a pair mounted on opposite faces of the same beam.
    pairs_by_base: dict[str, list[str]] = {}
    for gauge_name in gauges:
        base = re.sub(r"\d$", "", gauge_name)
        pairs_by_base.setdefault(base, []).append(gauge_name)

    gauge_pairs: list[dict[str, Any]] = []
    for base, pair_names in pairs_by_base.items():
        if len(pair_names) != 2:
            continue
        by_step: dict[str, Any] = {}
        for step_name in reference_columns:
            if step_name not in axial_microstrain:
                continue
            first = axial_microstrain[step_name].get(pair_names[0])
            second = axial_microstrain[step_name].get(pair_names[1])
            if first is None or second is None:
                by_step[step_name] = {
                    "mean_axial_strain_ue": None,
                    "half_difference_axial_strain_ue": None,
                }
            else:
                by_step[step_name] = {
                    "mean_axial_strain_ue": 0.5 * (first + second),
                    "half_difference_axial_strain_ue": 0.5 * (first - second),
                }
        gauge_pairs.append(
            {
                "name": base,
                "gauge_1": pair_names[0],
                "gauge_2": pair_names[1],
                "by_step": by_step,
            }
        )

    inverse_validation = _inverse_validation(
        gauges=gauges,
        reference_steps=reference_columns,
        validation_step=validation_step,
        axial_microstrain=axial_microstrain,
        step_kind=step_kind,
        rated_force_n=rated_force_n,
        rated_moment_nmm=rated_moment_nmm,
    )

    validation: dict[str, Any] = {
        "stress_component_order": list(stress_order),
        "stress_order_candidates": [
            {
                "order": candidate["order"],
                "component_count": candidate["component_count"],
                "rms_error_mpa": candidate["rms_error_mpa"],
                "max_error_mpa": candidate["max_error_mpa"],
            }
            for candidate in order_candidates
        ],
        "principal_stress_max_error_mpa": max_principal_error,
        "von_mises_max_error_mpa": max_von_mises_error,
        "max_snap_distance_mm": max_snap_distance,
        "gauge_points": len(gauges),
        "probe_points_with_stress": points_with_stress,
        "steps_requested": len(step_names),
        "steps_succeeded": steps_succeeded,
        "step_errors": step_errors,
        "warnings": warnings,
    }

    model = {
        "material": material,
        "units": {
            "length": "mm",
            "force": "N",
            "moment": "N*mm",
            "stress": "MPa",
            "strain": "1",
            "displacement": "mm",
            "rotation": "rad",
            "temperature": "degC",
        },
        "display_units": (model_info or {}).get("display_units"),
        "stress_component_order": list(stress_order),
        "strain_convention": (
            "tensor components; engineering shear gamma_ij = 2 * eps_ij"
        ),
        "strain_method": (
            "isotropic Hooke's law applied to the nodal stress returned by "
            "solve.probe, using the model material's E and nu"
        ),
        "linear_superposition": (
            "Each step is a linear static unit-load result. Results may be "
            "superposed for combined loads in the same linear model."
        ),
    }

    return {
        "schema": "fieldcraft-strain-extraction/1",
        "generated_at_utc": generated_at,
        "source": {
            "host": args.host,
            "port": args.port,
            "protocol": "newline-delimited JSON-RPC on TCP",
            "project_file": str(project_path) if project_path else None,
            "project_generator": project_generator,
            "steps": list(step_names),
            "reference_steps": list(reference_steps),
            "validation_step": validation_step,
            "gauge_file": str(Path(args.gauges).resolve()),
            "model_info": model_info,
            "live_activity_available": activity is not None,
            "generated_by": "extract_strain.py",
        },
        "model": model,
        "gauge_groups": group_info,
        "gauges": gauges,
        "steps": output_steps,
        "summary": {
            "axial_strain": axial_strain,
            "axial_strain_microstrain": axial_microstrain,
            "von_mises_mpa": von_mises_map,
            "max_abs_axial_strain_per_step": max_abs_per_step,
            "max_abs_axial_strain_overall": overall,
            "sensitivity_matrix": sensitivity_matrix,
            "rated_load_sensitivity": rated_section,
            "inverse_validation": inverse_validation,
            "gauge_pairs": {
                "description": (
                    "pairs of gauges on opposite faces/sides; mean is the "
                    "membrane/axial component and half the difference is the "
                    "bending component, in microstrain"
                ),
                "pairs": gauge_pairs,
            },
            "rows": rows,
        },
        "validation": validation,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Extract stress and strain at gauge locations from a running "
            "FieldCraft session and write a JSON report."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help="FieldCraft host")
    parser.add_argument(
        "--port", type=int, default=DEFAULT_PORT, help="FieldCraft control port"
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help="seconds to wait for a control-port reply",
    )
    parser.add_argument(
        "--gauges",
        default=str(DEFAULT_GAUGES),
        help="gauge JSON file (name -> [x,y,z] or rich objects)",
    )
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT),
        help="output JSON file, or '-' for stdout",
    )
    parser.add_argument(
        "--steps",
        default=None,
        help="comma-separated step names; default: discover from FieldCraft",
    )
    parser.add_argument(
        "--reference-steps",
        default="Fx,Fy,Fz,Mx,My,Mz",
        help=(
            "comma-separated unit-load steps used to build the sensitivity "
            "matrix for the inverse calculation"
        ),
    )
    parser.add_argument(
        "--validation-step",
        default="Validation",
        help=(
            "step whose strain field is inverted to estimate an unknown "
            "force/torque; empty string disables the inversion"
        ),
    )
    parser.add_argument(
        "--project",
        default=None,
        help="optional .fieldcraft project file for material/load metadata",
    )
    parser.add_argument(
        "--material-name",
        default=None,
        help="material name to record when overriding E/nu",
    )
    parser.add_argument(
        "--young-mpa",
        type=float,
        default=None,
        help="override Young's modulus in MPa",
    )
    parser.add_argument(
        "--poisson",
        type=float,
        default=None,
        help="override Poisson's ratio",
    )
    parser.add_argument(
        "--material-from-deck",
        action="store_true",
        help=(
            "read E and nu from a temporary solver deck written by the live "
            "session instead of the project file"
        ),
    )
    parser.add_argument(
        "--rated-force-n",
        type=float,
        default=250.0,
        help=(
            "reference force rating in N for the rated-load comparison view "
            "(default matches the commercial analogue)"
        ),
    )
    parser.add_argument(
        "--rated-moment-nm",
        type=float,
        default=18.0,
        help=(
            "reference moment rating in N*m for the rated-load comparison view "
            "(default matches the commercial analogue)"
        ),
    )
    parser.add_argument(
        "--compact", action="store_true", help="write compact JSON (no indentation)"
    )
    parser.add_argument(
        "--quiet", action="store_true", help="suppress progress messages"
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    quiet = args.quiet

    if args.rated_force_n <= 0.0 or args.rated_moment_nm <= 0.0:
        print(
            "error: --rated-force-n and --rated-moment-nm must be positive",
            file=sys.stderr,
        )
        return 2

    try:
        gauges = _load_gauges(Path(args.gauges))
        gauge_definitions, group_info = _derive_gauge_bases(gauges)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    project_path = None
    project_model = None
    project_generator = None
    try:
        project_path = _find_project_file(args.project)
        project_model = _read_project(project_path)
        project_generator = _read_project_generator(project_path)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    client = FieldCraftClient(args.host, args.port, args.timeout)

    _log("FieldCraft strain extraction", quiet)
    _log(f"  target: {args.host}:{args.port}", quiet)
    _log(f"  gauges: {len(gauges)} from {Path(args.gauges).resolve()}", quiet)

    try:
        model_info = client.execute("model.info", {})
    except FieldCraftError as exc:
        print(f"error: {exc}", file=sys.stderr)
        print(
            "hint: start FieldCraft with --control PORT and leave the model open",
            file=sys.stderr,
        )
        return 2

    try:
        activity = client.execute("model.activity", {})
    except FieldCraftError as exc:
        _warn(f"model.activity failed: {exc}")
        activity = None

    warnings: list[str] = []
    try:
        step_names, step_metadata, step_warnings = _build_steps(
            args, activity, project_model
        )
        warnings.extend(step_warnings)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if not step_names:
        print("error: no steps found", file=sys.stderr)
        return 2

    _log(f"  steps: {', '.join(step_names)}", quiet)

    reference_steps = [
        name.strip()
        for name in args.reference_steps.split(",")
        if name.strip()
    ]
    validation_step = args.validation_step.strip() or None
    if not reference_steps:
        print(
            "error: --reference-steps must name at least one step",
            file=sys.stderr,
        )
        return 2
    missing_reference = [
        name for name in reference_steps if name not in step_names
    ]
    if missing_reference:
        warnings.append(
            "reference step(s) "
            + ", ".join(missing_reference)
            + " were not probed; the inverse calculation will be incomplete"
        )
    if validation_step and validation_step not in step_names:
        warnings.append(
            f"validation step {validation_step!r} was not probed; "
            "inversion skipped"
        )
    _log(
        "  inverse calibration: "
        f"{', '.join(reference_steps)} -> {validation_step or 'disabled'}",
        quiet,
    )

    display_units = (model_info or {}).get("display_units")
    if display_units and display_units != "mm-t-s-N-MPa":
        warnings.append(
            f"model display units are {display_units!r}; gauge coordinates are "
            "assumed to be millimetres"
        )

    try:
        material, material_warnings = _resolve_material(
            args, project_model, client, step_names[0]
        )
        warnings.extend(material_warnings)
    except (FieldCraftError, ConfigError) as exc:
        print(f"error: could not determine material: {exc}", file=sys.stderr)
        return 2

    _log(
        "  material: "
        f"{material.get('name')} E={material['youngs_modulus_mpa']:.6f} MPa "
        f"nu={material['poisson_ratio']:.4f} ({material.get('source')})",
        quiet,
    )

    # Probe every requested step. Raw results are kept, then processed after
    # the stress-component order has been detected from all available nodes.
    raw_results: dict[str, dict[str, Any]] = {}
    points = [gauge["requested_xyz_mm"] for gauge in gauges.values()]

    for index, step_name in enumerate(step_names, start=1):
        _log(f"  probing {step_name} ({index}/{len(step_names)}) ...", quiet)
        try:
            result = _probe_step(client, step_name, points)
            result["_nodes"] = result.pop("nodes", [])
            raw_results[step_name] = result
            if result.get("fallback_per_point"):
                _warn(
                    f"step {step_name!r}: the probe coalesced points; "
                    "fell back to one request per point"
                )
            _log(
                f"    ok: {len(result['_nodes'])} nodes, "
                f"max von Mises {result.get('max_von_mises', {}).get('value')} MPa",
                quiet,
            )
        except FieldCraftError as exc:
            _warn(f"step {step_name!r} failed: {exc}")
            raw_results[step_name] = {"_error": str(exc), "_nodes": []}

    if not any(result.get("_nodes") for result in raw_results.values()):
        print(
            "error: no step returned any result; is the model solved?",
            file=sys.stderr,
        )
        return 1

    stress_order, order_candidates, _ = _detect_stress_order(raw_results)
    if stress_order != EXPECTED_STRESS_ORDER:
        warnings.append(
            "detected stress component order "
            f"{stress_order!r}; expected {EXPECTED_STRESS_ORDER!r}"
        )

    _log(
        f"  stress component order: {','.join(stress_order)}",
        quiet,
    )

    # Build the final output. This also validates every node and accumulates
    # warnings/errors.
    output = _build_output(
        args=args,
        project_path=project_path,
        project_model=project_model,
        project_generator=project_generator,
        model_info=model_info,
        activity=activity,
        material=material,
        gauges=gauge_definitions,
        group_info=group_info,
        step_names=step_names,
        reference_steps=reference_steps,
        validation_step=validation_step,
        step_metadata=step_metadata,
        step_results=raw_results,
        stress_order=stress_order,
        order_candidates=order_candidates,
        warnings=warnings,
    )

    # Add final validation warnings based on assembled results.
    validation = output["validation"]
    max_stress = 0.0
    for step_output in output["steps"].values():
        for gauge_output in (step_output.get("gauges") or {}).values():
            stress = gauge_output.get("stress_mpa")
            if stress:
                max_stress = max(
                    max_stress,
                    abs(stress["xx"]),
                    abs(stress["yy"]),
                    abs(stress["zz"]),
                    abs(stress["xy"]),
                    abs(stress["xz"]),
                    abs(stress["yz"]),
                )

    tolerance = max(1.0e-6, 1.0e-6 * max_stress)
    if validation["principal_stress_max_error_mpa"] > tolerance:
        validation["warnings"].append(
            "principal-stress validation error is "
            f"{validation['principal_stress_max_error_mpa']:.3e} MPa "
            f"(tolerance {tolerance:.3e} MPa); check the stress component order"
        )
    if validation["von_mises_max_error_mpa"] > tolerance:
        validation["warnings"].append(
            "von Mises validation error is "
            f"{validation['von_mises_max_error_mpa']:.3e} MPa "
            f"(tolerance {tolerance:.3e} MPa); check the stress component order"
        )
    if validation["max_snap_distance_mm"] > 1.0:
        validation["warnings"].append(
            "some gauge points snapped to a mesh node more than 1 mm away "
            f"(max {validation['max_snap_distance_mm']:.3f} mm); the local mesh "
            "may be too coarse at those points"
        )
    if validation["step_errors"]:
        validation["warnings"].append(
            "some steps failed: "
            + "; ".join(
                f"{step}: {error}"
                for step, error in validation["step_errors"].items()
            )
        )

    output = _finite(output)

    text = json.dumps(
        output,
        indent=None if args.compact else 2,
        allow_nan=False,
        ensure_ascii=False,
    )

    if args.output == "-":
        print(text)
    else:
        output_path = Path(args.output).expanduser().resolve()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = output_path.with_name(output_path.name + ".tmp")
        with open(temp_path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.write("\n")
        os.replace(temp_path, output_path)
        _log(
            f"wrote {output_path} ({len(text):,} chars, "
            f"{output_path.stat().st_size:,} bytes)",
            quiet,
        )

    if validation["warnings"]:
        _log("warnings:", quiet)
        for warning in validation["warnings"]:
            _log(f"  - {warning}", quiet)

    return 0 if validation["steps_succeeded"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
