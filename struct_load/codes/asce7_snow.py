"""
ASCE 7-22 Snow and Roof Live Load Provisions.
Compliant with ASCE 7-22 Chapter 7 (Snow Loads) and Section 4.5 (Roof Live Loads).

ASCE 7-22 ground snow loads are strength-level and risk-category specific, so the snow
importance factor Is of earlier editions no longer appears in the roof snow load.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Union


# ASCE 7-22 Table 7.3-4: minimum snow load upper limit pm,max (psf, kPa) by Risk Category
_PM_MAX: Dict[str, tuple] = {
    "I": (25.0, 1.20),
    "II": (30.0, 1.44),
    "III": (35.0, 1.68),
    "IV": (40.0, 1.92),
}


ROOF_THERMAL_CONDITIONS: tuple = ("heated_unventilated", "unheated", "freezer", "greenhouse")

# ASCE 7-22 Table 7.3-2 (p. 61): Thermal Factor C_t for structures other than Table 7.3-3
_TABLE_7_3_2_CT: Dict[str, tuple] = {
    "unheated": (
        1.2,
        "Unheated, open-air, kept just above freezing [40 to 50 °F (4 to 10 °C)], or cold ventilated roof",
    ),
    "freezer": (1.3, "Freezer building"),
    "greenhouse": (
        0.85,
        "Continuously heated greenhouse with R < 2.0 h·ft²·°F/Btu (0.4 m²·K/W) or U > 0.5 Btu/h·ft²·°F (2.5 W/m²·K)",
    ),
}

# ASCE 7-22 Table 7.3-3 (p. 62): Thermal Factor C_t for Heated Structures with Unventilated Roofs
_TABLE_7_3_3_R_US = (20.0, 30.0, 40.0, 50.0)  # h·ft²·°F/Btu (first row is <= 20; > 50 uses Note b = 1.2)
_TABLE_7_3_3_R_SI = (3.52, 5.28, 7.04, 8.80)  # m²·K/W
_TABLE_7_3_3_PG_US = (10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0)  # psf (<= 10 first col, >= 70 last col)
_TABLE_7_3_3_PG_SI = (0.48, 0.96, 1.44, 1.92, 2.40, 2.88, 3.36)  # kPa
_TABLE_7_3_3_GRID = (
    (1.20, 1.11, 1.05, 1.01, 1.00, 1.00, 1.00),
    (1.20, 1.17, 1.14, 1.13, 1.12, 1.11, 1.10),
    (1.20, 1.19, 1.17, 1.16, 1.16, 1.15, 1.15),
    (1.20, 1.20, 1.19, 1.19, 1.19, 1.18, 1.18),
)


def roof_r_value_unit(units: Union[str, Any, dict]) -> str:
    """Return the Table 7.3-3 roof thermal resistance unit ('h·ft²·°F/Btu' for in/ft models, else 'm²·K/W')."""
    from struct_core import parse_units

    active = parse_units(units)
    return "h·ft²·°F/Btu" if active.length in ("in", "ft") else "m²·K/W"


@dataclass(frozen=True)
class ThermalFactorResult:
    """Computed ASCE 7-22 Thermal Factor C_t with its cited Table 7.3-2 or Table 7.3-3 row and column."""

    ct: float
    table: str
    row: str
    column: str
    source: str


def _bracket(value: float, grid: tuple) -> tuple:
    """Return ``(i0, i1, fraction)`` for linear interpolation on sorted ``grid``, clamping outside its ends."""
    if value <= grid[0] or math.isclose(value, grid[0], rel_tol=1e-9, abs_tol=1e-12):
        return 0, 0, 0.0
    if value >= grid[-1] or math.isclose(value, grid[-1], rel_tol=1e-9, abs_tol=1e-12):
        last = len(grid) - 1
        return last, last, 0.0
    for idx in range(len(grid) - 1):
        lo, hi = grid[idx], grid[idx + 1]
        if math.isclose(value, hi, rel_tol=1e-9, abs_tol=1e-12):
            return idx + 1, idx + 1, 0.0
        if lo < value < hi:
            return idx, idx + 1, (value - lo) / (hi - lo)
    last = len(grid) - 1
    return last, last, 0.0


def _table_7_3_3_thermal_factor(pg: float, roof_r_value: float, units: Union[str, Any, dict]) -> ThermalFactorResult:
    """Compute C_t from ASCE 7-22 Table 7.3-3 (p. 62) with bilinear interpolation (Note a) and Note b (> 50 / 8.80)."""
    from struct_core import conversion_factor, parse_units

    active = parse_units(units)
    is_us = active.length in ("in", "ft")
    r_grid = _TABLE_7_3_3_R_US if is_us else _TABLE_7_3_3_R_SI
    p_grid = _TABLE_7_3_3_PG_US if is_us else _TABLE_7_3_3_PG_SI
    r_unit = "h·ft²·°F/Btu" if is_us else "m²·K/W"
    p_unit = "psf" if is_us else "kPa"
    ref_sys = "lbf, ft" if is_us else "kN, m"
    pg_tab = float(pg) * conversion_factor(active, ref_sys, "pressure")

    table = "ASCE 7-22 Table 7.3-3 (p. 62)"
    if roof_r_value > r_grid[-1] * (1.0 + 1e-9):
        row = f"R_roof > {r_grid[-1]:g} {r_unit} (given {roof_r_value:g}; Note b)"
        col = "all P_g (Note b)"
        return ThermalFactorResult(ct=1.2, table=table, row=row, column=col, source=f"{table}, {row}")

    r0, r1, tr = _bracket(float(roof_r_value), r_grid)
    c0, c1, tp = _bracket(pg_tab, p_grid)
    v00 = _TABLE_7_3_3_GRID[r0][c0]
    v01 = _TABLE_7_3_3_GRID[r0][c1]
    v10 = _TABLE_7_3_3_GRID[r1][c0]
    v11 = _TABLE_7_3_3_GRID[r1][c1]
    ct = (1.0 - tr) * ((1.0 - tp) * v00 + tp * v01) + tr * ((1.0 - tp) * v10 + tp * v11)

    if r0 == r1:
        prefix = "<= " if r0 == 0 and roof_r_value < r_grid[0] else ""
        row = f"R_roof {prefix}{r_grid[r0]:g} {r_unit}"
    else:
        row = f"R_roof between {r_grid[r0]:g} and {r_grid[r1]:g} {r_unit} (at {roof_r_value:g})"

    if c0 == c1:
        prefix = "<= " if c0 == 0 and pg_tab <= p_grid[0] else (">= " if c0 == len(p_grid) - 1 and pg_tab >= p_grid[-1] else "")
        col = f"P_g {prefix}{p_grid[c0]:g} {p_unit}"
    else:
        col = f"P_g between {p_grid[c0]:g} and {p_grid[c1]:g} {p_unit} (at {pg_tab:g})"

    interp = " (bilinear interpolation, Note a)" if (r0 != r1 or c0 != c1) else ""
    return ThermalFactorResult(ct=ct, table=table, row=row, column=col, source=f"{table}, {row}, {col}{interp}")


def calculate_thermal_factor(
    thermal_condition: str,
    *,
    pg: Optional[float] = None,
    roof_r_value: Optional[float] = None,
    units: Optional[Union[str, Any, dict]] = None,
) -> ThermalFactorResult:
    """Compute the ASCE 7-22 Chapter 7 thermal factor C_t from Tables 7.3-2 and 7.3-3 (pp. 61–62).

    Parameters
    ----------
    thermal_condition : str
        One of ``'heated_unventilated'``, ``'unheated'``, ``'freezer'``, or ``'greenhouse'``.
    pg : float, optional
        Ground snow load in the active pressure unit (required for ``'heated_unventilated'``).
    roof_r_value : float, optional
        Roof thermal resistance R_roof (required for ``'heated_unventilated'``, refused otherwise):
        in ``h·ft²·°F/Btu`` for models with inch or foot lengths and ``m²·K/W`` for SI models.
    units : str, Units, or dict, optional
        Active engineering units (required for ``'heated_unventilated'``).
    """
    key = str(thermal_condition).strip().lower()
    if key not in ROOF_THERMAL_CONDITIONS:
        raise ValueError(
            f"thermal_condition must be one of {ROOF_THERMAL_CONDITIONS}, got {thermal_condition!r}."
        )
    if key != "heated_unventilated":
        if roof_r_value is not None:
            raise ValueError(
                f"roof_r_value applies only to thermal_condition='heated_unventilated' (Table 7.3-3), "
                f"got thermal_condition={key!r} and roof_r_value={roof_r_value!r}."
            )
        ct_val, row_desc = _TABLE_7_3_2_CT[key]
        table = "ASCE 7-22 Table 7.3-2 (p. 61)"
        return ThermalFactorResult(ct=ct_val, table=table, row=row_desc, column="C_t", source=f"{table}, {row_desc}")

    if roof_r_value is None:
        raise ValueError(
            "roof_r_value is required when thermal_condition='heated_unventilated' "
            "(ASCE 7-22 Table 7.3-3: h·ft²·°F/Btu in models with in/ft lengths, m²·K/W in SI models)."
        )
    r_val = float(roof_r_value)
    if not (math.isfinite(r_val) and r_val > 0.0):
        raise ValueError(f"roof_r_value must be positive and finite, got {roof_r_value!r}.")
    if pg is None:
        raise ValueError("pg (ground snow load) is required when thermal_condition='heated_unventilated'.")
    pg_val = float(pg)
    if not (math.isfinite(pg_val) and pg_val > 0.0):
        raise ValueError(f"pg (ground snow load) must be positive and finite, got {pg!r}.")
    if units is None:
        raise ValueError("units are required when thermal_condition='heated_unventilated' (ASCE 7-22 Table 7.3-3).")
    return _table_7_3_3_thermal_factor(pg_val, r_val, units)


@dataclass
class SnowParameters:
    """ASCE 7-22 Chapter 7 Snow Design Parameters."""
    ground_snow_load: float          # pg in kPa (SI) or psf (US), Risk-Category-specific (Sec 7.2)
    exposure_factor_ce: float = 1.0  # Ce per Table 7.3-1 (0.9 to 1.2)
    thermal_factor_ct: float = 1.0   # Ct per Tables 7.3-2 and 7.3-3 (1.0 for heated)
    risk_category: str = "II"        # Risk Category per Table 1.5-1 (sets pm,max, Table 7.3-4)
    roof_slope_deg: float = 0.0      # Roof slope angle in degrees


@dataclass(frozen=True)
class MinimumSnowLoadResult:
    """ASCE 7-22 Section 7.3.3 / Table 7.3-4 minimum low-slope roof snow load result."""

    value: float
    pf_basic: float
    governs: bool
    risk_category: str
    pm_max: float
    table: str = "ASCE 7-22 Table 7.3-4"


@dataclass(frozen=True)
class RoofLiveLoadResult:
    """Resolved roof live load pressure L_r and its source."""

    value: float
    source: str
    tributary_area: Optional[float] = None


def calculate_minimum_roof_snow_load(
    pg: float,
    *,
    units: Union[str, Any, dict],
    ce: float,
    ct: float,
    risk_category: str,
) -> MinimumSnowLoadResult:
    """Compute ASCE 7-22 Table 7.3-4 minimum low-slope roof snow load p_m and compare to 0.7 Ce Ct pg."""
    from struct_core import conversion_factor, normalize_risk_category, parse_units

    if not (math.isfinite(pg) and pg > 0.0):
        raise ValueError(f"ground_snow_load (pg) must be positive and finite, got {pg!r}.")
    if not (math.isfinite(ce) and ce > 0.0):
        raise ValueError(f"exposure_factor_ce (Ce) must be positive and finite, got {ce!r}.")
    if not (math.isfinite(ct) and ct > 0.0):
        raise ValueError(f"thermal_factor_ct (Ct) must be positive and finite, got {ct!r}.")
    rc = normalize_risk_category(risk_category)
    active_units = parse_units(units)
    pm_psf, pm_kpa = _PM_MAX[rc]
    # Convert the tabulated limit of the matching unit family (psf for US, kPa for SI)
    if active_units.length in ("in", "ft") or active_units.force in ("kip", "lbf"):
        pm_max = pm_psf * conversion_factor("lbf, ft", active_units, "pressure")
    else:
        pm_max = pm_kpa * conversion_factor("kN, m", active_units, "pressure")

    pf_basic = 0.7 * ce * ct * pg
    pm = pg if pg <= pm_max else pm_max
    return MinimumSnowLoadResult(
        value=pm,
        pf_basic=pf_basic,
        governs=pm > pf_basic,
        risk_category=rc,
        pm_max=pm_max,
    )


def calculate_flat_roof_snow_load(
    pg: float,
    *,
    units: Union[str, Any, dict],
    ce: float = 1.0,
    ct: float = 1.0,
    risk_category: str = "II",
) -> float:
    """
    Calculate the uniform design roof snow load per ASCE 7-22 Section 7.3:
    pf = 0.7 * Ce * Ct * pg  (Eq. 7.3-1)

    The minimum low-slope roof snow load pm (Sec 7.3.3) is pm = pg where pg <= pm,max and
    pm = pm,max otherwise (Table 7.3-4). pm is a separate uniform load case, so the governing
    uniform roof snow load is max(pf, pm).

    Parameters
    ----------
    pg : float
        Ground snow load in the active pressure unit (kPa for 'kN, m', psf for 'lbf, ft',
        ksf for 'kip, ft').
    ce : float
        Exposure factor Ce.
    ct : float
        Thermal factor Ct.
    risk_category : str
        Risk Category 'I', 'II', 'III', or 'IV' (Table 7.3-4).
    units : str, Units, or dict
        Active engineering units.

    Returns
    -------
    float
        Governing uniform roof snow load in the active pressure unit.
    """
    min_res = calculate_minimum_roof_snow_load(
        pg=pg,
        units=units,
        ce=ce,
        ct=ct,
        risk_category=risk_category,
    )
    return max(min_res.pf_basic, min_res.value)


def calculate_roof_live_load(
    *,
    units: Union[str, Any, dict],
    tributary_area: float = 20.0,
    slope_rise_over_12: float = 0.0,
) -> float:
    """
    Calculate minimum roof live load Lr per ASCE 7 Section 4.5.3:
    Lr = 20 * R1 * R2 (psf)
    or
    Lr = 0.96 * R1 * R2 (kPa)

    12 psf <= Lr <= 20 psf  (0.58 kPa <= Lr <= 0.96 kPa).

    Parameters
    ----------
    tributary_area : float
        Tributary area of roof member At in active area units.
    slope_rise_over_12 : float
        Roof slope pitch F (inches of rise per foot). Default 0 for flat roof.
    units : str, Units, or dict
        Active engineering units.

    Returns
    -------
    float
        Minimum roof live load pressure Lr in the active pressure unit.
    """
    from struct_core import parse_units, conversion_factor, Units
    active_units = parse_units(units)
    is_us = active_units.length in ("in", "ft") or active_units.force in ("kip", "lbf")

    # Eq. 4.8-1 reduction factors are defined on the tributary area in ft²
    at_sqft = tributary_area * conversion_factor(active_units, Units(force="kN", length="ft"), "area")

    # R1 tributary area reduction factor
    if at_sqft <= 200.0:
        r1 = 1.0
    elif at_sqft < 600.0:
        r1 = 1.2 - 0.001 * at_sqft
    else:
        r1 = 0.6

    # R2 slope reduction factor
    f = max(0.0, slope_rise_over_12)
    if f <= 4.0:
        r2 = 1.0
    elif f < 12.0:
        r2 = 1.2 - 0.05 * f
    else:
        r2 = 0.6

    if is_us:
        lr_psf = max(12.0, min(20.0, 20.0 * r1 * r2))
        return lr_psf * conversion_factor("lbf, ft", active_units, "pressure")
    lr_kpa = max(0.575, min(0.9576, 0.9576 * r1 * r2))  # 12-20 psf in kPa
    return lr_kpa * conversion_factor("kN, m", active_units, "pressure")
