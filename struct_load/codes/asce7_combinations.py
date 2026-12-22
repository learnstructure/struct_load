"""
Standard ASCE 7-22 / ACI 318 Load Combinations Generator.
Produces valid struct_core.LoadCombination instances for LRFD and ASD design.
Fully supports Dead, Live, Roof Live, Snow, and multi-directional Wind and Seismic cases.
"""

from __future__ import annotations

from typing import Dict, List, Literal, Mapping, Optional, Sequence, Tuple, Union
from struct_core import CombinationGeneratorName, CombinationFactor, LoadCombination

# The marker of every combination this module creates (struct_core LoadCombination.generated_by)
COMBINATION_GENERATOR: CombinationGeneratorName = "combinations"

EV_OMITTED_MESSAGE = (
    "Vertical seismic load effect E_v was set to zero per the engineer's explicit vertical_seismic_effect='omit' "
    "statement without site values. This omission is outside ASCE 7-22 §12.4.2.2 (p. 122), which permits E_v = 0 "
    "only in Seismic Design Category B (Exception 2(a)) and in Eq. 12.4-2 alone at the soil-structure interface "
    "of foundations (Exception 2(b), commentary C12.4.2.2 p. 657)."
)
EV_SDC_B_MESSAGE = (
    "Vertical seismic load effect E_v = 0 per ASCE 7-22 §12.4.2.2 Exception 2(a) (p. 122, Seismic Design Category B)."
)


def _fmt(value: float) -> str:
    """Compact load-factor label with at least one decimal (1.0, 1.2, 0.15, 1.105, ...)."""
    text = f"{value:.4g}"
    return text if "." in text or "e" in text else text + ".0"


def _direction_vectors(n_dirs: int, orthogonal: bool) -> List[Tuple[float, ...]]:
    """Signed participation of each lateral direction case, both senses of every direction.

    One direction: (+1), (-1). Two directions: (+-1, 0), (0, +-1) and, with ``orthogonal``,
    the 100-30 combinations of ASCE 7-22 Section 12.5.1.2(a) (p. 122).
    """
    if n_dirs == 1:
        return [(1.0,), (-1.0,)]
    vectors = [(1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0)]
    if orthogonal:
        for major, minor in ((1.0, 0.3), (0.3, 1.0)):
            for sx in (1.0, -1.0):
                for sy in (1.0, -1.0):
                    vectors.append((sx * major, sy * minor))
    return vectors


def _lateral_tag(
    case_ids: Sequence[str],
    vector: Tuple[float, ...],
    scales: Union[float, Sequence[float]],
    label: Optional[str],
) -> str:
    """Signed lateral part of a combination name, e.g. '+1.0E' or '+1.3EQ_X-0.3EQ_Y'.

    Uses ``label`` when provided (callers pass the generic label only when the
    combination set has exactly one case of that kind); otherwise uses each case ID.
    """
    if label is not None and len(case_ids) > 1:
        raise ValueError(
            f"Generic lateral label {label!r} requires a single-case term, got {len(case_ids)} cases."
        )
    scale_seq = [float(scales)] * len(case_ids) if isinstance(scales, (int, float)) else list(scales)
    parts = []
    for cid, f, sc in zip(case_ids, vector, scale_seq):
        if abs(f) > 1e-12:
            parts.append(f"{'+' if f > 0 else '-'}{_fmt(abs(f) * sc)}{label if label is not None else cid}")
    return "".join(parts)


def _resolve_directional_factor(
    name: str,
    value: Optional[Union[float, Mapping[str, float]]],
    active_dirs: Sequence[str],
    clause: str,
) -> Dict[str, float]:
    """Resolve scalar or per-direction seismic factor (rho or Omega_0); raise ValueError if missing."""
    if value is None:
        raise ValueError(
            f"{name} is required for seismic load combinations ({clause}); give {name} or set Project.seismic_criteria."
        )
    if isinstance(value, Mapping):
        norm = {str(k).strip().lower(): v for k, v in value.items()}
        resolved: Dict[str, float] = {}
        for d in sorted(set(active_dirs)):
            if d not in norm or norm[d] is None:
                raise ValueError(f"{name} is missing for seismic direction '{d}' ({clause}).")
            val = float(norm[d])
            if val <= 0.0:
                raise ValueError(f"{name} for direction '{d}' must be positive ({clause}), got {val:g}.")
            resolved[d] = val
        return resolved
    val = float(value)
    if val <= 0.0:
        raise ValueError(f"{name} must be positive ({clause}), got {val:g}.")
    return {d: val for d in active_dirs}


