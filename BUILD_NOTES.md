# Build notes — 36-gauge six-axis sensor

**Status:** design released for a first machined prototype. The FieldCraft model is now solved with **C45 / 45# steel**; the old Al6061-T6 results are superseded.

## 1. Design basis

| Item | Value |
|---|---|
| Frame material | 45# steel (GB/T 45), C45 equivalent |
| Frame process | CNC machining, JLCCNC quote |
| Young's modulus | 210 GPa |
| Poisson's ratio | 0.30 |
| Yield strength | 490 MPa (0.2 % proof, quenched and tempered) |
| CTE | 12 × 10⁻⁶ /K |
| Density | 7.85 g/cm³ |
| Gauges | BX120-3AA, 120 Ω, GF 2.08, 3 × 2 mm grid, steel-compensated |
| Gauge bonding | Vishay M-Bond 200 |
| Channels | 36 gauges, one HX711 module per gauge/channel |
| Frame CAD | `frame.step`, `frame.sc` |
| Gauge map | `gauges.json` |

45# steel is the Chinese designation; C45 is the EN equivalent. The FieldCraft model material is C45, so the machined frame and the simulation now match.

## 2. Bill of materials (items already quoted)

| Item | Listing / specification | Quantity | Unit price | Subtotal | Notes |
|---|---|---:|---:|---:|---|
| Machined frame | 45# steel, JLCCNC | 1 | $78.62 USD | **$78.62 USD** | Shipping, tax and any heat treatment not included |
| Strain gauges | Unbranded “10ud” BX120-3AA, 10-pack | 4 packs = 40 gauges | 209 MXN/pack | **836 MXN** | 36 needed + 4 spares; confirm the 10-pack price |
| Gauge adhesive | Vishay M-Bond 200 kit | 1–2 kits | TBD | **TBD** | Cyanoacrylate; shelf-life limited; buy a spare if possible |
| ADC modules | Aediko HX711, 6-pack | 6 packs = 36 modules | 192 MXN/pack | **1,152 MXN** | One module per gauge/channel; confirm the 6-pack price |

**Known subtotal:** **$78.62 USD + 1,988 MXN**, plus adhesive, shipping, tax and the consumables below.

### Price assumptions to confirm

- The gauge listing is assumed to be **209 MXN per 10-pack**, not per gauge. If it is per gauge, 36 gauges would be 7,524 MXN.
- The HX711 listing is assumed to be **192 MXN per 6-pack**, not per module. If it is per module, 36 modules would be 6,912 MXN.
- The frame quote is assumed to be for one frame, machined to the supplied STEP file, without stress relief or heat treatment.

## 3. Still needed / consumables

| Category | Item | Quantity | Notes |
|---|---|---:|---|
| Surface preparation | 320/600/800-grit abrasive paper, conditioner/neutralizer, lint-free wipes, acetone or isopropyl alcohol | 1 set | Vishay M-Bond surface-prep kit or equivalent |
| Bonding tools | Tweezers, scalpel, masking tape, clamps, silicone or hot glue for lead strain relief | 1 set | Practice on scrap steel first |
| Bridge completion | 120 Ω, 0.1 %, resistors | 108 pcs | 3 per quarter bridge; or use half/full bridges |
| Bridge balance | 10 kΩ trim potentiometers or fixed resistors | 36 pcs | To null the initial offset |
| Wiring | Shielded twisted-pair cable, solder, flux, heat-shrink, connectors | 1 lot | 36 channels; 78-pin D-sub (or two 37-pin connectors) or terminal blocks |
| DAQ | Microcontroller with at least 37 GPIO, or shift registers/multiplexers | 1 set | 36 HX711 DOUT lines plus one shared PD_SCK |
| Power | Stable, low-noise 5 V supply; 2.7–3 V bridge excitation | 1 | HX711 AVDD minimum is 2.7 V; do not run the 3 × 2 mm gauges at 5 V continuously without checking self-heating |
| Enclosure | Base plate, enclosure, cable glands, strain relief | 1 set | |
| Calibration | Known weights, lever/fixture, or a six-axis reference load cell | 1 set | At least three non-collinear load points for rank 6 |
| Protection | Black oxide, nickel, paint or oil; masking tape | 1 set | 45# steel will rust; mask the gauge areas |
| Metrology | Multimeter, oscilloscope, thermometer, dial indicator | 1 set | Check gauge resistance, insulation and zero drift |

