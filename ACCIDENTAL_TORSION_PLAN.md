# Accidental Torsion and Torsional Irregularity Plan (ASCE 7-22)

Status: **In progress** (M2 complete; M3 next).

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
- **`"off"`**: Skip accidental torsion in design combinations. When §12.8.4.2.1 screening shows that accidental torsion is required, record a failing procedural `TorsionFinding` (`status="fail"`, no invented DCR) in `TorsionalIrregularityReport.findings` citing `ASCE 7-22 §12.8.4.2.1`, which marks `DesignResult.passed = False` without changing `DesignResult.governing_dcr`.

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
- ASCE 7-22 §12.3.4.2 (p. 121): in SDC D-F, rho = 1.3 in the direction of interest unless one of two conditions permits rho = 1.0.
  - Condition 1 applies to each story resisting more than 35% of the base shear. With the notional removal of an element per Table 12.3-3: (a) at least two bays of seismic force-resisting framing remain on each side of the center of mass; (b) the story strength loss is at most 35%; (c) the resulting system has no Type 1 irregularity with TIR > 1.4. Systems with elements not listed in Table 12.3-3 need not consider condition 1.
  - Condition 2 requires no horizontal irregularity (§12.3.2.1) at any level in the direction of interest. It also requires at least two bays of perimeter framing on each side at each story resisting more than 35% of the base shear.
- ASCE 7-22 §12.3.4.2.1 (p. 121): in SDC D-F, a Type 1 irregularity with TIR > 1.4 in both orthogonal directions at any level requires rho = 1.3 for the whole structure in both directions. Otherwise §12.3.4.2 applies.
- Do not change $\rho$ automatically, and never emit an invented DCR on `CodeCheckResult`. Record procedural findings in `TorsionalIrregularityReport.findings`:
  - **§12.3.4.2.1 (`TIR > 1.4` in both orthogonal directions at any level in SDC D–F):** `"fail"` when active $\rho < 1.3$ (`"pass"` when $\rho \ge 1.3$), which marks `DesignResult.passed = False` without altering `DesignResult.governing_dcr`, or `"not_determined"` when `rho is None` (*"rho = 1.3 required; active rho not provided"*).
  - **§12.3.4.2 (Type 1 irregularity without `TIR > 1.4` in both directions):** `"not_determined"` when active $\rho < 1.3$ or `rho is None`, because Type 1 rules out Item 2 only while Item 1 (element removal, including Item 1(c)) remains open and unevaluated.

### D13. Single Input Path for Eccentricity and $B_\perp$ Overrides
- **One input path:** Effective accidental eccentricity length for a rigid `axis='Z'` diaphragm $d$ is derived uniquely as $e_{\perp,d} = A_{x,d} \cdot \varepsilon \cdot B_{\perp,d}$, from three orthogonal quantities:
  1. Unamplified ratio $\varepsilon$: `LoadCase.eccentricity_ratio` and `ResponseSpectrumAnalysis.eccentricity_ratio` (default `0.05` when active; guarded `<= 0.15` = $0.05 \times 3.0$ to reject entering `5` instead of `0.05`).
  2. Plan dimension $B_{\perp,d}$ (model length unit): computed from diaphragm joint extents ($\max(y)-\min(y)$ for X load, $\max(x)-\min(x)$ for Y load), or taken from `Diaphragm.dimension_y` / `Diaphragm.dimension_x` when set (for slab edges extending beyond outermost framing joints). Converted automatically by `convert_project_units`.
  3. Per-diaphragm amplification factor $A_{x,d} \in [1.0, 3.0]$: stored on `ResponseSpectrumAnalysis.diaphragm_ax` (defaults to `1.0` when omitted) and reported in `TorsionalIrregularityReport`. No separate RSA eccentricity length override field exists in `struct_core`.
- **Precedence and reporting:** Only $B_\perp$ can be overridden (`Diaphragm.dimension_y` for X forces and `Diaphragm.dimension_x` for Y forces take precedence over joint extents). Both `TorsionCaseEvaluation` and `StoryTorsionSummary` record the exact `perpendicular_dimension` used and `perpendicular_dimension_source` (`"diaphragm_override"` or `"joint_extents"`).
- **CSI exchange (`struct_link`):** At CSI export, if $A_{x,d} = 1.0$ and $B_{\perp,d}$ equals joint extents for every diaphragm, only `SetEccentricity(eccentricity_ratio)` is written; otherwise `SetDiaphragmEccentricityOverride` receives the derived length $e_{\perp,d} = A_{x,d} \cdot \varepsilon \cdot B_{\perp,d}$. At CSI import, an override length $e_{\text{csi},d}$ converts to `diaphragm_ax[d] = e_csi / (eccentricity_ratio * B_perp)` when `eccentricity_ratio > 0` and $1.0 \le A_x \le 3.0$ (with an import note); otherwise import refuses under `allow_partial_import=False` (or records in `dropped_items` under `True`).
- Confirm the exact joint-extent rule in live ETABS 23 and SAP2000 27 probes in M4, rather than relying on manuals alone.