def _resolve_ev(
    sds: Optional[float],
    seismic_design_category: Optional[str],
    vertical_seismic_effect: Optional[str],
) -> Tuple[float, Optional[str]]:
    """Return (0.2 * S_DS or 0.0, reporting message or None) per ASCE 7-22 §12.4.2.2 (p. 122)."""
    vse = None if vertical_seismic_effect is None else str(vertical_seismic_effect).strip().lower()
    if vse is not None and vse not in ("asce7", "omit"):
        raise ValueError(f"vertical_seismic_effect={vertical_seismic_effect!r} must be 'asce7', 'omit', or None.")
    sdc = seismic_design_category.strip().upper() if seismic_design_category is not None else None
    if vse == "omit":
        if sds is not None:
            raise ValueError(
                "vertical_seismic_effect='omit' is allowed only when S_DS (site values) is not given: with S_DS "
                "given, ASCE 7-22 §12.4.2.2 (p. 122) governs E_v (E_v = 0 in SDC B under Exception 2(a))."
            )
        return 0.0, EV_OMITTED_MESSAGE
    if sdc == "B":
        return 0.0, EV_SDC_B_MESSAGE
    if sds is None:
        raise ValueError(
            "S_DS is required for the vertical seismic load effect E_v = 0.2 S_DS D (ASCE 7-22 §12.4.2.2, p. 122). "
            "Provide sds (via Project.seismic_criteria) or state vertical_seismic_effect='omit' explicitly when no "
            "site values apply."
        )
    if float(sds) < 0.0:
        raise ValueError(f"S_DS = {sds:g} must be non-negative (ASCE 7-22 §11.4.4).")
    return 0.2 * float(sds), None


