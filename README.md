# 6-DOF Force/Torque Sensor Concept — Simulation and Inverse Validation

A 75 mm class six-axis force/torque sensor frame was designed in SolidCraft, analysed in FieldCraft, and evaluated as a 36-gauge load cell. The six unit-load sensitivity cases were used to build a 36 × 6 calibration matrix, which was then inverted to recover an unknown combined wrench from the gauge strains alone. The inverse reconstruction is exact to machine precision in the linear static model.

**Physical build:** the 45#/C45 steel design, procurement BOM, gauge bonding, bridge/electronics, and noise-budget notes are in [`BUILD_NOTES.md`](BUILD_NOTES.md).

| Item | Value |
|---|---|
| Design | 75 mm diameter sensor frame, 3 spokes + 3 lateral beams |
| Material | C45 (45#) steel, E = 210 GPa, ν = 0.30 |
| Instrumentation | 36 strain-gauge locations |
| CAE | FieldCraft 0.10.1, linear static, 7 steps |
| Mesh | 15,799 nodes, 59,232 tet4 elements |
| Calibration | 36 × 6 axial-strain sensitivity matrix |
| Documentation date | 2026-12-11 |

## 1. Executive summary

The frame carries 12 gauges on the three spokes and 24 gauges on the three lateral beams, for 36 locations in total. Six unit-load steps (Fx, Fy, Fz = 1 N; Mx, My, Mz = 1 N·mm) provide the strain sensitivity of every gauge to every load component.

Key results:

- The 36 × 6 sensitivity matrix has full rank 6 and is well conditioned (column-norm condition number 1.48; rating-scaled 11.4).
- The six load modes produce distinct, nearly orthogonal strain patterns across the 36 gauges.
- At a reference rating pair of 250 N / 18 N·m, the moment channels produce about 5.7× the strain of the force channels, with the moment/force balance crossing over at equivalent moment arms of 6.6–16 mm.
- A combined-load `Validation` step was inverted from its 36 axial strains. The recovered wrench reproduces the entire measured strain field with an RMS residual of 1.03 × 10⁻¹⁴ µε — machine precision.
- The recovered validation wrench is:

| Fx | Fy | Fz | Mx | My | Mz |
|---:|---:|---:|---:|---:|---:|
| +2.476 N | +4.853 N | −0.832 N | −1.396 N·mm | +1.709 N·mm | +1.463 N·mm |
| | | | (−0.001396 N·m) | (+0.001709 N·m) | (+0.001463 N·m) |

The result demonstrates that the concept is observable and invertible: six independent load modes can be recovered from the 36 strain readings with large redundancy. The remaining work is practical — bridge definition, per-unit empirical calibration, thermal compensation, and hardware validation.

## 2. Sensor concept and gauge layout

![CAD frame](<CAD Frame.png>)

**Figure 1 — Sensor frame with gauge locations (orange markers).** The central hub is connected to the outer ring by three spokes; three lateral beams are integrated into the outer ring between the spokes. The nominal envelope is 75 mm diameter.

The gauge set is split into two families:

| Family | Groups | Gauges per group | Total | Gauge axis |
|---|---|---:|---:|---|
| Spokes | Spoke1, Spoke2, Spoke3 | 4 (A/B stations × 2 faces) | 12 | Radial, along the spoke |
| Laterals | Lateral1, Lateral2, Lateral3 | 8 (Left/Right × A/B × top/bottom) | 24 | Tangential, along the beam |
| **Total** | 6 groups | | **36** | |

Spoke gauges are mounted on the two side faces of each spoke; their gauge axis is radial and their surface normal points away from the spoke centreline. Lateral gauges are mounted on the top and bottom faces; their gauge axis is the beam length direction and their normal is ±Z. The lateral axes are oriented from the `Left` gauges to the `Right` gauges so that bending-strain signs have a consistent physical meaning.

| Group | Kind | Gauges | In-plane axis (x, y, z) | Normal |
|---|---|---:|---|---|
| Spoke1 | spoke | 4 | (0, −1, 0) | ±X side face |
| Spoke2 | spoke | 4 | (+0.866, +0.5, 0) | side face |
| Spoke3 | spoke | 4 | (−0.866, +0.5, 0) | side face |
| Lateral1 | lateral | 8 | (+1, 0, 0) | ±Z |
| Lateral2 | lateral | 8 | (−0.5, +0.866, 0) | ±Z |
| Lateral3 | lateral | 8 | (−0.5, −0.866, 0) | ±Z |

The four gauges in a spoke group form two opposite-face pairs: `A1/A2` and `B1/B2`. The eight gauges in a lateral group form four pairs: `LeftA1/LeftA2`, `LeftB1/LeftB2`, `RightA1/RightA2`, `RightB1/RightB2`. For each pair, the mean axial strain is the membrane component and half the difference is the bending component — the usual half-bridge arithmetic.

## 3. Finite element model and load cases

![CAE simulation](<CAE simulation.png>)

**Figure 2 — FieldCraft tet4 mesh and an example von Mises contour.** The contour labels show the whole-model minimum and maximum; the extraction probes nodal values only at the 36 gauge locations, so the gauge-node maxima are lower than the whole-model contour maximum.

| Item | Value |
|---|---|
| Material | C45 (45#) steel, quenched and tempered |
| Young's modulus | 210,000 MPa (210 GPa) |
| Poisson's ratio | 0.30 |
| Yield strength | 490 MPa (0.2 % proof) |
| CTE | 12 × 10⁻⁶ /K |
| Density | 7.85 g/cm³ |
| Elements | 59,232 tet4 |
| Nodes | 15,799 |
| Units | mm-t-s-N-MPa |
| Boundary conditions | 1 |
| Couplings | 1 |
| Reference point | `center_ref` |
| Sets | 3 (including `MotionInput`) |

The six calibration steps are linear static unit-load cases applied through the `MotionInput` set and the `center_ref` reference point:

| Step | Type | Magnitude | Target |
|---|---|---:|---|
| Fx | force | 1 N | `MotionInput` |
| Fy | force | 1 N | `MotionInput` |
| Fz | force | 1 N | `MotionInput` |
| Mx | moment | 1 N·mm | `center_ref` |
| My | moment | 1 N·mm | `center_ref` |
| Mz | moment | 1 N·mm | `center_ref` |
| Validation | combined | withheld | — |

FieldCraft stores moments internally in N·m, so 1 N·mm is 0.001 N·m. The final model defines Fz as a 1 N force; an earlier revision used a 1 MPa traction on the same set, and those earlier results are superseded by the force-based model used here.

All steps are linear static, so superposition is exact: any combined load is a linear combination of the six unit-load strain fields. The `Validation` step is a combined-load case whose input values were withheld from the inversion; only its 36 gauge strains were used.

## 4. Strain extraction

The extraction connects to the FieldCraft control port (newline-delimited JSON-RPC on `127.0.0.1:7070`) and issues one `solve.probe` per step with all 36 gauge points. Each point snaps to the nearest mesh node.

| Extraction check | Result |
|---|---|
| Gauges probed | 36 per step, 7 steps |
| Unique nodes per step | 36 |
| Maximum snap distance | 0.827 mm |
| Stress component order | `xx, yy, zz, xy, xz, yz` |
| Principal-stress cross-check | 1.8 × 10⁻¹⁶ MPa maximum error |
| von Mises cross-check | 2.8 × 10⁻¹⁷ MPa maximum error |
| Step solve/probe failures | none |

The six stress components returned by `solve.probe` are interpreted in the order `xx, yy, zz, xy, xz, yz`. This order was verified independently by matching the eigenvalues of the stress tensor to the probe's reported principal stresses for every gauge and step, and by a raw VTU export of a reference node.

Strains are obtained from the nodal stress with isotropic Hooke's law:

$$\varepsilon = \frac{1}{E}\left[(1+\nu)\sigma - \nu\,\mathrm{tr}(\sigma)I\right]$$

Reported shear strains are tensor components; engineering shear is provided separately as γᵢⱼ = 2εᵢⱼ. For each gauge the strain is resolved in the local basis e₁ = gauge axis, e₃ = surface normal, e₂ = e₃ × e₁. This gives the axial, transverse, and normal strains, the 0°/45°/90°/−45° rosette values, and the in-plane principal strains.

The per-gauge data, the full strain tensors, and the derived quantities are written to `strain_results.json`. The script uses only the Python standard library.

## 5. Sensitivity matrix and conditioning

The calibration matrix **S** has one row per gauge and one column per unit load, in microstrain per unit load. Its singular values and conditioning are:

| View | Condition number | Comment |
|---|---:|---|
| Raw mixed-unit matrix | 22.5 | Forces in µε/N, moments in µε/(N·mm) |
| Rated-load scaled (250 N / 18 N·m) | 11.4 | Columns normalized to the reference envelope |
| Column-norm scaled | **1.48** | Used for the inversion; nearly orthogonal modes |

The full-rank, well-conditioned matrix means the six load modes are strongly distinguishable across the 36 gauges. The 36 × 6 system has 30 redundant rows, which provides noise averaging and fault-detection capability.

Peak sensitivity per load case, with sign:

| Load case | Unit | Peak sensitivity | Gauge |
|---|---|---:|---|
| Fx | µε/N | +0.1870 | Spoke3A1 |
| Fy | µε/N | −0.2225 | Spoke2B2 |
| Fz | µε/N | −0.3620 | Lateral3RightB2 |
| Mx | µε/(N·mm) | −0.02237 | Lateral1LeftA2 |
| My | µε/(N·mm) | −0.02374 | Lateral3RightB2 |
| Mz | µε/(N·mm) | +0.02857 | Spoke3A2 |

Within each load type the response is well balanced: the three forces are within 1.9× of one another and the three moments within 1.3×, consistent with the three-fold symmetry of the frame. Across load types the raw numbers must not be compared 1:1 because the units differ.

The 18 opposite-face pairs also expose the decomposition of the response. For example, under Fz at unit load the `Spoke2A` pair has a membrane component of −0.0609 µε and a bending component of +0.0909 µε; at the 250 N rating these scale to −15.2 µε and +22.7 µε, so the pair arithmetic separates axial and bending behaviour directly.

## 6. Rated-load comparison

Force and moment sensitivities have different units, so the meaningful comparison is the strain produced at a common rated load. Using the commercial analogue reference of 250 N and 18 N·m (18,000 N·mm):

| Channel | Rated load | Peak axial strain | Gauge |
|---|---:|---:|---|
| Fx | 250 N | 46.7 µε | Spoke3A1 |
| Fy | 250 N | −55.6 µε | Spoke2B2 |
| Fz | 250 N | −90.5 µε | Lateral3RightB2 |
| Mx | 18 N·m | −402.6 µε | Lateral1LeftA2 |
| My | 18 N·m | −427.3 µε | Lateral3RightB2 |
| Mz | 18 N·m | +514.3 µε | Spoke3A2 |

The moment channels produce about **5.7×** the strain of the force channels at their rated loads. This is not a small correction: at the rated envelope the moment gauges operate at 400–520 µε while the force gauges operate at only 47–90 µε.

The balance can also be expressed as an equivalent moment arm — the arm at which the peak force and moment sensitivities produce equal strain:

| Pair | Equivalent arm |
|---|---:|
| Fx vs Mz | 6.6 mm |
| Fx vs My | 8.0 mm |
| Fy vs Mz | 7.8 mm |
| Fy vs Mx | 10.0 mm |
| Fz vs Mx | 16.0 mm |
| Fz vs My | 15.2 mm |

The rating pair 18 N·m / 250 N implies a 72 mm arm. Because the sensor's own crossover is at 6.6–16 mm, a load applied at the rated arm produces much more moment strain than direct force strain. Equivalently, if both channels were rated to a comparable 1,000 µε peak strain, the balanced ratings would be about 5.3 kN and 35 N·m, not 250 N and 18 N·m. The present design is therefore force-overbuilt and moment-heavy relative to the 250 N / 18 N·m reference envelope.

This is a design observation, not an inversion error. It means force resolution will be coarser than moment resolution unless the bridge/calibration design compensates for it.

## 7. Inverse method

For a measured axial-strain vector **ε** (36 × 1) and the calibration matrix **S** (36 × 6), the unknown wrench is

$$\hat{\mathbf{w}} = \left(\mathbf{S}^{T}\mathbf{W}\mathbf{S}\right)^{-1}\mathbf{S}^{T}\mathbf{W}\,\boldsymbol{\varepsilon}$$

where **W** is the measurement weighting (identity for equal per-gauge noise) and **w** = [Fx, Fy, Fz, Mx, My, Mz]ᵀ. The implementation uses column-norm scaling for numerical conditioning and a Cholesky solve of the 6 × 6 normal equations. No regularization is required because the matrix is full rank and well conditioned.

The 30-dimensional residual **ε** − **Sŵ** serves two purposes: it checks that the measured field lies in the six-mode subspace, and it provides a basis for detecting a failed or debonded gauge.

For independent per-gauge noise of 1 µε, the propagated 1σ load uncertainty is:

| Channel | 1σ uncertainty | % of 250 N / 18 N·m |
|---|---:|---:|
| Fx | 2.38 N | 0.95 % |
| Fy | 1.87 N | 0.75 % |
| Fz | 1.22 N | 0.49 % |
| Mx | 23.8 N·mm (0.0238 N·m) | 0.13 % |
| My | 25.7 N·mm (0.0257 N·m) | 0.14 % |
| Mz | 15.7 N·mm (0.0157 N·m) | 0.087 % |

The estimator was checked in two ways before applying it to the validation data:

- Re-inverting each reference unit-load strain vector recovered its own unit vector with a maximum error of 1.5 × 10⁻¹⁵.
- A synthetic six-component wrench (100, −50, 80 N; 3,000, −2,000, 1,000 N·mm) was forward-projected through **S** and recovered with a maximum error of 4.5 × 10⁻¹³.

The validation step's load metadata was redacted from the report and was not read by the inversion. The estimate uses only the 36 axial strains and the six calibration columns.

## 8. Validation result

The combined-load `Validation` step was solved and probed at all 36 gauges. The measured axial strain range is −1.173 to +0.972 µε. Inverting the strain vector gives:

| Channel | Estimate | In N·m | % of reference rating |
|---|---:|---:|---:|
| Fx | +2.476 N | — | 0.99 % |
| Fy | +4.853 N | — | 1.94 % |
| Fz | −0.832 N | — | −0.33 % |
| Mx | −1.396 N·mm | −0.001396 | −0.008 % |
| My | +1.709 N·mm | +0.001709 | +0.009 % |
| Mz | +1.463 N·mm | +0.001463 | +0.008 % |

The reconstruction diagnostics are:

| Metric | Value |
|---|---:|
| Gauges used | 36 |
| Reference steps | 6 |
| Condition number (column-norm scaled) | 1.48 |
| Residual RMS | 1.03 × 10⁻¹⁴ µε |
| Residual maximum | 4.09 × 10⁻¹⁴ µε |
| Relative L2 residual | 2.16 × 10⁻¹⁴ |
| Reference unit-load self-test | 1.51 × 10⁻¹⁵ |
| Synthetic 6-DOF self-test | 4.55 × 10⁻¹³ |
| Measured strain range | −1.173 … +0.972 µε |

The residual is at floating-point round-off. This proves that the validation strain field is exactly a linear combination of the six unit-load fields in the model, and that the estimate above is the unique least-squares wrench consistent with the 36 gauge readings. The validation input values were not used to obtain the estimate; the strain reconstruction is the verification.

**Noise interpretation.** The simulation is noise-free, so the recovery is exact. With 1 µε per-gauge noise, the force estimates are about 1.0σ (Fx), 2.6σ (Fy), and 0.7σ (Fz); the recovered moments (1.4–1.7 N·mm) are far below the 1σ moment noise floor (16–26 N·mm). In hardware, this particular small validation case would require sub-µε gauge noise to resolve; larger loads, such as 50 N / 2 N·m, produce tens of microstrain and are measured comfortably.

## 9. Discussion and limitations

The virtual study establishes observability and inversion quality, but a physical sensor needs several further gates:

1. **Gauge and bridge transfer function.** The model uses nodal axial strain. A real gauge averages strain over its grid, has transverse sensitivity, and is wired into a Wheatstone bridge with lead resistance and gauge-factor tolerance. The FE matrix must be converted to predicted bridge outputs before it can serve as a calibration prior.
2. **Empirical calibration.** Gauge placement tolerances, bond line, beam thickness, and material batch cause gain and cross-talk scatter. A per-unit calibration on a six-axis load rig is still required; the FE matrix reduces the number of calibration loads and provides the initial C matrix.
3. **Zero and temperature.** The model has no thermal step. Differential pairs and full bridges can reject common-mode temperature and membrane strain, but thermal zero and sensitivity drift must be measured and compensated.
4. **Mesh and load introduction.** The mesh is linear tet4, which is stiff in bending; a mesh-convergence check on the sensitivities is needed. The unit loads are applied through the `MotionInput` coupling; verify that the gauge response is governed by the resultant wrench rather than the local load distribution.
5. **Gauge selection.** The 36-gauge set is generous. A practical sensor will use fewer channels (6–18). Selection must be conditioning-aware: for example, Fz and My both peak on `Lateral3RightB2`, so a naive six-gauge set using the peak gauge per channel is singular. A conditioning-aware subset selected from the same matrix achieves a condition number of 24.5, so a well-chosen reduced set remains usable.
6. **Linearity and fatigue.** At 18 N·m the peak gauge strain is about 514 µε, corresponding to roughly 108 MPa in C45 — below the 490 MPa yield strength for a single moment. The all-six 250 N / 18 N·m vector is more demanding: the peak is 517 MPa, about 105 % of yield, so combined loads should be derated to roughly 100 N / 8 N·m for a safety factor of 2. Bond creep, hysteresis, and gauge fatigue at 400–520 µε must be characterised.
7. **Dynamics.** The model is static. If the application involves dynamic loads, the frame's modal frequencies and damping must be checked.
8. **Wrench, not contact point.** The inverse returns the six-component wrench at the sensor reference frame. It does not determine where a pure force is applied; that is a separate, underdetermined problem along the force direction.

## 10. Next steps

| Phase | Work | Gate |
|---|---|---|
| A — Model qualification | Mesh convergence, gauge-length averaging, free-surface check, load-introduction sensitivity | Sensitivity uncertainty budget |
| B — Channel definition | Choose 6–18 channels, bridge types, signs, connector pinout; recompute **S** for bridge outputs | Predicted bridge outputs and thermal rejection |
| C — Estimator validation | Weighted/robust least squares, zero offsets, Monte Carlo with noise, gain and placement scatter, fault detection | Resolution and cross-talk predictions |
| D — Empirical calibration | Six-axis load rig, known forces/moments, combined loads, thermal tests | Calibration matrix, nonlinearity, hysteresis, creep |
| E — Implementation | Real-time ŵ = C(ε − ε₀), filtering, saturation, temperature compensation | Acceptance tests against the targets |

Suggested acceptance targets for a first prototype: cross-talk below 1–2 % of full scale, nonlinearity below 0.5 % of full scale, repeatability and creep consistent with the application, and a force resolution consistent with the 1 µε noise estimates above.

## 11. Conclusion

A 75 mm, 36-gauge six-axis sensor frame has been modelled and shown to be fully observable: the six unit-load modes are independent, the 36 × 6 sensitivity matrix is well conditioned, and a combined validation wrench was recovered from strain readings alone with a machine-precision strain reconstruction.

The design is moment-heavy relative to a 250 N / 18 N·m reference envelope, with moment channels producing about 5.7× the strain of force channels at rated load. That is a design-balance observation to address in the gauge and bridge layout, not a limitation of the inversion.

The concept is viable for further development. The next critical step is the transition from the ideal FE calibration to a physical bridge definition and a per-unit empirical calibration.

## Appendix A — Reproduction

```powershell
# Full extraction, including the Validation inverse estimate
python extract_strain.py

# Reference and validation step selection
python extract_strain.py --reference-steps Fx,Fy,Fz,Mx,My,Mz --validation-step Validation

# Rated-load comparison reference
python extract_strain.py --rated-force-n 250 --rated-moment-nm 18
```

| File | Contents |
|---|---|
| `frame.sc`, `frame.step` | SolidCraft CAD source and STEP export |
| `Untitled.fieldcraft` | FieldCraft project (model, mesh, results) |
| `gauges.json` | 36 gauge coordinates |
| `extract_strain.py` | Extraction, strain conversion, sensitivity, rated-load view, inverse |
| `strain_results.json` | Full results and `summary.inverse_validation` |
| `README.md` | Tool usage and JSON field reference |
| `BUILD_NOTES.md` | BOM, machining, gauge bonding, electronics, steel working range, and noise-budget comparison |

Key JSON locations:

- `summary.sensitivity_matrix` — 36 × 6 axial strain per unit load.
- `summary.rated_load_sensitivity` — rated-load normalized view and equivalent arms.
- `summary.gauge_pairs` — membrane/bending pair arithmetic.
- `summary.inverse_validation` — recovered wrench, residuals, noise, self-tests.
- `steps.<step>.gauges.<gauge>` — per-gauge stress, strain, displacement, node data.

The validation step's load metadata is deliberately written as `null`; the inverse is strain-only by construction.
