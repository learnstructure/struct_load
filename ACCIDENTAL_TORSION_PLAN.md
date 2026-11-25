# Accidental Torsion and Torsional Irregularity Plan (ASCE 7-22)

Status: **In progress** (M1 active).

## 1. Purpose and Code Basis

Implement accidental torsion and torsional irregularity checks for 3D building models with rigid diaphragms per **ASCE 7-22**. The implementation follows the normative standard text inspected directly on the standard pages:

- **§12.3.1.1 & §12.3.1.2** (p. 117): Flexible and rigid diaphragm conditions.
- **§12.3.2.1 & §12.3.2.1.1** (pp. 117–120, Eq. 12.3-2): Horizontal irregularity classification and Torsional Irregularity Ratio ($\text{TIR} = \Delta_{\max} / \Delta_{\text{avg}}$ from story drifts under ELF forces with accidental torsion and $A_x = 1.0$).
- **Table 12.3-1 & Table 12.3-1a** (p. 119): Type 1 Horizontal Torsional Irregularity. ASCE 7-22 consolidated ASCE 7-16 Types 1a and 1b into Type 1 with TIR thresholds ($> 1.2$, $> 1.4$, $> 1.4$ in both directions, $> 1.6$).
- **§12.3.3.1** (p. 120): Prohibited irregularities in SDC E and F apply only to vertical irregularities (Table 12.3-2). Horizontal Type 1 with $\text{TIR} > 1.4$ is no longer prohibited in SDC E and F.
- **§12.8.4.1** (p. 126): Inherent torsion $M_t$.
- **§12.8.4.2, §12.8.4.2.1, §12.8.4.2.2** (p. 126): Accidental torsion screening for nonflexible diaphragms, inclusion in analysis and design (normative text governs over Table 12.3-1a per Footnote `a`: SDC B with Type 1 and $\text{TIR} > 1.4$; SDC C–F with Type 1), and 5% perpendicular dimension offsets.
- **§12.8.4.3** (p. 126, Eq. 12.8-15, Fig. 12.8-1): Torsional amplification factor $A_x = (\delta_{\max} / (1.2\,\delta_{\text{avg}}))^2$, bounded to $[1.0, 3.0]$, computed once from level displacements relative to the base with $A_x = 1.0$.
- **§12.8.6.5** (p. 127): Design story drift at building edges for SDC C–F with Type 1 irregularity.
- **§12.9.1.5** (p. 128): Accidental torsion in Modal Response Spectrum Analysis (MRSA).
- **§12.5.1.2, §12.5.4, §12.3.4.2.1** (pp. 121–122): Orthogonal directional combinations and redundancy factor $\rho$.

---

## 2. Approved Design Decisions

### D1. `torsion_mode` and Defaults
- Parameter `torsion_mode: Literal["auto", "always", "off"]`, with default `"auto"` defined once in `struct_agent/defaults.py` (`TORSION_MODE`) and reported in every result that uses it.
- **`"auto"`**: For 3D models with rigid diaphragms in SDC B through F, always run the §12.8.4.2.1 screening step (eccentric ELF load cases at $A_x = 1.0$, TIR per story, direction, and sign). Include accidental torsion and $A_x$ in the design combinations and analysis results only where §12.8.4.2.1 and §12.8.4.3 require them.
- **`"always"`**: Include accidental torsion and applicable $A_x$ regardless of SDC or regularity (used for CSI parity checks and studies).
- **`"off"`**: Skip accidental torsion in design combinations. When §12.8.4.2.1 screening shows that accidental torsion is required, report `"off"` as non-compliant via a failing `CodeCheckResult` citing `ASCE 7-22 §12.8.4.2.1`.

### D2. Per-Case $A_x$ Evaluation
- For each level and direction, the case with positive COM shift (`+shift`) uses $A_x(+)$ computed from that case's level displacements at $A_x = 1.0$. The case with negative COM shift (`-shift`) uses $A_x(-)$.
- Report $A_x(+)$, $A_x(-)$, and $\max(A_x(+), A_x(-))$ per story and direction, as well as the building maximum $A_{x,\max}$.
- Computed once with $A_x = 1.0$ per §12.8.4.3. Never iterated.

### D3. Canonical Load Case Names and Structured Fields
- Canonical ELF seismic case IDs:
  - Centered (no accidental shift): `EQ_X`, `EQ_Y`
  - Accidental COM shifts for X forces: `EQ_X_ECC_POSY` ($+Y$ shift), `EQ_X_ECC_NEGY` ($-Y$ shift)
  - Accidental COM shifts for Y forces: `EQ_Y_ECC_POSX` ($+X$ shift), `EQ_Y_ECC_NEGX` ($-X$ shift)