def _build_seismic_terms(
    seismic_x_id: Optional[str],
    seismic_y_id: Optional[str],
    seismic_x_eccentric_ids: Sequence[str],
    seismic_y_eccentric_ids: Sequence[str],
    orthogonal_combinations: bool,
    seismic_x_torsion_id: Optional[str] = None,
    seismic_y_torsion_id: Optional[str] = None,
) -> List[Tuple[Tuple[str, ...], Tuple[str, ...], Tuple[float, ...]]]:
    """
    Build signed seismic direction factor tuples ``(case_ids, directions, base_factors)``
    for ASCE 7-22 combinations.

    Supports:
    - Standard centered cases (or 100-30 orthogonal sets);
    - ELF eccentric cases (32 orthogonal sets per D6);
    - Sign-less centered RSA cases paired with signed static torsion cases
      (``seismic_x_torsion_id``, ``seismic_y_torsion_id``) per D16 Item 6:
      16 orthogonal sets per gravity combination (4 placements x 2 spectral axial senses
      x 2 static torsion signs), or 4 per gravity combination per direction when single-direction.
    """
    ex_ecc = list(seismic_x_eccentric_ids)
    ey_ecc = list(seismic_y_eccentric_ids)

    if ex_ecc and seismic_x_torsion_id is not None:
        raise ValueError(
            "seismic_x_eccentric_ids and seismic_x_torsion_id are mutually exclusive for the X direction."
        )
    if ey_ecc and seismic_y_torsion_id is not None:
        raise ValueError(
            "seismic_y_eccentric_ids and seismic_y_torsion_id are mutually exclusive for the Y direction."
        )
    if seismic_x_torsion_id is not None:
        if seismic_x_id is None:
            raise ValueError("seismic_x_torsion_id requires seismic_case_id (the centered X RSA result ID).")
        if seismic_x_torsion_id == seismic_x_id:
            raise ValueError("seismic_x_torsion_id cannot equal seismic_case_id.")
    if seismic_y_torsion_id is not None:
        if seismic_y_id is None:
            raise ValueError("seismic_y_torsion_id requires seismic_y_case_id (the centered Y RSA result ID).")
        if seismic_y_torsion_id == seismic_y_id:
            raise ValueError("seismic_y_torsion_id cannot equal seismic_y_case_id.")

    has_rsa_tors = seismic_x_torsion_id is not None or seismic_y_torsion_id is not None
    if has_rsa_tors:
        if ex_ecc or ey_ecc:
            raise ValueError(
                "Cannot mix ELF eccentric cases (seismic_*_eccentric_ids) with RSA static torsion cases "
                "(seismic_*_torsion_id) in the same combination call."
            )
        if seismic_x_id is not None and seismic_y_id is not None:
            if seismic_x_torsion_id is None or seismic_y_torsion_id is None:
                raise ValueError(
                    "When both seismic_case_id and seismic_y_case_id are provided with RSA static torsion, "
                    "both seismic_x_torsion_id and seismic_y_torsion_id are required."
                )
        terms: List[Tuple[Tuple[str, ...], Tuple[str, ...], Tuple[float, ...]]] = []
        if orthogonal_combinations and seismic_x_id is not None and seismic_y_id is not None:
            for sx, sy in ((1.0, 0.3), (-1.0, -0.3)):
                for st in (1.0, -1.0):
                    terms.append(((seismic_x_id, seismic_y_id, seismic_x_torsion_id), ("x", "y", "x"), (sx, sy, st)))
            for sx, sy in ((0.3, 1.0), (-0.3, -1.0)):
                for st in (1.0, -1.0):
                    terms.append(((seismic_x_id, seismic_y_id, seismic_y_torsion_id), ("x", "y", "y"), (sx, sy, st)))
            for sx, sy in ((1.0, 0.3), (-1.0, -0.3)):
                for st in (0.3, -0.3):
                    terms.append(((seismic_x_id, seismic_y_id, seismic_y_torsion_id), ("x", "y", "y"), (sx, sy, st)))
            for sx, sy in ((0.3, 1.0), (-0.3, -1.0)):
                for st in (0.3, -0.3):
                    terms.append(((seismic_x_id, seismic_y_id, seismic_x_torsion_id), ("x", "y", "x"), (sx, sy, st)))
            return terms

        for d_name, d_id, t_id in (("x", seismic_x_id, seismic_x_torsion_id), ("y", seismic_y_id, seismic_y_torsion_id)):
            if d_id is None:
                continue
            if t_id is not None:
                for sd in (1.0, -1.0):
                    for st in (1.0, -1.0):
                        terms.append(((d_id, t_id), (d_name, d_name), (sd, st)))
            else:
                terms.append(((d_id,), (d_name,), (1.0,)))
                terms.append(((d_id,), (d_name,), (-1.0,)))
        return terms

    has_ecc = bool(ex_ecc or ey_ecc)

    if not has_ecc:
        eq_pairs = [(e, d) for e, d in ((seismic_x_id, "x"), (seismic_y_id, "y")) if e is not None]
        if not eq_pairs:
            return []
        eq_ids = tuple(e for e, _ in eq_pairs)
        eq_dirs = tuple(d for _, d in eq_pairs)
        vecs = _direction_vectors(len(eq_ids), orthogonal_combinations and len(eq_ids) == 2)
        return [(eq_ids, eq_dirs, v) for v in vecs]

    terms = []
    if orthogonal_combinations and (seismic_x_id or ex_ecc) and (seismic_y_id or ey_ecc):
        if (ex_ecc and seismic_y_id is None) or (ey_ecc and seismic_x_id is None):
            raise ValueError(
                "32-set orthogonal seismic combinations require the centered orthogonal load pattern "
                "(seismic_case_id for X and seismic_y_case_id for Y) alongside eccentric cases."
            )
        if ex_ecc and seismic_y_id is not None:
            for ex_id in ex_ecc:
                for sx in (1.0, -1.0):
                    for sy in (0.3, -0.3):
                        terms.append(((ex_id, seismic_y_id), ("x", "y"), (sx, sy)))
        if ey_ecc and seismic_x_id is not None:
            for ey_id in ey_ecc:
                for sy in (1.0, -1.0):
                    for sx in (0.3, -0.3):
                        terms.append(((seismic_x_id, ey_id), ("x", "y"), (sx, sy)))
        if seismic_x_id is not None and ey_ecc:
            for ey_id in ey_ecc:
                for sx in (1.0, -1.0):
                    for sy in (0.3, -0.3):
                        terms.append(((seismic_x_id, ey_id), ("x", "y"), (sx, sy)))
        if seismic_y_id is not None and ex_ecc:
            for ex_id in ex_ecc:
                for sy in (1.0, -1.0):
                    for sx in (0.3, -0.3):
                        terms.append(((ex_id, seismic_y_id), ("x", "y"), (sx, sy)))
        return terms

    non_orth: List[Tuple[str, str]] = []
    if ex_ecc:
        non_orth.extend((cid, "x") for cid in ex_ecc)
    elif seismic_x_id is not None:
        non_orth.append((seismic_x_id, "x"))
    if ey_ecc:
        non_orth.extend((cid, "y") for cid in ey_ecc)
    elif seismic_y_id is not None:
        non_orth.append((seismic_y_id, "y"))
    for cid, d_name in non_orth:
        terms.append(((cid,), (d_name,), (1.0,)))
        terms.append(((cid,), (d_name,), (-1.0,)))
    return terms


