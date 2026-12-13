"""
ASCE 7-22 Directional Wind Force Calculator (Chapter 26 and Chapter 27, MWFRS).

Windward wall pressure uses qz at each level (Cp = 0.8); leeward wall pressure uses qh at the mean
roof height with Cp from L/B (Fig. 27.3-1). Internal pressure cancels on the net lateral load.

The basic wind speed V is read in the unit of the velocity pressure equation of the model's unit system
(``wind_speed_unit``): m/s in a model with SI lengths (Eq. 26.10-1.SI), mi/h otherwise (Eq. 26.10-1).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Union

# Code values of the MWFRS of a building (not assumptions the user states): K_d of Table 26.6-1 and the gust-effect
# factor G of a rigid building (§26.11.1, §26.11.4; rigid: n1 >= 1 Hz, §26.2)
KD_MWFRS_BUILDINGS = 0.85
KD_SOURCE = "ASCE 7-22 Table 26.6-1 (buildings, main wind force resisting system)"
GUST_FACTOR_RIGID = 0.85
GUST_FACTOR_SOURCE = ("ASCE 7-22 §26.11.1 and §26.11.4 (rigid building, fundamental frequency of at least 1 Hz by "
                      "§26.2; assumed, not checked)")
WINDWARD_WALL_CP = 0.8  # Fig. 27.3-1, windward wall, all L/B, with qz

# The basic wind speed units of the velocity pressure equations, in m/s per unit (1 mi/h = 0.44704 m/s exactly)
WIND_SPEED_UNITS = {"mph": 0.44704, "m/s": 1.0}
_SI_LENGTHS = ("m", "mm", "cm")


def wind_speed_unit(units: Union[str, Any, dict]) -> str:
    """The unit in which ``calculate_wind_forces`` reads the basic wind speed V for a model in ``units``: 'm/s' with SI
    lengths (ASCE 7-22 Eq. 26.10-1.SI, V in m/s), 'mph' with inch or foot lengths (Eq. 26.10-1, V in mi/h)."""
    from struct_core import parse_units

    return "m/s" if parse_units(units).length in _SI_LENGTHS else "mph"


def convert_wind_speed(value: float, from_unit: str, to_unit: str) -> float:
    """``value`` (a wind speed in ``from_unit``) in ``to_unit``; the units are the keys of ``WIND_SPEED_UNITS``."""
    for unit in (from_unit, to_unit):
        if unit not in WIND_SPEED_UNITS:
            raise ValueError(f"Wind speed unit must be one of {sorted(WIND_SPEED_UNITS)}, got {unit!r}.")
    return float(value) * WIND_SPEED_UNITS[from_unit] / WIND_SPEED_UNITS[to_unit]


@dataclass
class WindParameters:
    """Design wind criteria for a building site and one wind direction."""
    basic_wind_speed: float         # V in the unit of wind_speed_unit(units): m/s (SI lengths) or mph
    kzt: float                      # Topographic factor (Section 26.8.2); 1.0 where §26.8.1 does not apply
    ke: float                       # Ground elevation factor (Section 26.9, Table 26.9-1)
    l_over_b: float                 # Plan depth parallel to the wind / width normal to it, for the leeward Cp (Fig. 27.3-1)
    exposure_category: str = "B"    # 'B' (suburban/urban), 'C' (open terrain), 'D' (coastal)
    risk_category: str = "II"       # 'I', 'II', 'III', 'IV'
    kd: float = KD_MWFRS_BUILDINGS  # Wind directionality factor (Table 26.6-1, MWFRS of buildings)
    gust_factor: float = GUST_FACTOR_RIGID  # Gust-effect factor G (Sections 26.11.1 and 26.11.4, rigid building)


@dataclass
class StoryWindResult:
    """Calculated lateral wind forces at each story level, with the values used (pressures in the model's pressure
    unit). ``plan_length`` and ``plan_width`` (L parallel to the wind, B normal to it) are set by the caller that
    measured them (``LoadGenerator.apply_lateral_wind``); None when L/B was given directly."""
    total_base_shear: float
    story_pressures: Dict[int, float]  # story index -> net pressure
    story_forces: Dict[int, float]     # story index -> lateral force (model force unit)
    kz: Dict[int, float]               # story index -> K_z at the story height (Table 26.10-1)
    qz: Dict[int, float]               # story index -> velocity pressure q_z (Eq. 26.10-1)
    qh: float                          # velocity pressure at the mean roof height (taken as the top level)
    l_over_b: float
    leeward_cp: float                  # Fig. 27.3-1 leeward wall Cp (negative: suction)
    plan_length: Optional[float] = None
    plan_width: Optional[float] = None


# ASCE 7-22 Table 26.11-1 terrain exposure constants: alpha, zg (m)
_EXPOSURE_CONSTANTS = {"B": (7.5, 1000.0), "C": (9.8, 750.0), "D": (11.5, 590.0)}


def calculate_kz(z: float, exposure: str = "B", *, units: Union[str, Any, dict]) -> float:
    """
    Velocity pressure exposure coefficient per ASCE 7-22 Table 26.10-1, Note 1:
    Kz = 2.41 (z / zg)^(2/alpha) for 4.6 m <= z <= zg (z < 4.6 m uses 4.6 m; z > zg gives 2.41),
    with alpha and zg from Table 26.11-1.
    """
    from struct_core import parse_units, conversion_factor, Units
    active_units = parse_units(units)
    z_m = z * conversion_factor(active_units, Units(force="kN", length="m"), "length")

    exp = exposure.upper().strip()
    if exp not in _EXPOSURE_CONSTANTS:
        raise ValueError(
            f"Invalid exposure category '{exposure}'. ASCE 7 specifies exposure categories 'B', 'C', or 'D'."
        )
    alpha, zg = _EXPOSURE_CONSTANTS[exp]
    z_eff = min(max(4.6, z_m), zg)
    return round(2.41 * ((z_eff / zg) ** (2.0 / alpha)), 3)


def leeward_wall_cp(l_over_b: float) -> float:
    """Leeward wall pressure coefficient Cp (ASCE 7-22 Fig. 27.3-1): -0.5 (L/B 0 to 1), -0.3 (2), -0.2 (>= 4), linear
    between the tabulated L/B (Note 2)."""
    if not (math.isfinite(l_over_b) and l_over_b > 0.0):
        raise ValueError(f"L/B must be a positive plan ratio (ASCE 7-22 Fig. 27.3-1), got {l_over_b!r}.")
    if l_over_b <= 1.0:
        return -0.5
    if l_over_b <= 2.0:
        return -0.5 + 0.2 * (l_over_b - 1.0)
    if l_over_b < 4.0:
        return -0.3 + 0.1 * (l_over_b - 2.0) / 2.0
    return -0.2


def calculate_wind_forces(
    stories: List[Any],
    tributary_widths: List[float],
    story_heights: List[float],
    params: WindParameters,
    *,
    base_elevation: float,
    units: Union[str, Any, dict],
) -> StoryWindResult:
    """
    Calculate story lateral wind forces along the height of a building frame.

    Parameters
    ----------
    stories : List[Story]
        Named stories above base (elevations in m or ft).
    tributary_widths : List[float]
        Width of building normal to wind tributary to this frame (m or ft).
    story_heights : List[float]
        Tributary story height for each level (m or ft).
    params : WindParameters
        Wind criteria (speed in the unit of ``wind_speed_unit(units)``, exposure, K_zt, K_e, L/B).
    base_elevation : float
        Base datum elevation from which heights z above ground are measured (no default of 0).
    units : str, Units, or dict
        Active engineering units.

    Returns
    -------
    StoryWindResult
        Contains net pressures and story lateral forces.
    """
    from struct_core import Story, conversion_factor, parse_units
    if not stories:
        raise ValueError("stories cannot be empty.")
    heights_above_base: List[float] = []
    for st in stories:
        if not isinstance(st, Story):
            raise TypeError(f"stories must contain struct_core.Story objects, got {type(st).__name__}.")
        hx = float(st.elevation) - float(base_elevation)
        if hx <= 0.0:
            raise ValueError(
                f"Story {st.name!r} elevation ({st.elevation:g}) must be strictly above base_elevation ({base_elevation:g})."
            )
        heights_above_base.append(hx)

    if not (math.isfinite(params.basic_wind_speed) and params.basic_wind_speed > 0.0):
        raise ValueError(f"The basic wind speed V must be positive, got {params.basic_wind_speed!r}.")
    if not (math.isfinite(params.kzt) and params.kzt >= 1.0):
        raise ValueError(f"K_zt = (1 + K1 K2 K3)^2 with K1, K2, K3 >= 0 is at least 1.0 (ASCE 7-22 Eq. 26.8-1), got "
                         f"{params.kzt!r}.")
    if not (math.isfinite(params.ke) and params.ke > 0.0):
        raise ValueError(f"K_e must be positive (ASCE 7-22 §26.9, Table 26.9-1), got {params.ke!r}.")
    if len(tributary_widths) != len(stories) or len(story_heights) != len(stories):
        raise ValueError("tributary_widths and story_heights need one value per story.")
    cp_leeward = leeward_wall_cp(params.l_over_b)

    active_units = parse_units(units)
    is_si = wind_speed_unit(active_units) == "m/s"

    # Velocity pressure (Eq. 26.10-1): q = 0.00256 Kz Kzt Ke V^2 (psf, V in mph), 0.613 Kz Kzt Ke V^2
    # (N/m^2, V in m/s). Kd enters the MWFRS pressure p = q Kd G Cp (Eq. 27.3-1).
    coeff = 0.613 if is_si else 0.00256
    # pressures are returned in the model's pressure unit so that p x (model area) is a model force
    to_model = (
        conversion_factor("kN, m", active_units, "pressure") if is_si
        else conversion_factor("lbf, ft", active_units, "pressure")
    )

    def velocity_pressure(kz: float) -> float:
        q = coeff * kz * params.kzt * params.ke * (params.basic_wind_speed ** 2)
        return (q / 1000.0 if is_si else q) * to_model  # kPa or psf -> model pressure unit

    story_pressures: Dict[int, float] = {}
    story_forces: Dict[int, float] = {}
    kz_by_story: Dict[int, float] = {}
    qz_by_story: Dict[int, float] = {}
    total_force = 0.0

    g = params.gust_factor
    # Leeward wall: Cp from L/B with qh at the mean roof height (taken as the top level), uniform over height
    qh = velocity_pressure(calculate_kz(max(heights_above_base), params.exposure_category, units=active_units))
    p_leeward = qh * params.kd * g * abs(cp_leeward)

    for idx, (z, trib_w, h_story) in enumerate(zip(heights_above_base, tributary_widths, story_heights)):
        # Windward wall: Cp = 0.8 with qz at the level
        kz = calculate_kz(z, params.exposure_category, units=active_units)
        qz = velocity_pressure(kz)
        p_windward = qz * params.kd * g * WINDWARD_WALL_CP
        p_net = p_windward + p_leeward
        story_pressures[idx + 1] = p_net
        kz_by_story[idx + 1] = kz
        qz_by_story[idx + 1] = qz

        # Story lateral force F = p_net * Tributary Area
        area = trib_w * h_story
        f_story = p_net * area
        story_forces[idx + 1] = f_story
        total_force += f_story

    return StoryWindResult(
        total_base_shear=total_force,
        story_pressures=story_pressures,
        story_forces=story_forces,
        kz=kz_by_story,
        qz=qz_by_story,
        qh=qh,
        l_over_b=float(params.l_over_b),
        leeward_cp=cp_leeward,
    )