## 4. Machining and steel notes

- **Heat treatment:** the model assumes C45 quenched and tempered to about 490 MPa yield. If JLCCNC supplies 45# steel as-rolled or normalized, the yield strength will be lower and the working range must be reduced. Specify “C45 / 45# QT, 490 MPa minimum yield” or re-run the analysis with the actual yield.
- **Stress relief:** for a thin flexure, rough machine → stress relieve → finish machine. Ask JLCCNC whether stress relief is included. Without it, the frame may distort during machining or gauge bonding.
- **Gauge surfaces:** Ra ≤ 1.6 µm, flat, clean, no scratches or burrs. The gauge bond is only as good as the surface.
- **Critical dimensions:** spoke thickness and flatness control the sensitivity. Aim for ±0.05 mm or better on the flexure dimensions; the FEA assumes nominal.
- **Rust protection:** 45# steel rusts quickly. Bond the gauges first, then apply black oxide, nickel, paint or a protective oil, masking the gauge areas and lead exits. Do not coat the gauge backing or the bonded surface.
- **Gauge locations:** use `gauges.json` for the coordinates; the gauge orientation is derived from the gauge name and its mounting face. The machinist only needs the frame geometry and the surface-finish requirement; the gauges are bonded after machining.

## 5. Gauge bonding notes

- M-Bond 200 is a cyanoacrylate adhesive. It cures quickly with the catalyst; the working time is short, so plan each gauge individually.
- Surface preparation: abrade → clean → condition → neutralize → apply catalyst → apply adhesive → clamp for 1–2 minutes → cure 24 hours at room temperature (follow the datasheet).
- Bond in a dry, warm room. M-Bond 200 is moisture-sensitive; store the adhesive and catalyst as directed, preferably refrigerated.
- Practice on a scrap piece of 45# steel before touching the frame. Thirty-six gauges is a full day’s work; buy the 40-gauge lot and keep spares.
- Check each gauge’s resistance and insulation before and after bonding. Label every lead; a wiring error is much easier to fix before the harness is bundled.
- Keep the lead wires strain-relieved. A pulled lead can debond a gauge or crack the foil.

## 6. Electronics notes

- The 36 HX711 modules give one channel per gauge. Each HX711 has two inputs (A and B), so **18 modules are electrically sufficient** for 36 quarter bridges. However, channel B has a fixed gain of 32 while channel A supports gain 128/64; using one channel per module (channel A) keeps all 36 channels at the same gain and noise performance. The 6-pack quantity follows the 36-module listing; dropping to 18 modules would cut the HX711 cost from 1,152 MXN to 576 MXN but make half the channels lower-gain.
- Thirty-six HX711 modules need **37 GPIO pins** if read directly: one DOUT per module plus a single shared PD_SCK clock. Use a microcontroller with enough pins, or add shift registers/multiplexers. An alternative is to build 9 full bridges and use 9 HX711 modules; that is much simpler but has a higher load-noise floor (see the analysis in `README.md`).
- At 5 V full-bridge excitation, each 3 × 2 mm gauge dissipates about **52 mW** (~8.7 mW/mm²), which is likely too hot for precision work. Use **2.7–3 V continuous** (the HX711 AVDD minimum is 2.7 V) or pulsed excitation, and check the HX711 gain/range at the lower excitation.
- The HX711 is a 24-bit ADC, but its effective noise and gain range may limit the weak force channels. If force resolution is critical, consider an ADS1256 or similar higher-resolution ADC.
- Use a stable, low-noise excitation; keep the bridge ratiometric; shield the gauge cables; keep lead lengths equal; calibrate each channel’s offset and gain.