def _append_seismic_combinations(
    add: Any,
    *,
    method: str,
    dead_key: str,
    live_key: Optional[str],
    snow_case_id: Optional[str],
    seismic_terms: Sequence[Tuple[Tuple[str, ...], Tuple[str, ...], Tuple[float, ...]]],
    e_label: Optional[str],
    ev: float,
    e_factors: Mapping[str, float],
    reduce_live_in_seismic: bool,
    lateral_fn: Any,
) -> None:
    """Append ASCE 7-22 §2.3.6 (LRFD 6–7, p. 8) or §2.4.5 (ASD 8–10, p. 9) seismic combinations."""
    if method == "LRFD":
        f_live = 0.5 if reduce_live_in_seismic else 1.0
        d_add, d_sub = round(1.2 + ev, 4), round(0.9 - ev, 4)
        for term_ids, term_dirs, vec in seismic_terms:
            scales = [e_factors[d] for d in term_dirs]
            tag = _lateral_tag(term_ids, vec, scales, e_label)
            w = {dead_key: d_add, **lateral_fn(term_ids, vec, scales)}
            name = f"{_fmt(d_add)}D"
            if live_key:
                w[live_key] = f_live
                name += f" + {_fmt(f_live)}L"
            if snow_case_id:
                w[snow_case_id] = 0.15
                name += f" + 0.15{snow_case_id}"
            add("COMB_" + name.replace(" ", "") + tag, f"{name} {tag}", w, fluid_factor=1.2)
            add(f"COMB_{_fmt(d_sub)}D{tag}", f"{_fmt(d_sub)}D {tag}", {dead_key: d_sub, **lateral_fn(term_ids, vec, scales)}, fluid_factor=0.9)
    else:
        d8, d9, d10 = round(1.0 + 0.7 * ev, 4), round(1.0 + 0.525 * ev, 4), round(0.6 - 0.7 * ev, 4)
        for term_ids, term_dirs, vec in seismic_terms:
            scales_70 = [0.7 * e_factors[d] for d in term_dirs]
            scales_525 = [0.525 * e_factors[d] for d in term_dirs]
            tag_70 = _lateral_tag(term_ids, vec, scales_70, e_label)
            add(f"ASD_{_fmt(d8)}D{tag_70}", f"{_fmt(d8)}D {tag_70}", {dead_key: d8, **lateral_fn(term_ids, vec, scales_70)}, fluid_factor=1.0)
            tag_525 = _lateral_tag(term_ids, vec, scales_525, e_label)
            w = {dead_key: d9, **lateral_fn(term_ids, vec, scales_525)}
            name = f"{_fmt(d9)}D"
            if live_key:
                w[live_key] = 0.75
                name += " + 0.75L"
            if snow_case_id:
                w[snow_case_id] = 0.1
                name += f" + 0.1{snow_case_id}"
            add("ASD_" + name.replace(" ", "") + tag_525, f"{name} {tag_525}", w, fluid_factor=1.0)
            add(f"ASD_{_fmt(d10)}D{tag_70}", f"{_fmt(d10)}D {tag_70}", {dead_key: d10, **lateral_fn(term_ids, vec, scales_70)}, fluid_factor=0.6)


