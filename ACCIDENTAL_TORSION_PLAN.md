# Accidental Torsion and Torsional Irregularity Plan (ASCE 7-22)

Status: Complete (M1-M6).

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
- Store `direction` (`'x'`, `'y'`), `eccentricity_axis` (`'x'`, `'y'`), `eccentricity_sign` (`+1` or `-1`), and unamplified `eccentricity_ratio` (ASCE 7-22 §12.8.4.2.2 item 2, `0.05` for 5%; guarded `<= 0.15` to catch entering `5` instead of `0.05`) as validated structured fields on `LoadPattern`. Combination generation reads these structured fields, never the ID string.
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
  1. Unamplified ratio $\varepsilon$: `LoadPattern.eccentricity_ratio` and `ResponseSpectrumAnalysis.eccentricity_ratio` (default `0.05` when active; guarded `<= 0.15` = $0.05 \times 3.0$ to reject entering `5` instead of `0.05`).
  2. Plan dimension $B_{\perp,d}$ (model length unit): computed from diaphragm joint extents ($\max(y)-\min(y)$ for X load, $\max(x)-\min(x)$ for Y load), or taken from `Diaphragm.dimension_y` / `Diaphragm.dimension_x` when set (for slab edges extending beyond outermost framing joints). Converted automatically by `convert_project_units`.
  3. Per-diaphragm amplification factor $A_{x,d} \in [1.0, 3.0]$: stored on `ResponseSpectrumAnalysis.diaphragm_ax` (defaults to `1.0` when omitted) and reported in `TorsionalIrregularityReport`. No separate RSA eccentricity length override field exists in `struct_core`.
- **Precedence and reporting:** Only $B_\perp$ can be overridden (`Diaphragm.dimension_y` for X forces and `Diaphragm.dimension_x` for Y forces take precedence over joint extents). Both `TorsionCaseEvaluation` and `StoryTorsionSummary` record the exact `perpendicular_dimension` used and `perpendicular_dimension_source` (`"diaphragm_override"` or `"joint_extents"`).
- **CSI exchange (`struct_link`):** At CSI export, if $A_{x,d} = 1.0$ and $B_{\perp,d}$ equals joint extents for every diaphragm, only `SetEccentricity(eccentricity_ratio)` is written; otherwise `SetDiaphragmEccentricityOverride` receives the derived length $e_{\perp,d} = A_{x,d} \cdot \varepsilon \cdot B_{\perp,d}$. At CSI import, an override length $e_{\text{csi},d}$ converts to `diaphragm_ax[d] = e_csi / (eccentricity_ratio * B_perp)` when `eccentricity_ratio > 0` and $1.0 \le A_x \le 3.0$ (with an import note); otherwise import refuses under `allow_partial_import=False` (or records in `dropped_items` under `True`).
- Confirm the exact joint-extent rule in live ETABS 23 and SAP2000 27 probes in M4, rather than relying on manuals alone.

### D13a. Extreme Twist Reversal ($\Delta_{\text{avg}} \le 0$ and $\delta_{\text{avg}} \le 0$) and Report Consistency
- **Sign orientation of edge drifts and displacements:** Edge drifts ($\Delta_1, \Delta_2$) and edge displacements ($\delta_1, \delta_2$) are oriented positive in the direction of the applied seismic force (from `LoadPattern.direction`, cross-checked against the resultant diaphragm lateral force on that level), not by the global $+X/+Y$ coordinate sign. A symmetric structure loaded in $-X$ therefore gives the same positive $\Delta_{\text{avg}}$, $\Delta_{\max}$, and TIR as $+X$, and the reversal rule triggers only for genuine torsional reversal opposing the applied load.
- **Unbounded TIR ($\Delta_{\text{avg}} \le 0$):** Under extreme torsional twist where one edge moves against the applied load such that $\Delta_{\text{avg}} \le 0$, $\Delta_{\max} / \Delta_{\text{avg}}$ is undefined or negative. `TorsionCaseEvaluation.tir` is stored as `None` with `tir_unbounded = True` (JSON-safe), and treated as exceeding every finite TIR threshold (`tir_gt_1_2 = True`, `tir_gt_1_4 = True`, `tir_gt_1_6 = True`, and contributing to `tir_gt_1_4_both_directions_at_any_level`).
- **Reversed $A_x$ ($\delta_{\text{avg}} \le 0$):** Per ASCE 7-22 §12.8.4.3 (*"not required to exceed 3.0"*), `ax` is set to `3.0` with `ax_raw = None` and `ax_clamped = "max_3.0_reversal"`. Low-level `calculate_torsional_amplification(delta_max, delta_avg)` continues to raise `ValueError` for `delta_avg <= 0`; the torsion engine and schemas use `evaluate_tir_from_edges` and `evaluate_torsional_amplification_from_edges`.
- **Report consistency invariant:** `TorsionalIrregularityReport` validates all derived summary flags (`tir_x`, `tir_y`, `tir_max`, `tir_unbounded`, `tir_gt_1_2`, `tir_gt_1_4`, `tir_gt_1_4_both_directions_at_any_level`, `tir_gt_1_6`, `ax_max`, and `type_1_status`) directly against `evaluations` whenever `evaluations` is non-empty.