## 7. Working range (steel)

Per-axis yield loads from the linear FEA (whole-model von Mises):

| Load | Yield load | At 250 N / 18 N·m rating |
|---|---:|---:|
| Fx | 4.85 kN | 5.2 % |
| Fy | 4.28 kN | 5.8 % |
| Fz | 2.40 kN | 10.4 % |
| Mx | 24.9 N·m | 72.3 % |
| My | 24.8 N·m | 72.7 % |
| Mz | 45.0 N·m | 40.0 % |

The all-six 250 N / 18 N·m vector peaks at **517 MPa** (whole-model von Mises), which is **105 % of the 490 MPa yield**. It is not a safe simultaneous rating.

| Criterion | Combined full-scale load |
|---|---:|
| Yield, safety factor 1.5 | 158 N / 11.4 N·m |
| Yield, safety factor 2.0 | 118 N / 8.5 N·m |
| Yield, safety factor 2.5 | 95 N / 6.8 N·m |
| Fatigue screen, 200 MPa allowable | 97 N / 7.0 N·m |
| Fatigue screen, 250 MPa allowable | 121 N / 8.7 N·m |

Practical recommendation: **100 N / 8 N·m continuous combined**, **50 N / 4 N·m** for very long fatigue life, or **150 N / 11 N·m** for a prototype with limited cycles. Single-axis forces can go much higher, but the force channels are the least sensitive.

At 1 µε of gauge noise, the 36-gauge inverse resolves about **2.4 N / 1.9 N / 1.2 N** and **24 / 26 / 16 N·mm**. At 0.1 µε, divide those by ten.

### 7.1 Bridge output

For a 120 Ω bridge with GF 2.08, the peak gauge strain at the 250 N / 18 N·m rating produces:

| Channel | Peak strain | Quarter bridge | Half bridge | Full bridge |
|---|---:|---:|---:|---:|
| Fx | 46.7 µε | 0.024 mV/V | 0.049 mV/V | 0.097 mV/V |
| Fy | 55.6 µε | 0.029 mV/V | 0.058 mV/V | 0.116 mV/V |
| Fz | 90.5 µε | 0.047 mV/V | 0.094 mV/V | 0.188 mV/V |
| Mx | 402.6 µε | 0.209 mV/V | 0.419 mV/V | 0.837 mV/V |
| My | 427.3 µε | 0.222 mV/V | 0.444 mV/V | 0.889 mV/V |
| Mz | 514.3 µε | 0.267 mV/V | 0.535 mV/V | 1.070 mV/V |

A combined **100 N / 8 N·m** load peaks at about **290 µε**, or roughly **0.60 mV/V** in a full bridge. At 2.7–3 V excitation that is 1.6–1.8 mV full scale, which is small but workable with a low-noise 24-bit front end. The all-six 250 N / 18 N·m vector peaks at **661 µε** (about **1.38 mV/V** full bridge), but that vector is already at 105 % of yield.

### 7.2 Channel-count trade-off

| Architecture | Channels | 1 µε inverse noise floor |
|---|---:|---|
| 36 quarter bridges | 36 | Fx 2.38 N, Fy 1.87 N, Fz 1.22 N; Mx 23.8, My 25.7, Mz 15.7 N·mm |
| 9 full bridges (natural groups) | 9 | Fx 5.98 N, Fy 3.08 N, Fz 1.44 N; Mx 29.5, My 35.1, Mz 43.5 N·mm |

The 36-channel quarter-bridge set has the better force noise floor and fault-detection redundancy. The 9-full-bridge set is much simpler to wire and still resolves a 100 N / 8 N·m envelope comfortably.

### 7.3 Foil averaging

The FEA reports nodal point strain. A real 3 × 2 mm foil averages over its grid, so the point value overestimates the foil average by roughly **5–30 %** depending on the gauge and load case, and by about **40–60 %** (strain-weighted) at the hottest Fz lateral gauges. The hottest Mz spoke gauges agree within about 5 %. Treat the point sensitivities as a calibration prior, not a final gain.