def generate_asce7_seismic_combinations(
    *,
    dead_case_id: Union[str, Sequence[str]],
    live_case_id: Optional[Union[str, Sequence[str]]],
    seismic_case_id: Optional[str],
    seismic_y_case_id: Optional[str],
    snow_case_id: Optional[str],
    orthogonal_combinations: bool,
    design_method: str,
    sds: Optional[float],
    rho: Optional[Union[float, Mapping[str, float]]],
    include_overstrength: bool,
    omega_0: Optional[Union[float, Mapping[str, float]]],
    seismic_design_category: Optional[str],
    reduce_live_in_seismic: bool,
    vertical_seismic_effect: Optional[Literal["asce7", "omit"]],
    fluid_pattern_ids: Optional[Sequence[str]],
) -> List[LoadCombination]:
    """Generate only the seismic ASCE 7-22 combinations (§2.3.6 / §2.4.5, §12.5.1.2(a)), always naming
    each seismic case by its explicit ID (e.g. ``RSX``, ``RSY``) so RSA combinations never collide with
    ELF combinations labeled ``E``."""
    if include_overstrength and omega_0 is None:
        raise ValueError("omega_0 (Table 12.2-1) is required when include_overstrength=True.")
    seismic_terms = _build_seismic_terms(seismic_case_id, seismic_y_case_id, (), (), orthogonal_combinations)
    if not seismic_terms:
        return []
    method = design_method.upper()
    dead_ids = [str(dead_case_id)] if isinstance(dead_case_id, str) else [str(d) for d in dead_case_id]
    live_ids = ([str(live_case_id)] if isinstance(live_case_id, str) else [str(l) for l in live_case_id]) if live_case_id else []
    active_dirs = [d for _, term_dirs, _ in seismic_terms for d in term_dirs]
    ev, _ = _resolve_ev(sds, seismic_design_category, vertical_seismic_effect)
    e_factors = (
        _resolve_directional_factor("omega_0", omega_0, active_dirs, "ASCE 7-22 §12.4.3 / Table 12.2-1")
        if include_overstrength
        else _resolve_directional_factor("rho", rho, active_dirs, "ASCE 7-22 §12.3.4 / §12.4.2.1")
    )
    combs: List[LoadCombination] = []
    seen_ids: set[str] = set()

    def add(cid: str, name: str, weights: Dict[str, float], *, fluid_factor: float) -> None:
        if cid in seen_ids:
            raise ValueError(f"Duplicate Load Combination ID generated: '{cid}'")
        seen_ids.add(cid)
        expanded: Dict[str, float] = {}
        for case_id, factor in weights.items():
            if case_id == "__DEAD__":
                for did in dead_ids:
                    expanded[did] = factor
            elif case_id == "__LIVE__":
                for lid in live_ids:
                    expanded[lid] = factor
            elif case_id is not None:
                expanded[case_id] = factor
        if fluid_pattern_ids and fluid_factor:
            for fid in fluid_pattern_ids:
                expanded[fid] = fluid_factor
            name += f" + {_fmt(fluid_factor)}F"
        factors = [
            CombinationFactor(case_id=case_id, factor=round(float(factor), 6))
            for case_id, factor in expanded.items()
            if case_id is not None and abs(factor) > 1e-6
        ]
        kind_val = "service" if method == "ASD" else "strength"
        combs.append(LoadCombination(id=cid, name=name, factors=factors, kind=kind_val, method=method,
                                     generated_by=COMBINATION_GENERATOR))

    def lateral(case_ids: Sequence[str], vector: Tuple[float, ...], scales: Union[float, Sequence[float]]) -> Dict[str, float]:
        scale_seq = [float(scales)] * len(case_ids) if isinstance(scales, (int, float)) else list(scales)
        return {cid: f * sc for cid, f, sc in zip(case_ids, vector, scale_seq) if abs(f) > 1e-12}

    _append_seismic_combinations(
        add,
        method=method,
        dead_key="__DEAD__",
        live_key="__LIVE__" if live_ids else None,
        snow_case_id=snow_case_id,
        seismic_terms=seismic_terms,
        e_label=None,
        ev=ev,
        e_factors=e_factors,
        reduce_live_in_seismic=reduce_live_in_seismic,
        lateral_fn=lateral,
    )
    return combs