### D14. RSA Derivation (decided 2026-11-24, except the CSI probe result)
Code basis: ASCE 7-22 §12.9.1.5 (p. 128) requires a static $M_{ta}$ per §12.8.4.2 and §12.8.4.3, combined with the
scaled MRSA results of §12.9.1.4. Commentary C12.9.1.5 (p. 674) applies the total lateral forces from the MRSA at an
offset from the center of mass. The CSI manuals (ETABS 23 Lateral Loads Manual §2.2.3; the SAP2000 OAPI pages of
`ResponseSpectrum.SetEccentricity` and `SetDiaphragmEccentricityOverride`) describe the inputs but not how the
programs form $M_{ta}$ in a response spectrum case.
1. **Story forces for $M_{ta}$ (U1, decided 2026-11-25):** the ecosystem uses **`R1`**, the **ETABS `23.3.2`** rule ($F_i = V_i - V_{i+1}$ from CQC-combined story shears, combined as $\pm(r + |s|)$), for three reasons:
   - (a) `R1` is the story force of Commentary C12.9.1.5;
   - (b) the SAP2000 `27.1.0` per-joint CQC rule depends on how a floor's mass is split among joints, because a sum of per-joint CQC values is at least the CQC of their sum ($\sum_{j} \mathrm{CQC}_n(f_{jn}) \ge \mathrm{CQC}_n(\sum_j f_{jn})$), and it also adds torsion from inertia forces perpendicular to the excitation, beyond §12.8.4.2.2 item 2;
   - (c) the main target is the engineer's ETABS model.
   - **T0 probe result (2026-11-24, updated 2026-11-25 without workaround after `struct_link` precision fix; `struct_link/tests/test_rsa_torsion_probe.py`):**
     - **ETABS `23.3.2`:** A0 matches `centered` to `5.961e-15` max relative difference (`4.614e-15` in initial probe). Both **A1** (`SetEccentricity(0.05)`) and **A2** (per-diaphragm overrides via `DatabaseTables` `"Load Case Definitions - Response Spectrum"` columns `OverStory`, `OverDiaph`, `OverEccen`) match **`R1`** to **`5.952e-15`** (A1) and **`4.576e-15`** (A2) max relative difference across all 16 quantities (other candidates: `R2` `1.654e-03`/`2.191e-03`, `R3` `2.739e-02`/`3.410e-02`, `R4` `5.470e-03`/`5.688e-03`). *(ETABS note for M4: `ETABSv1.cCaseResponseSpectrum` has `GetDiaphragmEccentricityOverride` but **no `SetDiaphragmEccentricityOverride`**; per-diaphragm overrides are written via `DatabaseTables` `"Load Case Definitions - Response Spectrum"` (`OverStory`, `OverDiaph`, `OverEccen`). Also fixed the `struct_link` `:g` formatting bug so `TransAccSF = 4.903325` is sent cleanly by `push_project`.)*
     - **SAP2000 `27.1.0`:** A0 matches `centered` to `2.695e-15` (`3.846e-15` initially) max relative difference. Neither **A1** (`SetEccentricity(0.05)`) nor **A2** (`SetDiaphragmEccentricityOverride`) matches any of `R1`–`R4` within `1e-6` (A1 max rel diff: `R1=2.292e-02`, `R2=2.461e-02`, `R3=5.093e-02`, `R4=2.009e-02`; A2 max rel diff: `R1=3.057e-02`, `R2=3.283e-02`, `R3=6.572e-02`, `R4=2.753e-02`). Reverse-engineering shows SAP2000 `27.1.0` uses a per-joint CQC rule $M_{ta,d} = \sum_{j \in d} \max(e_y \cdot \mathrm{CQC}_n(f_{x,jn}),\, e_x \cdot \mathrm{CQC}_n(f_{y,jn}))$ combined statically as $r + |s|$ (with $e_y = \varepsilon B_y, e_x = \varepsilon B_x$ in A1 and $e_y = e_x = e_{\text{override}}$ in A2), matching all 16 CSI quantities to **`4.057e-15`** (A1) and **`3.313e-15`** (A2). Classified as a **known difference** for M4 (the way the ETABS `I_zz` difference is).
   - **T0b two-tower probe result (2026-11-25, ETABS `23.3.2`, T8 model in `struct_link/tests/test_rsa_torsion_probe.py`):**
     - Run A1 (`SetEccentricity(0.05)`, X and Y) on Tower A alone (`9` modes; matches Appendix A `R1` to `8.371e-15`), Tower B alone (`+30 m` in X, level-3 masses `(30, 30, 10, 10)` t; `9` modes), and the combined T8 model (`18` modes, disconnected towers with separate diaphragms `TA_D1..3` and `TB_D1..3` on shared stories `L1`, `L2`, `L3`).
     - **Result:** Each tower in the combined ETABS model does **not** equal its own standalone run to `1e-9`:
       - **Tower A (combined vs. alone):** max relative difference = **`3.233e-03`** (at `X.ux_L2_y8`); `within_1e-9 = False`.
       - **Tower B (combined vs. alone):** max relative difference = **`5.235e-03`** (at `X.ux_L2_y8`); `within_1e-9 = False`.
     - ETABS `23.3.2` does **not** treat diaphragms on a shared story independently (`Tower A` max rel diff `3.233e-03`, `Tower B` `5.235e-03`, both `> 1e-9`). ETABS's rule for shared stories was not identified. Per user decision (2026-11-25), keep the per-diaphragm multi-tower `R1` definition in D16 (T8 requires per-diaphragm story forces) and record this shared-story discrepancy as an **ETABS known difference** for M4.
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

### D16. M3 RSA Accidental Torsion Design (2026-11-25, revised after Part 1 review)

Settles all seven items of §4.7 plus derived-quantity envelopes using **`R1`**, the ETABS `23.3.2` rule (D14 / U1). All names below are canonical across the ecosystem with no aliases or hidden fallbacks.

