"""
Values derived from the project seismic criteria (``struct_core.SeismicCriteria``) and the per-direction computation
input built from them (``struct_core/SEISMIC_PARAMETERS_PLAN.md`` D1, D2, D6):

- :func:`seismic_design_category`: ASCE 7-22 §11.6 (p. 108).
- :func:`system_limitations`: the system limitations and structural height limits of ASCE 7-22 Table 12.2-1
  (§12.2.1, pp. 111-113) for the eight systems of ``SEISMIC_SYSTEM_COEFFICIENTS``.
- :func:`criteria_system` and :func:`seismic_parameters`: the system of one direction (§12.2.2) and the
  ``SeismicParameters`` of one direction, every seismic value taken from the criteria.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, Literal, Optional, Tuple, Union

from struct_core import SeismicCriteria, SeismicSystem, parse_units
from struct_core.seismic_criteria import SEISMIC_DIRECTIONS

from .asce7_seismic import SeismicParameters, _sdc_from_tables

SystemLimitationStatus = Literal["not_applicable", "not_limited", "height_limit", "not_permitted"]
_HeightEntry = Tuple[Union[str, float], Optional[str]]  # ("NL" | "NP" | h_n limit in ft, footnote letter)

_NL: _HeightEntry = ("NL", None)
_NP: _HeightEntry = ("NP", None)

# ASCE 7-22 Table 12.2-1 (pp. 112-113): system key -> (row, printed page, entries for SDC B, C, D, E, F). An entry is
# "NL" (not limited), "NP" (not permitted), or the structural height limit h_n in ft, with the table footnote that
# applies to it (footnotes e and f head the SDC D, E, and F columns and refer to §12.2.5.4, which lists B.1 and B.26).
SYSTEM_HEIGHT_LIMITS: Dict[str, Tuple[str, int, Tuple[_HeightEntry, ...]]] = {
    "steel_ebf": ("B.1", 112, (_NL, _NL, (160.0, "e"), (160.0, "e"), (100.0, "f"))),
    "steel_brbf": ("B.26", 113, (_NL, _NL, (160.0, "e"), (160.0, "e"), (100.0, "f"))),
    "steel_smf": ("C.1", 113, (_NL, _NL, _NL, _NL, _NL)),
    "steel_imf": ("C.3", 113, (_NL, _NL, (35.0, "k"), ("NP", "k"), ("NP", "k"))),
    "steel_omf": ("C.4", 113, (_NL, _NL, ("NP", "l"), ("NP", "l"), ("NP", "l"))),
    "rc_smf": ("C.5", 113, (_NL, _NL, _NL, _NL, _NL)),
    "rc_imf": ("C.6", 113, (_NL, _NL, _NP, _NP, _NP)),
    "rc_omf": ("C.7", 113, (_NL, _NP, _NP, _NP, _NP)),
}
# Clauses the footnotes of Table 12.2-1 refer to (p. 114). They may permit what the entry limits; not checked here.
TABLE_12_2_1_FOOTNOTE_CLAUSES: Dict[str, str] = {
    "e": "§12.2.5.4", "f": "§12.2.5.4", "k": "§12.2.5.7", "l": "§12.2.5.6",
}
_TABLE_SDCS = ("B", "C", "D", "E", "F")


@dataclass(frozen=True)
class SystemLimitation:
    """
    Table 12.2-1 entry of a system in one Seismic Design Category.

    ``status`` is 'not_applicable' in SDC A (the table has no SDC A column; SDC A structures need only comply with
    §1.4, §11.7, p. 108), else the table entry: 'not_limited', 'height_limit' (``height_limit_ft``, compared with h_n
    when it is given), or 'not_permitted'. A footnoted entry (``footnote``, ``footnote_clause``) is the table entry;
    the clause of the footnote may permit more, and it is reported, not decided.
    """

    system_type: str
    table_row: str
    page: int
    sdc: str
    status: SystemLimitationStatus
    height_limit_ft: Optional[float]
    hn_ft: Optional[float]
    within_height_limit: Optional[bool]
    footnote: Optional[str]
    footnote_clause: Optional[str]

    @property
    def reference(self) -> str:
        return f"ASCE 7-22 Table 12.2-1 row {self.table_row} (p. {self.page})"


def system_limitations(
    system_type: str,
    sdc: str,
    hn: Optional[float] = None,
    *,
    units: Optional[Any] = None,
) -> SystemLimitation:
    """
    Structural system limitation of ASCE 7-22 Table 12.2-1 (§12.2.1, p. 111) for ``system_type`` (a key of
    ``SEISMIC_SYSTEM_COEFFICIENTS``) in Seismic Design Category ``sdc``.

    ``hn`` is the structural height in the length unit of ``units`` (required with ``hn``); without it a height limit
    is returned and not compared. Nothing is refused: the caller reports a 'not_permitted' or exceeded entry.
    """
    key = str(system_type).strip().lower()
    if key not in SYSTEM_HEIGHT_LIMITS:
        raise ValueError(
            f"System {system_type!r} has no Table 12.2-1 limitations here; use one of {sorted(SYSTEM_HEIGHT_LIMITS)}."
        )
    sdc_key = str(sdc).strip().upper()
    if sdc_key not in ("A", *_TABLE_SDCS):
        raise ValueError(f"Seismic Design Category {sdc!r} is not one of A to F (ASCE 7-22 §11.6).")
    hn_ft = _structural_height_ft(hn, units)
    row, page, entries = SYSTEM_HEIGHT_LIMITS[key]
    common = dict(system_type=key, table_row=row, page=page, sdc=sdc_key, hn_ft=hn_ft)
    if sdc_key == "A":
        return SystemLimitation(**common, status="not_applicable", height_limit_ft=None, within_height_limit=None,
                                footnote=None, footnote_clause=None)
    limit, footnote = entries[_TABLE_SDCS.index(sdc_key)]
    clause = TABLE_12_2_1_FOOTNOTE_CLAUSES[footnote] if footnote is not None else None
    if limit in ("NL", "NP"):
        status: SystemLimitationStatus = "not_limited" if limit == "NL" else "not_permitted"
        return SystemLimitation(**common, status=status, height_limit_ft=None, within_height_limit=None,
                                footnote=footnote, footnote_clause=clause)
    within = None if hn_ft is None else hn_ft <= float(limit)
    return SystemLimitation(**common, status="height_limit", height_limit_ft=float(limit),
                            within_height_limit=within, footnote=footnote, footnote_clause=clause)


def _structural_height_ft(hn: Optional[float], units: Optional[Any]) -> Optional[float]:
    if hn is None:
        return None
    if units is None:
        raise ValueError("The structural height hn needs its units (the model's units) to compare with Table 12.2-1.")
    if not hn > 0.0:
        raise ValueError(f"The structural height hn = {hn:g} must be positive.")
    from struct_core import Units, conversion_factor, parse_units
    return hn * conversion_factor(parse_units(units), Units(force="kip", length="ft"), "length")


def seismic_design_category(criteria: SeismicCriteria) -> str:
    """
    Seismic Design Category of ASCE 7-22 §11.6 (p. 108) from the criteria: SDC E (Risk Category I to III) or F (IV)
    where S_1 >= 0.75, else the more severe of Tables 11.6-1 and 11.6-2.

    The Risk Category selects the table column. Without one (a model that states I_e only), I_e selects it: Table
    1.5-2 (p. 5) gives I_e = 1.50 to Risk Category IV only, and Risk Categories I to III share a column. S_1 is
    required (``ValueError`` otherwise).
    """
    site = criteria.site
    if site is None:
        raise ValueError(
            "The Seismic Design Category (ASCE 7-22 §11.6, p. 108) needs site accelerations (S_DS, S_D1, S_1); "
            "criteria.site is not set."
        )
    if site.s1 is None:
        raise ValueError(
            "The Seismic Design Category (ASCE 7-22 §11.6, p. 108) needs S_1: where S_1 >= 0.75 it is E (Risk "
            "Category I to III) or F (IV). criteria.site.s1 is not given."
        )
    if criteria.risk_category is not None:
        risk_category_iv = criteria.risk_category == "IV"
    else:
        risk_category_iv = math.isclose(criteria.importance_factor, 1.5, rel_tol=1e-9)
    return _sdc_from_tables(site.sds, site.sd1, site.s1, risk_category_iv=risk_category_iv)


def criteria_system(criteria: SeismicCriteria, direction: str) -> SeismicSystem:
    """The seismic force-resisting system of ``direction`` ('x' or 'y', §12.2.2); ``ValueError`` when not set."""
    key = str(direction).strip().lower()
    if key not in SEISMIC_DIRECTIONS:
        raise ValueError(f"Seismic direction {direction!r} is not 'x' or 'y'.")
    if key not in criteria.systems:
        raise ValueError(
            f"The seismic criteria give no system for direction '{key}' (systems['{key}']); R, Omega_0, C_d, and "
            f"rho of each direction are required (ASCE 7-22 §12.2.2 and §12.3.4, pp. 115 and 121)."
        )
    return criteria.systems[key]


# Options of one run that are not criteria (plan D1); every seismic value comes from the criteria.
SEISMIC_RUN_OPTIONS = ("method", "apply_sds_cap", "has_irregularities", "num_stories", "damping_ratio", "sa_spectrum")


def seismic_parameters(criteria: SeismicCriteria, direction: str, **run_options: Any) -> SeismicParameters:
    """
    ``SeismicParameters`` of one horizontal direction: the site, the Risk Category, I_e, and that direction's
    system (R, rho) from ``criteria``, plus the run options of :data:`SEISMIC_RUN_OPTIONS`. Any other keyword, such
    as a seismic value, raises ``ValueError`` (one input path).
    """
    other = sorted(set(run_options) - set(SEISMIC_RUN_OPTIONS))
    if other:
        raise ValueError(
            f"{other} are not run options ({list(SEISMIC_RUN_OPTIONS)}); the seismic values come from the criteria."
        )
    system = criteria_system(criteria, direction)
    if not system.has_system:
        raise ValueError(
            f"Direction '{direction}' on Project.seismic_criteria has no seismic force-resisting system "
            "(R, Omega_0, C_d are unset; ASCE 7-22 §12.2.1, Table 12.2-1)."
        )
    site = criteria.site
    if site is None:
        raise ValueError(
            "Site accelerations (S_DS, S_D1, ASCE 7-22 §11.4.4) are required; criteria.site is not set."
        )
    return SeismicParameters(
        sds=site.sds,
        sd1=site.sd1,
        s1=site.s1,
        tl=site.tl,
        site_class=site.site_class,
        risk_category=criteria.risk_category,
        importance_factor=criteria.importance_factor,
        system_type=system.system_type,
        r_factor=system.r_factor,
        redundancy_factor=system.redundancy_factor,
        **run_options,
    )


def check_rsa_design_scale_factor(
    criteria: SeismicCriteria,
    direction: str,
    scale_factor: float,
    units: Any,
    *,
    case_id: Optional[str] = None,
) -> None:
    """
    Verify that a design-level RSA case's ``scale_factor`` equals ``g * I_e / R`` for ``direction``
    (ASCE 7-22 §12.9.1.2, p. 127). Raises ``ValueError`` naming the implied ``R/I_e`` when it differs.
    """
    parsed_u = parse_units(units) if isinstance(units, (str, dict)) else units
    if parsed_u is None:
        raise ValueError("Units are required to check the RSA design scale factor g * I_e / R.")
    g = float(parsed_u.gravity_acceleration)
    dir_key = str(direction).strip().lower()
    if dir_key not in SEISMIC_DIRECTIONS:
        raise ValueError(
            f"Design-level RSA requires a horizontal direction ('x' or 'y'), got {direction!r} "
            "(ASCE 7-22 §12.2.2, §12.9.1.2)."
        )
    sys_d = criteria_system(criteria, dir_key)
    if not sys_d.has_system or sys_d.r_factor is None:
        raise ValueError(
            f"Direction '{dir_key}' on Project.seismic_criteria has no seismic force-resisting system "
            "(R is required for design-level RSA per ASCE 7-22 §12.2.1 and §12.9.1.2)."
        )
    sf = float(scale_factor)
    if not math.isfinite(sf) or sf <= 0.0:
        raise ValueError(f"RSA scale_factor must be finite and positive, got {scale_factor!r}.")
    r = float(sys_d.r_factor)
    ie = float(criteria.importance_factor)
    expected_sf = g * ie / r
    if not math.isclose(sf, expected_sf, rel_tol=1e-6, abs_tol=0.0):
        implied = g / sf
        label = f"ResponseSpectrumAnalysis {case_id!r}" if case_id is not None else "ResponseSpectrumAnalysis"
        raise ValueError(
            f"{label} (direction '{dir_key}') has scale_factor = {sf:g}, which implies R/I_e = {implied:g} "
            f"(g / scale_factor = {g:g} / {sf:g}), but Project.seismic_criteria requires g * I_e / R = "
            f"{g:g} * {ie:g} / {r:g} = {expected_sf:g} (R/I_e = {r / ie:g}, ASCE 7-22 §12.9.1.2)."
        )
