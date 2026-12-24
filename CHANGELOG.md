# Changelog

All notable changes to `struct_load` are recorded in this file. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[semantic versioning](https://semver.org/). The code of the paper is the git tag `v2.1-paper`.

## [Unreleased]

### Changed — C40f (D26), 24 December 2026 (tests only)

- `superpose_results` of `struct_core` needs the vertical axis.

### Changed — C40b Part 0 (D26), 23 December 2026 (S_1 required)

- `SeismicParameters.s1` is required and stands after `sd1`. `StoryForceResult.s1_bound_evaluated` is removed: Eq. 12.8-7 is always
  evaluated. `seismic_design_category` needs only the site values.

### Added — C37b (D26), 23 December 2026

- `member_local_axes(ni, nj, *, is_2d, roll_angle_deg)` is public: the length and the local axes of a frame member, as
  in `fem3d` and `fem2d`. It was the private `_member_local_axes` of the mass source.
- Tests: `tests/test_member_local_axes.py` (against the rotation matrix of `fem3d`).

### Fixed — C37b review (D26), 23 December 2026 (local axes of members that point straight down)

- `member_local_axes`: local 2 of a member that points down (-Z) is -Y and local 3 is -X, as in `fem3d`. Both had the
  opposite sign, so the load totals that `struct_agent` reports had the wrong direction for loads given in the local
  axes of such a column. The analysis and the masses were not affected.

### Fixed — C37 Part 0 (D26), 22 December 2026 (C_q of Eq. 12.8-10; numbers change for SI shear wall buildings)

- `approximate_fundamental_period`: C_q = 0.0019 with h_n in feet for every unit system. ASCE 7-22 §12.8.2.1 prints
  C_q = 0.0019 ft (0.00058 m), but the equation needs 0.0019 s/ft (0.0062 s/m). With the printed SI value, T_a of a
  shear wall building with a stated C_w was 10.7 times too short in SI models, which gave a larger C_s where Eq. 12.8-3
  governs. Models in feet or inches do not change.
- Tests: `tests/test_elf_unrounded.py` (the same T_a in kN, m and kip, ft to 1e-12, and 0.95 s worked by hand) and the
  shear wall value in `tests/test_codes.py`.

### Fixed — C36b, 22 December 2026 (no rounding inside the ELF and wind calculations; numbers change)

- `codes/asce7_seismic.py`: T_a, C_u, C_s, k, C_vx, V, the story forces and the story shears keep full precision. Before,
  T_a was rounded to 0.001 s, C_s to 4 decimals, and V and the forces to 3 decimals of the model's force unit, so that
  V/W depended on the unit system. Near the least C_s of 0.01 (Eq. 12.8-6) the error of V was up to 0.5 %.
- The rounding difference is no longer added to the top story. The story forces add up to V by Eqs. 12.8-12 and 12.8-13.
- `generator.py`: the generated seismic and wind point loads and the story weights are not rounded.
- T_a uses the customary C_t of Table 12.8-2 with h_n in feet for every unit system. The SI values of the table are
  rounded equivalents, so the same building had two periods (concrete moment frames in SI: T_a changes by +0.03 %).
- Tests: `tests/test_elf_unrounded.py` (a five-story building worked by hand, C_u between the rows of Table 12.8-1, the
  same building in kN, m and kip, ft to 1e-9, and wind loads). Expected values of the other tests are worked by hand
  without rounding; the baseline `equal_mass_baseline.json` is unchanged, and its test works the ELF by hand.

### Changed — D27 S3b, 22 December 2026 (generator outputs, design preferences, axis casing; schema stays 3.0.0)

- `apply_floor_load_to_frame` returns `FloorLoadDistribution` (`pattern`, `loaded_floor_area`, `unloaded_beams`);
  the pattern holds no output. `LoadGenerator.apply_gravity_loads` keeps reporting `loaded_floor_area` and
  `unloaded_beams` of the live pattern as generator attributes, and no longer writes them onto the dead pattern.
- `apply_lateral_seismic` writes an `ElfRecord` with the definition only; the run values stay in the returned
  `StoryForceResult`. `build_eccentric_seismic_case` stores the applied A_x on the eccentric pattern
  (`LoadPattern.ax_by_diaphragm`); the torsional irregularity screen reads `LoadPattern.ax_amplified`.
- `generate_combinations` calls struct_core's `check_pattern_and_case_ids` instead of its own copy of the rule.
  `check_combination_patterns` and `undirected_lateral_patterns` are removed: the `LoadPattern` schema refuses a
  wind or seismic pattern without a direction.
- Diaphragm axes read in lower case (`'z'`) in the generator, the torsion screen and the mass source summary;
  `vertical_axis` is no longer lower-cased on read.
- Tests: `tests/test_d27_s3b_outputs.py`; tests updated (`FloorLoadDistribution.pattern`, lower-case axes, directions
  on lateral patterns, run values from the `StoryForceResult`). `tests/fixtures/equal_mass_baseline.json` regenerated
  by `scratch/d27s3b/baseline.py` (`ECC_LAT`, with forces on X and Y, is an `other` pattern).

### Changed — D27 S3a, 21 December 2026 (seismic parameters and spectrum functions; schema stays 3.0.0)

- `seismic_parameters(parameters, **run_options)` builds `SeismicParameters` from a seismic definition's
  `struct_core.SeismicDesignParameters` (an ELF pattern's `ElfInputs.parameters`, a response spectrum design
  block); it no longer takes `SeismicCriteria` and a direction. `apply_sds_cap` is no longer a run option of it,
  since a definition holds no site class (the §12.8.1.3 cap stays on `SeismicParameters`).
- `LoadGenerator.apply_lateral_seismic(model_or_project, *, parameters, ...)` takes the parameters of each
  direction (`{"x": SeismicDesignParameters, ...}`, required) and never reads `Project.seismic_criteria`. The ELF
  records it writes hold no R, Ω_0, C_d or criteria hash. The silent fallback to the `all_other` row of Table 12.8-2
  for a missing system is gone: the system is a required parameter.
- `check_rsa_design_scale_factor` is removed: the scale of a design-level case follows from its own design block
  (§12.9.1.2). `generate_combinations` detects a design-level response spectrum case by its design block.
- Examples `04_seismic_elf_procedure.py` and `07_end_to_end_building_loading.py` fill the parameters from the
  criteria with `struct_core.seismic_parameters_from_criteria`; README and tests follow; the
  `equal_mass_baseline.json` fixture is regenerated.

### Changed — D27 S2, 21 December 2026 (names and closed sets; schema stays 3.0.0)

- New names throughout (`LoadPattern`, `model.load_patterns`, `CombinationFactor.case_id`,
  `MassSourceFactor.pattern_id`). The pattern lists of `create_asce7_mass_source` are `dead_pattern_ids`,
  `storage_live_pattern_ids`, `general_live_pattern_ids`, `snow_pattern_ids`, `partition_pattern_ids`,
  `equipment_pattern_ids`, `roof_garden_pattern_ids`, and `fluid_pattern_ids`; `calculate_self_weight` takes
  `pattern_id`.
- Lower-case directions: the ELF and wind generators take `'x'`, `'y'` or `'both'` and key their results, story
  weights, and periods by `'x'` and `'y'`; mass source results (`total_mass`, `total_seismic_weight`,
  `story_weights`, `story_masses`) are keyed `'x'`, `'y'`, `'z'`. Pattern IDs keep their suffixes (`EQ_X`, `Wind_Y`).
  Accidental torsion reads `'x'` or `'y'` only (no signed directions).
- Removed with the required load type: `untyped_patterns`, `lateral_axis`, the untyped refusals of the combination
  generator and the §12.7.2 mass source, and the load type guessed from a pattern ID in `apply_floor_load_to_frame`,
  which now requires `load_type`.
- Unit conversion targets use `parse_units`.
- Tests and the `equal_mass_baseline.json` fixture (rebuilt by `scratch/d27s2/baseline.py`) use the new names.

### Changed — D27 S1, 21 December 2026 (schema 3.0.0)

- Self-weight, mass source and generator functions take units from the project. A bare model needs `units=`.
- The seismic weight needs a named mass source or the stated §12.7.2 selection.
- Area loads are read from load patterns only (`StructuralModel.area_loads` is removed).
- A response spectrum run uses the mass source of its modal case.
- `tests/fixtures/equal_mass_baseline.json` holds rebuilt 3.0.0 projects. The expected results are unchanged.
- The examples use the new API.

### Added — C32, 20 December 2026 (D25 stage 2)

- Exported `STRENGTH_ENVELOPE_ID = "ENV_STRENGTH"` from `struct_load.engine.generated_combinations` and `struct_load` (C32 correction B4).
- `LoadGenerator.generate_combinations` appends `STRENGTH_ENVELOPE_ID` (`combination_type="envelope"`, `kind="strength"`, `method="LRFD"`, `generated_by=COMBINATION_GENERATOR`) for LRFD when strength `linear_add` combinations are generated (omitted for ASD). Tests: `tests/test_c32.py`.
- **C32 correction (B3):** Removed removed `analysis_case_id="ENV"` kwargs from `DesignResult(...)` in `tests/test_accidental_torsion.py` (lines 799, 820, 891, 912) and updated the line 934 generated combination count from 65 to 66 (65 `linear_add` + `STRENGTH_ENVELOPE_ID`).

### Changed
- **C29, 19 December 2026 (Decision D23 part 1).** `LoadGenerator.generate_combinations` detects
  design-level horizontal `ResponseSpectrumAnalysis` cases in `model.analysis_cases` and emits visible
  ASCE 7-22 §§2.3.6 / 2.4.5 and §12.5.1.2(a) 100–30 RSA combinations directly inside
  `model.load_combinations` (tagged `generated_by="combinations"`, explicit RSA case IDs via shared
  `generate_asce7_seismic_combinations` / `_append_seismic_combinations`, keeping ELF combinations without
  collisions, refusing RSA IDs colliding with static pattern IDs). `patterns_outside_combinations`
  handles RSA references cleanly (static patterns referenced alongside RSA IDs count as covered; RSA IDs
  are never misreported as missing load patterns). Test: `tests/test_rsa_combinations.py`.
- **C28, 19 December 2026.** Self-weight, member mass and shear flexibility for load-to-mass conversion now use
  the product of section and frame factors. Tests check line weight and total mass independently.
- **Combination coverage (C26, 18 December 2026).** Generate fluid terms for strength and ASD
  combinations under ASCE 7-22 §§2.3.1, 2.3.6, 2.4.1 and 2.4.5. The vertical seismic effect
  applies to D alone. Refuse soil, temperature and other patterns by ID before replacing any
  combinations. Report partition weight as mass only. Expose `patterns_outside_combinations`
  and the same loaded-pattern test used by the service check.
- **Combination terms (C22, 18 December 2026).** Exposed the generator's inline classification as
  `combination_term(lc)` for design and analysis. Generated combinations are unchanged.
- **Generator targets (C17, D20, 17 December 2026).** Gravity, roof, ELF, wind and area distribution accept existing_loads. Replace reports deletions by pattern and kind. Add retains other loads, refuses duplicate self-weight and refreshes only the generator’s own loads.
- **Self-weight multiplier (C16, 17 December 2026).** Scale frame and shell self-weight by the pattern multiplier. Gravity generation keeps the multiplier and marks the stored copies. With element mass off, each source factor applies to all assigned gravity loads and the pattern multiplier. With element mass on, both forms of self-weight are excluded from the listed loads.
- **A dead pattern that carries only the self-weight is not listed in the §12.7.2 source (core step C15a, decision
  D17, 15 December 2026).** With element mass, `create_asce7_mass_source` leaves out a dead-type pattern selected by its
  load type when it carries member self-weight (the `include_self_weight` flag or `is_self_weight` loads) and no other
  load that becomes mass: its mass is the element self-mass, and listing it would count the self-weight twice in
  SAP2000 and ETABS (CSI Analysis Reference Manual §17.21.1). The mass is unchanged (`calculate_mass_source` already
  skipped those loads). It is reported among the patterns left out of W. A dead pattern named in
  `dead_load_case_ids`, or a source without element mass, lists it as before. Test:
  `tests/test_asce7_mass_source_by_type.py` (`test_self_weight_pattern_created_by_apply_self_weight_is_dead`).

### Added
- **The superimposed dead load in its own pattern, and the mixed dead patterns (C15a, D17).**
  `LoadGenerator.apply_gravity_loads(super_dead_case_id=...)` puts the superimposed dead load in a pattern of load
  type `super_dead` (`self.super_dead_case`), and the dead pattern then holds the self-weight alone; None keeps both
  in the dead pattern. A `super_dead` target may name an existing `dead` pattern (`target_patterns._ACCEPTED_TYPES`).
  `self_weight_only_pattern` and `mixed_self_weight_patterns` (exported) name the dead-type patterns that carry the
  self-weight alone, and those that carry it with other mass loads; `engine/self_weight.carries_other_mass_loads`.
  Tests: `tests/test_asce7_mass_source_by_type.py`.

### Changed
- **Test fixture alignment for dimensionless `ResponseSpectrumAnalysis.spectrum_scale` (decision D14, 13 December 2026).** Updated `tests/test_rsa_accidental_torsion.py` from stored `scale_factor` to `spectrum_scale`; `check_rsa_design_scale_factor` (`codes/asce7_seismic_criteria.py`) remains for ad hoc scale-factor validation.

- **Refusal messages point to `set_load_pattern_types` and current studio menus (ROADMAP §2 P1, 13 December 2026).**
  `engine/generated_combinations.py` (`_SET_PATTERN`, `_REMOVE_COMBINATION`) and `engine/mass_source.py` (C6 untyped-pattern refusal): replaced the studio-only wording and old `Model > Load Patterns…` / `Model > Load Combinations…` paths with `"Set them with set_load_pattern_types (in the studio: Loads → Load Patterns…; Set Load Types for patterns read from a file)."` and `"Loads → Combinations → Define…"`. Tests: `tests/test_generated_combinations.py`, `tests/test_asce7_mass_source_by_type.py`.

### Added
- **ELF story forces without load patterns, and the C_s of Eq. 12.8-7 (studio Phase 3 step C9, 14 December 2026).**
  - `generator.py` (exported at the package root): `calculate_elf_story_forces(model, params_by_direction, *, units, stories=None, base_elevation=None, mass_source=None, story_weights=None, custom_period=None, ...)` returns `ElfStoryForces` (the `StoryForceResult` of each direction, the stories, the base elevation, and the mass source result) without writing load patterns. `apply_elf_seismic_loads` now calls it, so the ELF and the response spectrum scaling of ASCE 7-22 §12.9.1.4 share one computation of W (story weights above the base) and h_n (top story above the base, `resolve_base_elevation`). Its input checks are split into `_validate_elf_directions`, `_validate_elf_options`, and `_elf_geometry`, with the same messages and order. ELF results are unchanged.
  - `codes/asce7_seismic.py` (exported at the package root): `minimum_cs_eq_12_8_7(params)` returns C_s = 0.5 S_1/(R/I_e) of Eq. 12.8-7 where S_1 >= 0.6, else None. `calculate_seismic_response_coefficient` uses it for its lower bound (results unchanged).
  - Tests: `tests/test_elf_story_forces.py`.
- **M6 review public exports and resolved load-result records (12 December 2026).**
  - `codes/asce7_tables.py` (exported at package root and `codes`): `OCCUPANCY_LIVE_LOADS` read-only `MappingProxyType` over the 13 ASCE 7-22 Table 4.3-1 occupancies (single source of truth for `struct_agent` and `struct_gui`).
  - `codes/asce7_snow.py` (exported at package root and `codes`): `MinimumSnowLoadResult`, `RoofLiveLoadResult`, and `calculate_minimum_roof_snow_load(pg, *, units, ce, ct, risk_category)` exposing ASCE 7-22 Table 7.3-4 `p_m` and whether `p_m` governs over `0.7 Ce Ct pg`; `calculate_flat_roof_snow_load` now delegates to `calculate_minimum_roof_snow_load`.
  - `generator.py` (exported at package root): `GravityLiveLoadResult` and `PartitionWeightResult` returned by `_seismic_partition_pressure` and stored on `LoadGenerator` (`gravity_live_load`, `gravity_partition_weight`, `snow_minimum_result`, `roof_live_result`). Tests: `tests/test_m6_review_exports.py`.
- **Planar wind width `building_width` (ROADMAP §2 P2 item 1, 12 December 2026).** `engine/geometry.py`: new public `horizontal_plan_extents` and `is_planar_model`; `wind_plan_dimensions(..., building_width=None)` and `LoadGenerator.apply_lateral_wind(..., building_width=None)` accept `building_width` (model length unit, normal to the frame's plane) for planar models (2D frames and planar 3D frames), refuse missing/non-positive `building_width` on planar models, and refuse `building_width` on 3D models with plan extent in both horizontal directions. Tests: `tests/test_wind_directional.py`.
- **Area-load `generated_by="area"` and distribution report (ROADMAP §2, studio Phase 2 step C4, 12 December 2026).** `engine/tributary.py`: new `AreaLoadDistribution` (exported) and `distribute_area_loads_with_report`; `distribute_area_loads_to_beams` and `LoadGenerator.distribute_area_loads` validate all target patterns upfront via `check_area_target_patterns` (refusing manual or other-generator loads while allowing the pattern's own `area_loads`), mark created beam loads with `generated_by="area"`, replace prior `'area'` loads instead of appending on reruns, and record `LoadGenerator.area_load_distribution` (`created`, `replaced`, `pattern_ids`). Removed the dead `use_equivalent_uniform` argument from `distribute_area_loads_with_report`, `distribute_area_loads_to_beams`, and `LoadGenerator.distribute_area_loads`, and documented the distributions produced (uniform tributary strips `q * L / 2` for one-way panels; equivalent uniform 45° yield-line loads for two-way panels matching `design_action`). Tests: `tests/test_panel_tributary.py`, `tests/test_m6_review_exports.py`.

### Changed
- **Roof snow `C_t` computation, `SnowRecord`, `seismic_criteria.risk_category`, `p_f` tracking in §12.7.2 W, and mass source units (C4 & C4 review, 12 December 2026).**
  - `codes/asce7_snow.py` (exported from `struct_load`): added `ROOF_THERMAL_CONDITIONS`, `roof_r_value_unit`, `ThermalFactorResult`, and `calculate_thermal_factor` implementing ASCE 7-22 Table 7.3-2 (`"unheated"` = `1.2`, `"freezer"` = `1.3`, `"greenhouse"` = `0.85`, p. 61) and Table 7.3-3 (heated unventilated roofs by `roof_r_value` and `p_g` with bilinear interpolation per Note a, `1.2` for `R_roof > 50 h·ft²·°F/Btu` / `8.80 m²·K/W` per Note b, and clamped end `p_g` columns, p. 62).
  - `LoadGenerator.apply_roof_loads`: removes silent `1.0`/`"II"` defaults from `exposure_factor_ce`, `thermal_factor_ct`, and `risk_category`; reads `Project.seismic_criteria.risk_category` when stored (refusing a conflicting stated `risk_category`, requiring one when neither exists); requires `exposure_factor_ce`; and computes `C_t` via `thermal_condition` (+ `roof_r_value` in model units for `'heated_unventilated'`) or accepts an explicit `thermal_factor_ct` override (refusing both together or neither when snow is loaded). Stores `thermal_condition`, `roof_r_value`, `thermal_factor_ct`, and `p_f` in `SnowCase.snow_record` (`SnowRecord`), and records `self.snow_thermal_result` (`ThermalFactorResult`). Example `07_end_to_end_building_loading.py` and roof tests updated.
  - `engine/mass_source.py` (`create_asce7_mass_source`): removes the silent `"kN, m"` fallback for missing/unknown units (raises `ValueError`) and removes the `0.0` literal default of `flat_roof_snow_pressure` (`Optional[float] = None`). When snow patterns enter W and `flat_roof_snow_pressure` is omitted, reads `p_f` from their `SnowRecord` (largest when several, reported in `messages`), and refuses snow patterns without a record. Stated `flat_roof_snow_pressure` is also reported in `messages`.
  - `generator.py`: removes `0.0` defaults/fallbacks for `flat_roof_snow_pressure` on `apply_elf_seismic_loads`, `calculate_model_seismic_weight`, and `apply_lateral_seismic`.
  Tests: `tests/test_snow_roof.py`, `tests/test_asce7_mass_source_by_type.py`, `tests/test_target_patterns.py`.
- **Wind inputs stated and reported (ROADMAP §2 P1 "The lateral tool schemas lack inputs", user decisions of 12
  December 2026).** `codes/asce7_wind.py`: `WindParameters` requires `kzt` (§26.8.2), `ke` (§26.9), and `l_over_b`
  (before: 1.0 each by default, unreported). `K_d` = 0.85 (Table 26.6-1) and G = 0.85 (§26.11.1, §26.11.4, rigid
  building) are the named code values `KD_MWFRS_BUILDINGS` and `GUST_FACTOR_RIGID`, with their sources. New
  `wind_speed_unit(units)` (m/s with SI lengths, mph otherwise: the unit of Eq. 26.10-1 or 26.10-1.SI that
  `calculate_wind_forces` reads) and `convert_wind_speed`. `calculate_wind_forces` refuses V <= 0, K_zt < 1.0 (Eq.
  26.8-1), K_e <= 0, and list lengths that differ from the stories. `StoryWindResult` reports K_z and q_z per level,
  q_h, L/B, the leeward C_p, and (from the generator) L and B. `leeward_wall_cp` refuses an L/B that is not positive.
- **`LoadGenerator.apply_lateral_wind` computes L/B per direction.** L (parallel to the wind) and B (normal to it) are
  the plan extents of the model's nodes (`engine/geometry.py` `wind_plan_dimensions`); before, every direction used
  L/B = 1.0 (leeward C_p -0.5). A model without plan extent in a direction is refused, so a plane frame (no B) can no
  longer take wind loads. `topographic_factor_kzt` and `ground_elevation_factor_ke` are required arguments. With
  `direction="both"` the method returns one `StoryWindResult` per direction (`{"X": ..., "Y": ...}`), as
  `apply_lateral_seismic` does. Examples 05 and 07 follow (05 now loads a two-frame 3D model).
- **The ELF seismic weight reads only the mass source it is given (ROADMAP §2, studio Phase 2 step C2, 12 December
  2026).** `generator.py` `_resolve_elf_weights` and `_resolve_diaphragm_masses`: `mass_source=None` now builds the
  automatic ASCE 7-22 §12.7.2 source from the load types and the pattern lists. Before, it read the model's active
  mass source, which a modal, RSA, or time-history run of the agent attaches, so the same ELF call gave another W
  after such a run. A given mass source that yields zero W in a direction is refused with its ID. Before, the
  generator switched to the automatic source without a message.
- **Eccentric ELF patterns do not copy the generation inputs (C2/C3).** `codes/asce7_torsion.py`
  `build_eccentric_seismic_case` sets `ElfRecord.inputs` to None on the copy of the centered record. The inputs stay
  on the centered pattern, from which the eccentric ones are rebuilt.
- The refusal text of the combination generator names `apply_seismic_loads` and `apply_wind_loads` instead of
  `apply_lateral_loads` (`engine/generated_combinations.py`).
  Tests: `tests/test_elf_mass_source_rule.py`. Tests that relied on the active mass source now pass it explicitly
  (`tests/test_accidental_torsion.py`, `tests/test_equal_mass_baseline.py`).

### Fixed
- **The automatic §12.7.2 mass source picked patterns by name (ROADMAP §2 P1, step C6 before studio Phase 2 M4, 12 December 2026).** `create_asce7_mass_source`
  sorted the patterns it was not given by substrings of their IDs ("dead", "sw", "sdl"; "part"; "stor"; "snow";
  "equip"; "garden"). Dead patterns `DL` and `WALL` were left out of W, and a live pattern `Apartment` got 1.0 as a
  partition. It sets the ELF seismic weight when no mass source is given (`generator.py`), the agent's default modal
  mass source, and `define_mass_source(asce7_auto=True)`. It now reads `LoadCase.load_type` only (ASCE 7-22
  §12.7.2): dead and super_dead 1.0; storage_live 0.25 (item 1); partition 1.0 (item 2); snow 0.15 where p_f
  exceeds 45 psf (item 4, unchanged); fluid 1.0 (item 6, new; `fluid_case_ids`); live 0 (not part of W).
  Equipment (item 3) and roof gardens (item 5) have no load type and come only from the IDs given.
  - A category given as IDs uses exactly those, and a pattern named in a list is not selected again by its type.
  - Refused, before anything is built: an ID that names no pattern (before, it was stored and
    `calculate_mass_source` skipped it without a message); an ID given twice (counted twice before); a pattern
    without a `load_type` that no list names (left out without a message before).
  - New `messages` argument: each pattern left out of W is reported with the reason (general live; roof_live, wind,
    seismic, temperature, soil, other; snow at p_f <= 45 psf; a typed pattern a given list leaves out). The ELF
    paths (`_resolve_elf_weights`, `_resolve_diaphragm_masses`, `calculate_model_seismic_weight`) pass
    `LoadGenerator.messages`.
  - Member self-weight is counted once, as before: element mass from density with `include_element_mass=True`,
    and `calculate_mass_source` skips the `is_self_weight` loads of the dead patterns.
  - `calculate_self_weight` types its pattern `dead`, so the `DEAD` pattern that `apply_self_weight` creates
    without a target is part of W (it had no load type).
  Tests: `tests/test_asce7_mass_source_by_type.py`; `tests/test_mass_source.py` types its patterns. Examples 04 and
  08 type their patterns, and example 08 and the README select by type (the README snippet passed
  `storage_live_factor`, which never existed).
- **Combination generation deleted manual combinations (ROADMAP §2 P1, step C5 of studio Phase 2, 11 December 2026).** `LoadGenerator.generate_combinations` ended with
  `model.load_combinations = combs`, so every combination the engineer defined or imported was removed without a
  message. New module `engine/generated_combinations.py`:
  - `generate_asce7_combinations` marks every combination it creates `generated_by="combinations"`
    (`COMBINATION_GENERATOR`).
  - `merge_generated_combinations` replaces only the marked combinations of an earlier run and keeps every
    unmarked one. A new ID equal to a kept one, compared without letter case as the generators match pattern IDs,
    is refused before the model changes; the message lists the IDs and says how to delete or rename them (studio
    *Model → Load Combinations…*; the agent has no tool for it). An unmarked combination is never taken for a
    generated one from its ID or factors, so a project saved before the marker is refused on a clash too.
  - `LoadGenerator.combination_merge` (`CombinationMerge`: `created`, `replaced`, `kept`) holds the IDs of the
    latest run, and `messages` reports the kept and replaced combinations.
- **No load type or direction guesses in combination generation (ROADMAP §2 P1, step C5 of studio Phase 2, 11 December 2026).** `generate_combinations` classified an
  untyped pattern by its ID or name (`classify_load_case`) and took a wind or seismic pattern without a direction
  for Y when its ID held `_y` or ended in `y` (an eccentric one from its eccentricity axis). It now reads
  `load_type` and `direction` only; `untyped_patterns` and `undirected_lateral_patterns` (exported) return the IDs of the patterns without them, and
  `check_combination_patterns` (exported) refuses an untyped pattern, or a wind
  or seismic pattern without `x` or `y`, before anything changes, and names each pattern and where to set it.
  `classify_load_case(allow_unknown=True)` stays as a suggestion for the user (studio Load Patterns dialog).
  Tests: `tests/test_generated_combinations.py`; `tests/test_generator.py` types its patterns.
- **Floor line loads rounded to 4 decimals of the model unit (ROADMAP §1c, 11 December 2026).**
  `engine/tributary.py` rounded every `DistributedLoad` of `apply_floor_load_to_frame` and
  `distribute_area_loads_to_beams`, the three values of `distribute_two_way_slab`, and `LoadCase.loaded_floor_area`
  to 4 decimals. The error depended on the unit. In a kip-in model, 10 psf on a 10 ft width (0.0083333 kip/in)
  became 0.0083 (0.4% low), and 1 psf on a 5 ft width (4.1667e-4 kip/in) became 0.0004 (4% low). These values now
  keep full precision.
  - Beam lines were found by rounding plan coordinates to 2 decimals (two-way panels) or 4 decimals (one-way
    strips). Spans were then taken from the rounded coordinates: a 20 ft x 24 ft panel in metres
    (6.096 m x 7.3152 m) was loaded as 6.10 m x 7.32 m. Two coordinates on either side of a rounding boundary fell
    on different lines. A one-way beam line whose two segments had mid-points 5.000049 m and 5.000051 m gave the
    second segment 0.0001 kN/m instead of 7.5 kN/m. A panel with corners at y = 5.00499 m and 5.00501 m was
    reported as not closed. Coordinates are now grouped within the existing `tolerance` argument (model length
    unit), and spans use the grouped coordinates without rounding.
  - The grouping helper of the diaphragm check moved from `codes/asce7_diaphragm.py` (`_cluster_coords`,
    `_coord_index`) to `engine/geometry.py` as `cluster_coordinates(values, tolerance)` and
    `coordinate_index(value, grid, tolerance)`, with the tolerance required. The diaphragm check passes its
    tolerance of 1e-4 explicitly, so its results are unchanged.
  - `distribute_area_loads_to_beams` skipped a line load with `abs(w_line) <= 1e-6` in the model unit, without a
    message. In kip-in, 0.001 psf on a 20 ft x 25 ft two-way panel gives about 6e-7 kip/in, and all four beams got
    no load. Only a line load of exactly zero is now skipped (a beam parallel to a one-way span, or a zero span).
  - Tests in `tests/test_tributary_precision.py`; `README.md` updated.
- **Partition weight below the ASCE 7-22 minimum (ROADMAP §1c, 10 December 2026).** `LoadGenerator.apply_gravity_loads`
  used a given `partition_weight` as given, so a value below 10 psf lowered the effective seismic weight W below the
  minimum of ASCE 7-22 §12.7.2 item 2 (p. 123). Item 2 applies where provision for partitions is made or is
  required by §4.3.2 (p. 13). A given `partition_weight` > 0 is a provision made, for every occupancy and also with
  `custom_live_load`. §4.3.2 requires one for an occupancy with the table's partition allowance (`office`) whose
  specified live load (Table 4.3-1, without the partition allowance, or `custom_live_load`) is below 80 psf
  (3.83 kPa, the §4.3.2 Exception). Where item 2
  applies, the partition case carries the greater of `partition_weight` and the minimum, and the minimum when
  `partition_weight` is omitted or 0. `messages` (reset at the start of the call) reports when the minimum is used,
  with the clause, the reason, and both values. Elsewhere no partition case is made. Before, an office with a
  `custom_live_load` got no partition case unless `partition_weight` was given. A negative `partition_weight` is
  refused with `ValueError`. The floor live load is unchanged.
  - Added `SEISMIC_PARTITION_MIN_PSF` (10.0), `SEISMIC_PARTITION_MIN_KPA` (0.48),
    `minimum_seismic_partition_weight(units)`, `PARTITION_EXCEPTION_LIVE_PSF` (80.0),
    `PARTITION_EXCEPTION_LIVE_KPA` (3.83), and `partition_exception_live_load(units)` to `codes/asce7_tables.py`,
    exported from `struct_load` and `struct_load.codes`. They replace the literals in `generator.py`. The unit-family conversion of tabulated
    pressures (psf for US customary units, kPa for SI) is one helper, `_tabulated_pressure`, which
    `get_occupancy_live_load` also uses.
  - The rule is in `_seismic_partition_pressure` (`generator.py`). Tests in `tests/test_partition_minimum.py`;
    `README.md` updated.

### Added
- **Span-to-depth ratio of each floor in the §12.3.1.2 checker (studio Phase 2 step C1, 11 December 2026).**
  `RigidDiaphragmEligibility.floor_span_to_depth` (and `to_dict()`) gives the ratio of each elevated floor by floor
  name (story name, or `Level_i`), None for zero plan width or depth; `max_span_to_depth` and the conditions are
  unchanged. `struct_agent`'s `define_rigid_diaphragms` reports it per story. Test in `tests/test_diaphragms.py`.
- **`elevated_floors` is public (C1 review, 11 December 2026).** The floor grouping of the §12.3.1.2 checker
  (`codes/asce7_diaphragm.py`, was `_elevated_floors`) is exported from `struct_load` next to
  `check_rigid_diaphragm_eligibility`, because `struct_agent`'s `define_rigid_diaphragms` uses it. Renamed at
  every call site; no alias. Behaviour unchanged.

- **Response spectrum scale factor check (`struct_core/SEISMIC_PARAMETERS_PLAN.md` M3, 6 December 2026):**
  - Added and exported `check_rsa_design_scale_factor(criteria, direction, scale_factor, units, *, case_id=None)` (`codes/asce7_seismic_criteria.py`): verifies `scale_factor == g * I_e / R` for that direction's `SeismicSystem` (ASCE 7-22 §12.9.1.2) and raises `ValueError` naming the implied `R/I_e` when a design-level RSA case uses a different scale factor. Updated `README.md`, `tests/fixtures/equal_mass_baseline.json`, `tests/test_rsa_accidental_torsion.py`, and `tests/test_seismic_criteria.py`.

### Changed
- **Complete dependency declarations**, found by an AST scan of the package's imports (`struct_agent/MCP_PLAN.md` §6,
  M5a; 10 December 2026): `pyproject.toml` also declares `fem2d` and `fem3d`, which `engine/self_weight.py` imports
  for the loads it returns to the solvers. No code changed.
- **Combinations and torsion read `Project.seismic_criteria` per direction (`struct_core/SEISMIC_PARAMETERS_PLAN.md` M2b, 5 December 2026):**
  - `generate_asce7_combinations` (`codes/asce7_combinations.py`): removed the `rho = 1.0` default (`rho` and `omega_0` accept scalar or per-direction mappings and are required for seismic combinations), added `vertical_seismic_effect: Optional[Literal["asce7", "omit"]] = None`, refused missing `S_DS` unless SDC B (ASCE 7-22 §12.4.2.2 Exception 2(a), p. 122) or `vertical_seismic_effect='omit'` (engineer's statement outside §12.4.2.2), refused `'omit'` when `S_DS` is given, and fixed 100-30 citations to ASCE 7-22 §12.5.1.2(a) (p. 122).
  - Exported `EV_OMITTED_MESSAGE` and `EV_SDC_B_MESSAGE` from `struct_load` and `struct_load.codes`.
  - `LoadGenerator.generate_combinations` (`generator.py`): removed `sds`, `rho`, `omega_0`, and `seismic_design_category` parameters and the M2a `rho == 1.0` / `first_sys` bridge; seismic combinations now read `S_DS`, per-direction `rho`, per-direction `Omega_0`, SDC, and `vertical_seismic_effect` from `Project.seismic_criteria` and record E_v policy notes in `messages`.
  - `evaluate_torsional_irregularity` (`codes/asce7_torsion.py`): replaced the `first_sys` pick with per-direction `rho` checking for §12.3.4.2.1 (both directions >= 1.3) and §12.3.4.2.
  - `seismic_parameters` (`codes/asce7_seismic_criteria.py`) refuses criteria directions without a seismic force-resisting system; `allowable_story_drift` (`codes/asce7_seismic.py`) accepts `system_type: Optional[str]` (refusing `None` in SDC D–F when `rho > 1.0`).
  - Updated `examples/06_factored_load_combinations.py`, `README.md`, and `tests/` (adding M2b hand-calculation combination and torsion tests in `tests/test_seismic_criteria.py`).
- **ELF reads `Project.seismic_criteria` per direction (`struct_core/SEISMIC_PARAMETERS_PLAN.md` M2a, 5 December 2026):**
  - `LoadGenerator.apply_lateral_seismic` no longer accepts a `params: SeismicParameters` argument or bare
    `StructuralModel` instances for seismic work: it reads `Project.seismic_criteria` per direction (refusing bare
    models or unset criteria/site naming `set_seismic_criteria`), removed the literal fallbacks (`r_factor or 8.0`,
    `importance_factor or 1.0`, `site_class or "D"`, `system_type or "rc_smf"`, `method or 2`), and writes typed
    `LoadCase.elf_record` (`ElfRecord` with `criteria_hash`).
  - Removed `determine_seismic_design_category` (`codes/asce7_seismic.py` and package export) and moved every
    caller to `seismic_design_category(criteria)`; `_sdc_from_tables` now requires `s1`.
  - `seismic_design_category` and `seismic_parameters` (`codes/asce7_seismic_criteria.py`) refuse `criteria.site is None`
    naming `site.sds`, `site.sd1`, and `set_seismic_criteria`.
  - `LoadGenerator.generate_combinations` reads `project.seismic_criteria` instead of `project.seismic_basis`, and
    `codes/asce7_torsion.py` (`build_eccentric_seismic_cases`, `evaluate_torsional_irregularity`) reads/writes
    `elf_record` and `project.seismic_criteria`.
  - Exported `apply_elf_seismic_loads` from `struct_load` as the single ELF load-generation code path used by both
    `LoadGenerator.apply_lateral_seismic` and `struct_link/backends/csi/auto_seismic_import.py` (no duplicate ELF
    loop or private method calls).
  - Updated `examples/04_seismic_elf_procedure.py`, `examples/07_end_to_end_building_loading.py`, `tests/helpers.py`,
    `tests/fixtures/equal_mass_baseline.json`, and tests (including a 3D SMF-X / IMF-Y ELF hand-calculation test).

### Added
- **Values from the project seismic criteria (`struct_core/SEISMIC_PARAMETERS_PLAN.md` M1, 5 December 2026):** new
  module `codes/asce7_seismic_criteria.py`, exported:
  - `seismic_design_category(criteria)`: ASCE 7-22 §11.6 (p. 108) from a `struct_core.SeismicCriteria`. S_1 is
    required. Without a Risk Category, I_e selects the table column (Table 1.5-2 gives 1.50 to Risk Category IV
    only).
  - `system_limitations(system_type, sdc, hn=None, units=...)` and `SystemLimitation`: the Table 12.2-1 limitation
    and structural height limit (§12.2.1, pp. 111-113) of the eight systems of `SEISMIC_SYSTEM_COEFFICIENTS`
    (`SYSTEM_HEIGHT_LIMITS`, with row and page, checked against the rendered table). Status `not_applicable` in
    SDC A (§11.7), `not_limited`, `height_limit` (ft, compared with h_n in the model's units), or `not_permitted`.
    A footnoted entry carries its footnote and clause (`TABLE_12_2_1_FOOTNOTE_CLAUSES`: e and f §12.2.5.4,
    k §12.2.5.7, l §12.2.5.6), reported and not decided.
  - `criteria_system(criteria, direction)` and `seismic_parameters(criteria, direction, **run_options)`: the system
    of one direction and its `SeismicParameters`, with every seismic value from the criteria. Only the run options
    of `SEISMIC_RUN_OPTIONS` may be added; a missing direction is a `ValueError` naming `systems['y']`.
  - Test: `tests/test_seismic_criteria.py` (SDC at the table boundaries, I_e of Table 1.5-2, R, Omega_0, C_d and
    limitations of Table 12.2-1, the per-direction builder).

### Changed
- `SeismicParameters.site_class` is optional (None by default, the true meaning "not given"): only the §12.8.1.3
  S_DS cap needs it, and `check_sds_cap_eligibility` raises `ValueError` (item 5) when it reaches the site class
  check without one. `tests/test_codes.py` updated for the new rule.
- `IMPORTANCE_FACTORS` (Table 1.5-2) is imported from `struct_core.seismic_criteria`, its one definition.
- The SDC tables are one data table (`_SDC_BY_SDS`, `_SDC_BY_SD1`) shared by `determine_seismic_design_category` and
  `seismic_design_category`. The printed Table 11.6-2 (p. 108) leaves the Risk Category IV cell of the row
  0.20 <= S_D1 blank; D is used, as before.

### Fixed
- `determine_seismic_design_category` had the parameter default `risk_category="II"` and mapped an unknown Risk
  Category silently to "II" (hard rule 1). The Risk Category is now required and an unknown one raises `ValueError`.
  All callers already passed it.
- ASCE 7-16 clause numbers in `codes/asce7_seismic.py`: T_L is cited as Figures 22-14 to 22-17 through §11.4.5.2
  (not §11.4.6, the MCE_R spectrum), S_DS and S_D1 as §11.4.4, S_1 as §11.4.3, and the site class as §11.4.2
  (docstrings and the missing-T_L message).

### Added
- **Generators never delete loads they did not create (`ROADMAP.md` §2, 5 December 2026):** every point and
  distributed load that `apply_gravity_loads`, `apply_roof_loads`, `apply_lateral_seismic` (with its eccentric
  patterns), and `apply_lateral_wind` create carries the generator in `generated_by` (struct_core). A call whose
  target pattern exists and holds any other load (an engineer's load, another generator's load, an element point,
  area, or shell load, or the `include_self_weight` flag) is refused before anything is applied. The message names
  the pattern, the number and kinds of its loads, and a free pattern ID to use instead. A rerun of the same
  generator still replaces its own patterns. One shared check, `engine/target_patterns.py` (the target checks moved
  there from `generator.py`).
- **Self-weight in one pattern only (5 December 2026):** `engine.self_weight.check_self_weight_target` refuses
  self-weight on a pattern when another pattern already carries it (the `include_self_weight` flag or
  `is_self_weight` loads), naming that pattern. `LoadGenerator.apply_gravity_loads(include_self_weight=True)` and
  `apply_self_weight` (both branches: flagged patterns and `target_case_id`) use it.
- Tests: `tests/test_target_patterns.py` (refusal and rerun per generator, manual load added to a generated pattern,
  self-weight refused and allowed), `tests/test_examples_run.py`.

- **Checked target patterns (`ROADMAP.md` §2, 5 December 2026):** `apply_gravity_loads`, `apply_roof_loads`,
  `apply_lateral_seismic`, and `apply_lateral_wind` check their target pattern IDs before any load is applied. Two
  targets with the same ID (case-insensitive) are refused, and so is an ID that names an existing pattern of another
  load type, or a wind or seismic pattern of the other direction (it would replace those loads). Dead loads may go
  into an existing `super_dead` pattern, which keeps its type. `LoadGenerator.check_lateral_targets` checks the
  seismic and wind targets of one request together. `LoadGenerator.partition_case` holds the partition case that
  `apply_gravity_loads` created (or None). Tests: `tests/test_target_patterns.py`.

### Changed
- `apply_lateral_wind(wind_case_id=None)`: the ID now applies to every direction, as `seismic_case_id` does in
  `apply_lateral_seismic` (`direction="both"` gives `<id>_X` and `<id>_Y`). Before, `direction="both"` always wrote
  `Wind_X` and `Wind_Y`. Without an ID the patterns are `Wind_X` and `Wind_Y` as before.

### Fixed
- `examples/05_wind_mwfrs_procedure.py` called `calculate_wind_forces` without the required `base_elevation` (and
  with plain elevations instead of `Story` objects) and applied wind to a model without supports;
  `examples/07_end_to_end_building_loading.py` read `total_weight` from the per-direction result of
  `apply_lateral_seismic(direction="both")`. Both run again.
- `apply_roof_loads` typed the roof live pattern `live` (guessed from the ID `RoofLive`), so `generate_combinations`
  combined it as floor live load (1.6 in combination 2a, no 1.6Lr in 3a of ASCE 7-22 §2.3.1); the snow pattern had
  no type. The generators now pass the load type of every floor-load pattern (`live`, `partition`, `snow`,
  `roof_live`) instead of letting `apply_floor_load_to_frame` guess it from the ID.
- `apply_lateral_wind(direction="Y")` named its pattern `Wind_X`; it is `Wind_Y`.
- `apply_lateral_seismic(direction="both")` stripped every trailing `_`, `X`, and `Y` from `seismic_case_id`
  (`str.rstrip`), so `"HEAVY"` gave `HEAV_X`; only one trailing `_X` or `_Y` is dropped now.
- `generate_combinations` took the direction of a wind pattern from its ID when the ID ended in "y" (an X pattern
  `W_Primary` became the Y wind case). It uses the pattern's `direction` first, as for seismic patterns.

### Changed
- **`allowable_story_drift` without defaults (`struct_agent/RESULTS_QUESTIONS_PLAN.md` R2b, 29 November 2026):**
  `system_type`, `seismic_design_category`, and `redundancy_factor` are required (they were "rc_smf", None, and 1.0),
  so no system or rho is assumed (rule 2 of `.agents/rules/update_rule.md`). The SDC may be None (no division by rho).
  Callers name them; `struct_agent` `frame_stability` passes the values of the project's seismic basis. Test:
  `tests/test_codes.py`.

### Changed
- **ASCE 7-22 Table 12.12-1 with its four rows (`struct_agent/RESULTS_QUESTIONS_PLAN.md` R2, 29 November 2026):**
  `allowable_story_drift_ratio(structure_type, risk_category)` (`codes/asce7_seismic.py`) returns Delta_a / h_sx of
  ASCE 7-22 Table 12.12-1 (p. 134) for the closed set of rows `DRIFT_LIMIT_STRUCTURE_TYPES`
  (`four_stories_or_less`, `masonry_cantilever_shear_wall`, `other_masonry_shear_wall`, `all_other`;
  `ALLOWABLE_DRIFT_RATIOS`). An unknown row or Risk Category raises `ValueError`, and the Risk Category is required.
  The previous lookup matched substrings and had an invented "cantilever" row (0.0125/0.010); it is gone.
  `allowable_story_drift(story_height, risk_category, structure_type, ...)` takes the row key (required) and still
  divides by rho for moment frames in SDC D-F (§12.12.1.1, p. 133).
- `calculate_design_story_drift` returns Cd (delta_top - delta_bot) / Ie unrounded (§12.8.6.5, Eq. 12.8-16 with the
  diaphragm deformation neglected); `importance_factor` is required, and a non-positive value raises `ValueError`
  instead of being clamped to 1e-4.

### Removed
- `check_story_drift_limit`: `allowable_story_drift` and a comparison replace it (one canonical name). Tests:
  `tests/test_codes.py` (one case per Table 12.12-1 row and Risk Category, typed from the rendered table).

### Fixed
- **Unique ASCE 7 load combination IDs and names (`ACCIDENTAL_TORSION_PLAN.md`, 27 November 2026):**
  `_lateral_tag` (`codes/asce7_combinations.py`) now uses generic labels (`"E"`, `"Em"`, `"W"`) in combination IDs
  and human-readable names only when the combination set has a single case of that kind; multi-case lateral sets
  (eccentric seismic, RSA + static torsion, multi-direction non-orthogonal seismic, or multi-direction wind)
  always include each load case ID in both `id` and `name`. `generate_asce7_combinations` also raises
  `ValueError` if a duplicate combination ID is ever generated (`tests/test_accidental_torsion.py`).

### Changed
- **Modal damping resolution without body fallback (`ACCIDENTAL_TORSION_PLAN.md` M5, 27 November 2026):**
  `calculate_design_response_spectrum` (`codes/asce7_seismic.py`) reads `params.damping_ratio` directly instead of
  using `getattr(params, "damping_ratio", 0.05)` and raises `ValueError` when missing or `None`
  (`tests/test_design_spectrum_damping.py`).

### Added
- **Tabulated design spectrum (`ACCIDENTAL_TORSION_PLAN.md` M4 Part 2, 26 November 2026):**
  `asce7_design_spectrum_points(*, sds, sd1, tl, num_points=150, max_period=None)` returns the ASCE 7-22 §11.4.5.2
  spectrum as (periods, Sa) on the grid of `calculate_design_response_spectrum` (extracted into
  `_design_spectrum_period_grid`, unchanged), for the CSI user functions of `struct_link`.

### Changed
- `SeismicParameters.risk_category` is optional (default `None`). It is needed for the importance factor when
  `importance_factor` is not given and for the §12.8.1.3 SDS cap check; both raise when it is missing. A CSI import
  states Ie but no Risk Category, which no longer needs a placeholder.

### Changed
- **5%-damped design spectrum (`ROADMAP.md` §4, 25 November 2026):** the ASCE 7-22 §11.4.5 design spectrum is
  5%-damped (§11.4.4, §11.4.5) and modal response spectrum analysis uses it as defined (§12.9.1.2).
  `evaluate_asce7_design_spectrum` no longer divides Sa by the damping coefficient B when the damping ratio is not
  0.05. That B, `4 / (5.6 - ln(100 beta))`, is the FEMA 440 form quoted in ASCE 7-22 Commentary C18.7.3.1. The
  normative Table 18.7-1 applies only to structures with damping systems (Chapter 18). Removed the
  `damping_ratio` parameter of `evaluate_asce7_design_spectrum`; the signature is now
  `(period, *, sds, sd1, tl)`. `_eval_single_sa`, and so `evaluate_design_spectral_acceleration` and
  `calculate_design_response_spectrum`, no longer pass `params.damping_ratio` to it.
  `SeismicParameters.damping_ratio` (default 0.05, unchanged) is the modal damping of the CQC combination only
  (§12.9.1.3). Results change only for a damping ratio other than 0.05
  (`tests/test_design_spectrum_damping.py`; the damping 0.10 values in `tests/test_rsa_accidental_torsion.py`
  are now the 5%-damped values).

### Added
- **ASCE 7-22 §12.9.1.5 RSA accidental torsion preparation and combinations (`struct_load/ACCIDENTAL_TORSION_PLAN.md`, M3 Part 2, D16):**
  - Extracted the shared ASCE 7-22 §11.4.5 standard spectrum formula into `evaluate_asce7_design_spectrum(period, *, sds, sd1, tl, damping_ratio)` and shared `_resolve_long_period_transition` helper in `codes/asce7_seismic.py` (exported from `struct_load.codes` and `struct_load`), passed `params.damping_ratio` directly in `_eval_single_sa`, kept `SeismicParameters` strict for ELF with no placeholder fields, and preserved `evaluate_design_spectral_acceleration` bitwise.
  - Added `RsaAccidentalTorsionPrep` (`ax_required: Optional[bool]` and validated `ax_source` / `ax_by_diaphragm` pairing) and `prepare_rsa_accidental_torsion(model_or_project, rsa_case, torsion_report, *, ax_policy=...)` in `codes/asce7_torsion.py` (exported from `struct_load`), delegating model/diaphragm checks to `struct_core.rsa_accidental_torsion_errors`, treating `None` in `torsion_report` strictly as `"undetermined"` (`not_determined` findings or `ValueError` under `derive_from_report`), supporting `"validate_case"` (refusing missing diaphragms per U4 and flagging under-amplified `Ax` as a `fail` finding), and supporting `"derive_from_report"` (computing $\max(A_x(+), A_x(-))$ per diaphragm or explicit `1.0` in SDC B / when not required).
  - Extended `generate_asce7_combinations` (`codes/asce7_combinations.py`) with `seismic_x_torsion_id` and `seismic_y_torsion_id` (mutually exclusive with `seismic_*_eccentric_ids`, requiring both torsion IDs whenever both seismic direction IDs and either torsion ID are provided regardless of `orthogonal_combinations`), generating 16 orthogonal combinations per gravity combination (or 4 per gravity combination per direction when single-direction) pairing sign-less centered RSA cases with signed static torsion cases (`tests/test_rsa_accidental_torsion.py`).

### Added
- **ASCE 7-22 §12.8.4 accidental torsion engine (`struct_load/ACCIDENTAL_TORSION_PLAN.md`, M2):**
  - Added `codes/asce7_torsion.py` (exported from `struct_load`) implementing per-level perpendicular dimension `diaphragm_perpendicular_dimension` (joint extents and `Diaphragm.dimension_x`/`dimension_y` overrides), directional COM accidental moment builders `build_eccentric_seismic_case` / `build_eccentric_seismic_cases` (`EQ_X_ECC_POSY`, `EQ_X_ECC_NEGY`, `EQ_Y_ECC_POSX`, `EQ_Y_ECC_NEGX`), `extract_ax_by_shift`, and `evaluate_torsional_irregularity` returning `TorsionalIrregularityReport` (reading `LoadCase.eccentricity_ratio` directly as the single input path).
  - Enforced ASCE 7-22 §12.8.4.2.1 applicability/screening (`torsion_mode="auto" | "always" | "off"`), sign-oriented edge displacements/drifts along `LoadCase.direction`, §12.8.6.5 / §11.2 story-level vertically aligned drift resolution (`_resolve_torsion_story_levels` using `model.stories` when defined, else rigid Z-diaphragm elevations together with horizontal beams via `engine.geometry.is_horizontal_beam` and `get_beam_elevation` — never bare node elevations, and refusing ambiguous lower aligned joints or any aligned intermediate joint carrying `added_mass` or a screening lateral point load with a `ValueError` asking to define `model.stories`) with scale-relative tolerances (ignoring unloaded massless mid-height column splits with or without beams while supporting multi-tower podiums, undiaphragmed lower stories via joint displacements, and overhang refusal), non-iterated Eq. (12.8-15) $A_x$ per level/direction/sign with complete-key checking (`ax_by_diaphragm`, `ax_by_case_and_diaphragm`, `ax_by_shift`), Table 12.3-1 `not_determined` strength-criterion handling, explicit §12.3.1.1 flexible diaphragm and 2D/no-diaphragm `not_evaluated` rules, §12.9.1.5 static $M_{ta}$ triggered whenever accidental torsion is required in every SDC, and procedural `TorsionFinding` entries for omitted accidental torsion (`status="fail"` under §12.8.4.2.1 and `status="not_determined"` when strength criterion is missing), omitted $A_x$ (`status="fail"` under §12.8.4.3), and §12.3.4.2.1 / §12.3.4.2 redundancy (`pass` / `fail` / `not_determined`, including `rho=None` without guessing) without inventing `CodeCheckResult` DCR values.
  - Extended `codes/asce7_combinations.py` and `generator.py` to classify seismic cases by `LoadCase` structured fields and generate all 32 orthogonal seismic combinations per gravity combo (16 with shift on 100%, 16 with shift on 30%), requiring explicit `include_eccentric_seismic=True|False` on `LoadGenerator.generate_combinations` when eccentric cases are present, plus opt-in `include_accidental_torsion` and strict `ax_by_shift` validation on `LoadGenerator.apply_lateral_seismic`.
  - Added `tests/test_accidental_torsion.py` verifying directional-mass single-story `fem3d` vs. closed-form $3 \times 3$ matrix parity (`rtol <= 1e-10`), $-X/+X$ TIR symmetry, 2-story setback drift TIR vs. total-displacement $A_x$ and `Diaphragm.dimension_y` override, mid-height column-split drift invariance (both with floor beams and beamless with or without `model.stories`), unidentified intermediate floor refusal (joints with `added_mass` or lateral point load without beams/`model.stories`), multi-tower podium & undiaphragmed-story drift resolution (requiring explicit `model.stories` on beamless undiaphragmed levels), 32-set structured-field orthogonal combinations (with aspect ratio $4.0 > 3.3$ solved in `fem3d`), strict `ax_by_shift`/`include_eccentric_seismic` validation, and applicability/redundancy/finding gates.

- **ASCE 7-22 §12.3.1.2 eligibility relocation & torsion helpers (`struct_load/ACCIDENTAL_TORSION_PLAN.md`, M1):**
  - Moved `RigidDiaphragmEligibility` and `check_rigid_diaphragm_eligibility` from `struct_agent` into `codes/asce7_diaphragm.py` and exported them as the single canonical location from `struct_load` (`tests/test_diaphragms.py`).
  - Added `TorsionalAmplificationResult`, `EdgeTirResult`, `evaluate_tir_from_edges`, and `evaluate_torsional_amplification_from_edges` in `codes/asce7_seismic.py` supporting extreme twist reversal (`avg <= 0`: unbounded TIR exceeding finite thresholds, $A_x = 3.0$ clamped per §12.8.4.3).

### Fixed
- `LoadGenerator.generate_combinations` (`generator.py`): read `seismic_design_category` from `Project.seismic_basis.seismic_design_category` (replacing stale `.sdc` attribute lookup).

### Changed
- `calculate_accidental_torsion` and `calculate_torsional_amplification` (`codes/asce7_seismic.py`): removed premature `round(..., 3)` truncation, removed silent `ax` clamping in `calculate_accidental_torsion`, and replaced the `delta_avg <= 1e-9 -> 1.0` silent fallback in `calculate_torsional_amplification` with explicit `ValueError` validation and `TorsionalAmplificationResult` clamp reporting (`tests/test_codes.py`).

### Changed
- **ASCE 7-22 §12.7.2 item 4 snow threshold (`engine/mass_source.py`, M6 follow-up):** converted the primary `45 lb/ft^2` threshold directly to the model's pressure unit via `conversion_factor("lb, ft", active_units, "pressure")` (replacing the rounded `2.16 kN/m^2`) and enforced strict `p_f > threshold` with a `1 + 1e-12` round-off tolerance so `p_f = 45 psf` does not trigger the `0.15` snow mass factor (`tests/test_mass_source.py::test_asce7_mass_source_snow_threshold_45_psf_boundary`).
- Documentation (`README.md`, M6): fixed `calculate_mass_source` / `total_seismic_weight` snippet and documented directional above-base `W_X, W_Y`, directional COM, and `lateral_only` support.

### Added
- `tests/test_directional_mass.py`: hand-computed M3 verification with IEEE-754 round-off bounds (`gamma_n`) covering
  directional `W_X` / `W_Y` (D4 Rule R1, ASCE 7-22 §12.7.2), directional `story_masses`, `story_weights`, and
  `center_of_mass` (`X_cm` weighted by `m_y`, `Y_cm` by `m_x`), 2D `W_X`-only and D3 out-of-plane added-mass refusal,
  `lateral_only=True` across element half-masses, shells, and rigid `Z`/`X` diaphragms (`DiaphragmMassSummary` keeping
  `RZ` only, matching `fem3d` `T^T M T`), flat shell slabs at `z = 0`, directional ELF base shear and vertical
  distribution `C_vx` (ASCE 7-22 §12.8.1, §12.8.3, §12.8.4.1), and §12.8.7 stability coefficient independence from `W_X`/`W_Y`.

### Changed
- **Directional mass source, D4 Rule R1 effective seismic weight, and D5 `lateral_only` (`struct_core/DIRECTIONAL_MASS_PLAN.md`, M3):**
  - `MassSourceResult.total_seismic_weight`, `story_masses`, and `story_weights` are now keyed per horizontal direction
    (`"X"`, `"Y"` in 3D; `"X"` only in 2D); `total_seismic_weight` shares the single `story_masses_for_elevations`
    base-exclusion rule with `LoadGenerator._story_weights_from_mass_source` so `W` represents mass above the
    restrained base times `g` per ASCE 7-22 §12.7.2, equal to the sum of the ELF story weights. When no elevation lies
    above the base (single-elevation horizontal models), `MassSourceResult.above_base_seismic_weight` is `False`,
    `total_seismic_weight` falls back to whole-model horizontal mass times `g` with an explicit note in `messages`, and
    `LoadGenerator.apply_lateral_seismic` refuses such models. `total_mass` keeps the
    whole assembled translational mass (including mass at the restrained base) per active global axis (`"X"`, `"Y"`, `"Z"`
    in 3D; `"X"`, `"Y"` in 2D). Vertical components and rotational inertias never enter `W`, story weights, or horizontal
    `center_of_mass`.
  - `calculate_mass_source` enforces D3 on 2D models (refusing nonzero `uz`, `rx`, `ry`), computes directional `center_of_mass`
    (`X_cm` by `m_y`, `Y_cm` by `m_x`, `Z_cm` by `m_x + m_y`), and zeroes vertical mass on element half-masses in
    `nodal_lumped_masses` and `RX`/`RY` inertias plus `UZ` mass in `DiaphragmMassSummary` under `lateral_only=True`.
  - `LoadGenerator.calculate_model_seismic_weight` returns directional story weight dicts, and
    `LoadGenerator.apply_lateral_seismic` builds `EQ_X` with `W_X` / X story weights and `EQ_Y` with `W_Y` / Y story
    weights per ASCE 7-22 §12.7.2, §12.8.1, and §12.8.3 (returning a `{direction: StoryForceResult}` dict when
    `direction="both"` in 3D), with its full `Parameters` docstring restored and updated for directional `story_weights`
    and return values.
  - `detect_model_dimensionality` (`engine/geometry.py`) recognizes models with `dimension=None` and `shell_elements`
    or `diaphragms` as 3D: shells and rigid diaphragms exist only in 3D in `struct_core`/`fem2d`, whereas a coplanar
    horizontal slab or diaphragm floor in a single `z = const` plane has zero `z`-span and previously fell back to
    `"2d"`, dropping vertical `UZ` mass (`tests/test_geometry_3d.py`); `resolve_vertical_axis` keeps `detect_stories`
    and `resolve_base_elevation` consistent on such coplanar 3D models.
  - Restored `tests/test_diaphragms.py::test_diaphragm_mass_summary_x_y_axes_and_lateral_only` to one unified assertion
    block matching `fem3d`'s `M_r` and `master_coords` for both `lateral_only=False` and `lateral_only=True`.
  - Updated `tests/test_equal_mass_baseline.py` (equal-mass models match M0 baseline; verified `total_seismic_weight[d]`
    equals the sum of ELF story weights for `frame_2d`, `frame_3d`, and `diaphragm_3d`; `lateral_only` and D6
    differences verified against D4 R1 and D5) and existing tests and examples for directional outputs and above-base `W`.
- `calculate_mass_source` reads the components of `struct_core.Node.added_mass` (`struct_core/DIRECTIONAL_MASS_PLAN.md`, M1): `ux`, `uy`, `uz` add to
  the nodal masses, with the vertical component left out under `lateral_only`; the rigid-diaphragm summary reads the
  inertia about the diaphragm normal. For a 2D model, `total_mass` is the mean of the two in-plane totals (its nodes
  carry no out-of-plane mass). With equal masses the results equal those before the change, except where an
  unconnected diaphragm joint loses its out-of-plane mass (`tests/test_equal_mass_baseline.py`, fixture
  `tests/fixtures/equal_mass_baseline.json`, where each difference is asserted).

### Removed
- `MassSourceResult.element_masses` and the read of an element `mass` field that fed it: `struct_core` elements have no
  such field, so the values were always zero.

### Fixed
- `LoadGenerator.calculate_model_seismic_weight`: checks `getattr(dl, "is_self_weight", False)` before marking an
  element as already carrying materialized self-weight, matching `calculate_mass_source`. Previously, a superimposed
  dead load (`is_self_weight=False`) on a beam caused `calculate_model_seismic_weight` to skip the beam's unmaterialized
  self-weight when `include_self_weight=True`, understating the effective seismic weight (by 17.5% on benchmark `C02`'s
  model when computed without a mass source). Test: `tests/test_generator.py`.

### Changed
- **Named stories and explicit base elevation (ROADMAP §1a):** replaced `detect_story_elevations` with `detect_stories`
  (returning `List[Story]` for levels above the base only) and added `resolve_base_elevation` (using
  `model.base_elevation` when set, or inferring from the lowest supported nodes with a message). Renamed
  `story_elevations` to `stories` everywhere, including `calculate_seismic_elf`, `calculate_wind_forces`,
  `LoadGenerator.apply_lateral_seismic`, `LoadGenerator.apply_lateral_wind`, and floor/mass helpers. Both
  `calculate_seismic_elf` and `calculate_wind_forces` now take `stories: List[Story]` and a required keyword-only
  `base_elevation: float` (no default of 0), measuring heights `h_x = story.elevation - base_elevation` per ASCE 7-22
  §12.8.3. Unified restrained-base mass exclusion across `calculate_mass_source` and
  `LoadGenerator.calculate_model_seismic_weight` (whether `base_elevation` is explicit or inferred from lowest
  supports), matching ETABS 23 and SAP2000 27 effective seismic weight. Tests: `tests/test_codes.py`,
  `tests/test_geometry_3d.py`, `tests/test_mass_source.py`.

### Added
- **Rigid floor diaphragms & unified ELF seismic weight (`fem3d/DIAPHRAGM_PLAN.md`, M3 & pre-M4):**
  - `LoadGenerator.apply_lateral_seismic` distributes ELF story forces in proportion to nodal seismic mass on rigid
    Z-diaphragm floors so the resultant acts at the floor center of mass (ASCE 7-22 §12.8.4.1), while floors
    without diaphragms retain the existing `face` / `uniform` distribution unchanged.
  - `calculate_mass_source` and `calculate_model_seismic_weight` keep identical values with or without diaphragms and
    expose read-only `DiaphragmMassSummary` (`MassSourceResult.diaphragm_masses`) and `nodal_lumped_masses()` matching
    `fem3d`'s `T^T M T` master mass, center of mass, and rotational inertia across `Z`, `X`, and `Y` planes and
    `lateral_only=True`/`False`.
  - Unified `LoadGenerator.calculate_model_seismic_weight` and `apply_lateral_seismic` to compute story weights `W_x`
    and diaphragm nodal mass proportions from the same ASCE 7-22 seismic mass definition as `create_asce7_mass_source`
    (`MS_ASCE7`) / `calculate_mass_source` when `Node.mass` is present. Tests: `tests/test_diaphragms.py`.
- `LoadGenerator.messages`: `generate_combinations` now records every load case left out of the generated ASCE 7-22
  combinations (`other`, `temperature`, `soil`, `fluid`, `partition`, and extra cases beyond one per direction for
  wind, seismic, snow, or roof live), with its ID, type, and reason. Test: `tests/test_generator.py`.
- `apply_self_weight` on a fem3d `Structure` adds the self-weight of its shell elements (unit weight x membrane
  thickness, CSI §10.12) as fem3d `ShellLoad`s along the gravity axis, once (fem3d/SHELL_PLAN.md, M5). A structure
  with shells is treated as 3D. Test: `fem3d/tests/test_shell_structure.py`.
- Shell elements in self-weight and mass (fem3d/SHELL_PLAN.md, M1); without them the ELF seismic weight of a model
  with slabs or walls was understated:
  - `calculate_self_weight` and `apply_self_weight` add `ShellLoad` self-weight (unit weight x membrane thickness,
    CSI Analysis Reference Manual §10.12), once per element.
  - `calculate_mass_source` lumps shell self-mass and the shell loads of its load patterns at the element nodes, in
    the shares of CSI §10.11, so nodal masses, total weight, center of mass, and story masses include shells.
  - `LoadGenerator.calculate_model_seismic_weight` adds shell loads and the shell self-weight not already in a dead
    case to the stories of the element nodes.
  - Helpers in `struct_load.engine.self_weight`: `shell_weight_per_area`, `shell_self_weights`, and `shell_tributary`.
  - Tests: `tests/test_shell_weight.py`.
- `element_weight_per_length` and `element_mass_per_length`: the self-weight and self-mass per unit length of a
  frame element, with its `weight` and `mass` modifiers (`BeamElement.stiffness_modifiers`).

### Fixed
- `calculate_mass_source` now lumps member distributed and point loads (`DistributedLoad`, `ElementPointLoad`) to
  end nodes using the element's consistent static end reactions (including Timoshenko shear deformation and end
  releases, reducing to the simple-beam lever rule when moment-released), matching SAP2000's load-to-mass conversion
  instead of splitting asymmetric loads 50/50. Test: `tests/test_mass_source.py`.
- `material_weight_density` and `_solver_weight_density` now allow explicit zero density (`unit_weight=0.0` and
  `rho=0.0`, returning `0.0` for massless elements with lumped joint masses) while still refusing materials with
  unspecified density (`unit_weight=None` and `rho=0.0`). Test: `tests/test_mass_source.py`.
- `calculate_mass_source` now converts user-assigned `Node.mass` and element `mass` from `units.mass` to consistent
  solver mass units (`units.consistent_mass_factor`), matching `fem2d`, `fem3d`, and `self_weight`. Test:
  `tests/test_mass_source.py`.
- The element `weight` and `mass` modifiers were ignored. Self-weight (`calculate_self_weight`) now follows the
  weight modifier, and the element self-mass of the mass source and the story seismic weights follow the mass
  modifier (the seismic weight is the mass times g, as in the CSI mass source). The `A` modifier changes neither:
  as SAP2000 27.1 shows (struct_link tests), it scales the axial stiffness only.
- `examples/07_end_to_end_building_loading.py` now passes `two_way=True` instead of `tributary_width` to
  `apply_gravity_loads` and `apply_roof_loads` on its 3D frame.