1. **Rule (`R1`), multi-diaphragm stories (T8), and complete `diaphragm_ax`:**
   - For each horizontal RSA case (`direction` in `"X"`, `"Y"`), **`R1`** computes static diaphragm torsional moments $M_{ta,d}$ from CQC-combined (or case modal rule SRSS/ABS) per-diaphragm story shears and combines the static torsional response with the centered RSA envelope $r$ as the symmetric envelope $\pm(r + |s|)$. Probe reference errors on P3 in ETABS `23.3.2`: A0 `5.961e-15`, A1 `5.952e-15`, A2 `4.576e-15`.
   - **Multi-diaphragm-per-level definition:**
     - Let $F_{kn}$ be the modal inertia force resultant of rigid `axis="Z"` diaphragm $k$ in the excitation direction, from the scaled MRSA.
     - Let $S_d$ be diaphragm $d$ together with every rigid `axis="Z"` diaphragm $k$ strictly above it ($z_k > z_d$) whose 2D plan footprint (convex hull of its joints) overlaps the convex-hull footprint of $d$.
     - $V_d = \mathrm{CQC}_n\!\left(\sum_{k \in S_d} F_{kn}\right)$, where $\mathrm{CQC}_n$ denotes the RSA case's modal combination rule (CQC with `damping_ratio`, SRSS, or ABS).
     - $F_d = V_d - \mathrm{CQC}_n\!\left(\sum_{k \in S_d,\, k \neq d} F_{kn}\right)$; the second term is `0.0` when no overlapping diaphragm lies above $d$.
     - $e_{\perp,d} = A_{x,d} \cdot \varepsilon \cdot B_{\perp,d}$ and $M_{ta,d} = e_{\perp,d} \cdot F_d$, applied about the diaphragm master `rz` DOF (`Mz = -M_{ta,d}` for X loading with $+Y$ COM shift; `Mz = +M_{ta,d}` for Y loading with $+X$ COM shift).
     - With one diaphragm per level, $S_d$ is diaphragm $d$ and all levels above it, so $V_d = V_i$, the second term is $V_{i+1}$, and $F_d = V_i - V_{i+1}$, identical to Appendix A `R1`.
     - For two disconnected towers on shared stories (T8), their convex-hull footprints do not overlap, so each tower has independent $S_d$, $V_d$, $F_d$, and $M_{ta,d}$. In T0b, ETABS `23.3.2` does not treat diaphragms on a shared story independently (`Tower A` max `3.233e-03`, `Tower B` `5.235e-03`); ETABS's rule for shared stories was not identified. This discrepancy is recorded as an ETABS known difference in M4 while keeping the per-diaphragm definition.
   - **Complete `diaphragm_ax` requirement and refusals (no implicit `1.0`):** When `eccentricity_ratio > 0`, `diaphragm_ax` MUST name every rigid `axis="Z"` diaphragm in the model, with `1.0` written explicitly where $A_x$ amplification is not required; missing or unknown diaphragm IDs raise `ValueError` in `fem3d.Structure.response_spectrum_analysis`, `fem3d.solve_response_spectrum_from_core`, and `struct_core.validate_structural_model`. Also refuse 2D models (`dimension != "3D"`), 3D models without `axis="Z"` rigid diaphragms, vertical RSA (`direction == "Z"`), `eccentricity_ratio < 0` or `> 0.15`, and non-finite or out-of-range `Ax` (`< 1.0` or `> 3.0`).

2. **Solver placement (`fem3d` vs. `structdyn`) and mass outside diaphragms:**
   - `structdyn.ResponseSpectrumAnalysis` remains unchanged as a pure reduced-DOF modal spectrum solver; `fem3d` reuses `structdyn`'s CQC/SRSS/ABS modal combination rule helpers for combining scalar modal story-shear series $\sum F_{kn}$ and derived-quantity series (Item 7).
   - Add module **`fem3d/fem3d/rsa_torsion.py`** called by **`fem3d.Structure.response_spectrum_analysis`** when `eccentricity_ratio > 0.0`. Extend **`fem3d.RigidDiaphragm`** (`fem3d/fem3d/diaphragm.py`) and **`fem3d.Structure.add_diaphragm`** with `dimension_x: Optional[float] = None` and `dimension_y: Optional[float] = None`.
   - **Parameters on `fem3d.Structure.response_spectrum_analysis`:** `eccentricity_ratio: float = 0.0` *(approved Q1; code compliance is enforced by `prepare_rsa_accidental_torsion` T7a)* and `diaphragm_ax: Optional[Mapping[str, float]] = None` *(required to name every rigid Z diaphragm when `eccentricity_ratio > 0`; Q2)*. No `ax_source` parameter (the solver takes values, not provenance).
   - **Per-diaphragm modal inertia forces ($F_{kn}$) and mass outside diaphragms:** For each mode $n$ of the active eigensolution with period $T_n$, spectral value $S_a(T_n)$ (`scale_factor * spectrum_curve(T_n)`), participation factor $\Gamma_n$, and expanded full-DOF eigenvector $\phi_{\text{full},n} = T \phi_{\text{red},n}$, the scaled modal equivalent static inertia force vector on the full mesh is
     $$f_{\text{iner},n} = \text{scale\_factor} \cdot \Gamma_n \cdot S_a(T_n) \cdot M_{\text{full}}\,\phi_{\text{full},n}$$
     (canceling $\omega_n^2$ analytically); $F_{kn}$ sums the excitation-direction translational entries of $f_{\text{iner},n}$ over `node_ids` of diaphragm $k$. **Mass at joints that are not in any rigid `axis="Z"` diaphragm does not enter $F_{kn}$.** When such joints carry nonzero horizontal lateral mass (X or Y), the solver appends a message to `accidental_torsion["messages"]` stating the excluded mass per direction and the affected joint count/IDs.
   - **Single `+shift` static solve:** Assemble one global force vector `F_stat_pos` placing `Mz = -M_{ta,d}` (X) or `+M_{ta,d}` (Y) on the kinematic rotational DOF corresponding to each diaphragm's `rz` generalized coordinate, solve the reduced system `K_red u_stat_red = T^T F_stat_pos` once, expand `u_stat_pos = T u_stat_red`, and compute full linear static displacements, support reactions, element forces, and shell resultants (`static`). Under U3 ($\max(A_x(+), A_x(-))$ per diaphragm), the `-shift` response is exact `-s`.
   - **Return payload (one meaning per key):**
     - Existing top-level keys of `Structure.response_spectrum_analysis` (`rsa`, `omega`, `periods`, `phi`, `participation_factors`, `effective_mass`, `mass_participation_ratio`, `modal_displacements`, `combined_displacements`, `full_modal_displacements`, `full_combined_displacements`, `modal_element_forces`, `combined_element_forces`, `combined_shell_resultants`, `modal_base_shear`, `combined_base_shear`, `combination_method`) **always hold the centered RSA result $r$**, whatever `eccentricity_ratio` is, so T1 holds trivially.
     - When `eccentricity_ratio == 0.0`: `"accidental_torsion": None`.
     - When `eccentricity_ratio > 0.0`: `"accidental_torsion"` dict holds:
       - `"rule": "R1"`
       - `"static"`: dict `{"displacements": ..., "reactions": ..., "element_forces": ..., "shell_resultants": ...}` of the single `+shift` static case $s$
       - `"diaphragm_records"`: list of per-diaphragm dicts matching `RsaDiaphragmTorsionRecord`
       - `"messages"`: list of solver messages (including excluded non-diaphragm lateral mass per direction when nonzero).