- No `+` or `-` characters in load case IDs.
- Store `direction` (`'x'`, `'y'`), `eccentricity_axis` (`'x'`, `'y'`), `eccentricity_sign` (`+1` or `-1`), and unamplified `eccentricity_ratio` (ASCE 7-22 §12.8.4.2.2 item 2, `0.05` for 5%; guarded `<= 0.15` to catch entering `5` instead of `0.05`) as validated structured fields on `LoadCase`. Combination generation reads these structured fields, never the ID string.
- `ResponseSpectrumAnalysis` uses the same canonical `eccentricity_ratio` (unamplified, guarded `<= 0.15`) plus optional dimensionless per-diaphragm `diaphragm_ax: Dict[str, float]` (`[1.0, 3.0]`, default `1.0`). Per-level $A_x$ is reported in `TorsionalIrregularityReport`.

### D4. Table 12.3-1 One-Sided 75% Strength Criterion
- Accept an optional user input `one_sided_strength_exceeds_75pct: Optional[bool] = None`. Otherwise record `one_sided_strength_criterion = "not_evaluated"`.
- If $\text{TIR} \le 1.2$ and `one_sided_strength_criterion == "not_evaluated"`, report `type_1_status = "not_determined"` (*"not determined (strength criterion not evaluated)"*), never `"regular"`. List all Table 12.3-1 / 12.3-1a provisions that would apply if the strength criterion holds.

### D5. Response Spectrum Analysis Uses Static $M_{ta}$ Only
- Drop the dynamic mass-offset RSA option. The normative §12.9.1.5 exception permits dynamic COM offset only for structures without a Type 1 irregularity (the $\text{TIR} \le 1.6$ bound appears in Table 12.3-1a and Commentary C12.9.1.5). Without Type 1 irregularity, §12.8.4.2.1 does not require accidental torsion in design.
- RSA applies the static accidental torsional moment $M_{ta}$ of §12.9.1.5 only. Dynamic mass-offset RSA is added to `ROADMAP.md` as a P3 item with this explanation.

### D6. Orthogonal Combinations (32 Sets)
- §12.8.4.2.2 item 3 requires the 5% shift *"in the direction that produces the greater effect for each element"*.
- Generate both placements per gravity combination (**32 orthogonal sets**):
  - 16 sets with accidental shift on the 100% direction and centered 30% direction:
    `±Q_EX_ECC_POSY ± 0.3 Q_EY`, `±Q_EX_ECC_NEGY ± 0.3 Q_EY`, `±Q_EY_ECC_POSX ± 0.3 Q_EX`, `±Q_EY_ECC_NEGX ± 0.3 Q_EX`
  - 16 sets with centered 100% direction and accidental shift on the 30% direction:
    `±Q_EX ± 0.3 Q_EY_ECC_POSX`, `±Q_EX ± 0.3 Q_EY_ECC_NEGX`, `±Q_EY ± 0.3 Q_EX_ECC_POSY`, `±Q_EY ± 0.3 Q_EX_ECC_NEGY`
- The 30% placement governs when $0.3 B_x F_y > B_y F_x$. Include a dedicated test with plan aspect ratio above $3.3$ verifying that the 30% placement produces the governing element demand.

### D7. Single Location for §12.3.1.2 Eligibility Checker
- Move `check_rigid_diaphragm_eligibility` and `RigidDiaphragmEligibility` from `struct_agent/tools/diaphragms.py` into `struct_load` (`struct_load/codes/asce7_diaphragm.py`, exported from `struct_load`).
- Leave no re-export in `struct_agent/tools/diaphragms.py` (one canonical name). Update all imports and tests across the monorepo.

### D8. `Diaphragm.rigidity` and Flexible Diaphragms
- Keep `Diaphragm.rigidity: Literal["rigid"]` unchanged. Semi-rigid diaphragms remain refused by the schema.
- `"not_applicable"` status is returned only when the user explicitly declares flexible diaphragms naming the qualifying ASCE 7-22 §12.3.1.1 condition (or SDC A where Chapter 12 does not apply).

### D9. 3D Without Diaphragms and 2D Models
- Report `status = "not_evaluated"` (never `"not_applicable"`) for 3D models without `Diaphragm` objects and for 2D models.
- State explicitly in `status_reason` that ASCE 7-22 §12.8.4.2.1 still applies to the building unless its diaphragms qualify as flexible under §12.3.1.1, and that rigid diaphragms must be defined (or a 3D model used) to evaluate accidental torsion and TIR.