def generate_asce7_combinations(
    dead_case_id: Union[str, Sequence[str]] = "Dead",
    live_case_id: Optional[Union[str, Sequence[str]]] = "Live",
    wind_case_id: Optional[str] = None,
    seismic_case_id: Optional[str] = None,
    roof_live_case_id: Optional[str] = None,
    snow_case_id: Optional[str] = None,
    wind_y_case_id: Optional[str] = None,
    seismic_y_case_id: Optional[str] = None,
    orthogonal_combinations: bool = False,
    design_method: str = "LRFD",
    sds: Optional[float] = None,
    rho: Optional[Union[float, Mapping[str, float]]] = None,
    include_overstrength: bool = False,
    omega_0: Optional[Union[float, Mapping[str, float]]] = None,
    seismic_design_category: Optional[str] = None,
    reduce_live_in_seismic: bool = False,
    seismic_x_eccentric_ids: Optional[Sequence[str]] = None,
    seismic_y_eccentric_ids: Optional[Sequence[str]] = None,
    seismic_x_torsion_id: Optional[str] = None,
    seismic_y_torsion_id: Optional[str] = None,
    vertical_seismic_effect: Optional[Literal["asce7", "omit"]] = None,
    fluid_pattern_ids: Optional[Sequence[str]] = None,
) -> List[LoadCombination]:
    """
    Generate code-compliant factored load combinations per ASCE 7-22 Sections 2.3 and 2.4
    and Section 12.4 (seismic load effects), as adopted by ACI 318-25 Chapter 5.

    Strength design (Section 2.3.1 and 2.3.6):
        1a. 1.4D
        2a. 1.2D + 1.6L + (0.5Lr or 0.3S)
        3a. 1.2D + (1.6Lr or 1.0S) + (L or 0.5W)
        4a. 1.2D + 1.0W + L + (0.5Lr or 0.3S)
        5a. 0.9D + 1.0W
        6.  1.2D + Ev + Eh + L + 0.15S
        7.  0.9D - Ev + Eh
    Allowable stress design (Section 2.4.1 and 2.4.5):
        1a. D;  2a. D + L;  3a. D + (Lr or 0.7S);  4a. D + 0.75L + 0.75(Lr or 0.7S)
        5a. D + 0.6W;  6a. D + 0.75L + 0.75(0.6W) + 0.75(Lr or 0.7S);  7a. 0.6D + 0.6W
        8.  1.0D + 0.7Ev + 0.7Eh
        9.  1.0D + 0.525Ev + 0.525Eh + 0.75L + 0.1S
        10. 0.6D - 0.7Ev + 0.7Eh

    Wind and seismic cases are reversible, so every combination containing them is generated
    for both senses of each direction. Ev = 0.2 SDS D (Section 12.4.2.2) is folded into the dead
    load factor; Eh = rho QE (Section 12.4.2.1), or Emh = Omega0 QE with ``include_overstrength``
    (Section 12.4.3).

    Parameters
    ----------
    dead_case_id : str
        ID of Dead load pattern (self-weight + superimposed).
    live_case_id : str, optional
        ID of Live load pattern.
    fluid_pattern_ids : sequence of str, optional
        Patterns of F (§2.2, p. 7). Groundwater pressure belongs to H.
    wind_case_id, wind_y_case_id : str, optional
        IDs of the lateral wind cases along X and Y.
    seismic_case_id, seismic_y_case_id : str, optional
        IDs of the lateral seismic cases along X and Y.
    roof_live_case_id : str, optional
        ID of Roof Live load pattern (Lr).
    snow_case_id : str, optional
        ID of Snow load pattern (S).
    orthogonal_combinations : bool
        If True and both seismic directions are given, adds the 100-30 combinations of
        ASCE 7-22 Section 12.5.1.2(a) (p. 122).
    design_method : str
        'LRFD' (strength design) or 'ASD' (allowable stress design).
    sds : float, optional
        Design spectral response acceleration at short periods S_DS (ASCE 7-22 §11.4.4); required for
        seismic combinations (E_v = 0.2 S_DS D, §12.4.2.2) unless SDC B (Exception 2(a)) or
        ``vertical_seismic_effect='omit'``.
    rho : float or mapping of direction -> float, optional
        Redundancy factor rho per ASCE 7-22 Section 12.3.4; required whenever seismic cases are present
        unless ``include_overstrength=True``.
    include_overstrength : bool, default=False
        Generate the seismic combinations with overstrength Emh = Omega0 QE (Section 12.4.3).
    omega_0 : float or mapping of direction -> float, optional
        Overstrength factor Omega0 (Table 12.2-1); required with ``include_overstrength``.
    seismic_design_category : str, optional
        Seismic Design Category. In SDC B, E_v = 0 (ASCE 7-22 §12.4.2.2 Exception 2(a), p. 122).
    reduce_live_in_seismic : bool, default=False
        Use 0.5L in LRFD combination 6 (Section 2.3.6 Exception 1: Lo <= 100 psf,
        not a garage or place of public assembly).
    vertical_seismic_effect : {'asce7', 'omit'}, optional
        Pass ``'omit'`` only when ``sds`` is None to record the engineer's explicit statement outside
        ASCE 7-22 §12.4.2.2 leaving out E_v.

    Returns
    -------
    List[LoadCombination]
        List of configured struct_core.LoadCombination objects, each marked
        ``generated_by='combinations'``.
    """
    if include_overstrength and omega_0 is None:
        raise ValueError("omega_0 (Table 12.2-1) is required when include_overstrength=True.")

    combs: List[LoadCombination] = []
    seen_ids: set[str] = set()
    dead_ids: List[str] = [str(dead_case_id)] if isinstance(dead_case_id, str) else [str(d) for d in dead_case_id]
    live_ids: List[str] = ([str(live_case_id)] if isinstance(live_case_id, str) else [str(l) for l in live_case_id]) if live_case_id else []

    def add(cid: str, name: str, weights: Dict[str, float], *, fluid_factor: float) -> None:
        if cid in seen_ids:
            raise ValueError(f"Duplicate Load Combination ID generated: '{cid}'")
        seen_ids.add(cid)
        expanded: Dict[str, float] = {}
        for case_id, factor in weights.items():
            if case_id == "__DEAD__":
                for did in dead_ids:
                    expanded[did] = factor
            elif case_id == "__LIVE__":
                for lid in live_ids:
                    expanded[lid] = factor
            elif case_id is not None:
                expanded[case_id] = factor

        # §§2.3.1, 2.3.6, 2.4.1, 2.4.5 (pp. 7–9): F takes the basic D coefficient
        # except in wind uplift 5a/7a. E_v modifies only D (§12.4.2.2, p. 122).
        if fluid_pattern_ids and fluid_factor:
            for fid in fluid_pattern_ids:
                expanded[fid] = fluid_factor
            name += f" + {_fmt(fluid_factor)}F"

        factors = [
            CombinationFactor(case_id=case_id, factor=round(float(factor), 6))
            for case_id, factor in expanded.items()
            if case_id is not None and abs(factor) > 1e-6
        ]
        kind_val = "service" if method == "ASD" else "strength"
        combs.append(LoadCombination(id=cid, name=name, factors=factors, kind=kind_val, method=method,
                                     generated_by=COMBINATION_GENERATOR))

    method = design_method.upper()
    D = "__DEAD__"
    L = "__LIVE__" if live_ids else None
    wind_ids = [w for w in (wind_case_id, wind_y_case_id) if w is not None]
    wind_vectors = _direction_vectors(len(wind_ids), orthogonal=False) if wind_ids else []
    seismic_terms = _build_seismic_terms(
        seismic_case_id,
        seismic_y_case_id,
        seismic_x_eccentric_ids or (),
        seismic_y_eccentric_ids or (),
        orthogonal_combinations,
        seismic_x_torsion_id=seismic_x_torsion_id,
        seismic_y_torsion_id=seismic_y_torsion_id,
    )
    wind_label: Optional[str] = "W" if len(wind_ids) == 1 else None
    seismic_case_ids = {
        cid
        for term_ids, _term_dirs, vec in seismic_terms
        for cid, f in zip(term_ids, vec)
        if abs(f) > 1e-12
    }
    single_seismic_case = len(seismic_case_ids) == 1 and all(
        len(term_ids) == 1 for term_ids, _term_dirs, _vec in seismic_terms
    )

    ev = 0.0
    e_factors: Dict[str, float] = {}
    if seismic_terms:
        active_dirs = [d for _, term_dirs, _ in seismic_terms for d in term_dirs]
        ev, _ = _resolve_ev(sds, seismic_design_category, vertical_seismic_effect)
        e_factors = (
            _resolve_directional_factor("omega_0", omega_0, active_dirs, "ASCE 7-22 §12.4.3 / Table 12.2-1")
            if include_overstrength
            else _resolve_directional_factor("rho", rho, active_dirs, "ASCE 7-22 §12.3.4 / §12.4.2.1")
        )

    def lateral(
        case_ids: Sequence[str],
        vector: Tuple[float, ...],
        scales: Union[float, Sequence[float]],
    ) -> Dict[str, float]:
        scale_seq = [float(scales)] * len(case_ids) if isinstance(scales, (int, float)) else list(scales)
        return {cid: f * sc for cid, f, sc in zip(case_ids, vector, scale_seq) if abs(f) > 1e-12}

    # Companion roof loads: each of Lr and S is investigated as the governing roof load
    roof_options: List[Tuple[str, str]] = []  # (case_id, kind)
    if roof_live_case_id:
        roof_options.append((roof_live_case_id, "Lr"))
    if snow_case_id:
        roof_options.append((snow_case_id, "S"))

    if method == "LRFD":
        # 1a. 1.4D
        add("COMB_1.4D", "1.4D", {D: 1.4}, fluid_factor=1.4)

        # 2a. 1.2D + 1.6L + (0.5Lr or 0.3S)
        companions = [(cid, 0.5 if kind == "Lr" else 0.3) for cid, kind in roof_options] or [(None, 0.0)]
        for roof_id, f_roof in companions:
            w = {D: 1.2}
            name = "1.2D"
            if L:
                w[L] = 1.6
                name += " + 1.6L"
            if roof_id:
                w[roof_id] = f_roof
                name += f" + {_fmt(f_roof)}{roof_id}"
            if L or roof_id:
                add("COMB_" + name.replace(" ", ""), name, w, fluid_factor=1.2)

        # 3a. 1.2D + (1.6Lr or 1.0S) + (L or 0.5W)
        for roof_id, kind in roof_options:
            f_roof = 1.6 if kind == "Lr" else 1.0
            base = {D: 1.2, roof_id: f_roof}
            name = f"1.2D + {_fmt(f_roof)}{roof_id}"
            if L:
                add("COMB_" + (name + " + 1.0L").replace(" ", ""), name + " + 1.0L", {**base, L: 1.0}, fluid_factor=1.2)
            for vec in wind_vectors:
                tag = _lateral_tag(wind_ids, vec, 0.5, wind_label)
                add("COMB_" + (name + tag).replace(" ", ""), f"{name} {tag}", {**base, **lateral(wind_ids, vec, 0.5)}, fluid_factor=1.2)

        # 4a. 1.2D + 1.0W + L + (0.5Lr or 0.3S);  5a. 0.9D + 1.0W
        companions = [(cid, 0.5 if kind == "Lr" else 0.3) for cid, kind in roof_options] or [(None, 0.0)]
        for vec in wind_vectors:
            tag = _lateral_tag(wind_ids, vec, 1.0, wind_label)
            for roof_id, f_roof in companions:
                w = {D: 1.2, **lateral(wind_ids, vec, 1.0)}
                name = "1.2D"
                if L:
                    w[L] = 1.0
                    name += " + 1.0L"
                if roof_id:
                    w[roof_id] = f_roof
                    name += f" + {_fmt(f_roof)}{roof_id}"
                add("COMB_" + (name + tag).replace(" ", ""), f"{name} {tag}", w, fluid_factor=1.2)
            add("COMB_0.9D" + tag, f"0.9D {tag}", {D: 0.9, **lateral(wind_ids, vec, 1.0)}, fluid_factor=0.0)

        # 6. (1.2 + 0.2SDS)D + Eh + L + 0.15S;  7. (0.9 - 0.2SDS)D + Eh
        if seismic_terms:
            e_label: Optional[str] = ("Em" if include_overstrength else "E") if single_seismic_case else None
            _append_seismic_combinations(
                add,
                method=method,
                dead_key=D,
                live_key=L,
                snow_case_id=snow_case_id,
                seismic_terms=seismic_terms,
                e_label=e_label,
                ev=ev,
                e_factors=e_factors,
                reduce_live_in_seismic=reduce_live_in_seismic,
                lateral_fn=lateral,
            )

    else:  # ASD
        # 1a. D;  2a. D + L
        add("ASD_D", "D", {D: 1.0}, fluid_factor=1.0)
        if L:
            add("ASD_D+L", "D + L", {D: 1.0, L: 1.0}, fluid_factor=1.0)

        # 3a. D + (Lr or 0.7S);  4a. D + 0.75L + 0.75(Lr or 0.7S)
        for roof_id, kind in roof_options:
            f_roof = 1.0 if kind == "Lr" else 0.7
            add(f"ASD_D+{_fmt(f_roof)}{roof_id}", f"D + {_fmt(f_roof)}{roof_id}", {D: 1.0, roof_id: f_roof}, fluid_factor=1.0)
            if L:
                f_r = 0.75 * f_roof
                add(
                    f"ASD_D+0.75L+{_fmt(f_r)}{roof_id}",
                    f"D + 0.75L + {_fmt(f_r)}{roof_id}",
                    {D: 1.0, L: 0.75, roof_id: f_r},
                    fluid_factor=1.0,
                )

        # 5a. D + 0.6W;  6a. D + 0.75L + 0.75(0.6W) + 0.75(Lr or 0.7S);  7a. 0.6D + 0.6W
        for vec in wind_vectors:
            tag = _lateral_tag(wind_ids, vec, 0.6, wind_label)
            add(f"ASD_D{tag}", f"D {tag}", {D: 1.0, **lateral(wind_ids, vec, 0.6)}, fluid_factor=1.0)
            tag_75 = _lateral_tag(wind_ids, vec, 0.45, wind_label)
            companions = [(cid, 0.75 * (1.0 if kind == "Lr" else 0.7)) for cid, kind in roof_options] or [(None, 0.0)]
            for roof_id, f_roof in companions:
                w = {D: 1.0, **lateral(wind_ids, vec, 0.45)}
                name = "D"
                if L:
                    w[L] = 0.75
                    name += " + 0.75L"
                if roof_id:
                    w[roof_id] = f_roof
                    name += f" + {_fmt(f_roof)}{roof_id}"
                if L or roof_id:
                    add("ASD_" + name.replace(" ", "") + tag_75, f"{name} {tag_75}", w, fluid_factor=1.0)
            add(f"ASD_0.6D{tag}", f"0.6D {tag}", {D: 0.6, **lateral(wind_ids, vec, 0.6)}, fluid_factor=0.0)

        # 8. (1.0 + 0.14SDS)D + 0.7Eh;  9. (1.0 + 0.105SDS)D + 0.525Eh + 0.75L + 0.1S;
        # 10. (0.6 - 0.14SDS)D + 0.7Eh
        if seismic_terms:
            e_label = ("Em" if include_overstrength else "E") if single_seismic_case else None
            _append_seismic_combinations(
                add,
                method=method,
                dead_key=D,
                live_key=L,
                snow_case_id=snow_case_id,
                seismic_terms=seismic_terms,
                e_label=e_label,
                ev=ev,
                e_factors=e_factors,
                reduce_live_in_seismic=reduce_live_in_seismic,
                lateral_fn=lateral,
            )

    return combs