3. **`struct_core` schema, model validation, and superposition guard:**
   - Add **`RsaDiaphragmTorsionRecord`** and **`RsaAccidentalTorsionResult`** in `struct_core/struct_core/analysis_result/torsion_result.py` (exported from `struct_core.analysis_result` and `struct_core`):
     - `RsaDiaphragmTorsionRecord(BaseSchemaModel)`: `diaphragm_id: str`, `elevation: float`, `direction: Literal["x", "y"]`, `story_shear_diaphragm_ids: List[str]` (ordered set $S_d$ sorted by elevation then ID, validated to contain `diaphragm_id` with no duplicates), `rsa_story_shear: float` ($V_d$), `rsa_story_force: float` ($F_d = V_d - V_{\text{above}}$), `perpendicular_dimension: float` ($B_{\perp,d}$), `perpendicular_dimension_source: Literal["diaphragm_override", "joint_extents"]`, `eccentricity_ratio: float` ($\varepsilon > 0$), `ax: float` ($1.0 \le A_{x,d} \le 3.0$), `eccentricity_length: float` ($e_{\perp,d} = A_{x,d} \cdot \varepsilon \cdot B_{\perp,d}$, validated consistent), and `accidental_moment: float` ($M_{ta,d} = e_{\perp,d} \cdot F_d$, unsigned magnitude, validated consistent). *(No `ax_source` field; provenance lives on `RsaAccidentalTorsionPrep.ax_source`.)*
     - `RsaAccidentalTorsionResult(BaseSchemaModel)`: `rule: Literal["R1"]` (**required, no default**; always written by solver), `direction: Literal["x", "y"]`, `eccentricity_ratio: float`, `diaphragm_records: List[RsaDiaphragmTorsionRecord]`, `centered_result_id: str`, `static_torsion_id: str`, `messages: List[str] = Field(default_factory=list)`.
   - On **`struct_core.AnalysisResult`** (`struct_core/struct_core/analysis_result/analysis_result.py`): add `rsa_torsion: Optional[RsaAccidentalTorsionResult] = None` (validator refuses `rsa_torsion is not None` when `result_type != "rsa"`).
   - On **`struct_core.ResponseSpectrumAnalysis`** (`struct_core/struct_core/structural_model/analysis.py`): add `gt=0.0` bounds to optional `sds`, `sd1`, and `tl` (`default=None`), and rewrite `diaphragm_ax` description to match U4 / Q2: *"Per-diaphragm ASCE 7-22 §12.8.4.3 torsional amplification factor Ax in [1.0, 3.0], keyed by Diaphragm.id. When eccentricity_ratio > 0, must name every rigid axis='Z' diaphragm in the model (write 1.0 explicitly where Ax amplification is not required); missing or unknown diaphragm IDs raise ValueError."* Record in `struct_core/CHANGELOG.md` in M3 Part 2.
   - Export canonical **`rsa_accidental_torsion_errors(model: StructuralModel, rsa_case: ResponseSpectrumAnalysis) -> List[str]`** from `struct_core` (`structural_model/validation.py`) covering unknown/non-Z `diaphragm_ax` keys and `eccentricity_ratio > 0` rules (2D model, `direction='Z'`, missing rigid `axis='Z'` diaphragms, incomplete `diaphragm_ax`). Called by `validate_structural_model`, `fem3d.solve_response_spectrum_from_core`, and `struct_load.prepare_rsa_accidental_torsion`.
   - On **`struct_core.superpose_results`** (`struct_core/struct_core/analysis_result/superposition.py`): raise `ValueError` whenever an active spectral case whose `AnalysisResult` has `rsa_torsion` set (an envelope that already includes accidental torsion) is combined in `factors` with `rsa_torsion.static_torsion_id` (the static torsion case of the same RSA case), naming both case IDs and `output_case_id` so accidental torsion cannot be counted twice.