### D10. `asce7_seismic.py` Precision and Validation Cleanup
- Remove `round(..., 3)` from `calculate_accidental_torsion` and `calculate_torsional_amplification` so full float64 precision is preserved.
- Remove the `delta_avg <= 1e-9 -> 1.0` silent fallback in `calculate_torsional_amplification`; raise `ValueError` for `delta_avg <= 0` (unit-independent).
- Validate `1.0 <= ax <= 3.0` in `calculate_accidental_torsion` instead of silently clamping. Return a `TorsionalAmplificationResult(ax, ax_raw, clamped, clause)` from `calculate_torsional_amplification` so the §12.8.4.3 clamp (`"none"`, `"min_1.0"`, `"max_3.0"`) is always reported.

### D11. Required Seismic Design Category in `"auto"`
- When `torsion_mode == "auto"`, SDC is mandatory (taken from `SeismicDesignBasis` or computed via `determine_seismic_design_category`). Missing SDC raises an explicit error and never falls back to a default.

### D12. Redundancy Factor $\rho$ Checks (§12.3.4.2 & §12.3.4.2.1)
- §12.3.4.2.1 sets $\rho = 1.3$ in SDC D–F when $\text{TIR} > 1.4$ in both orthogonal directions at any given level.
- §12.3.4.2 item 2 ($\rho = 1.0$ without the element-removal check) requires no horizontal irregularity in the direction of interest at any level.
- Do not change $\rho$ automatically. Emit a failing `CodeCheckResult` when the active $\rho$ is lower than §12.3.4.2.1 (or §12.3.4.2 item 2 when relied upon) requires, and ask the user before changing $\rho$.

### D13. Single Input Path for Eccentricity and $B_\perp$ Overrides
- **One input path:** Effective accidental eccentricity length for a rigid `axis='Z'` diaphragm $d$ is derived uniquely as $e_{\perp,d} = A_{x,d} \cdot \varepsilon \cdot B_{\perp,d}$, from three orthogonal quantities:
  1. Unamplified ratio $\varepsilon$: `LoadCase.eccentricity_ratio` and `ResponseSpectrumAnalysis.eccentricity_ratio` (default `0.05` when active; guarded `<= 0.15` = $0.05 \times 3.0$ to reject entering `5` instead of `0.05`).
  2. Plan dimension $B_{\perp,d}$ (model length unit): computed from diaphragm joint extents ($\max(y)-\min(y)$ for X load, $\max(x)-\min(x)$ for Y load), or taken from `Diaphragm.dimension_y` / `Diaphragm.dimension_x` when set (for slab edges extending beyond outermost framing joints). Converted automatically by `convert_project_units`.
  3. Per-diaphragm amplification factor $A_{x,d} \in [1.0, 3.0]$: stored on `ResponseSpectrumAnalysis.diaphragm_ax` (defaults to `1.0` when omitted) and reported in `TorsionalIrregularityReport`. No separate RSA eccentricity length override field exists in `struct_core`.
- **Precedence and reporting:** Only $B_\perp$ can be overridden (`Diaphragm.dimension_y` for X forces and `Diaphragm.dimension_x` for Y forces take precedence over joint extents). Both `TorsionCaseEvaluation` and `StoryTorsionSummary` record the exact `perpendicular_dimension` used and `perpendicular_dimension_source` (`"diaphragm_override"` or `"joint_extents"`).
- **CSI exchange (`struct_link`):** At CSI export, if $A_{x,d} = 1.0$ and $B_{\perp,d}$ equals joint extents for every diaphragm, only `SetEccentricity(eccentricity_ratio)` is written; otherwise `SetDiaphragmEccentricityOverride` receives the derived length $e_{\perp,d} = A_{x,d} \cdot \varepsilon \cdot B_{\perp,d}$. At CSI import, an override length $e_{\text{csi},d}$ converts to `diaphragm_ax[d] = e_csi / (eccentricity_ratio * B_perp)` when `eccentricity_ratio > 0` and $1.0 \le A_x \le 3.0$ (with an import note); otherwise import refuses under `allow_partial_import=False` (or records in `dropped_items` under `True`).
- Confirm the exact joint-extent rule in live ETABS 23 and SAP2000 27 probes in M4, rather than relying on manuals alone.

