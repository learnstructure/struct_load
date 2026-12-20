# struct_load

A building code load determination and management package for the [Structural Engineering Ecosystem](../README.md).

`struct_load` bridges architectural criteria (occupancy, story heights, bay spacing, geographic location) and deterministic structural engineering loads. It provides code table lookups (ASCE 7-16/22 & IBC Chapter 16), automated element self-weight calculation, tributary area distribution, seismic ELF & wind pressure calculators, roof snow & live load determination, and standard LRFD/ASD factored load combination generation.

> **AI Philosophy:** The AI decides *what* building to load (e.g. occupancy = "office", location = "Reno, NV"); `struct_load` deterministically computes *how* the loads are calculated per building code equations.

---

## Explicit RSA combinations

`LoadGenerator.generate_combinations` detects design-level horizontal `ResponseSpectrumAnalysis`
cases in `model.analysis_cases` and emits visible ASCE 7-22 §§2.3.6 / 2.4.5 and §12.5.1.2(a)
100–30 combinations directly inside `model.load_combinations` (tagged `generated_by="combinations"`,
named with explicit RSA case IDs via `generate_asce7_seismic_combinations`). ELF combinations are
retained alongside RSA combinations without name collisions, and an RSA case ID colliding with a
static pattern ID is refused. `patterns_outside_combinations` counts static patterns referenced in
RSA combinations as covered and never reports RSA IDs as missing load patterns.

## Frame stiffness modifiers

Frame line weight uses gross area × unit weight × section `weight` × member `weight`.
Element mass uses the analogous `mass` product. The axial `A` factor affects neither quantity.
The load-to-mass calculation also uses effective bending and shear properties.

## Features

- **2D & 3D Dimension & Coordinate Awareness**:
  - Automatically senses model dimensionality (`2d` plane frame vs `3d` space frame).
  - In 2D: Story elevations along $Y$, gravity along $-Y$ ($w_y$), lateral loads along $X$ ($f_x$).
  - In 3D: Story elevations along $Z$, gravity along $-Z$ ($w_z$), lateral loads along $X$ ($f_x$) and $Y$ ($f_y$).
  - Automatic floor elevation detection from beam levels above foundation.
- **Canonical Unit System Auto-Inference**:
  - Automatically reads `Units` directly from `source.units` (`fem3d.Structure`, `fem2d.Structure`, `StructuralModel`) or `project.metadata.units`.
  - Automatically derives exact acceleration due to gravity $g$ from active length units ($9.80665\text{ m/s}^2$, $386.0886\text{ in/s}^2$, $32.174\text{ ft/s}^2$), eliminating manual $g$ specification.
- **Panel & `AreaLoad` Tributary Distribution**:
  - Maps floor surface pressures directly from `struct_core.AreaLoad` onto perimeter supporting beams.
  - **One-way slabs**: tributary strips ($w = q \cdot S/2$) applied to beams perpendicular to span axis; parallel beams receive 0 load.
  - **Two-way slabs**: 45° yield-line distribution. Computes triangular equivalent uniform loads on short beams and trapezoidal equivalent uniform loads on long beams.
  - Line loads and loaded floor areas keep full precision in any unit system. Beam lines and panel grid lines are found by grouping plan coordinates that lie within the `tolerance` argument (model length unit) of each other.