### D13a. Extreme Twist Reversal ($\Delta_{\text{avg}} \le 0$ and $\delta_{\text{avg}} \le 0$) and Report Consistency
- **Sign orientation of edge drifts and displacements:** Edge drifts ($\Delta_1, \Delta_2$) and edge displacements ($\delta_1, \delta_2$) are oriented positive in the direction of the applied seismic force (from `LoadCase.direction`, cross-checked against the resultant diaphragm lateral force on that level), not by the global $+X/+Y$ coordinate sign. A symmetric structure loaded in $-X$ therefore gives the same positive $\Delta_{\text{avg}}$, $\Delta_{\max}$, and TIR as $+X$, and the reversal rule triggers only for genuine torsional reversal opposing the applied load.
- **Unbounded TIR ($\Delta_{\text{avg}} \le 0$):** Under extreme torsional twist where one edge moves against the applied load such that $\Delta_{\text{avg}} \le 0$, $\Delta_{\max} / \Delta_{\text{avg}}$ is undefined or negative. `TorsionCaseEvaluation.tir` is stored as `None` with `tir_unbounded = True` (JSON-safe), and treated as exceeding every finite TIR threshold (`tir_gt_1_2 = True`, `tir_gt_1_4 = True`, `tir_gt_1_6 = True`, and contributing to `tir_gt_1_4_both_directions_at_any_level`).
- **Reversed $A_x$ ($\delta_{\text{avg}} \le 0$):** Per ASCE 7-22 §12.8.4.3 (*"not required to exceed 3.0"*), `ax` is set to `3.0` with `ax_raw = None` and `ax_clamped = "max_3.0_reversal"`. Low-level `calculate_torsional_amplification(delta_max, delta_avg)` continues to raise `ValueError` for `delta_avg <= 0`; the torsion engine and schemas use `evaluate_tir_from_edges` and `evaluate_torsional_amplification_from_edges`.
- **Report consistency invariant:** `TorsionalIrregularityReport` validates all derived summary flags (`tir_x`, `tir_y`, `tir_max`, `tir_unbounded`, `tir_gt_1_2`, `tir_gt_1_4`, `tir_gt_1_4_both_directions_at_any_level`, `tir_gt_1_6`, `ax_max`, and `type_1_status`) directly against `evaluations` whenever `evaluations` is non-empty.

### D14. RSA Derivation (decided 2026-11-24, except the CSI probe result)
Code basis: ASCE 7-22 §12.9.1.5 (p. 128) requires a static $M_{ta}$ per §12.8.4.2 and §12.8.4.3, combined with the
scaled MRSA results of §12.9.1.4. Commentary C12.9.1.5 (p. 674) applies the total lateral forces from the MRSA at an
offset from the center of mass. The CSI manuals (ETABS 23 Lateral Loads Manual §2.2.3; the SAP2000 OAPI pages of
`ResponseSpectrum.SetEccentricity` and `SetDiaphragmEccentricityOverride`) describe the inputs but not how the
programs form $M_{ta}$ in a response spectrum case.
1. **Story forces for $M_{ta}$ (U1):** scaled MRSA forces per diaphragm. The exact rule (R1, R2, or R4 of §4.3) is
   the one ETABS 23 and SAP2000 27 use, found by the live probe T0 (§4.4). If the probe gives R3, the programs
   differ, or no rule matches, stop and ask the user. *Probe result: pending.*
2. **Displacements for $A_x$ (U2):** the M2 ELF eccentric cases at $A_x = 1$, the cases TIR is defined on
   (§12.3.2.1.1). The C12.9.1.5 per-mode method is not used.
3. **Combination with the MRSA envelope:** both signs of the static torsion are considered. For R1 and R4 the
   envelope is $\pm(r + |s|)$, where $r$ is the MRSA envelope and $s$ the static response. R2 combines the per-mode
   static responses by CQC.