### D13a. Extreme Twist Reversal ($\Delta_{\text{avg}} \le 0$ and $\delta_{\text{avg}} \le 0$) and Report Consistency
- **Unbounded TIR ($\Delta_{\text{avg}} \le 0$):** Under extreme torsional twist where one edge moves against the applied load such that $\Delta_{\text{avg}} \le 0$, $\Delta_{\max} / \Delta_{\text{avg}}$ is undefined or negative. `TorsionCaseEvaluation.tir` is stored as `None` with `tir_unbounded = True` (JSON-safe), and treated as exceeding every finite TIR threshold (`tir_gt_1_2 = True`, `tir_gt_1_4 = True`, `tir_gt_1_6 = True`, and contributing to `tir_gt_1_4_both_directions_at_any_level`).
- **Reversed $A_x$ ($\delta_{\text{avg}} \le 0$):** Per ASCE 7-22 §12.8.4.3 (*"not required to exceed 3.0"*), `ax` is set to `3.0` with `ax_raw = None` and `ax_clamped = "max_3.0_reversal"`. Low-level `calculate_torsional_amplification(delta_max, delta_avg)` continues to raise `ValueError` for `delta_avg <= 0`; the torsion engine and schemas use `evaluate_tir_from_edges` and `evaluate_torsional_amplification_from_edges`.
- **Report consistency invariant:** `TorsionalIrregularityReport` validates all derived summary flags (`tir_x`, `tir_y`, `tir_max`, `tir_unbounded`, `tir_gt_1_2`, `tir_gt_1_4`, `tir_gt_1_4_both_directions_at_any_level`, `tir_gt_1_6`, `ax_max`, and `type_1_status`) directly against `evaluations` whenever `evaluations` is non-empty.

### D14. Open RSA Derivation (To Be Completed at Start of M3)
Before implementing M3, run a live diagnostic probe on ETABS 23 and SAP2000 27 (`ResponseSpectrum.SetEccentricity`) and record the exact derivation covering:
1. Which story forces define $M_{ta}$ (ELF story forces vs. scaled MRSA story forces per C12.9.1.5).
2. Which displacements define $A_x$ under RSA.
3. How the $\pm$ static accidental torsional moments combine with the unsigned positive MRSA modal envelope.
*(Placeholder — will be populated and checked before writing M3 solver code.)*

### D15. Table 12.3-1 / Table 12.3-1a Type 1 Provision Matrix

| Provision | Code Trigger (Type 1 Horizontal Irregularity) | Status in Ecosystem | Reason / Behavior |
|---|---|---|---|
| **§12.7.3** | TIR $> 1.2$ (or $>75\%$ strength), SDC C–F (Table 12.3-1 also lists B–F) | **Implemented** | Enforces 3D structural model (`dimension="3D"`) with minimum 3 DOFs per level ($u_x, u_y, r_z$). Flags failure if evaluated or required on unsupported model. |
| **§12.8.4.2** | SDC B with TIR $> 1.4$; SDC C–F with Type 1 (per §12.8.4.2.1 normative text) | **Implemented** | Computes $\pm 0.05 B_\perp$ COM shift, screening cases at $A_x = 1.0$, and active inclusion in design load cases/combinations. |
| **§12.8.4.3** | SDC C–F with Type 1 | **Implemented** | Computes $A_x = (\delta_{\max}/(1.2\,\delta_{\text{avg}}))^2 \in [1.0, 3.0]$ once from total level displacements at $A_x = 1.0$; multiplies $M_{ta}$ per level, direction, and sign. |
| **§12.8.6 (§12.8.6.5)** | SDC C–F with Type 1 | **Implemented** | Computes design story drift $\Delta$ from vertically aligned building edge displacements including torsional rotation when Type 1 holds in SDC C–F. |
| **§12.5.1.2 & §12.5.4** | SDC D–F with Type 1 (Table 12.3-1a also notes TIR $> 1.4$) | **Implemented** | Generates the 32 orthogonal combination sets (100% + 30% with single-axis accidental torsion placement). |
| **§12.9.1.5** | MRSA with Type 1 or TIR $> 1.6$ (SDC D–F) | **Implemented (M3)** | Applies static $M_{ta}$ (with $A_x$ where required) to RSA results; dynamic mass-offset route deferred to ROADMAP P3. |
| **§12.3.4.2.1** | SDC D–F with TIR $> 1.4$ in both directions at any level | **Reported** | Emits failing `CodeCheckResult` when active $\rho < 1.3$ (§12.3.4.2.1). Does not auto-modify user-supplied $\rho$. |
| **§12.2.5.4** | SDC D–F with Type 1 (TIR $> 1.2$ / Table 12.3-1a notes $> 1.4$) | **Reported** | Flags ineligibility for increased $h_n$ limits (160→240 ft / 100→160 ft) for braced/wall systems in `triggered_provisions` / report notes. |
| **§12.3.3.5** | SDC D–F with Type 1 (Table 12.3-1a TIR $> 1.2$) | **Reported / Out of scope for design** | Reported in `triggered_provisions` (+25% force increase for diaphragm-to-vertical-element/collector connections and collectors). Collector and connection design are not modeled yet in `aci318`. |
| *(Ch. 15, 16, 17, 18)* | §15.4.1, §16.3.4, §17.2.2, §18.2.1.1, §18.2.3.2 | **Out of scope** | Nonbuilding structures, nonlinear response history, seismic isolation, and damping systems are outside the current frame/RSA scope. |

