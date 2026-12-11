# Gauge locations

{
  "Spoke1A1":        [-3.5, -13.5, 3.5],
  "Spoke1A2":        [3.5, -13.5, 3.5],
  "Spoke1B1":        [-3.5, -20.5, 3.5],
  "Spoke1B2":        [3.5, -20.5, 3.5],
  "Spoke2A1":        [13.441342951089922, 3.7189110867544715, 3.5],
  "Spoke2A2":        [9.941342951089919, 9.78108891324554, 3.5],
  "Spoke2B1":        [19.503520777580988, 7.218911086754474, 3.5],
  "Spoke2B2":        [16.003520777580988, 13.281088913245544, 3.5],
  "Spoke3A1":        [-9.941342951089922, 9.781088913245533, 3.5],
  "Spoke3A2":        [-13.441342951089922, 3.7189110867544617, 3.5],
  "Spoke3B1":        [-16.003520777580995, 13.28108891324553, 3.5],
  "Spoke3B2":        [-19.503520777580995, 7.218911086754459, 3.5],
  "Lateral1LeftA1":  [-15.5, -27.5, 7.0],
  "Lateral1LeftA2":  [-15.5, -27.5, 0.0],
  "Lateral1LeftB1":  [-8.5, -27.5, 7.0],
  "Lateral1LeftB2":  [-8.5, -27.5, 0.0],
  "Lateral1RightA1": [15.5, -27.5, 7.0],
  "Lateral1RightA2": [15.5, -27.5, 0.0],
  "Lateral1RightB1": [8.5, -27.5, 7.0],
  "Lateral1RightB2": [8.5, -27.5, 0.0],
  "Lateral2LeftA1":  [31.565698604071674, 0.32660624134190286, 7.0],
  "Lateral2LeftA2":  [31.565698604071674, 0.32660624134190286, 0.0],
  "Lateral2LeftB1":  [28.06569860407167, 6.38878406783297, 7.0],
  "Lateral2LeftB2":  [28.06569860407167, 6.38878406783297, 0.0],
  "Lateral2RightA1": [16.065698604070906, 27.17339375865904, 7.0],
  "Lateral2RightA2": [16.065698604070906, 27.17339375865904, 0.0],
  "Lateral2RightB1": [19.56569860407125, 21.111215932168168, 7.0],
  "Lateral2RightB2": [19.56569860407125, 21.111215932168168, 0.0],
  "Lateral3LeftA1":  [-16.065698604072466, 27.17339375865811, 7.0],
  "Lateral3LeftA2":  [-16.065698604072466, 27.17339375865811, 0.0],
  "Lateral3LeftB1":  [-19.565698604072466, 21.111215932167042, 7.0],
  "Lateral3LeftB2":  [-19.565698604072466, 21.111215932167042, 0.0],
  "Lateral3RightA1": [-31.565698604071684, 0.3266062413400892, 7.0],
  "Lateral3RightA2": [-31.565698604071684, 0.3266062413400892, 0.0],
  "Lateral3RightB1": [-28.065698604072033, 6.3887840678313585, 7.0],
  "Lateral3RightB2": [-28.065698604072033, 6.3887840678313585, 0.0]
}
```

## Strain extraction

`extract_strain.py` connects to the running FieldCraft control port, probes the
nearest mesh node at every gauge location for each solved static step, computes
the full isotropic-elastic strain tensor from the nodal stress, and writes one
JSON report.

### Run

```powershell
python extract_strain.py
```

Defaults:

- FieldCraft: `127.0.0.1:7070`
- gauges: `gauges.json`
- output: `strain_results.json`
- steps: discovered from the live session (`Fx`, `Fy`, `Fz`, `Mx`, `My`, `Mz`)
- material: read from the `.fieldcraft` project file (`C45` / 45# steel, E = 210 GPa, ν = 0.30)

Useful options:

```powershell
python extract_strain.py --steps Fx,Fy,Fz,Mx,My,Mz
python extract_strain.py --output results\strain_results.json
python extract_strain.py --material-from-deck
python extract_strain.py --young-mpa 210000 --poisson 0.30
```

`--material-from-deck` asks the live session to write a temporary Abaqus deck
and reads the `*ELASTIC` line from it, which is useful if the live model differs
from the saved project file.

### What is in the JSON

- `gauges` — nominal gauge basis derived from the names and coordinates:
  `axis` (e1), `surface_normal` (e3) and `transverse` (e2 = e3 × e1).
- `steps.<step>.gauges.<gauge>` — node label, snap distance, node coordinates,
  displacement, reactions, full stress tensor, principal stress, von Mises
  stress, full strain tensor, principal strain, and the strain resolved in the
  gauge basis (axial, transverse, normal, rosette 0/±45/90, surface principal).
- `summary.sensitivity_matrix` — 36 gauges × 6 load cases, axial strain in
  microstrain per unit load. Because the steps are linear static unit-load
  cases, any combined load is a linear combination of these columns.
- `summary.rated_load_sensitivity` — the same 36 × 6 values scaled to reference
  ratings (`--rated-force-n`, default 250 N; `--rated-moment-nm`, default
  18 N·m), so force and moment channels can be compared on a common strain
  scale. Includes per-channel peaks, the moment/force peak ratio, and
  equivalent moment arms.
- `summary.gauge_pairs` — opposite-face gauge pairs; the mean is the
  membrane/axial component and half the difference is the bending component.
- `summary.inverse_validation` — the inverse estimate. It builds the 36 × 6
  sensitivity matrix from `Fx, Fy, Fz, Mx, My, Mz`, reads the axial strains of
  the `Validation` step, and solves for the equivalent wrench. Validation load
  metadata is redacted, so the estimate is demonstrably strain-only. Includes
  estimated forces and moments, per-gauge measured/predicted/residual strains,
  residual statistics, conditioning, and noise propagation.
- `summary.rows` — the same core values as a flat table.
- `validation` — detected stress component order, stress/principal/von Mises
  cross-check errors, snap distances, and warnings.

### Inverse estimate from strain readings

Given the six unit-load sensitivity columns, any measured strain vector is
inverted by least squares:

```powershell
python extract_strain.py --validation-step Validation
```

`--reference-steps` selects the calibration steps (default
`Fx,Fy,Fz,Mx,My,Mz`); an empty `--validation-step` disables the inversion.
The result is in `summary.inverse_validation`:

```json
"estimated_forces_n":   {"Fx": ..., "Fy": ..., "Fz": ...},
"estimated_moments_nmm":{"Mx": ..., "My": ..., "Mz": ...},
"estimated_moments_nm": {...},
"residual": {"rms_ue": ..., "max_abs_ue": ..., "relative_l2": ...},
"noise": {"assumed_gauge_sigma_ue": 1.0, "estimated_std": {...}},
"conditioning": {"gauge_count": 36, "condition_number": ...}
```

The 36-gauge system is overdetermined (six unknowns, 30 redundant rows), so
the residual is also a check that the validation strain field is a linear
combination of the six reference fields. The validation step's load
definitions are deliberately not read or written.

### Comparing force and moment sensitivity

Force steps are in N and moment steps in N·mm, so `sensitivity_matrix` columns
must **not** be compared 1:1 — the units differ and the moments are numerically
large in N·mm. Normalize by a rating or expected application envelope instead:

```powershell
python extract_strain.py --rated-force-n 250 --rated-moment-nm 18
```

At 250 N / 18 N·m the peak gauge strains are roughly:

| Fx | Fy | Fz | Mx | My | Mz |
|---:|---:|---:|---:|---:|---:|
| 46.7 µε | 55.6 µε | 90.5 µε | 402.6 µε | 427.3 µε | 514.3 µε |

The moment channels produce about 5.7× the strain of the force channels at
rated load. Another way to see the balance is the equivalent moment arm: the
peak force and moment sensitivities are equal at arms of 6.6–16 mm, well below
the 72 mm arm implied by the 18 N·m / 250 N rating pair. A force applied beyond
that arm produces more moment strain than direct force strain.

Strain is reported as a tensor; engineering shear is provided separately as
`gamma_ij = 2 * eps_ij`. The six stress components returned by FieldCraft
0.10.x are interpreted as `xx, yy, zz, xy, xz, yz` MPa. The script verifies this
against the probe's principal stresses for every run.