- **ASCE 7 & IBC Occupancy Live Loads**:
  - Full database of standard occupancies (Offices, Residential, Classrooms, Corridors, Retail, Storage, Assembly, Parking, Roof).
  - Built-in partition load allowances (15 psf / 0.72 kPa for offices).
  - `combination_term(pattern)` returns D, L, Lr, S, W, E or F from the stated type. A missing type raises an error naming the pattern. The generator reports partition weight as mass only and refuses soil, temperature and other patterns by name.
  - `apply_gravity_loads(partition_weight=...)` adds a `PartitionWeight` case with the §12.7.2 item 2 partition weight. Item 2 applies where provision for partitions is made (a given `partition_weight` > 0) or required by §4.3.2 (an occupancy with the table's partition allowance whose specified live load (Table 4.3-1, without the partition allowance, or `custom_live_load`) is below 80 psf / 3.83 kPa: `PARTITION_EXCEPTION_LIVE_PSF`, `PARTITION_EXCEPTION_LIVE_KPA`, `partition_exception_live_load(units)`). There the case carries the greater of `partition_weight` and the minimum of 10 psf / 0.48 kPa (`SEISMIC_PARTITION_MIN_PSF`, `SEISMIC_PARTITION_MIN_KPA`, `minimum_seismic_partition_weight(units)`), the minimum when `partition_weight` is omitted, and `messages` reports when the minimum is used. Elsewhere no case is made. The case adds seismic weight only; load combinations ignore it, because the live load already carries the partition allowance.
  - Pressures are returned in the model's pressure unit (kPa for `kN, m`, ksf for `kip, ft`, psf for `lbf, ft`); `apply_gravity_loads` expects `superimposed_dead` and `custom_live_load` in the same unit.
  - Project inputs are never assumed: `apply_gravity_loads` requires `occupancy` and `superimposed_dead` (0 for none) and, for one-way distribution (every 2D frame), `tributary_width`; `apply_roof_loads` takes `risk_category` from `Project.seismic_criteria` when stored (refusing a differing stated value), requires `exposure_factor_ce`, `thermal_factor_ct`, and `risk_category` when `ground_snow_load > 0`, records `SnowRecord` on the snow pattern, and reduces the minimum roof live load for `tributary_area` only when given (Eq. 4.8-1; R1 = 1 otherwise); `apply_lateral_wind` requires `basic_wind_speed`, `tributary_width`, `topographic_factor_kzt`, `ground_elevation_factor_ke`, and (on planar models) `building_width`.
  - Target patterns: each generator writes into patterns named by its `*_case_id` arguments (`dead_case_id`, `live_case_id`, `partition_case_id`, `snow_case_id`, `roof_live_case_id`, `seismic_case_id`, `wind_case_id`; defaults `Dead`, `Live`, `PartitionWeight`, `Snow`, `RoofLive`, `EQ_X`/`EQ_Y`, `Wind_X`/`Wind_Y`). A new ID creates a pattern with the right `load_type`; an existing pattern with the ID must have the same load type (and, for wind and seismic, the same direction). Every generated point and distributed load carries its generator in `generated_by` (struct_core, including `'area'` for `distribute_area_loads_to_beams` / `LoadGenerator.distribute_area_loads`, which populates `LoadGenerator.area_load_distribution` with created and replaced pattern IDs).
    Gravity, roof, ELF, wind and area distribution refuse other loads unless you pass `existing_loads="replace"`
    to delete them or `existing_loads="add"` to retain them. Check for overlapping loads before adding.
    Reruns replace only the generator's own loads in Add mode. A second self-weight is refused.
    `LoadGenerator.deleted_loads` reports counts by pattern and kind. The area report also exposes these counts. Dead loads without self-weight may also go into a `super_dead` pattern, which keeps its type. Self-weight (`apply_gravity_loads(include_self_weight=True)`, `apply_self_weight`) is refused when another pattern already carries it. Colliding targets are refused before anything is applied (`LoadGenerator.check_lateral_targets` checks the seismic and wind targets of one request together). `generate_combinations` finds the patterns by load type and direction, whatever their IDs.
  - ASCE 7 Section 4.7 live load reduction calculator ($L = L_0 (0.25 + 15/\sqrt{K_{LL} A_T})$).
- **Universal Self-Weight Engine**:
  - Computes continuous gravity line loads for frame members (`element_weight_per_length`, `element_mass_per_length`) and uniform surface weights (`unit_weight * thickness`, CSI §10.12) for shell elements from section geometry and material density (`unit_weight` or $\rho \cdot g$). A material without density raises `ValueError`.
  - Works polymorphically on `fem3d.Structure`, `fem2d.Structure`, `struct_core.StructuralModel`, and `Project`.
  - Automatically detects 3D ($-z$) vs 2D ($-y$) direction (any structure with shells is 3D), applies frame `DistributedLoad(..., is_self_weight=True)` and shell `ShellLoad(..., is_self_weight=True)` once per element. Shell helpers (`shell_weight_per_area`, `shell_self_weights`, `shell_tributary`) live in `struct_load.engine.self_weight`.
- **Exact Model-Derived Seismic Weights & 3D ELF**:
  - Calculates exact story seismic weights $W_i$ directly from model dead loads, frame self-weights, shell self-weights, and shell loads (`LoadGenerator.calculate_model_seismic_weight`).
  - Directional seismic loads (`EQ_X`, `EQ_Y`, or `direction="both"`; other pattern IDs through `seismic_case_id`).
  - Calculates approximate fundamental period $T_a$, seismic response coefficient $C_s$, base shear $V = C_s W$, and vertical force distribution $F_x, F_y$ along building height.
  - $C_s$ Method 1 (Eq. 12.8-2) requires the multi-period spectrum (`sa_spectrum`); Method 2 (Eqs. 12.8-3 to 12.8-5) is the default. Eq. 12.8-7 is evaluated only when $S_1$ is supplied (`StoryForceResult.s1_bound_evaluated`). $T_a = 0.1N$ (Eq. 12.8-9) is accepted only for moment frames with $N \le 12$ and an average story height ≥ 10 ft (3 m).
- **Mass Source & Effective Seismic Weight Engine (ASCE 7-22 Section 12.7.2)**:
  - Section 12.7.2 factors, by the `load_type` of each pattern:
    - Dead load and self-weight (`dead`, `super_dead`): 100% ($1.0D$).
    - Storage live load (`storage_live`): minimum 25% ($0.25 L_{\text{storage}}$, Section 12.7.2 Item 1). General floor live load (`live`) is not part of W.
    - Partition load (`partition`): 100% of actual or minimum code partition allowance ($10\text{ psf}$ / $0.48\text{ kPa}$, Item 2).
    - Permanent operating equipment: 100% ($1.0$, Item 3); no load type, so only the patterns given in `equipment_case_ids`.
    - Snow load (`snow`): 15% included only when flat roof snow load $P_f > 45\text{ psf}$ ($2.16\text{ kN/m}^2$, Item 4).
    - Roof gardens: 100% ($1.0$, Item 5); no load type, so only the patterns given in `roof_garden_case_ids`.
    - Fluids and bulk material (`fluid`): 100% ($1.0$, Item 6).
  - Commercial-grade mass source evaluation converting load cases into inertial mass ($m = \sum c_i W_i / g$). With element mass off, each listed pattern contributes its factored gravity loads, including assigned frame and shell self-weight plus `self_weight_multiplier` times element weight. With element mass on, member mass comes from density and the pattern contributes only its other loads. Generated copies marked `self_weight_origin="multiplier"` describe the multiplier and add no separate load.
  - `generate_combinations` applies the dead-load factor to every dead-type case (e.g. `DEAD` and `SuperDead`).
  - Use `fluid` for F with defined pressure and maximum height (ASCE 7-22 §2.2, p. 7). Groundwater and bulk material pressure belong to H. For strength, F takes 1.4 in 1a, 1.2 in 2a–4a and 6, and 0.9 in 7. For ASD it takes 1.0 in 1a–6a, 8 and 9, and 0.6 in 10. Wind uplift 5a and 7a respectively exclude F (§§2.3.1, 2.3.6, 2.4.1, 2.4.5, pp. 7–9). The vertical seismic effect applies to D alone (§12.4.2.2, p. 122).
  - Define combinations manually for H after assessing whether each effect adds or resists and whether it is permanent. For T assess adverse effects, uncertainty and concurrence (§§2.3.4, 2.4.4). For `other`, assign the correct type or obtain the required approval for nonspecified loads (§2.3.5).
  - `patterns_outside_combinations(model)` returns `missing` and `mass_only` ID lists. Both are empty until combinations exist. Every nonzero factor in every stored combination counts, including child combinations. Assigned loads, positive self-weight and generated loads count even before analysis.
  - Supports frame self-masses ($\rho \cdot A \cdot L$), shell self-masses and `ShellLoad` pressures (lumped to corner nodes via `struct_core.geometry.shell_corner_weights`, CSI §10.11), assigned nodal added masses (`Node.added_mass`, six directional components: `ux`, `uy`, `uz`, `rx`, `ry`, `rz`), and load case forces (point loads, distributed loads, area loads, shell loads). Gravity and roof load generators (`apply_gravity_loads`, `apply_roof_loads`, `distribute_area_loads_to_beams`) apply to frame beams only, not shell elements.
  - Calculates per-direction above-base seismic weight $W_X, W_Y$, whole-model inertial mass $M_X, M_Y, M_Z$, directional Center of Mass $(X_{cm}, Y_{cm}, Z_{cm})$, and per-direction story masses and weights.
  - `create_asce7_mass_source(model, ...)` builds the §12.7.2 mass source from the `load_type` of each pattern, never from its ID or name (units are required, with no silent `"kN, m"` fallback); it sets the ELF seismic weight when no mass source is given (the model's active mass source is then not read; a given mass source that yields zero W is refused). When `flat_roof_snow_pressure` is omitted and snow patterns enter W, `p_f` is read from their `SnowRecord` (largest when several, reported; a snow pattern without a record is refused). A category given as IDs (`storage_live_case_ids`, ...) uses exactly those. A pattern without a load type, an ID that names no pattern, and an ID given twice are refused. With element mass, a dead-type pattern selected by its load type that carries only member self-weight is left out (its mass is the element mass; decision D17), and `mixed_self_weight_patterns` names the dead-type patterns that carry the self-weight and other loads (listed). `LoadGenerator.apply_gravity_loads(super_dead_case_id=...)` puts the superimposed dead load in its own `super_dead` pattern, the self-weight alone in the dead pattern. `messages` receives each snow inclusion/exclusion and every pattern left out of W with the reason (general live; roof live, wind, seismic, temperature, soil, other; snow at $P_f \le 45$ psf).
  - Directly consumed by `fem2d` and `fem3d` adapters for modal and response spectrum dynamic analysis.
- **Seismic Design Category & Lateral Procedures (ASCE 7-22 Chapters 11 & 12)**:
  - **SDC Determination (Section 11.6)**: Evaluates Risk Category (I–IV), $S_{DS}$, $S_{D1}$, and $S_1 \ge 0.75$ criteria per Tables 11.6-1 and 11.6-2 (Categories A through F). `seismic_design_category(criteria)` gives the SDC of a `struct_core.SeismicCriteria`; it requires `criteria.site` and $S_1$, and without a Risk Category $I_e$ selects the column ($I_e = 1.50$ only for Risk Category IV, Table 1.5-2). The printed Table 11.6-2 leaves the Risk Category IV cell of the row $0.20 \le S_{D1}$ blank; D is used.
  - **Design Response Spectrum (Section 11.4.5)**: `evaluate_asce7_design_spectrum(period, *, sds, sd1, tl)`, `evaluate_design_spectral_acceleration`, and `calculate_design_response_spectrum` give the two-period spectrum $S_a(T)$ of §11.4.5.2 (Eqs. 11.4-3 to 11.4-5), which §11.4.5 Exception 2 permits where the multi-period values of §11.4.5.1 are not available from the USGS. The spectrum is 5%-damped and is never adjusted for damping. `SeismicParameters.damping_ratio` is the modal damping of the CQC combination in response spectrum analysis (Section 12.9.1.3) and nothing else. The damping coefficient $B$ of Table 18.7-1 applies only to structures with damping systems (Chapter 18), which are not modeled.
  - **Accidental Torsion & Amplification (Section 12.8.4 & 12.9.1.5)**: Applies accidental torsional moment $M_{ta} = A_x (e \, B_{\perp}) F_x$ on 3D rigid Z-diaphragm stories using the §12.8.4.2 default eccentricity ratio $e = 0.05$ or caller-supplied `eccentricity_ratio` and torsional amplification factor $A_x = (\delta_{\max} / 1.2 \delta_{\text{avg}})^2$ bounded by $[1.0, 3.0]$ (§12.8.4.3). Supports signed ELF eccentric cases, orthogonal 3D load combinations, and RSA accidental torsion preparation (`prepare_rsa_accidental_torsion`).
  - **Design Story Drift (Section 12.8.6 & 12.12)**: `calculate_design_story_drift` gives $\Delta = C_d (\delta_{\text{top}} - \delta_{\text{bot}}) / I_e$ (§12.8.6.5, Eq. 12.8-16 with the diaphragm deformation neglected; $I_e$ required). `allowable_story_drift_ratio(structure_type, risk_category)` gives $\Delta_a / h_{sx}$ of Table 12.12-1 for its four rows (`DRIFT_LIMIT_STRUCTURE_TYPES`: `four_stories_or_less`, `masonry_cantilever_shear_wall`, `other_masonry_shear_wall`, `all_other`); an unknown row or Risk Category raises `ValueError`.
  - **System limitations (Table 12.2-1, §12.2.1)**: `system_limitations(system_type, sdc, hn=None, units=...)` returns a `SystemLimitation` for the eight systems of `SEISMIC_SYSTEM_COEFFICIENTS` (`SYSTEM_HEIGHT_LIMITS`, with the table row and page): `not_applicable` in SDC A (§11.7), `not_limited`, `height_limit` (in ft, compared with $h_n$ given in the model's units), or `not_permitted`. A footnoted entry carries its footnote and clause (e and f: §12.2.5.4; k: §12.2.5.7; l: §12.2.5.6), which may permit more and is not checked. Nothing is refused.
  - **Parameters from the criteria**: `seismic_parameters(criteria, direction, **run_options)` builds the `SeismicParameters` of one horizontal direction from a `struct_core.SeismicCriteria` (site, Risk Category, $I_e$, and that direction's R and $\rho$); only the run options of `SEISMIC_RUN_OPTIONS` may be added. `criteria_system(criteria, direction)` returns the direction's system or raises `ValueError`. `check_rsa_design_scale_factor(criteria, direction, scale_factor, units, *, case_id=None)` verifies that a design-level RSA case uses $g I_e / R$ for that direction (§12.9.1.2) and refuses any different scale factor naming `implies R/I_e = ...`. `SeismicParameters.site_class` is optional: only the §12.8.1.3 $S_{DS}$ cap needs it (item 5).
  - **System keys**: `SEISMIC_SYSTEM_TYPES` lists the accepted keys. `normalize_system_type` lower-cases a key and raises ValueError for anything else, and the agent tools reject unknown systems.
  - **System coefficients and stability**: `seismic_system_coefficients` ($R$, $\Omega_0$, $C_d$ from Table 12.2-1 for RC special, intermediate and ordinary moment frames); `allowable_story_drift(story_height, risk_category, structure_type, system_type, seismic_design_category, redundancy_factor)` (Table 12.12-1 row `structure_type`, divided by $\rho$ for moment frames in SDC D–F per §12.12.1.1; every argument is required, the SDC may be None); `stability_coefficient` ($\theta = P_x \Delta_{xe} / (V_x h_{sx})$, Eq. 12.8-18) and `max_stability_coefficient` ($\theta_{max} = 0.5/(\beta C_d) \le 0.25$, Eq. 12.8-19, not less than 0.10).
- **ASCE 7-22 Snow & Roof Live Loads**:
  - Chapter 7 roof snow load $p_f = 0.7 C_e C_t p_g$ (Eq. 7.3-1; ASCE 7-22 snow loads are strength-level, so there is no $I_s$), with the low-slope minimum $p_m = \min(p_g, p_{m,\max})$ by Risk Category (Table 7.3-4: 25/30/35/40 psf).
  - `calculate_thermal_factor` computes $C_t$ from Table 7.3-2 (`"unheated"` 1.2, `"freezer"` 1.3, `"greenhouse"` 0.85; p. 61) or Table 7.3-3 for `"heated_unventilated"` roofs (bilinear interpolation in `roof_r_value` and $p_g$, Note a; $C_t = 1.2$ above $R_{\text{roof}} = 50\text{ h}\cdot\text{ft}^2\cdot{}^\circ\text{F/Btu}$ / $8.80\text{ m}^2\cdot\text{K/W}$, Note b; clamped end columns, p. 62). `roof_r_value_unit(units)` returns the table's $R$-value unit (`h·ft²·°F/Btu` for in/ft models, `m²·K/W` for SI).
  - `LoadGenerator.apply_roof_loads` reads `risk_category` from `Project.seismic_criteria` when stored (refusing mismatches), requires `exposure_factor_ce` and either `thermal_condition` (plus `roof_r_value` for `'heated_unventilated'`) or an explicit `thermal_factor_ct` override, and stores the computed $p_f$ and inputs on `LoadCase.snow_record` (`SnowRecord`).
  - Section 4.5 minimum roof live load ($L_r = 20 R_1 R_2$, 12–20 psf).
  - Inputs and results are pressures in the model's pressure unit (kPa, psf, ksf, ...), applied specifically to roof level framing beams.
- **ASCE 7 Wind MWFRS Procedure**:
  - Directional procedure computing velocity pressure $q_z = 0.00256 K_z K_{zt} K_e V^2$ (psf, V in mi/h, Eq. 26.10-1) or $0.613 K_z K_{zt} K_e V^2$ (N/m², V in m/s, Eq. 26.10-1.SI), exposure coefficient $K_z = 2.41 (z/z_g)^{2/\alpha}$ (Table 26.10-1 Note 1, with the Table 26.11-1 constants for Exposure B, C, D), and story lateral forces along $X$ and $Y$.
  - The basic wind speed is read in m/s in a model with SI lengths (m, cm, mm) and in mi/h otherwise: `wind_speed_unit(units)` gives the unit, and `convert_wind_speed(value, from_unit, to_unit)` converts between `'mph'` and `'m/s'`.
  - $K_{zt}$ (§26.8.2), $K_e$ (§26.9), and $L/B$ are required inputs of `WindParameters` (no library default; $K_{zt} \ge 1.0$ by Eq. 26.8-1, $K_e > 0$). $K_d = 0.85$ (Table 26.6-1, MWFRS of buildings) and $G = 0.85$ (§26.11.4, rigid building) are the code values `KD_MWFRS_BUILDINGS` and `GUST_FACTOR_RIGID`, with their sources `KD_SOURCE` and `GUST_FACTOR_SOURCE`.
  - Windward walls use $q_z$ ($C_p = 0.8$); leeward walls use $q_h$ with $C_p$ from $L/B$ (Fig. 27.3-1: −0.5 up to 1, −0.3 at 2, −0.2 from 4, linear between; `leeward_wall_cp`). `LoadGenerator.apply_lateral_wind` computes $L$ (parallel to the wind) and $B$ (normal to it) per direction from the node extents on 3D plans, or with `building_width` (model length unit, required, normal to the frame's plane) on planar frames (refused for 3D models with extent in both horizontal directions). With `direction="both"` on a 3D frame it returns one `StoryWindResult` per direction (`{"X": ..., "Y": ...}`).
  - `StoryWindResult` reports the values used: $K_z$ and $q_z$ per level, $q_h$, $L/B$, the leeward $C_p$, and (from the generator) $L$ and $B$.
- **ASCE 7-22 Factored Load Combinations (Sections 2.3, 2.4, and 12.4)**:
  - Strength (LRFD, Section 2.3.1/2.3.6): $1.4D$; $1.2D + 1.6L + (0.5L_r \text{ or } 0.3S)$; $1.2D + (1.6L_r \text{ or } 1.0S) + (L \text{ or } 0.5W)$; $1.2D + 1.0W + L + (0.5L_r \text{ or } 0.3S)$; $0.9D + 1.0W$; $(1.2 + 0.2 S_{DS}) D + \rho Q_E + L + 0.15S$; $(0.9 - 0.2 S_{DS}) D + \rho Q_E$.
  - Allowable stress (ASD, Section 2.4.1/2.4.5): $D$; $D + L$; $D + (L_r \text{ or } 0.7S)$; $D + 0.75L + 0.75(L_r \text{ or } 0.7S)$; $D + 0.6W$; $D + 0.75L + 0.45W + 0.75(L_r \text{ or } 0.7S)$; $0.6D + 0.6W$; $(1.0 + 0.14 S_{DS})D + 0.7\rho Q_E$; $(1.0 + 0.105 S_{DS})D + 0.525\rho Q_E + 0.75L + 0.1S$; $(0.6 - 0.14 S_{DS})D + 0.7\rho Q_E$.
  - Wind and seismic loads are reversible: every combination containing them is generated for both senses ($\pm W$, $\pm Q_E$), which matters for frames that are not symmetric.
  - Supports seismic overstrength $E_{mh} = \Omega_0 Q_E$ (Section 12.4.3); `omega_0` (Table 12.2-1) is required with `include_overstrength=True`.
  - Enforces SDC B vertical seismic effect exemption ($E_v = 0$ per Section 12.4.2.2 Exception 2(a)).
  - Includes ASCE 7-22 Section 12.5.1.2(a) orthogonal seismic combinations ($1.0 E_X \pm 0.3 E_Y$ and $0.3 E_X \pm 1.0 E_Y$).
  - `LoadGenerator.generate_combinations` reads each pattern's `load_type` and the `direction` (`x` or `y`) of each wind and seismic pattern. It never guesses them from the pattern ID or name: an untyped pattern, or a wind or seismic pattern without a direction, is refused (`check_combination_patterns`).
  - Every combination it creates carries `generated_by="combinations"`. A rerun replaces only those and keeps every other combination of the model (defined by the engineer, imported from SAP2000 or ETABS, or saved before the marker existed). A new combination whose ID equals a kept one, compared without letter case, is refused before the model changes. `generator.combination_merge` (`CombinationMerge`) holds the IDs created, replaced, and kept, and `generator.messages` reports the kept and replaced ones.

---

## Installation

```bash
conda activate structeng
pip install -e struct_load/
```

---

## Quick Start

### 1. High-Level Loading via `LoadGenerator`

```python
from struct_core import Project, StructuralModel
from struct_load import LoadGenerator

# LoadGenerator auto-infers units from project.metadata.units
generator = LoadGenerator()

# Apply Office gravity loads with 5 m tributary width and self-weight
dead_case, live_case = generator.apply_gravity_loads(
    project,
    occupancy="office",
    tributary_width=5.0,
    superimposed_dead=1.5,
    include_self_weight=True,
)

# Apply roof snow and live loads to top floor framing
roof_cases = generator.apply_roof_loads(
    project,
    ground_snow_load=1.5,                # pg in the model pressure unit (here kPa)
    exposure_factor_ce=1.0,              # Ce per ASCE 7-22 Table 7.3-1
    thermal_condition="heated_unventilated",  # Table 7.3-2 / Table 7.3-3 condition (or pass thermal_factor_ct override)
    roof_r_value=5.28,                   # R_roof in m^2*K/W for SI models (or h*ft^2*F/Btu for in/ft models)
    risk_category="II",                  # sets minimum low-slope roof snow load (Table 7.3-4; or read from seismic_criteria)
    tributary_width=5.0,
)

# Apply ASCE 7 seismic ELF lateral loads from Project.seismic_criteria (Section 12.7.2 seismic weight).
# R, Omega_0, Cd, Ie, and site accelerations come from project.seismic_criteria per direction, and each
# generated LoadCase stores a typed LoadCase.elf_record (with criteria_hash). TL is needed only above 4 s.
seismic_cases, elf_res = generator.apply_lateral_seismic(
    project,
    direction="both",
    storage_live_cases=["LIVE_STORAGE"],  # 25% per Section 12.7.2 Item 1
)

# Generate factored ASCE 7-22 LRFD combinations (reads S_DS, per-direction rho/Omega_0, SDC, and E_v policy from Project.seismic_criteria)
combs = generator.generate_combinations(
    project,
    design_method="LRFD",
    orthogonal_seismic=True,
)
print(f"Generated {len(combs)} load combinations.")
```

### 2. Panel `AreaLoad` Tributary Distribution

```python
from struct_core import AreaLoad, LoadCase
from struct_load import distribute_area_loads_to_beams

# Define two-way slab pressure over panel nodes [5, 6, 7, 8]
al = AreaLoad(
    id="SLAB_FLOOR1",
    pressure=3.5,  # kPa
    load_type="live",
    node_ids=[5, 6, 7, 8],
    one_way=False,
)
project.model.load_cases.append(LoadCase(id="Live", area_loads=[al]))

# Distribute area loads into uniform beam line loads:
# - One-way panels: uniform tributary strip load (q * L / 2) on perpendicular beams
# - Two-way panels: equivalent uniform 45-degree yield-line beam loads (moment or shear equivalent)
n_created = distribute_area_loads_to_beams(project.model, target_case_id="Live")
print(f"Distributed into {n_created} beam line loads.")
```

### 3. Materializing Element Self-Weight (`apply_self_weight`)

`apply_self_weight` can be called directly on analysis solver structures (`fem3d.Structure`, `fem2d.Structure`) or schema containers (`StructuralModel`, `Project`):

```python
from struct_load import apply_self_weight

# Option A: Direct solver application (no schema conversion required)
struct.apply_self_weight()      # via method on fem3d/fem2d Structure
# or: apply_self_weight(struct)

# Option B: Schema model application (infers units and direction automatically)
apply_self_weight(project)  # supports in-place and return: project = apply_self_weight(project)
# Frame loads go to DEAD case.element_loads and shell loads to case.shell_loads
# Each stored copy has is_self_weight=True. The pattern retains self_weight_multiplier.
# An explicit multiplier scales both line loads and shell pressures.
apply_self_weight(project, target_case_id="DEAD", self_weight_multiplier=1.2)
```

### 4. Code-Compliant Mass Source & Seismic Diagnostics (ASCE 7-22)

```python
from struct_load import (
    calculate_mass_source,
    create_asce7_mass_source,
    seismic_design_category,
    calculate_accidental_torsion,
    calculate_torsional_amplification,
    calculate_design_story_drift,
    allowable_story_drift,
)

# Determine Seismic Design Category (Section 11.6) from Project.seismic_criteria
sdc = seismic_design_category(project.seismic_criteria)  # e.g. "D"

# ASCE 7-22 Section 12.7.2 mass source from the load type of each pattern
messages = []
ms = create_asce7_mass_source(
    project.model,
    flat_roof_snow_pressure=1.2,  # < 2.16 kPa (45 psf) -> snow left out per Item 4
    messages=messages,            # patterns left out of W, with the reason
)
res = calculate_mass_source(project.model, mass_source=ms)
print(f"Seismic Weight (X/Y): {res.total_seismic_weight}, Center of Mass: {res.center_of_mass}")

# Accidental Torsion & Amplification (Section 12.8.4)
M_ta = calculate_accidental_torsion(fx=120.0, perpendicular_dimension=30.0, ax=1.0)  # 180.0 kN*m
ax_res = calculate_torsional_amplification(delta_max=0.025, delta_avg=0.018)         # ax_res.ax ~= 1.3395

# Story Drift Verification (Section 12.8.6.5, 12.12 & Table 12.12-1)
delta = calculate_design_story_drift(0.045, 0.020, cd=5.5, importance_factor=1.0)       # 0.1375 m
delta_a = allowable_story_drift(3.5, risk_category="II", structure_type="all_other", system_type="rc_smf",
                                seismic_design_category="C", redundancy_factor=1.0)      # 0.020 * 3.5 = 0.07 m
drift_ok = delta <= delta_a                                                             # False
```

---

## Running Tests

```bash
conda activate structeng
pytest struct_load/tests -v
```

---

## Examples Suite

The [`examples/`](examples/) directory contains standalone, runnable scripts demonstrating every capability of `struct_load`:

| Script | Description |
|---|---|
| [`01_asce7_code_lookups.py`](examples/01_asce7_code_lookups.py) | ASCE 7 occupancy live load lookups, partition allowances, live load reduction, flat roof snow, and minimum roof live loads. |
| [`02_tributary_and_area_loads.py`](examples/02_tributary_and_area_loads.py) | 1D tributary strips, 2-way slab 45° yield-line distributions (moment and shear equivalents), and automated `AreaLoad` to beam distribution on a 3D bay. |
| [`03_self_weight_engine.py`](examples/03_self_weight_engine.py) | Section area and linear self-weight calculations in SI and US units, 2D plane frame (-Y) and 3D space frame (-Z) self-weight materialization. |
| [`04_seismic_elf_procedure.py`](examples/04_seismic_elf_procedure.py) | ASCE 7 Section 12.8 Equivalent Lateral Force (ELF) procedure, $T_a$, $C_s$, exact model-derived story seismic weights $W_i$, and story shears. |
| [`05_wind_mwfrs_procedure.py`](examples/05_wind_mwfrs_procedure.py) | ASCE 7 Chapter 27 MWFRS directional wind procedure, velocity pressure $q_z$, exposure coefficient $K_z$ profiles (B, C, D), and story wind forces. |
| [`06_factored_load_combinations.py`](examples/06_factored_load_combinations.py) | ASCE 7 / ACI 318 LRFD and ASD combinations generator, and 3D orthogonal seismic combinations ($1.0E_X \pm 0.3E_Y$ and $0.3E_X \pm 1.0E_Y$). |
| [`07_end_to_end_building_loading.py`](examples/07_end_to_end_building_loading.py) | Complete automated loading pipeline on a 3-story concrete building project using `LoadGenerator`. |
| [`08_mass_source_and_seismic_weight.py`](examples/08_mass_source_and_seismic_weight.py) | Commercial-grade Mass Source evaluation converting $1.0D + 0.25L$ into dynamic mass, Center of Mass $(X_{cm}, Y_{cm}, Z_{cm})$, and story mass distribution. |
| [`run_all.py`](examples/run_all.py) | Master runner executing all examples sequentially. |

To run all examples:
```bash
conda activate structeng
python struct_load/examples/run_all.py
```

---

## Architecture Compliance

- **Inputs**: Reads `struct_core.StructuralModel` (nodes, elements, sections, materials).
- **Outputs**: Produces standard `struct_core.LoadCase` and `struct_core.LoadCombination` objects.
- **No Solver Logic**: Does not solve stiffness matrices or check rebar; strictly handles load determination.