#### Exact Standard Text Check for the Collector/Connection Citation (§12.3.3.4 vs. §12.3.3.5)
- **Table 12.3-1** (ASCE 7-22 p. 119, Row 1 *"Torsional Irregularity"*, column *"Reference Section"*): lists **`12.3.3.5`** for SDC `B, C, D, E, F` (alongside `Table 12.3-1a`, `12.5.1.2`, `12.7.3`, `12.8.4.3`, `12.8.6`, `16.3.4`).
- **Table 12.3-1a** (ASCE 7-22 p. 119, Row `>1.2`, SDC `D, E, F`): prints **`12.3.3.4`** with Description: *"Amplification of design force for collectors, their connections, and connections of diaphragms to collectors or vertical elements of the seismic force-resisting system (SFRS)"*.
- **Body Text** (ASCE 7-22 pp. 120–121):
  - **`12.3.3.4 Elements Supporting Discontinuous Walls or Frames`** deals with overstrength $\Omega_0$ for horizontal Type 4 / vertical Type 3 discontinuities.
  - **`12.3.3.5 Increase in Forces Caused by Irregularities for Seismic Design Categories D through F`** specifies the 25% force increase for Type 1, 2, 3, or 4 horizontal irregularities on `(1) Connections of diaphragms to vertical elements and to collectors` and `(2) Collectors and their connections`.
- Per Table 12.3-1a Footnote `a` (*"Refer to the reference section for the precise requirement"*), the implementation cites **`§12.3.3.5`**.

---

## 3. Milestones

| Milestone | Scope | Status | Verification Summary |
|---|---|---|---|
| **M1** | `struct_core` schemas (`LoadCase.eccentricity_ratio`, `ResponseSpectrumAnalysis.eccentricity_ratio` & `diaphragm_ax`, `Diaphragm.dimension_x`/`dimension_y`, `TorsionalIrregularityReport` models & consistency validators, unit conversions), move §12.3.1.2 checker to `struct_load`, clean `asce7_seismic.py` + edge twist-reversal helpers, add `TORSION_MODE` default in `struct_agent`. | `[x]` | Passed across all 8 packages (`struct_core` 220, `fem2d` 120, `fem3d` 210, `structdyn` 115, `struct_load` 107, `struct_gui` 111, `struct_link` 300 passed / 1 skipped incl. live CSI, `struct_agent` 203 passed incl. live CSI) |
| **M2** | `struct_load` accidental torsion engine: per-level $B_\perp$, directional COM moments, §12.8.4.2.1 screening/gate, TIR & non-iterated $A_x$, 32-set orthogonal combinations (including aspect ratio $> 3.3$ test). | `[ ]` | Planned |
| **M3** | Live CSI RSA probe & D14 derivation; static $M_{ta}$ RSA accidental torsion in `fem3d` and `structdyn`. | `[ ]` | Planned |
| **M4** | `struct_link` SAP2000 27 & ETABS 23 exchange (`ResponseSpectrum` eccentricity/overrides, Auto Seismic diaphragm eccentricity) and live verification (`ux == uy`) to existing comparison tolerances. | `[ ]` | Planned |
| **M5** | `struct_agent` tools (`loads.py`, `analysis.py`, `dynamics.py`, `frame_stability.py`, `design.py`), `aci318` adapter propagation, schemas, prompts, and `research_paper/experiment_run.md` log. | `[ ]` | Planned |
| **M6** | Finalize plan, update `ROADMAP.md` & `CHANGELOG.md`, full monorepo regression. | `[ ]` | Planned |