## 8. Noise budget and comparison with the Epson S250

The Epson S250 is a useful benchmark because it has the same 250 N / 18 N·m rated envelope. It is also a different sensing principle: quartz piezoelectric charge sensing rather than foil strain gauges on a steel flexure. The two noise figures are therefore not directly comparable.

### 8.1 Like-for-like noise table

The 36-gauge inverse noise floor is proportional to the assumed per-gauge strain noise. Epson's 0.035 N is a digital noise level; its published 5 s resolution is ≤ 0.1 N. At 10 SPS, a 5 s average is 50 samples. The averaged column assumes white, independent noise and no drift.

| Per-gauge noise | Fx | Fy | Fz | Mx / My / Mz | 5 s average (Fx / Fy / Fz) |
|---|---:|---:|---:|---:|---:|
| 1 µε | 2.38 N | 1.87 N | 1.22 N | 23.8 / 25.7 / 15.7 N·mm | 0.34 / 0.26 / 0.17 N |
| 0.1 µε | 0.238 N | 0.187 N | 0.122 N | 2.38 / 2.57 / 1.57 N·mm | 0.034 / 0.026 / 0.017 N |
| Epson S250 | — | — | — | — | 0.035 N digital; ≤ 0.1 N over 5 s |

For Fx, 1 µε is 0.95 % of the 250 N rating, 0.1 µε is 0.095 %, and the 5 s average at 0.1 µε is about 0.014 % FS; Fy and Fz are slightly better. Epson's 0.035 N is also 0.014 % FS. The comparison is only fair if the same averaging window and noise definition are used.

The 1 µε and 0.1 µε rows are assumptions, not measured hardware noise. A foil-gauge channel can do better than 1 µε with a low-noise ADC, shielding, and a full bridge, but 0.1 µε is not trivial. The 5 s average assumes white noise; 1/f drift, thermal gradients, and gain drift will reduce the actual improvement.

### 8.2 Why the steel force channels are the weak link

- **Steel reduced the strain signal.** Strain scales as 1/E. Steel has E = 210 GPa versus 69 GPa for Al6061-T6, so the same geometry and load produce about 3.05× less strain. The old aluminum force noise floor at 1 µε was 0.78 / 0.61 / 0.40 N; the steel version is 2.38 / 1.87 / 1.22 N, essentially the modulus ratio. Steel improved thermal match (~1 µε/K versus ~12 µε/K) and strength, but cost force resolution.
- **The force channels are overbuilt.** At 250 N the force gauges see only 47–90 µε. At 18 N·m the moment gauges see 400–514 µε. The Fx/Fy/Fz yield loads are about 4.85 / 4.28 / 2.40 kN, so 250 N is only 5–10 % of yield. The inverse has to extract a small force signal from a moment-dominated strain field.
- **The combined rating is not the commercial envelope.** The all-six 250 N / 18 N·m vector reaches 517 MPa, about 105 % of the 490 MPa yield; the practical combined rating is about 100 N / 8 N·m. Epson's 250 N / 18 N·m is a rated load with 1 kN / 36 N·m maximum static. Our single-axis force yield loads are higher (Fx 4.85 kN, Fy 4.28 kN, Fz 2.40 kN), but the frame is not balanced for the combined envelope.
- **The inversion is not the limit.** The 36-gauge OLS estimator is essentially at the least-squares/Cramér–Rao noise bound for the current 36 × 6 matrix. Changing the math will not fix the force noise; the sensitivity matrix and the gauge noise must change.

### 8.3 Other noise contributors