4. **Wiring from `struct_core` (single input path):**
   - Update `model_from_core` and `model_to_core` in `fem3d/fem3d/adapters/struct_core_adapter.py` to propagate `Diaphragm.dimension_x` and `Diaphragm.dimension_y` to/from `fem3d.RigidDiaphragm`.
   - Add **`RsaCoreRunResult`** (dataclass with `combined_result: AnalysisResult`, `centered_result: Optional[AnalysisResult]`, `static_torsion: Optional[AnalysisResult]`), **`rsa_result_to_core(..., stiffness_basis: str)`** (required keyword argument with no default; `solve_response_spectrum_from_core` passes `format_stiffness_basis(cracked=False, include_shear_deformation=None)`), and
     `solve_response_spectrum_from_core(model_or_project, rsa_case, *, modal_case=None, num_modes=None) -> RsaCoreRunResult`
     in `fem3d/fem3d/adapters/struct_core_adapter.py` (exported from `fem3d`). No `spectrum_curve` or `ax_source` parameter.
   - **ASCE 7-22 spectrum from case only:** evaluates $S_a(T)$ via `struct_load.evaluate_asce7_design_spectrum(period, *, sds, sd1, tl)` from `rsa_case.sds`, `rsa_case.sd1`, and `rsa_case.tl`, multiplied by `rsa_case.scale_factor` (the spectrum is 5%-damped; `rsa_case.damping_ratio` is the CQC modal damping only, since the 5%-damped design spectrum task of 25 November 2026) (keeping `SeismicParameters` strict for ELF with no placeholder `site_class`, `risk_category`, or `r_factor`). Missing `sds`, `sd1`, or `scale_factor` raises `ValueError` naming `rsa_case.id` and the missing fields; `tl=None` follows the shared `MIN_MAPPED_TL` (`4 s`) rule (`ValueError` when any period $> 4\text{ s}$). (`struct_link`'s `sds = sd1 = None` unit-curve convention is not adopted here; M4 decides how comparisons handle it.)
   - Enforces complete `diaphragm_ax` when `eccentricity_ratio > 0` (`ValueError` naming missing IDs).
   - **Output `AnalysisResult`s (one meaning per key):**
     - `combined_result`: ID `rsa_case.id`, `result_type="rsa"`, holding design envelope **$r + |s|$** (same meaning as ETABS RS case with eccentricity, for reporting, drift, and CSI comparison); populates `rsa_torsion` (`rule="R1"`, `centered_result_id=f"{rsa_case.id}_CENTERED"`, `static_torsion_id=f"{rsa_case.id}_TORS"`) when `eccentricity_ratio > 0`, or `rsa_torsion=None` when `eccentricity_ratio == 0.0`.
     - `centered_result`: ID `f"{rsa_case.id}_CENTERED"`, `result_type="rsa"`, `rsa_torsion=None`, holding **$r$** (`None` when `eccentricity_ratio == 0.0`).
     - `static_torsion`: ID `f"{rsa_case.id}_TORS"`, `result_type="case"`, holding signed `+shift` **$s$** (`None` when `eccentricity_ratio == 0.0`).

5. **`struct_load` preparation function (T7):**
   - Add **`RsaAccidentalTorsionPrep`** and **`prepare_rsa_accidental_torsion(model_or_project, rsa_case, torsion_report, *, ax_policy: Literal["validate_case", "derive_from_report"]) -> RsaAccidentalTorsionPrep`** in `struct_load/struct_load/codes/asce7_torsion.py` (exported from `struct_load`). `ax_policy` is required (no default).
   - Provenance **`ax_source: Optional[Literal["elf_m2_report_max_sign", "explicit_diaphragm_ax", "sdc_b_unity", "not_required_unity"]]`** lives exclusively on `RsaAccidentalTorsionPrep` alongside `rsa_case: ResponseSpectrumAnalysis`, `accidental_torsion_active: bool`, `ax_required: Optional[bool]`, `ax_by_diaphragm: Dict[str, float]`, `findings: List[TorsionFinding]`, and `messages: List[str]`. `ax_source` is `None` (and `ax_by_diaphragm == {}`) if and only if `accidental_torsion_active is False`, validated on `RsaAccidentalTorsionPrep`.
   - Always returns a **complete** `diaphragm_ax` naming every rigid Z diaphragm whenever `eccentricity_ratio > 0`, with `1.0` written explicitly where $A_x$ is not required.
   - Exact T7 and undetermined-report rules (`None` in `torsion_report` always means `"undetermined"`, never `"not required"`):
     - **T7e:** `eccentricity_ratio > 0` on 2D model, 3D model without rigid `axis="Z"` diaphragms, or vertical (`"Z"`) RSA → `ValueError` (via `struct_core.rsa_accidental_torsion_errors`).
     - **T7a / undetermined `accidental_torsion_required`:** when `rsa_case.eccentricity_ratio == 0.0`, `torsion_report.accidental_torsion_required is True` → `TorsionFinding(status="fail", clause="ASCE 7-22 §12.9.1.5")`; `torsion_report.accidental_torsion_required is None` → `TorsionFinding(status="not_determined", clause="ASCE 7-22 §12.9.1.5")` (both policies; no invented DCR).
     - **`ax_policy == "validate_case"` (Q2):**
       - Missing Z diaphragm in `rsa_case.diaphragm_ax` (when `eccentricity_ratio > 0`) → `ValueError` naming missing IDs (T7b / U4).
       - When `torsion_report.ax_amplification_required is None`, keep `rsa_case.diaphragm_ax` (`ax_source="explicit_diaphragm_ax"`) and add `TorsionFinding(status="not_determined", clause="ASCE 7-22 §12.8.4.3")` stating the $A_x$ requirement could not be checked.
       - When `torsion_report.ax_amplification_required is True`, any diaphragm entry `< max(Ax(+), Ax(-))` from `torsion_report` (for `rsa_case.direction`) → `TorsionFinding(status="fail", clause="ASCE 7-22 §12.8.4.3")` (no invented DCR).
       - Any diaphragm entry `> max(Ax(+), Ax(-))` (still in `[1.0, 3.0]`) → allowed and reported in `messages`.
     - **`ax_policy == "derive_from_report"` (T7c, T7d):**
       - When `torsion_report.ax_amplification_required is None`, raise `ValueError` naming the report status and `ASCE 7-22 §12.8.4.3`.
       - When `torsion_report.ax_amplification_required is True`, sets `max(Ax(+), Ax(-))` for every Z diaphragm from `torsion_report` (`ax_source="elf_m2_report_max_sign"`; raises `ValueError` if any Z diaphragm is absent from `torsion_report`).
       - When `torsion_report.ax_amplification_required is False` (e.g., SDC B with TIR > 1.4, T7d), sets `1.0` explicitly for every Z diaphragm (`ax_source="sdc_b_unity"` in SDC B with §12.8.4.3 message, or `"not_required_unity"` otherwise).

6. **Combinations (T10):**
   - Add optional keyword parameters `seismic_x_torsion_id: Optional[str] = None` and `seismic_y_torsion_id: Optional[str] = None` to **`struct_load.generate_asce7_combinations`** (`struct_load/struct_load/codes/asce7_combinations.py`), mutually exclusive per direction with `seismic_x_eccentric_ids` / `seismic_y_eccentric_ids` (raising `ValueError` if both are given).
   - Callers pass **`f"{x_id}_CENTERED"`** / **`f"{y_id}_CENTERED"`** as `seismic_case_id` / `seismic_y_case_id` (the sign-less spectral cases) and **`f"{x_id}_TORS"`** / **`f"{y_id}_TORS"`** as `seismic_x_torsion_id` / `seismic_y_torsion_id` (signed static torsion, factored by `+1` and `-1` on 100% placement and `+0.3` and `-0.3` on 30% placement), **never `rsa_case.id`**.
   - **Combination counts per gravity combination and reason:**
     - **Orthogonal two-direction RSA (`orthogonal_combinations=True`): 16 combinations per gravity combination** (`4 placements × 2 spectral axial senses (+1.0, +0.3) and (-1.0, -0.3) × 2 static torsion signs`):
       1. `100% X_CENTERED + 30% Y_CENTERED ± 100% X_TORS` (`(+1.0, +0.3, ±1.0)` and `(-1.0, -0.3, ±1.0)` → 4)
       2. `100% Y_CENTERED + 30% X_CENTERED ± 100% Y_TORS` (`(+1.0, +0.3, ±1.0)` and `(-1.0, -0.3, ±1.0)` → 4)
       3. `100% X_CENTERED + 30% Y_CENTERED ± 30% Y_TORS` (`(+1.0, +0.3, ±0.3)` and `(-1.0, -0.3, ±0.3)` → 4)
       4. `100% Y_CENTERED + 30% X_CENTERED ± 30% X_TORS` (`(+1.0, +0.3, ±0.3)` and `(-1.0, -0.3, ±0.3)` → 4)
       *Reason:* Because `*_CENTERED` hold sign-less envelopes ($r_x, r_y \ge 0$), opposite-sign spectral pairs `(+1.0, -0.3)` and `(-1.0, +0.3)` produce the exact same constructive non-axial magnitude ($r_{\text{major}} + 0.3 r_{\text{minor}}$) while their axial values lie strictly between the `(+1.0, +0.3)` max-compression and `(-1.0, -0.3)` min-compression bounds, so mixed spectral signs cannot govern. (Across LRFD combos 6 & 7 this gives 32 seismic combinations; across ASD combos 8, 9, 10 it gives 48.)
     - **Single-direction RSA: 4 combinations per gravity combination per direction** (`(+1.0, ±1.0)` and `(-1.0, ±1.0)`).
   - In `struct_core.superpose_results`: pass `spectral_case_ids=(f"{x_id}_CENTERED", f"{y_id}_CENTERED")` (excluding `*_TORS`). Gravity + signed `±s` sum linearly first, and sign-less centered RSA magnitudes add constructively (`|G ± rho*s| + rho*(r_major + 0.3*r_minor)`). Combining an envelope result with `rsa_torsion` set and its own `static_torsion_id` raises `ValueError` per Item 3.

7. **Envelopes of derived quantities (never subtract two envelopes):**
   - Every linear response quantity $q(u)$ (story drift at an edge point, element force components, reactions) is enveloped as
     $$q_{\text{env}} = \mathrm{CQC}_n\!\left(q(u_n)\right) + \left|q(u_{\text{static}})\right|$$
     using the case's modal combination rule (`CQC`, `SRSS`, or `ABS`), with $q(u_{\text{static}}) = 0$ when `eccentricity_ratio == 0.0`.
   - **Canonical `fem3d` function:** **`rsa_story_drift_envelope(structure, rsa_output, top_node_id, bottom_node_id, axis) -> float`** in `fem3d/fem3d/rsa_torsion.py` (exported from `fem3d`). Evaluates $\Delta_n = u_{\text{top},\text{axis},n} - u_{\text{bot},\text{axis},n}$ across modes from `rsa_output["full_modal_displacements"]`, combines with `rsa_output["rsa"].combine_modal_responses(..., method=rsa_output["combination_method"])`, adds $\left|u_{\text{stat,top},\text{axis}} - u_{\text{stat,bot},\text{axis}}\right|$ from `rsa_output["accidental_torsion"]["static"]["displacements"]` when present, and validates vertical alignment with $z_{\text{top}} > z_{\text{bot}}$ (raising `ValueError` otherwise). M5 reuses `rsa_story_drift_envelope` for ASCE 7-22 §12.8.6 RSA design drifts.
   - T2's `drift_S3_y8` (and T3/T4/T6/T8/T9 `drift_S3_*`) must use `rsa_story_drift_envelope`.

8. **Test files for T1–T10:**
   - **`fem3d/tests/test_rsa_accidental_torsion.py`**: T1, T2 (using `rsa_story_drift_envelope` for `drift_S3_y8`), T3, T4, T5, T6, T8, T9, and the `struct_core` wiring test (running P3 with an ASCE 7-22 spectrum `sds`, `sd1`, `tl`, `scale_factor` through `solve_response_spectrum_from_core` and matching a direct `Structure.response_spectrum_analysis` call using the same $S_a(T)$ to `1e-12`).
   - **`struct_core/tests/test_torsion_schema.py`**: `RsaDiaphragmTorsionRecord`, `RsaAccidentalTorsionResult` (required `rule`), `AnalysisResult.rsa_torsion`, U4/Q2 `diaphragm_ax` description & `validate_structural_model` missing-diaphragm check, and `superpose_results` double-counting `ValueError` guard.
   - **`struct_load/tests/test_rsa_accidental_torsion.py`**: T7 (`prepare_rsa_accidental_torsion` T7a–T7e plus `validate_case` below-report `fail` finding and above-report allowed message) and T10 (16-per-gravity-combo orthogonal RSA + static torsion combinations and `superpose_results` arithmetic on P3).

---

## 3. Milestones

| Milestone | Scope | Status | Verification Summary |
|---|---|---|---|
| **M1** | `struct_core` schemas (`LoadPattern.eccentricity_ratio`, `ResponseSpectrumAnalysis.eccentricity_ratio` & `diaphragm_ax`, `Diaphragm.dimension_x`/`dimension_y`, `TorsionalIrregularityReport` models & consistency validators, unit conversions), move §12.3.1.2 checker to `struct_load`, clean `asce7_seismic.py` + edge twist-reversal helpers, add `TORSION_MODE` default in `struct_agent`. | `[x]` | Passed across all 8 packages (`struct_core` 220, `fem2d` 120, `fem3d` 210, `structdyn` 115, `struct_load` 107, `struct_gui` 111, `struct_link` 300 passed / 1 skipped incl. live CSI, `struct_agent` 203 passed incl. live CSI) |
| **M2** | `struct_load` accidental torsion engine: per-level $B_\perp$, directional COM moments, §12.8.4.2.1 screening/gate, TIR & non-iterated $A_x$, 32-set orthogonal combinations (including aspect ratio $> 3.3$ test), procedural `TorsionFinding`s, §12.3.4.2 vs §12.3.4.2.1 redundancy, §12.8.6 story-level vertically aligned edge drifts, and §12.9.1.5 triggers. | `[x]` (open: story levels in models without floor beams or `stories`) | `struct_core` 220 passed, `struct_load` 115 passed, `struct_agent` (`-m "not csi and not live"`) 197 passed / 7 deselected, oracle `test_benchmark_suite.py` 262 passed / 2 skipped (0 shifts); `struct_link` and live CSI skipped (`struct_link` unchanged; non-eccentric combinations unchanged) |
| **M3** | Live CSI RSA probe & D14 derivation; static $M_{ta}$ RSA accidental torsion in `fem3d` and `struct_load` + `struct_core` D16 schemas. | `[x]` | Part 1: `struct_link/tests/test_rsa_torsion_probe.py` T0 (`ETABS 23.3.2` matches `R1` to `5.952e-15`/`4.576e-15`; `SAP2000 27.1.0` uses per-joint CQC matching to `4.057e-15`/`3.313e-15`), U1 (`R1`), T0b (`Tower A` `3.233e-03`, `Tower B` `5.235e-03` recorded as ETABS known difference). Part 2 (accepted 25 November 2026): D16 implemented across `struct_core`, `fem3d` (`test_rsa_accidental_torsion.py` T1–T6, T8, T9, podium overlap, static-solve parity, wiring test), and `struct_load` (`evaluate_asce7_design_spectrum`, T7, T10). |
| **M4** | `struct_link` SAP2000 27 & ETABS 23 exchange (`ResponseSpectrum` eccentricity/overrides, Auto Seismic diaphragm eccentricity) and live verification (`ux == uy`) to existing comparison tolerances. **SAP2000 `27.1.0` RSA eccentricity per-joint CQC rule (D14) and ETABS `23.3.2` non-independent shared-story diaphragms (D14 T0b; ETABS's shared-story rule was not identified) will both be classified as known differences** (the way the ETABS `I_zz` difference is). *(Notes: ETABS has no `SetDiaphragmEccentricityOverride` — write overrides via `DatabaseTables` `"Load Case Definitions - Response Spectrum"` `OverStory`/`OverDiaph`/`OverEccen`; CSI import must write `diaphragm_ax` explicitly for every rigid Z diaphragm when `eccentricity_ratio > 0`, writing `1.0` where no override exists.)* **Hidden-fallback sweep in `struct_link` (Rule 1):** audit and eliminate ~90 lines substituting invented values for missing inputs (e.g., `sds or 1.0`, `sd1 or 0.4`, `s1 = sd1 * 0.875`, `r` `8.0`, `omega` `3.0`, `cd` `5.5`, `tl` `8.0`, site `"D"`, `"rc_smf"` across `.s2k`/`.e2k` writers/readers — including ETABS `.e2k` reader setting `SDS = 1.0` when missing — `live_com.py`, and `compare.py`), converting each to an error, a reported value, or an explicit `"not read"` item. Also probe live in ETABS 23 how Story Max/Avg Drifts treats diaphragm points without a joint below (cantilever slab edges); then decide whether to evaluate the rigid-body field of the supporting lower diaphragm at the projected point instead of refusing. **Spectrum damping in CSI exchange (decided 26 November 2026, after the 5%-damped spectrum task):** the writers keep the CSI function damping equal to the case modal damping, so CSI makes no spectrum adjustment (CSI Analysis Reference Manual §20.3.1) and matches ASCE 7-22 §12.9.1.2; record the reason in the known-differences note. On import, the program's modal damping becomes `damping_ratio`. Where the program defines none, the reader uses the 5% default and reports it. Where the function damping differs from the modal damping, the import report states both values, since CSI then runs a damping-adjusted spectrum that the ecosystem does not. **Part 1 `[x]` (26 November 2026, awaiting review): CSI exchange of RSA eccentricity, diaphragm overrides, and damping; live verification; known differences. Part 2 `[x]` (26 November 2026, awaiting review): hidden-fallback sweep (Stage A answers of 26 November 2026), ELF eccentricity exchange (X1: explicit loads written; CSI auto seismic patterns imported per direction), one rule for RSA cases without spectrum parameters (refused everywhere), user spectra (`ResponseSpectrumAnalysis.spectrum_points`), ETABS overhang drift probe. M4 stays `[~]` until the C02 oracle decision (the benchmark fixture's ETABS auto seismic pattern can no longer be imported).** *Part 2 also covers (review of Part 1, 26 November 2026):* (1) the exchange of the Auto Seismic (ELF) diaphragm eccentricity. (2) One rule for an RSA case without spectrum parameters in every writer, replacing the unit user curve (Sa = 1) that the `.s2k` writer and both live sessions send. (3) The import of SAP2000 USER spectrum points. (4) A non-constant modal damping type under `allow_partial_import=True`: the case is dropped and listed in `dropped_items` instead of raising. (5) The ratio limit 0.15 in `rsa_exchange.py`, taken from the struct_core validator instead of being repeated. (6) A check of whether the r + |s| envelope in `compare._solve_rsa_case` can reuse `fem3d.rsa_result_to_core`. | `[x]` (2026-11-27) | Part 2 (26 November 2026): the readers take omitted keys from the program defaults observed live in SAP2000 27.1.0 and ETABS 23.3.2 (reported), and refuse missing geometry, section properties, and load values; `tests/test_csi_reader_rules.py` (41 fast tests, expected values from the programs and hand calculations); live `tests/test_csi_auto_seismic_live.py` (2 passed): SAP2000 and ETABS run the auto seismic patterns the readers import, base reactions equal the imported loads to 1e-6 (SAP2000, including a negative PercentEcc, sign -1) and to 1e-6 for user and approximate periods in ETABS; program calculated periods differ by 8.9e-4 because struct_load rounds Ta (3 decimals) and Cs (4 decimals). ETABS overhang drift probe (23.3.2): Story and Diaphragm Max/Avg drifts use only diaphragm points with a point at the story below; overhang points are excluded from the maximum and the average (LATY X: ETABS 0.017962 max / 0.007169 avg; with the lower diaphragm's rigid-body field at the overhang point y = 11 m the maximum would be 0.026057). Oracle 261 passed, C02 failed (fixture EQx refused). Part 1: `struct_link/backends/csi/rsa_exchange.py` used by the `.s2k`/`.e2k` writers and readers, both live sessions, and `compare.py`; override eccentricities are lengths in both programs (SAP2000 `SetDiaphragmEccentricityOverride` [L]; ETABS `OverEccen`, `.e2k` `ECCENOVERWRITE`). Fast tier `tests/test_rsa_eccentricity_exchange.py` (32 passed). Live (`--csi`, `tests/test_rsa_eccentricity_live.py`, 5 passed): P3 through the new export, read back (A_x to 4 ulp), ETABS 23.3.2 agrees with `fem3d` (max `1.360e-14`) and Appendix A R1 (`7.069e-15` ratio only, `3.661e-15` with overrides); SAP2000 27.1.0 is the D14 known difference (per-joint rule matched to `4.497e-15` / `3.103e-15`; vs R1 `2.292e-02` / `3.057e-02`), modal case agrees; T8 two towers in ETABS is the T0b known difference (max `1.065e-02`). Closed 2026-11-27: regenerated benchmark fixtures verified live in ETABS 23.3.2 and SAP2000 27.1.0 (< 0.24% vs CAE_REFERENCE), C02 reference updated (governing_member_id "16" -> "9", metrics unchanged), struct_agent E2K tests restored to strict import, ETABS .e2k reader from-file/no-SPECTYPE function fix, mapping.self_weight_pattern_ids fix across all 5 CSI export/validation paths, Example 01 (test_etabs_live and analysis_ex01) and Example 07 (test_compare_etabs_verification_example07_as_opened) marked strict xfail (ROADMAP.md §4); fast suites (struct_core 233, fem3d 231, struct_load 133, struct_link 274/120 skipped, struct_agent 197/7 skipped), research_paper/tests (275/2 skipped), live --csi (struct_link 390 passed/1 skipped/3 xfailed across full run + test_etabs_compare rerun, struct_agent 204 passed). |
| **M5** | `struct_agent` tools (`loads.py`, `analysis.py`, `dynamics.py`, `frame_stability.py`, `design.py`), `aci318` adapter propagation, schemas, prompts, and `research_paper/experiment_run.md` log. **Modal damping defaults (decided 26 November 2026):** 5% stays the default, as a visible parameter default the caller can override, never a literal in a function body. Replace the body fallbacks `getattr(params, "damping_ratio", 0.05) if params is not None else 0.05` in structdyn `response_spectrum_analysis.py`, fem3d `structure.py`, and fem2d `structure.py`, the `... else 0.05` in `struct_agent/tools/dynamics.py` (`run_response_spectrum`), and `getattr(params, "damping_ratio", 0.05)` in `struct_load` `calculate_design_response_spectrum`. The tools report the damping used. The `run_response_spectrum` schema says that `damping_ratio` sets the CQC modal damping and does not scale the ASCE 7 design spectrum. | `[x]` (2026-11-27) | `defaults.ECCENTRICITY_RATIO = 0.05` and `defaults.MODAL_DAMPING_RATIO = 0.05`; `eccentricity_ratio` added to `apply_lateral_loads` and `run_response_spectrum` (reports when omitted on models without horizontal rigid diaphragms, refuses explicit `> 0`); 3D `run_response_spectrum` routed through `fem3d.solve_response_spectrum_from_core` with §12.9.1.1 90% mass participation check and `cracked_sections`; `validate_modal_damping(ji, params)` refuses `ji` vs `params.damping_ratio` conflicts; removed `system_type or "rc_smf"` and `redundancy_factor or 1.0`. Fast suites: `structdyn` 116, `fem2d` 121, `fem3d` 232, `struct_load` 134, `struct_link` 274/120 skipped, `struct_agent` 205/7 skipped, `research_paper/tests` 275/2 skipped (0 oracle shifts). |
| **M6** | Finalize plan, update `ROADMAP.md` & `CHANGELOG.md`, full monorepo regression. | `[x]` (2026-11-27) | Complete |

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
cannot be constant over all nine P3 periods. Also add one wiring test: run P3 with an ASCE 7-22 design spectrum
(`sds`, `sd1`, `tl`, `scale_factor` on `ResponseSpectrumAnalysis`) through `solve_response_spectrum_from_core` and
verify that it equals the solver-level `Structure.response_spectrum_analysis` call using the same $S_a(T)$ to
1e-12. T7 tests the `struct_load` function that prepares the RSA torsion input from the M2 report. T10 tests the
combinations. The test files are named in the Step 2 decision (§4.7).

- **T1. No change without eccentricity.** With `eccentricity_ratio = 0`, the RSA results of P3 and of every
  existing RSA test are identical to the current code (1e-12). The oracle `research_paper/tests/test_benchmark_suite.py`
  passes unchanged.
- **T2. X direction, A_x = 1.** All 8 quantities equal column R* (with `drift_S3_y8` computed by `rsa_story_drift_envelope`,
  never as a difference of envelopes). The result also records, per diaphragm:
  - `rsa_story_force`, equal to the R* story forces of Appendix A;
  - `perpendicular_dimension` and its source;
  - `eccentricity_ratio`;
  - `ax` (its source is tested in T7);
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

### 4.6 User decisions (approved 2026-11-24; U1 decided 2026-11-25)

- **U1 (decided 2026-11-25).** Following T0, the ecosystem uses **`R1`**, the ETABS `23.3.2` rule ($F_i = V_i - V_{i+1}$ from CQC story shears, $\pm(r + |s|)$), because: (a) `R1` is the story force of Commentary C12.9.1.5; (b) the SAP2000 `27.1.0` per-joint CQC rule depends on how floor mass is split among joints ($\sum \mathrm{CQC}(f_{jn}) \ge \mathrm{CQC}(\sum f_{jn})$) and adds torsion from perpendicular inertia forces beyond §12.8.4.2.2 item 2; and (c) the main target is the engineer's ETABS model. In M4, SAP2000 `27.1.0`'s RSA eccentricity rule is classified as a known difference. For multi-diaphragm stories (T8), each diaphragm's $V_d$ uses only overlapping-footprint diaphragms above it; in T0b, ETABS `23.3.2` does not treat diaphragms on a shared story independently (`3.233e-03` on Tower A, `5.235e-03` on Tower B; ETABS's rule for shared stories was not identified), recorded as an ETABS known difference while keeping the per-diaphragm rule.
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