4. **Per-sign $A_x$ (U3):** each diaphragm and RSA direction uses $\max(A_x(+), A_x(-))$, per §12.8.4.3 ("the more
   severe loading for each element"). It fits the one value per diaphragm of `ResponseSpectrumAnalysis.diaphragm_ax`
   and the CSI eccentricity overrides.
5. **Missing `diaphragm_ax` (U4):** when $A_x$ is required, a missing entry is an error, not 1.0.

The acceptance tests are in §4.

### D15. Table 12.3-1 / Table 12.3-1a Type 1 Provision Matrix

| Provision | Code Trigger (Type 1 Horizontal Irregularity) | Status in Ecosystem | Reason / Behavior |
|---|---|---|---|
| **§12.7.3** | TIR $> 1.2$ (or $>75\%$ strength), SDC C–F (Table 12.3-1 also lists B–F) | **Implemented** | Enforces 3D structural model (`dimension="3D"`) with minimum 3 DOFs per level ($u_x, u_y, r_z$). Flags failure if evaluated or required on unsupported model. |
| **§12.8.4.2** | SDC B with TIR $> 1.4$; SDC C–F with Type 1 (per §12.8.4.2.1 normative text) | **Implemented** | Computes $\pm 0.05 B_\perp$ COM shift, screening cases at $A_x = 1.0$, and active inclusion in design load cases/combinations. |
| **§12.8.4.3** | SDC C–F with Type 1 | **Implemented** | Computes $A_x = (\delta_{\max}/(1.2\,\delta_{\text{avg}}))^2 \in [1.0, 3.0]$ once from total level displacements at $A_x = 1.0$; multiplies $M_{ta}$ per level, direction, and sign. |
| **§12.8.6 (§12.8.6.5)** | SDC C–F with Type 1 | **Implemented** | Computes design story drift $\Delta$ from vertically aligned building edge displacements including torsional rotation when Type 1 holds in SDC C–F. |
| **§12.5.1.2 & §12.5.4** | SDC D–F with Type 1 (Table 12.3-1a also notes TIR $> 1.4$) | **Implemented** | Generates the 32 orthogonal combination sets (100% + 30% with single-axis accidental torsion placement). |
| **§12.9.1.5** | Whenever accidental torsion is required (§12.8.4.2.1: SDC B with TIR $> 1.4$; SDC C–F with Type 1) | **Implemented (M3)** | Applies static $M_{ta}$ (with $A_x$ where required) to RSA results whenever accidental torsion is required; dynamic mass-offset exception (applicable only without Type 1) deferred to ROADMAP P3. |
| **§12.3.4.2.1** | SDC D–F with TIR $> 1.4$ in both directions at any level | **Reported** | Emits procedural `TorsionFinding(status="fail")` when active $\rho < 1.3$ (§12.3.4.2.1), failing `DesignResult.passed` without inventing a DCR (§12.3.4.2 without both-direction TIR $> 1.4$ reports `"not_determined"`). Does not auto-modify $\rho$. |
| **§12.2.5.4** | SDC D–F with Type 1 (TIR $> 1.2$ / Table 12.3-1a notes $> 1.4$) | **Reported** | Flags ineligibility for increased $h_n$ limits (160→240 ft / 100→160 ft) for braced/wall systems in `triggered_provisions` / report notes. |
| **§12.3.3.5** | SDC D–F with Type 1 (Table 12.3-1a TIR $> 1.2$) | **Reported / Out of scope for design** | Reported in `triggered_provisions` (+25% force increase for diaphragm-to-vertical-element/collector connections and collectors). Collector and connection design are not modeled yet in `aci318`. |
| *(Ch. 15, 16, 17, 18)* | §15.4.1, §16.3.4, §17.2.2, §18.2.1.1, §18.2.3.2 | **Out of scope** | Nonbuilding structures, nonlinear response history, seismic isolation, and damping systems are outside the current frame/RSA scope. |

#### Cross-Check of Collector/Connection Citation (§12.3.3.4 vs. §12.3.3.5)
- **Table 12.3-1** (ASCE 7-22 p. 119, Torsional Irregularity row): lists **`12.3.3.5`** for SDC `B, C, D, E, F` alongside `Table 12.3-1a`, `12.5.1.2`, `12.7.3`, `12.8.4.3`, `12.8.6`, and `16.3.4`.
- **Table 12.3-1a** (ASCE 7-22 p. 119, TIR `>1.2`, SDC `D, E, F`): prints **`12.3.3.4`** for collector and diaphragm-connection force amplification (a known section-number typo relative to the body text).
- **Body Text** (ASCE 7-22 pp. 120–121): **`§12.3.3.4`** covers overstrength $\Omega_0$ for discontinuous elements, whereas **`§12.3.3.5`** specifies the 25% force increase for horizontal Type 1–4 irregularities on diaphragm-to-vertical/collector connections and collectors in SDC D–F.
- Per Table 12.3-1a Footnote `a` directing readers to the reference section for the governing requirement, the implementation cites **`§12.3.3.5`**.

---

## 3. Milestones

| Milestone | Scope | Status | Verification Summary |
|---|---|---|---|
| **M1** | `struct_core` schemas (`LoadCase.eccentricity_ratio`, `ResponseSpectrumAnalysis.eccentricity_ratio` & `diaphragm_ax`, `Diaphragm.dimension_x`/`dimension_y`, `TorsionalIrregularityReport` models & consistency validators, unit conversions), move §12.3.1.2 checker to `struct_load`, clean `asce7_seismic.py` + edge twist-reversal helpers, add `TORSION_MODE` default in `struct_agent`. | `[x]` | Passed across all 8 packages (`struct_core` 220, `fem2d` 120, `fem3d` 210, `structdyn` 115, `struct_load` 107, `struct_gui` 111, `struct_link` 300 passed / 1 skipped incl. live CSI, `struct_agent` 203 passed incl. live CSI) |
| **M2** | `struct_load` accidental torsion engine: per-level $B_\perp$, directional COM moments, §12.8.4.2.1 screening/gate, TIR & non-iterated $A_x$, 32-set orthogonal combinations (including aspect ratio $> 3.3$ test), procedural `TorsionFinding`s, §12.3.4.2 vs §12.3.4.2.1 redundancy, §12.8.6 story-level vertically aligned edge drifts, and §12.9.1.5 triggers. | `[~]` (open: story levels in models without floor beams or `stories`) | `struct_core` 220 passed, `struct_load` 115 passed, `struct_agent` (`-m "not csi and not live"`) 197 passed / 7 deselected, oracle `test_benchmark_suite.py` 262 passed / 2 skipped (0 shifts); `struct_link` and live CSI skipped (`struct_link` unchanged; non-eccentric combinations unchanged) |
| **M3** | Live CSI RSA probe & D14 derivation; static $M_{ta}$ RSA accidental torsion in `fem3d` and `structdyn`. | `[ ]` | Planned. Acceptance tests in §4 (T0 probe first) |
| **M4** | `struct_link` SAP2000 27 & ETABS 23 exchange (`ResponseSpectrum` eccentricity/overrides, Auto Seismic diaphragm eccentricity) and live verification (`ux == uy`) to existing comparison tolerances. Probe live in ETABS 23 how Story Max/Avg Drifts treats diaphragm points without a joint below (cantilever slab edges); then decide whether to evaluate the rigid-body field of the supporting lower diaphragm at the projected point instead of refusing. | `[ ]` | Planned |
| **M5** | `struct_agent` tools (`loads.py`, `analysis.py`, `dynamics.py`, `frame_stability.py`, `design.py`), `aci318` adapter propagation, schemas, prompts, and `research_paper/experiment_run.md` log. | `[ ]` | Planned |
| **M6** | Finalize plan, update `ROADMAP.md` & `CHANGELOG.md`, full monorepo regression. | `[ ]` | Planned |

---

## 4. M3 Acceptance Tests (fixed; written before implementation)

These tests define M3. Do not change their models, tolerances, or expected numbers. If a test fails, stop and
report the numbers. The expected values come from an independent closed-form script,
`fem3d/tests/reference_rsa_torsion_p3.py`. It imports only `numpy` and `scipy` and nothing from the ecosystem. It is committed with this plan. Tests may import it, and they also hard-code the numbers below, so that a change
to the script is caught.

### 4.1 Reference model P3

The model is a three-story shear building, so the stiffness and mass matrices have a closed form.

| Item | Value |
|---|---|
| Units | `Units(force="kN", length="m")`; `NodalMass` in kg (the model mass unit for kN and m) |
| Plan | 12.0 m (X) x 8.0 m (Y). Corners c0 (0, 0), c1 (12, 0), c2 (0, 8), c3 (12, 8) |
| Story heights | 4.0, 3.5, 3.5 m (levels at z = 4.0, 7.5, 11.0); `base_elevation = 0.0`; `stories` named L1 to L3 |
| Material | `ElasticMaterial` E = 3.0e7 kN/m², nu = 0.25, rho = 0 |
| Columns | One per corner per story. `GeneralSection` with A = d², I2 = I3 = d⁴/12, J = 0.1406 d⁴. Side d (c0, c1, c2, c3): story 1 (0.50, 0.85, 0.50, 0.50), story 2 (0.45, 0.70, 0.45, 0.45), story 3 (0.35, 0.40, 0.35, 0.60) |
| Supports | Base joints `Support.fixed_3d`. Every floor joint `Support(uz=True, rx=True, ry=True)`, so each column acts with 12EI/h³ laterally and GJ/h in torsion |
| Diaphragms | Rigid `axis="Z"` diaphragms D1, D2, D3, one per level, holding the four corner joints. B_perp = 8.0 m for X and 12.0 m for Y (joint extents) |
| Masses | `NodalMass(ux=m, uy=m)` with ux == uy (ETABS 23 safe). m in t, enter 1000 m in kg. Level 1 (40, 40, 60, 60), level 2 (25, 35, 25, 35), level 3 (20, 20, 15, 15). Mass source: added mass only |
| Analysis | No self-weight, no shear deformation, lumped mass, 9 modes (all) |
| Spectrum | Constant Sa = 0.5 g = 4.903325 m/s² at every period. 5% damping. CQC (Der Kiureghian coefficient). `scale_factor` 1.0 unless a test says otherwise |
| Eccentricity | `eccentricity_ratio = 0.05`, e_i = A_x,i x 0.05 x B_perp |

Check already made by the reviewer: the centered RSA edge displacements of P3 in fem3d (struct_core adapter, the
current code) equal the closed form to 2.5e-15 relative. The periods are 0.417003721, 0.290683999, 0.227205037,
0.192203699, 0.148194535, 0.111023899, 0.106263456, 0.083942259, and 0.072441898 s.

### 4.2 Quantities

For X loading, the quantities are:
- ux at the edge points (0, 0) and (0, 8) of each level (`ux_L1_y0` ... `ux_L3_y8`);
- the story-3 drift at (0, 8) (`drift_S3_y8`);
- the X shear of column c1 in story 1 (`shearx_C2_S1`).

For Y loading, use uy at (0, 0) and (12, 0), the story-3 drift at (12, 0), and the Y shear of column c1 in story 1.
All values are magnitudes of the RSA envelope.

### 4.3 Candidate rules for M_ta under RSA

ASCE 7-22 §12.9.1.5 requires a static M_ta per §12.8.4.2 and §12.8.4.3, combined with the scaled MRSA results.
C12.9.1.5 says the "total seismic lateral forces obtained from MRSA" are applied at an offset from the center of
mass. The CSI manuals do not state their rule. The candidates are listed below. Here r is the centered RSA envelope,
and s is the static response to the moments.

| Rule | Story force F_i at diaphragm i | Total |
|---|---|---|
| R1 | V_i − V_{i+1}, from the CQC-combined story shears | r + abs(s) |
| R2 | Modal force F_in. The static response s_n is computed per mode | r + CQC_n(s_n) |
| R3 | Modal force F_in. Combined inside the modal sum | max(CQC_n(r_n + s_n), CQC_n(r_n − s_n)) |
| R4 | CQC_n(F_in), the CQC of the modal diaphragm forces | r + abs(s) |
| R0 | ELF story force F_x of §12.8.3 (not MRSA; listed for completeness, not probed) | r + abs(s) |

The sign convention for M_ta is: X force with +Y shift gives Mz = −e Fx. Y force with +X shift gives Mz = +e Fy.

### 4.4 Gate T0: live D14 probe (before any solver code)

Write the probe as a live test, `struct_link/tests/test_rsa_torsion_probe.py`. It runs only with `pytest --csi`.

- **Model:** build P3 as a `struct_core` project, with a `ModalAnalysis` of 9 modes and `ResponseSpectrumAnalysis`
  cases in X and Y. Give them `sds = sd1 = None`, `scale_factor = 4.903325` (0.5 g), CQC, and
  `damping_ratio = 0.05`. Without `sds` and `sd1`, `struct_link` sends a unit user spectrum (Sa = 1.0 at every
  period), so the scale factor gives the constant 0.5 g of §4.1.
- **Push:** use `Sap2000LiveSession.push_project` and `EtabsLiveSession.push_project`. For EigenTol = 1e-11 and the
  section properties (J; shear deformation off), reuse what `verify_project_with_sap2000` and
  `verify_project_with_etabs` do. Do not re-implement them.
- **Eccentricity:** `push_project` writes eccentricity 0. Set it afterwards with the raw API on `session.sap_model`
  (`LoadCases.ResponseSpectrum.SetEccentricity` and `SetDiaphragmEccentricityOverride`). Check the ETABS signatures
  in `references/CSI_OAPI_html_ETABS/`. Exporting the eccentricity from `struct_core` is M4.
- **Runs:** for X and Y,
  - **A0:** eccentricity 0;
  - **A1:** `SetEccentricity(0.05)`;
  - **A2:** `SetDiaphragmEccentricityOverride` with lengths e = A_x x 0.05 x B_perp, for A_x = (1.0, 1.2, 1.5) at
    (D1, D2, D3).
- **Read:** the quantities of §4.2, with the existing `struct_link` result readers (joint displacements and frame
  forces of RS cases).
- **Compare** with `fem3d/tests/p3_reference_values.txt` and `fem3d/tests/reference_rsa_torsion_p3.py`. Do not edit
  either file.

Pass criteria:
1. **A0** equals the "RSA centered" column to 1e-6 relative for every quantity. If it does not, the model differs.
   Stop and report.
2. **A1** equals exactly one of the columns R1 to R4 to 1e-6 relative for all 16 quantities (X and Y). Record which
   column it is, for each program. If no column matches, record the raw numbers in D14 and stop.
3. **A2** equals the same column of the A_x = (1.0, 1.2, 1.5) tables. This confirms that the overrides are lengths,
   about the center of mass.

Record the result in D14 with the program versions. Per decision U1, the ecosystem uses the rule that the CSI
programs use if it is R1, R2, or R4. All three are readings of C12.9.1.5. If the CSI result is R3, if ETABS and
SAP2000 differ, or if no column matches, stop and ask the user. R3 is not a static moment "combined with" the MRSA
results.

### 4.5 Implementation tests

Use the chosen column (R*) of Appendix A. The tolerance is 1e-9 relative unless stated.

T1 to T6, T8, and T9 are solver-level tests in `fem3d/tests`. They call `Structure.response_spectrum_analysis` with
the constant spectrum (`spectrum_curve` returning 4.903325 m/s² for every period). An ASCE 7-22 design spectrum
cannot be constant over all nine P3 periods. Also add one wiring test: the same P3 run through the path that M3 adds
from `struct_core` (`ResponseSpectrumAnalysis.eccentricity_ratio` and `diaphragm_ax`) gives the solver-level result to
1e-12. T7 tests the `struct_load` function that prepares the RSA torsion input from the M2 report. T10 tests the
combinations. The test files are named in the Step 2 decision (§4.7).

- **T1. No change without eccentricity.** With `eccentricity_ratio = 0`, the RSA results of P3 and of every
  existing RSA test are identical to the current code (1e-12). The oracle `research_paper/tests/test_benchmark_suite.py`
  passes unchanged.
- **T2. X direction, A_x = 1.** All 8 quantities equal column R*. The result also records, per diaphragm:
  - `rsa_story_force`, equal to the R* story forces of Appendix A;
  - `perpendicular_dimension` and its source;
  - `eccentricity_ratio`;
  - `ax` and its source;
  - `accidental_moment`, equal to e_i x F_i.
- **T3. X direction, A_x = (1.0, 1.2, 1.5)** through `ResponseSpectrumAnalysis.diaphragm_ax`: all 8 quantities equal
  column R* of that table.
- **T4. Y direction:** T2 and T3 repeated for Y.
- **T5. Envelope and signs.** For every quantity, the design envelope is [−(r + abs(s)), +(r + abs(s))] for R1 and
  R4, and [−(r + CQC_n(s_n)), +(r + CQC_n(s_n))] for R2. Both the +shift and the −shift static cases are
  considered. Their responses are equal and opposite here, because A_x is the same for both signs (see T7c).
- **T6. Scaling.** Scale the MRSA by 1.37, as the §12.9.1.4.1 factor V/V_t would. Every T2 quantity becomes 1.37 times
  its T2 value, because M_ta comes from the scaled MRSA forces (U1 excludes R0). This holds both when the factor
  scales the spectrum and when it scales the results afterwards, as `struct_agent` `run_response_spectrum` does. The
  drift scaling of §12.9.1.4.2 is M5.
- **T7. Gates and findings** (the `struct_load` RSA torsion preparation function):
  - **a.** Accidental torsion required by the M2 report (`accidental_torsion_required is True`), and an RSA case with
    `eccentricity_ratio == 0`: `TorsionFinding(status="fail", clause="ASCE 7-22 §12.9.1.5")`, with no invented DCR.
  - **b.** `ax_amplification_required is True`, and `diaphragm_ax` missing a Z diaphragm: `ValueError` naming the
    diaphragms. The "1.0 when omitted" rule applies only when A_x is not required. *(User decision U4.)*
  - **c.** `diaphragm_ax` derived from an M2 report where A_x(+) ≠ A_x(−): each diaphragm gets max(A_x(+), A_x(−))
    for the RSA direction, per §12.8.4.3 "the more severe loading for each element". The source is recorded.
    *(User decisions U2 and U3.)*
  - **d.** SDC B with TIR > 1.4: M_ta is applied, and A_x is 1.0 for every diaphragm (§12.8.4.3 applies to SDC C–F
    only). The report says so.
  - **e.** `eccentricity_ratio > 0` on a 2D model or a 3D model without Z diaphragms: `ValueError`, never a silent
    skip. ETABS ignores eccentricity without diaphragms; we do not.
- **T8. Two towers at the same levels.** Build one model holding P3 and a copy of P3 shifted by +30 m in X, with the
  level-3 masses changed to (30, 30, 10, 10). The towers are not connected and have their own diaphragms at the same
  elevations. Each tower's quantities equal those of the same tower analyzed alone, to 1e-9, and the first tower also
  equals Appendix A. This checks that the story force is taken per diaphragm. Combined story shears of both towers
  must not enter M_ta. If T0 selects R1, the Step 2 decision must define the story shear of a diaphragm that shares
  its level with another diaphragm.
- **T9. Units.** P3 converted to (kN, mm) and to (kip, in) with `convert_project_units` gives the T2 values after
  conversion back, to 1e-9.
- **T10. Orthogonal sets (§12.5.1.2, §12.5.4(a), §12.8.4.2.2 item 3).** With RSA X and Y cases and torsion required, the generated
  combinations hold both placements of the static torsion:
  - 100% X with torsion + 30% Y centered;
  - 100% X centered + 30% Y with torsion;
  - the same pair for Y.

  Each combination must keep the RSA cases sign-less (as `struct_agent` `_seismic_design_envelope` does today) and
  add the static torsion for each sign. Check the arithmetic on P3: each combination's envelope equals the factored
  sum of its case results. The case results themselves are fixed by T2 to T4. The reference script gives
  single-direction quantities only, so do not extend it. The M2 rule of replacing centered ELF cases with eccentric
  ones does not apply here: under RSA the static torsion is added to the RSA case.

### 4.6 User decisions (approved 2026-11-24)

- **U1.** The M_ta rule is the one the CSI programs use, found by T0, if it is R1, R2, or R4. In any other outcome,
  stop and ask the user.
- **U2.** A_x under RSA comes from the M2 ELF eccentric cases at A_x = 1. Those are the cases TIR is defined on
  (§12.3.2.1.1), and they give one value per level and direction. The C12.9.1.5 alternative (CQC of per-mode edge
  displacements) is not used.
- **U3.** RSA uses max(A_x(+), A_x(−)) per diaphragm and direction. It is conservative, follows §12.8.4.3 ("the more
  severe loading for each element"), fits the one-value-per-diaphragm `diaphragm_ax`, and a CSI eccentricity override
  can express it.
- **U4.** When A_x is required, a missing `diaphragm_ax` entry is an error, not 1.0. Change the M1 field description
  "defaults to 1.0 when omitted" to match, and record the change in the `struct_core` changelog.

### 4.7 Step 2 decision (written after T0, reviewed before solver code)

Add a decision D16 to §2 that settles each item below. Name every new public function, parameter, and schema field.
List any new default as a question for the user, and do not add it.

1. **Rule:** the rule chosen by T0 (R1, R2, or R4), with the probe numbers. For R1, define the story shear of a
   diaphragm that shares its level with another diaphragm (T8).
2. **Solver placement:** where the static torsion is computed. Candidates are `fem3d`
   `Structure.response_spectrum_analysis`, a new `fem3d` function, or `structdyn`. Cover:
   - how the per-diaphragm modal inertia forces are formed;
   - how the ± static cases are solved;
   - what the RSA output returns (sign-less r, the signed s per sign, or CQC_n(s_n) for R2).
3. **`struct_core` schema:** the per-diaphragm RSA torsion record of T2 (`rsa_story_force`, `perpendicular_dimension`
   and its source, `eccentricity_ratio`, `ax` and its source, `accidental_moment`), and where it is stored. Also the
   new description of `ResponseSpectrumAnalysis.diaphragm_ax` under U4.
4. **Wiring from `struct_core`:** how `ResponseSpectrumAnalysis.eccentricity_ratio` and `diaphragm_ax` reach the
   solver. Today no package reads them.
5. **`struct_load` preparation function (T7):** its name and signature. It takes the M2 `TorsionalIrregularityReport`
   and an RSA case and returns findings and `diaphragm_ax` = max(A_x(+), A_x(−)) per diaphragm (U2, U3). It raises
   the U4 error.
6. **Combinations (T10):** how the sign-less RSA cases and the signed static torsion cases enter
   `generate_asce7_combinations` and `superpose_results`, including the 100% + 30% placements.
7. **Test files:** the file of each test T1 to T10.

### Appendix A. Expected values (from `reference_rsa_torsion_p3.py`)

Columns: RSA centered, R1, R2, R3, R4, and s_R1 (signed static response to the R1 moments, +shift).

```text
Periods [s]: 0.417003721 0.290683999 0.227205037 0.192203699 0.148194535 0.111023899 0.106263456 0.083942259 0.072441898

=== Direction X, Ax per level = [1.0, 1.0, 1.0], e_i = 0.4000, 0.4000, 0.4000 m
Story shears (CQC) [kN]: 1289.565775291 846.967646894 437.728822286
R1 story forces [kN]:    442.598128397 409.238824608 437.728822286
R4 story forces [kN]:    550.787296836 447.016527479 437.728822286
quantity             RSA centered                R1                R2                R3                R4      s_R1(+shift)
ux_L1_y0         3.5758581804e-03  3.6461725278e-03  3.6461725278e-03  3.6449090798e-03  3.6541314590e-03 -7.0314347335e-05
ux_L1_y8         6.4375804088e-03  6.7663738126e-03  6.7663738126e-03  6.7252575514e-03  6.8035901729e-03  3.2879340386e-04
ux_L2_y0         6.8270535683e-03  6.9623832277e-03  6.9607109070e-03  6.9584744583e-03  6.9732420679e-03 -1.3532965944e-04
ux_L2_y8         1.0328855214e-02  1.0880495264e-02  1.0873921256e-02  1.0805580256e-02  1.0927651360e-02  5.5164005013e-04
ux_L3_y0         1.4859758168e-02  1.5265588617e-02  1.5256031225e-02  1.5241231619e-02  1.5276447457e-02 -4.0583044893e-04
ux_L3_y8         1.2337256270e-02  1.2964854466e-02  1.2951855636e-02  1.2883565131e-02  1.3012010562e-02  6.2759819636e-04
drift_S3_y8      2.2554645618e-03  2.3314227080e-03  2.3314227080e-03  2.3262631146e-03  2.3314227080e-03  7.5958146231e-05
shearx_C2_S1     8.7497827467e+02  8.9218352253e+02  8.9218352253e+02  8.9187436890e+02  8.9413099683e+02 -1.7205247863e+01

=== Direction X, Ax per level = [1.0, 1.2, 1.5], e_i = 0.4000, 0.4800, 0.6000 m
Story shears (CQC) [kN]: 1289.565775291 846.967646894 437.728822286
R1 story forces [kN]:    442.598128397 409.238824608 437.728822286
R4 story forces [kN]:    550.787296836 447.016527479 437.728822286
quantity             RSA centered                R1                R2                R3                R4      s_R1(+shift)
ux_L1_y0         3.5758581804e-03  3.6625690395e-03  3.6612906160e-03  3.6596305477e-03  3.6709399411e-03 -8.6710859092e-05
ux_L1_y8         6.4375804088e-03  6.8430447214e-03  6.8370667489e-03  6.7854233617e-03  6.8821874758e-03  4.0546431266e-04
ux_L2_y0         6.8270535683e-03  7.0018631430e-03  6.9986965157e-03  6.9954170836e-03  7.0137139354e-03 -1.7480957474e-04
ux_L2_y8         1.0328855214e-02  1.1036286904e-02  1.1023034433e-02  1.0936797158e-02  1.1087357341e-02  7.0743169061e-04
ux_L3_y0         1.4859758168e-02  1.5440318927e-02  1.5429268586e-02  1.5406908797e-02  1.5452169720e-02 -5.8056075898e-04
ux_L3_y8         1.2337256270e-02  1.3158625180e-02  1.3138376500e-02  1.3051335785e-02  1.3209695617e-02  8.2136890996e-04
drift_S3_y8      2.2554645618e-03  2.3694017812e-03  2.3694017812e-03  2.3617826219e-03  2.3694017812e-03  1.1393721935e-04
shearx_C2_S1     8.7497827467e+02  8.9619559204e+02  8.9588277403e+02  8.9547657122e+02  8.9824387155e+02 -2.1217317370e+01

=== Direction Y, Ax per level = [1.0, 1.0, 1.0], e_i = 0.6000, 0.6000, 0.6000 m
Story shears (CQC) [kN]: 1192.583798435 738.337702270 307.515669120
R1 story forces [kN]:    454.246096165 430.822033150 307.515669120
R4 story forces [kN]:    521.050763236 457.139010621 307.515669120
quantity             RSA centered                R1                R2                R3                R4      s_R1(+shift)
uy_L1_x0         1.0071751915e-02  1.0755901426e-02  1.0755901426e-02  1.0537415953e-02  1.0809322517e-02 -6.8414951099e-04
uy_L1_x12        3.3413415611e-03  3.4876508416e-03  3.4876508416e-03  3.4701796603e-03  3.4990752470e-03  1.4630928048e-04
uy_L2_x0         1.6207659906e-02  1.7328905430e-02  1.7318994360e-02  1.6932925795e-02  1.7397906175e-02 -1.1212455242e-03
uy_L2_x12        6.3507425061e-03  6.6245741621e-03  6.6220416166e-03  6.5893965591e-03  6.6405439178e-03  2.7383165602e-04
uy_L3_x0         2.3311587285e-02  2.4891732552e-02  2.4850623620e-02  2.4228124101e-02  2.4960733297e-02 -1.5801452667e-03
uy_L3_x12        8.7343148899e-03  9.0968883534e-03  9.0884055924e-03  9.0440450717e-03  9.1128581091e-03  3.6257346352e-04
drift_S3_x12     2.5309407292e-03  2.6196825367e-03  2.6196825367e-03  2.6048911861e-03  2.6196825367e-03  8.8741807499e-05
sheary_C2_S1     8.1759430231e+02  8.5339478302e+02  8.5339478302e+02  8.4911975216e+02  8.5619022569e+02  3.5800480708e+01

=== Direction Y, Ax per level = [1.0, 1.2, 1.5], e_i = 0.6000, 0.7200, 0.9000 m
Story shears (CQC) [kN]: 1192.583798435 738.337702270 307.515669120
R1 story forces [kN]:    454.246096165 430.822033150 307.515669120
R4 story forces [kN]:    521.050763236 457.139010621 307.515669120
quantity             RSA centered                R1                R2                R3                R4      s_R1(+shift)
uy_L1_x0         1.0071751915e-02  1.0893537611e-02  1.0884602833e-02  1.0634368086e-02  1.0949978154e-02 -8.2178569572e-04
uy_L1_x12        3.3413415611e-03  3.5170851258e-03  3.5151743725e-03  3.4932630290e-03  3.5291552582e-03  1.7574356470e-04
uy_L2_x0         1.6207659906e-02  1.7608575612e-02  1.7587861084e-02  1.7128452045e-02  1.7683711739e-02 -1.4009157060e-03
uy_L2_x12        6.3507425061e-03  6.6954467395e-03  6.6904525475e-03  6.6472456874e-03  6.7129712923e-03  3.4470423338e-04
uy_L3_x0         2.3311587285e-02  2.5400852605e-02  2.5345321959e-02  2.4563183259e-02  2.5475988733e-02 -2.0892653199e-03
uy_L3_x12        8.7343148899e-03  9.2121318345e-03  9.2004106310e-03  9.1383499887e-03  9.2296563873e-03  4.7781694463e-04
drift_S3_x12     2.5309407292e-03  2.6640534405e-03  2.6640534405e-03  2.6422079745e-03  2.6640534405e-03  1.3311271125e-04
sheary_C2_S1     8.1759430231e+02  8.6059707068e+02  8.6012952764e+02  8.5476803158e+02  8.6355051657e+02  4.3002768362e+01
```