- **Bridge type.** The current analysis uses 36 independent quarter bridges. A full bridge with four active gauges gives about 4× the signal and common-mode rejection. The natural 9-full-bridge grouping is simpler but has a worse force noise floor (5.98 / 3.08 / 1.44 N at 1 µε) because its bridge matrix is less well-conditioned for force separation. An optimized bridge/sign layout could improve on both.
- **Excitation.** Running at 2.7–3 V limits gauge self-heating but also limits signal. Pulsed 5–10 V excitation would increase signal by roughly 2–3×; check self-heating and zero drift.
- **ADC and filtering.** The HX711 is a 24-bit weigh-scale ADC, not a precision low-noise instrument ADC. Its gain drift, AC rejection, and noise are weaker than an ADS1262/ADS1256. A lower-noise ADC, 10 SPS, 50/60 Hz rejection, and 5 s averaging would help.
- **Thermal and mechanical noise.** Steel/gauge mismatch is about 1 µε/K, so resolving 0.1 µε needs roughly 0.1 K stability or compensation. Bond line, lead wires, 1/f noise, hysteresis, creep, and excitation noise also contribute.
- **Foil averaging.** A real 3 × 2 mm grid averages strain; point strain overestimates the foil average by 5–30 % depending on the gauge and load case, and by 40–60 % (strain-weighted) at the hottest Fz lateral gauges. Calibration corrects gain, but the real signal is somewhat lower than the point values.

### 8.4 Possible future actions

No rebalancing study has been run for these notes. The following are options, in order of likely impact:

1. **Measure the real channel noise.** Bond a gauge to a dummy 45# steel coupon and record 5 s of data with the actual adhesive, lead length, HX711/ADC, shielding, and excitation. Replace the 1 µε assumption with a measured value before making a redesign decision.
2. **Improve the electronics.** Use full or half bridges with active gauges and optimized signs; raise excitation to 5–10 V pulsed; use a lower-noise ADC (ADS1262/ADS1256); run at 10 SPS with 50/60 Hz rejection and average over 5 s.
3. **Rebalance the flexure.** Target roughly 300–500 µε at 250 N and 18 N·m while keeping combined stress below yield with a safety factor. The force yield can drop to about 1 kN and still exceed the 250 N rating. This is the biggest lever, but it requires a new FEA/optimization study; the current geometry has not been shown to achieve it.
4. **Consider a different material.** Titanium (E ≈ 110 GPa, yield ≈ 800 MPa) would roughly double the strain of steel while keeping good strength and corrosion resistance. Aluminum (E ≈ 69 GPa, yield ≈ 276 MPa) would triple it, but it worsens thermal match and strength. Both are trade-offs against the current steel choice.
5. **Consider a different sensing principle.** If 0.035 N at 250 N is a hard requirement, a quartz/piezoelectric or capacitive element is a better fit. That is 0.014 % of full scale; foil strain gauges at that level are very demanding.

## 9. Calibration notes

- Use deadweights with **at least three non-collinear attachment points** to get rank 6. One hanging point only spans three wrench directions, no matter how many orientations you try.
- Tare at each orientation: measure unloaded, then loaded, and use the difference.
- Use known masses and geometry, or a six-axis reference load cell. Transform moments to the same reference point (`center_ref`).
- Validate with a load large enough to rise above the noise: **50 N / 2 N·m or more** (about 80 µε max). The current simulation validation is only ~1.2 µε, which is at the 1 µε noise floor.
- Thermal match is good: steel/gauge mismatch is about **1 µε/K**. Aluminum would have been about 12 µε/K.
- Check the gauge STC number on the packaging. If the gauges are not steel-compensated, the thermal drift will be larger.

## 10. Open items

1. Confirm 45# steel heat treatment (QT to 490 MPa) and stress relief with JLCCNC.
2. Confirm the gauge and HX711 pack prices and quantities.
3. Choose the channel architecture: 36 quarter bridges (best noise floor) or 9 full bridges (simpler wiring).
4. Choose the ADC/DAQ: HX711 vs ADS1256 or similar.
5. Design the calibration fixture with three non-collinear load points.
6. Specify rust protection and cable routing.
7. Produce a gauge-location/orientation drawing for the bonding step.
8. Measure the actual per-channel noise on a dummy coupon and update the 1 µε assumption.
