"""
ASCE 7-22 Equivalent Lateral Force (ELF) Seismic Design Procedure.
Compliant with ASCE 7-22 Chapter 11 and Section 12.8.

References:
    - ASCE 7-22 Section 12.8.1: Seismic Base Shear (Eq. 12.8-1)
    - ASCE 7-22 Section 12.8.1.1: Calculation of Seismic Response Coefficient (Method 1 & Method 2, Eq. 12.8-2 to 12.8-7)
    - ASCE 7-22 Section 12.8.1.3: Maximum SDS Value in Determination of Cs and Ev
    - ASCE 7-22 Section 12.8.2: Period Determination (Table 12.8-1, Eq. 12.8-8 to 12.8-11, Table 12.8-2)
    - ASCE 7-22 Section 12.8.3: Vertical Distribution of Seismic Forces (Eq. 12.8-12, 12.8-13)
    - ASCE 7-22 Section 12.8.4: Horizontal Distribution of Forces / Story Shear (Eq. 12.8-14)
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Literal, Optional, Tuple, Union

# Seismic importance factor I_e by Risk Category (ASCE 7-22 Table 1.5-2), defined once in struct_core
from struct_core.seismic_criteria import IMPORTANCE_FACTORS


@dataclass
class SeismicParameters:
    """
    Design spectral response accelerations and system coefficients per ASCE 7-22.

    Parameters
    ----------
    sds : float
        Design spectral response acceleration at short periods, SDS (g), per Sec 11.4.4.
    sd1 : float
        Design spectral response acceleration at 1-sec period, SD1 (g), per Sec 11.4.4.
    r_factor : float, optional
        Response modification coefficient R; by default that of ``system_type`` in Table 12.2-1 (8.0 for RC SMF).
    importance_factor : float, optional
        Seismic importance factor I_e; by default that of ``risk_category`` in Table 1.5-2 (I/II: 1.0, III: 1.25,
        IV: 1.5).
    tl : float, optional
        Long-period transition period TL (s) of ASCE 7-22 Figures 22-14 to 22-17, §11.4.5.2 (a mapped site value).
        It only matters for periods above 4 s, the smallest mapped TL; a period beyond that without TL raises
        ValueError.
    damping_ratio : float, default=0.05
        Modal damping ratio of the structure. It is used only in the CQC modal combination of a response
        spectrum analysis (Sec 12.9.1.3). The Sec 11.4.5 design spectrum is 5%-damped and does not depend on it.
    s1 : float, optional
        Mapped MCE_R spectral response acceleration parameter at 1-sec period S1 (g)
        per Sec 11.4.3. Used for Eq. (12.8-7) when S1 >= 0.6.
    system_type : str, optional
        Structural system type from Table 12.8-2:
        - 'steel_smf': Steel moment-resisting frame (Ct=0.028 / 0.0724, x=0.8)
        - 'rc_smf' / 'rc_imf' / 'rc_omf': Concrete moment-resisting frame (Ct=0.016 / 0.0466, x=0.9)
        - 'steel_ebf': Steel eccentrically braced frame (Ct=0.030 / 0.0731, x=0.75)
        - 'steel_brbf': Steel buckling-restrained braced frame (Ct=0.030 / 0.0731, x=0.75)
        - 'all_other' / 'rc_shear_wall': All other systems (Ct=0.020 / 0.0488, x=0.75)
    site_class : str, optional
        Site class per Sec 11.4.2 (needed only for the Sec 12.8.1.3 SDS cap, Item 5): 'A', 'B', 'BC', 'C', 'CD',
        'D', 'DE', 'E', or 'F'.
    risk_category : str, optional
        Risk Category per Table 1.5-1: 'I', 'II', 'III', or 'IV'. Needed for the importance factor when
        ``importance_factor`` is not given (Table 1.5-2), and for the Sec 12.8.1.3 SDS cap check (Item 6); an error
        when it is needed and missing (an imported model states I_e but no Risk Category).
    method : int, default=2
        Method to calculate Cs per Sec 12.8.1.1:
        - 1: Method 1 (Eq. 12.8-2) using multi-period design response spectrum Sa(T) / (R/Ie).
        - 2: Method 2 (Eq. 12.8-3 to 12.8-5) using SDS and SD1 parameters.
    sa_spectrum : callable or dict, optional
        Multi-period response spectrum Sa(T) for Method 1. Can be a callable f(T) -> Sa
        or a dictionary {period: Sa}. Required for Method 1.
    apply_sds_cap : bool, default=False
        Whether to evaluate and apply the Sec 12.8.1.3 cap on SDS (max(1.0, 0.70*SDS)).
    has_irregularities : bool, default=False
        Whether structure has horizontal or vertical irregularities defined in Sec 12.3.2.
    redundancy_factor : float, default=1.0
        Redundancy factor rho per Sec 12.3.4.2 (must be 1.0 to qualify for Sec 12.8.1.3 cap).
    num_stories : int, optional
        Number of stories above the base N. Used for Sec 12.8.1.3 cap (<= 5 stories)
        and approximate period Eq. (12.8-9) (Ta = 0.1 N).
    """
    sds: float
    sd1: float
    site_class: Optional[str] = None
    risk_category: Optional[str] = None
    system_type: Optional[str] = None
    tl: Optional[float] = None
    damping_ratio: float = 0.05
    r_factor: Optional[float] = None
    importance_factor: Optional[float] = None
    s1: Optional[float] = None
    method: int = 2
    sa_spectrum: Optional[Union[Callable[[float], float], Dict[float, float]]] = None
    apply_sds_cap: bool = False
    has_irregularities: bool = False
    redundancy_factor: float = 1.0
    num_stories: Optional[int] = None

    def __post_init__(self) -> None:
        if self.r_factor is None:
            if not self.system_type:
                raise ValueError("system_type is required when r_factor is not given.")
            self.r_factor = seismic_system_coefficients(self.system_type)[0]
        if self.importance_factor is None:
            if self.risk_category is None:
                raise ValueError(
                    "importance_factor or risk_category is required (ASCE 7-22 Sec 11.5.1, Table 1.5-2)."
                )
            self.importance_factor = seismic_importance_factor(self.risk_category)

    def long_period_transition(self, period: float) -> float:
        """TL for a response at ``period`` (s). Without a given TL, periods up to the smallest mapped TL (4 s,
        ASCE 7-22 maps of Figures 22-14 to 22-17) lie below every possible TL; a longer period needs the site's TL."""
        return _resolve_long_period_transition(self.tl, period)


# Smallest long-period transition period TL on the ASCE 7-22 maps (s)
MIN_MAPPED_TL = 4.0


def _resolve_long_period_transition(tl: Optional[float], period: float) -> float:
    """Resolve the ASCE 7-22 long-period transition TL (Figures 22-14 to 22-17, §11.4.5.2) for ``period`` (s)."""
    if tl is not None:
        return float(tl)
    if period > MIN_MAPPED_TL:
        raise ValueError(
            f"The long-period transition period TL (Figures 22-14 to 22-17, §11.4.5.2) is needed for "
            f"T = {period:.2f} s > {MIN_MAPPED_TL:g} s; give the site's mapped TL."
        )
    return MIN_MAPPED_TL


def seismic_importance_factor(risk_category: str) -> float:
    """Seismic importance factor Ie of a Risk Category (ASCE 7-22 Table 1.5-2)."""
    key = str(risk_category).strip().upper()
    if key not in IMPORTANCE_FACTORS:
        raise ValueError(f"Unknown Risk Category '{risk_category}'; use one of {list(IMPORTANCE_FACTORS)}.")
    return IMPORTANCE_FACTORS[key]


@dataclass
class StoryForceResult:
    """
    Calculated lateral seismic forces, story shears, and ELF parameters at each level.

    Attributes
    ----------
    base_shear : float
        Total seismic base shear V (kN or kips) per Eq. (12.8-1).
    cs : float
        Seismic response coefficient Cs per Sec 12.8.1.1.
    ta : float
        Fundamental period T used in analysis (s) per Sec 12.8.2.
    total_weight : float
        Effective seismic weight of structure W (kN or kips) per Sec 12.7.2.
    story_forces : Dict[int, float]
        Lateral design force Fx at each story level per Eq. (12.8-12).
    story_weights : Dict[int, float], optional
        Seismic weight wx assigned to each level.
    story_shears : Dict[int, float], optional
        Design story shear Vx at each story per Eq. (12.8-14): Vx = sum_{i=x}^n F_i.
    cvx : Dict[int, float], optional
        Vertical distribution factor Cvx at each story per Eq. (12.8-13).
    k : float, optional
        Vertical distribution exponent k related to period T per Sec 12.8.3.
    cu : float, optional
        Coefficient for upper limit on calculated period Cu from Table 12.8-1.
    t_used : float, optional
        Period T used to evaluate Cs (s), after applying Cu * Ta cap if applicable.
    sds_used : float, optional
        Effective SDS value used (capped per Sec 12.8.1.3 if applicable).
    method_used : int, optional
        ELF calculation method used (1 or 2).
    is_sds_capped : bool, optional
        Whether Sec 12.8.1.3 SDS cap was applied.
    """
    base_shear: float
    cs: float
    ta: float
    total_weight: float
    story_forces: Dict[int, float]
    story_weights: Optional[Dict[int, float]] = None
    story_shears: Optional[Dict[int, float]] = None
    cvx: Optional[Dict[int, float]] = None
    k: Optional[float] = None
    cu: Optional[float] = None
    t_used: Optional[float] = None
    sds_used: Optional[float] = None
    method_used: Optional[int] = None
    is_sds_capped: Optional[bool] = None
    s1_bound_evaluated: bool = True  # False when S1 was not given, so Eq. (12.8-7) could not be checked


def get_cu_coefficient(sd1: float) -> float:
    """
    Coefficient Cu for upper limit on calculated period per ASCE 7-22 Table 12.8-1.

    Parameters
    ----------
    sd1 : float
        Design spectral response acceleration parameter at 1 s.

    Returns
    -------
    float
        Cu coefficient (1.4 to 1.7).
    """
    if sd1 >= 0.3:
        return 1.4
    elif sd1 >= 0.2:
        return round(1.5 - (sd1 - 0.2) / 0.1 * 0.1, 3)
    elif sd1 >= 0.15:
        return round(1.6 - (sd1 - 0.15) / 0.05 * 0.1, 3)
    elif sd1 >= 0.1:
        return round(1.7 - (sd1 - 0.1) / 0.05 * 0.1, 3)
    else:
        return 1.7


def check_sds_cap_eligibility(
    params: SeismicParameters,
    period: float,
    num_stories: Optional[int] = None,
) -> Tuple[bool, str]:
    """
    Verify all 7 criteria of ASCE 7-22 Section 12.8.1.3 for capping SDS at max(1.0, 0.70*SDS).

    Returns
    -------
    Tuple[bool, str]
        (is_eligible, reason_string)
    """
    stories = num_stories if num_stories is not None else params.num_stories

    # Criterion 1: No irregularities (Sec 12.3.2)
    if params.has_irregularities:
        return False, "Structure has horizontal or vertical irregularities (Sec 12.8.1.3 Item 1)."

    # Criterion 2: <= 5 stories above base (Sec 12.8.1.3 Item 2)
    if stories is not None and stories > 5:
        return False, f"Number of stories ({stories}) exceeds five stories (Sec 12.8.1.3 Item 2)."

    # Criterion 3: Period T <= 0.5 s (Sec 12.8.1.3 Item 3)
    if period > 0.5001:
        return False, f"Fundamental period T={period:.3f} s exceeds 0.5 s (Sec 12.8.1.3 Item 3)."

    # Criterion 4: Redundancy factor rho == 1.0 (Sec 12.8.1.3 Item 4)
    if params.redundancy_factor > 1.0001:
        return False, f"Redundancy factor rho={params.redundancy_factor} > 1.0 (Sec 12.8.1.3 Item 4)."

    # Criterion 5: Site Class is not E or F (Sec 12.8.1.3 Item 5)
    if params.site_class is None:
        raise ValueError("The Sec 12.8.1.3 SDS cap check needs the site class (Item 5); site_class is not given.")
    site_cls = params.site_class.strip().upper()
    if site_cls in ("E", "F"):
        return False, f"Site Class '{site_cls}' is E or F (Sec 12.8.1.3 Item 5)."

    # Criterion 6: Risk Category I or II (Sec 12.8.1.3 Item 6)
    if params.risk_category is None:
        raise ValueError("The Sec 12.8.1.3 SDS cap check needs the Risk Category (Item 6); risk_category is not given.")
    rc = params.risk_category.strip().upper()
    if rc not in ("I", "II"):
        return False, f"Risk Category '{rc}' is not I or II (Sec 12.8.1.3 Item 6)."

    # Criterion 7: R >= 3.0 (Sec 12.8.1.3 Item 7)
    if params.r_factor < 3.0:
        return False, f"Response modification coefficient R={params.r_factor} < 3.0 (Sec 12.8.1.3 Item 7)."

    return True, "All 7 criteria of ASCE 7-22 Section 12.8.1.3 are satisfied."


def calculate_cw(
    ab: float,
    walls: List[Tuple[float, float]],
    hn: float,
) -> float:
    """
    Calculate shear wall building parameter Cw per ASCE 7-22 Eq. (12.8-11):
    Cw = (100 / AB) * sum_{i=1}^x [ Ai / (1 + 0.83 * (hn / Di)^2) ]

    Parameters
    ----------
    ab : float
        Area of base of structure [ft^2 or m^2].
    walls : List[Tuple[float, float]]
        List of (Ai, Di) tuples for each effective shear wall:
        - Ai: Web area of shear wall i [ft^2 or m^2]
        - Di: Length of shear wall i [ft or m]
    hn : float
        Structural height [ft or m].

    Returns
    -------
    float
        Dimensionless Cw parameter.
    """
    if ab <= 0.0 or not walls:
        return 0.0
    wall_sum = 0.0
    for ai, di in walls:
        if di > 0.0:
            wall_sum += ai / (1.0 + 0.83 * ((hn / di) ** 2))
    return (100.0 / ab) * wall_sum


def approximate_fundamental_period(
    total_height: float,
    *,
    units: Union[str, Any, dict],
    system_type: str = "rc_smf",
    num_stories: Optional[int] = None,
    use_story_count_formula: bool = False,
    cw: Optional[float] = None,
) -> float:
    """
    Calculate approximate fundamental period Ta per ASCE 7-22 Section 12.8.2.1:
    - Eq. (12.8-8): Ta = Ct * hn^x
    - Eq. (12.8-9): Ta = 0.1 * N (for moment frames <= 12 stories, story height >= 10 ft / 3 m)
    - Eq. (12.8-10): Ta = (Cq / sqrt(Cw)) * hn (for shear wall structures <= 120 ft / 36.6 m)

    Parameters
    ----------
    total_height : float
        Building height from base to highest level in active length units.
    system_type : str
        Structural system type from Table 12.8-2:
        - 'rc_smf' / 'rc_imf' / 'rc_omf' / 'concrete_moment': Concrete moment-resisting frame
        - 'steel_smf' / 'steel_moment': Steel moment-resisting frame
        - 'steel_ebf' / 'eccentrically': Steel eccentrically braced frame
        - 'steel_brbf' / 'buckling': Steel buckling-restrained braced frame
        - 'all_other' / 'rc_shear_wall': All other systems
    units : str, Units, or dict
        Active engineering units.
    num_stories : int, optional
        Number of stories N.
    use_story_count_formula : bool, default=False
        If True and structure qualifies, use Eq. (12.8-9): Ta = 0.1 N.
    cw : float, optional
        Cw parameter from Eq. (12.8-11) for shear wall structures.
        If provided and hn <= 120 ft (36.6 m), Eq. (12.8-10) is evaluated.

    Returns
    -------
    float
        Approximate fundamental period Ta in seconds.
    """
    from struct_core import parse_units, conversion_factor, Units
    active_units = parse_units(units)
    is_us = active_units.length in ("in", "ft")
    sys = (system_type or "all_other").lower()

    target_length = "ft" if is_us else "m"
    hn = total_height * conversion_factor(active_units, Units(force="kN", length=target_length), "length")

    # Alternative 1 (Eq. 12.8-9): Ta = 0.1 N, only for concrete or steel moment frames of at most
    # 12 stories with an average story height of at least 10 ft (3 m)
    if use_story_count_formula:
        min_avg_h = 10.0 if is_us else 3.0
        moment_frame = any(tag in sys for tag in ("smf", "imf", "omf", "moment"))
        if not moment_frame or num_stories is None or num_stories > 12 or hn / num_stories < min_avg_h:
            raise ValueError(
                "Eq. 12.8-9 (Ta = 0.1 N) applies only to concrete or steel moment frames of at most 12 stories "
                f"with an average story height of at least {min_avg_h:g} {target_length} "
                f"(system '{system_type}', N = {num_stories}, hn = {hn:.2f} {target_length})."
            )
        return round(0.1 * num_stories, 3)

    # Alternative 2 (Eq. 12.8-10): Ta = (Cq / sqrt(Cw)) * hn
    if cw is not None and cw > 0.0:
        max_h = 120.0 if is_us else 36.6
        if hn <= max_h:
            # Printed ASCE 7-22 values. The SI value is not the converted US one (0.0019 s/ft = 0.0062 s/m),
            # so SI shear-wall periods are about 10x shorter than US ones: an erratum candidate.
            cq = 0.0019 if is_us else 0.00058  # ASCE 7-22 Section 12.8.2.1
            ta_cw = (cq / math.sqrt(cw)) * hn
            return round(ta_cw, 3)

    # General Equation (Eq. 12.8-8): Ta = Ct * hn^x (Table 12.8-2)
    if any(tag in sys for tag in ("steel_smf", "steel_imf", "steel_omf", "steel_moment")):
        ct = 0.028 if is_us else 0.0724
        x = 0.8
    elif any(tag in sys for tag in ("rc_smf", "rc_imf", "rc_omf", "concrete_moment")):
        ct = 0.016 if is_us else 0.0466
        x = 0.9
    elif "steel_ebf" in sys or "eccentrically" in sys:
        ct = 0.030 if is_us else 0.0731
        x = 0.75
    elif "steel_brbf" in sys or "buckling" in sys:
        ct = 0.030 if is_us else 0.0731
        x = 0.75
    else:  # All other structural systems / shear walls
        ct = 0.020 if is_us else 0.0488
        x = 0.75

    ta = ct * (hn ** x)
    return round(ta, 3)


def evaluate_asce7_design_spectrum(
    period: float,
    *,
    sds: float,
    sd1: float,
    tl: Optional[float],
) -> float:
    """
    Evaluate the ASCE 7-22 Section 11.4.5.2 design response spectrum acceleration Sa(T) in g.

    The spectrum is 5%-damped: SDS and SD1 derive from the 5%-damped MCE_R parameters (Sec 11.4.4), and
    modal response spectrum analysis uses this spectrum as defined (Sec 12.9.1.2). It is never adjusted for
    the modal damping of a structure. The damping coefficient B of Table 18.7-1 applies only to structures
    with damping systems (Chapter 18). Modal damping enters the CQC modal combination only (Sec 12.9.1.3).

    Parameters
    ----------
    period : float
        Vibration period T (s).
    sds : float
        Design short-period spectral acceleration SDS (g).
    sd1 : float
        Design 1-second spectral acceleration SD1 (g).
    tl : float or None
        Long-period transition period TL (s), Figures 22-14 to 22-17, §11.4.5.2. ``None`` is permitted only
        while ``period <= 4.0`` s; longer periods raise ``ValueError``.
    """
    if sds <= 0.0:
        return 0.0

    t0 = 0.2 * sd1 / sds
    ts = sd1 / sds

    if period < t0:
        val = sds * (0.4 + 0.6 * (period / t0)) if t0 > 0.0 else sds
    elif period <= ts:
        val = sds
    elif period <= _resolve_long_period_transition(tl, period):
        val = sd1 / period if period > 0.0 else sds
    else:
        val = (sd1 * tl) / (period ** 2) if period > 0.0 else sds

    return float(val)


def _eval_single_sa(
    params: SeismicParameters,
    period: float,
    num_stories: Optional[int] = None,
) -> float:
    sds_eff = params.sds
    if params.apply_sds_cap:
        eligible, _ = check_sds_cap_eligibility(params, period, num_stories=num_stories)
        if eligible:
            sds_eff = min(params.sds, max(1.0, 0.70 * params.sds))

    if params.sa_spectrum is not None:
        if callable(params.sa_spectrum):
            return float(params.sa_spectrum(period))
        elif isinstance(params.sa_spectrum, dict):
            t_keys = sorted(params.sa_spectrum.keys())
            if period <= t_keys[0]:
                return float(params.sa_spectrum[t_keys[0]])
            elif period >= t_keys[-1]:
                return float(params.sa_spectrum[t_keys[-1]])
            for i in range(len(t_keys) - 1):
                t_lo, t_hi = t_keys[i], t_keys[i + 1]
                if t_lo <= period <= t_hi:
                    sa_lo, sa_hi = params.sa_spectrum[t_lo], params.sa_spectrum[t_hi]
                    return float(sa_lo + (period - t_lo) / (t_hi - t_lo) * (sa_hi - sa_lo))

    return evaluate_asce7_design_spectrum(
        period,
        sds=sds_eff,
        sd1=params.sd1,
        tl=params.tl,
    )


def evaluate_design_spectral_acceleration(
    params: SeismicParameters,
    period: Union[float, List[float], Any],
    num_stories: Optional[int] = None,
) -> Union[float, Any]:
    """
    Evaluate ASCE 7-22 design spectral response acceleration Sa(T) in (g) at period(s) T.
    Compliant with ASCE 7-22 Section 11.4.5 and Section 12.8.1.3 (SDS cap if applicable).

    Parameters
    ----------
    params : SeismicParameters
        Seismic parameters (SDS, SD1, TL, SDS cap options, etc.). The spectrum is 5%-damped and does not
        depend on ``params.damping_ratio``.
    period : float or array-like
        Vibration period T in seconds (scalar or array).
    num_stories : int, optional
        Number of stories (for Sec 12.8.1.3 SDS cap check).

    Returns
    -------
    float or np.ndarray
        Design spectral response acceleration Sa in (g).
    """
    if isinstance(period, (list, tuple)) or hasattr(period, "__iter__") and not isinstance(period, (str, dict)):
        import numpy as np
        return np.array(
            [_eval_single_sa(params, float(t), num_stories=num_stories) for t in period],
            dtype=float,
        )
    return _eval_single_sa(params, float(period), num_stories=num_stories)


def _design_spectrum_period_grid(
    *,
    t0: float,
    ts: float,
    tl: Optional[float],
    num_points: int,
    max_period: Optional[float],
) -> List[float]:
    """
    Periods (s) at which the ASCE 7-22 design spectrum is tabulated: 0, 0.01 s, T0, Ts, TL, and ``num_points`` + 1
    log-spaced periods from 0.01 s to the last period. The last period is ``max_period``, or max(TL + 2, 10) s, or
    the smallest mapped TL (4 s, Figures 22-14 to 22-17) when TL is not given.
    """
    t_max = max_period if max_period is not None else (max(tl + 2.0, 10.0) if tl is not None else MIN_MAPPED_TL)
    crit_pts = {0.0, 0.01, t0, ts, t_max} | ({tl} if tl is not None else set())
    linear_pts = list(
        math.pow(10, x) for x in (-2 + i * (math.log10(t_max) + 2) / num_points for i in range(num_points + 1))
    )
    all_pts = sorted(crit_pts.union(linear_pts))
    return [p for p in all_pts if 0.0 <= p <= t_max]


def asce7_design_spectrum_points(
    *,
    sds: float,
    sd1: float,
    tl: Optional[float],
    num_points: int = 150,
    max_period: Optional[float] = None,
) -> Tuple[List[float], List[float]]:
    """
    The ASCE 7-22 Sec 11.4.5.2 design spectrum as (periods [s], Sa [g]) points, for a program that takes a
    tabulated spectrum (a SAP2000 or ETABS user function). The periods are those of
    :func:`_design_spectrum_period_grid` (the grid and its defaults are those of
    :func:`calculate_design_response_spectrum`), and Sa is :func:`evaluate_asce7_design_spectrum` at each period.
    Needs no site class, risk category, or system type.
    """
    t0 = 0.2 * sd1 / sds
    ts = sd1 / sds
    periods = _design_spectrum_period_grid(t0=t0, ts=ts, tl=tl, num_points=num_points, max_period=max_period)
    return periods, [evaluate_asce7_design_spectrum(t, sds=sds, sd1=sd1, tl=tl) for t in periods]


def calculate_design_response_spectrum(
    params: SeismicParameters,
    periods: Optional[Union[List[float], Any]] = None,
    num_points: int = 150,
    max_period: Optional[float] = None,
    num_stories: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Generate the complete ASCE 7-22 design response spectrum curve Sa(T).

    Parameters
    ----------
    params : SeismicParameters
        Seismic parameters (SDS, SD1, TL, SDS cap options, etc.). The spectrum is 5%-damped and does not
        depend on ``params.damping_ratio``.
    periods : array-like, optional
        Pre-defined array of periods T (s). If None, an adaptive grid including
        0.0, T0, Ts, and TL is generated up to max_period.
    num_points : int, default=150
        Number of period samples if periods is not specified.
    max_period : float, optional
        Upper bound on period range (seconds). Defaults to max(params.tl + 2.0, 10.0), or the smallest mapped TL
        (4 s) when TL is not given.
    num_stories : int, optional
        Number of stories (for Sec 12.8.1.3 SDS cap check).

    Returns
    -------
    Dict[str, Any]
        - 'periods': List of period values T (s)
        - 'sa': List of spectral accelerations Sa (g)
        - 't0': T0 period (s)
        - 'ts': Ts period (s)
        - 'tl': Long-period transition period TL (s)
        - 'sds': Effective SDS used (g)
        - 'sd1': SD1 used (g)
        - 'site_class': Site soil class (e.g. 'D')
        - 'damping_ratio': Modal damping ratio of ``params`` (default 0.05), for the CQC modal combination. The
          spectrum itself is 5%-damped (Sec 11.4.5) and does not depend on it.
    """
    sds_eff = params.sds
    if params.apply_sds_cap:
        eligible, _ = check_sds_cap_eligibility(params, 0.2, num_stories=num_stories)
        if eligible:
            sds_eff = min(params.sds, max(1.0, 0.70 * params.sds))

    t0 = 0.2 * params.sd1 / sds_eff if sds_eff > 0.0 else 0.0
    ts = params.sd1 / sds_eff if sds_eff > 0.0 else 0.0
    tl = params.tl

    if periods is not None:
        t_vals = [float(t) for t in periods]
    else:
        t_vals = _design_spectrum_period_grid(t0=t0, ts=ts, tl=tl, num_points=num_points, max_period=max_period)

    sa_vals = [float(_eval_single_sa(params, t, num_stories=num_stories)) for t in t_vals]

    if not hasattr(params, "damping_ratio") or params.damping_ratio is None:
        raise ValueError("params.damping_ratio is required (ASCE 7-22 §12.9.1.3).")

    return {
        "periods": t_vals,
        "sa": sa_vals,
        "t0": round(t0, 4),
        "ts": round(ts, 4),
        "tl": round(tl, 4) if tl is not None else None,
        "sds": round(sds_eff, 4),
        "sd1": round(params.sd1, 4),
        "site_class": params.site_class,
        "damping_ratio": params.damping_ratio,
    }


def calculate_seismic_response_coefficient(
    params: SeismicParameters,
    period: float,
    num_stories: Optional[int] = None,
) -> float:
    """
    Calculate seismic response coefficient Cs per ASCE 7-22 Section 12.8.1.1:
    - Method 1: Eq. (12.8-2) Cs = Sa / (R / Ie)
    - Method 2: Eq. (12.8-3) Cs = SDS / (R / Ie), with upper bounds (Eq. 12.8-4 & 12.8-5)
    - Lower bounds: Eq. (12.8-6) and Eq. (12.8-7) for S1 >= 0.6g.
    - Section 12.8.1.3 SDS cap: max(1.0, 0.70*SDS) if requested and eligible.

    Parameters
    ----------
    params : SeismicParameters
        Seismic parameters defining design spectra and system coefficients.
    period : float
        Fundamental period T in seconds.
    num_stories : int, optional
        Number of stories above base (for checking Sec 12.8.1.3 cap).

    Returns
    -------
    float
        Seismic response coefficient Cs.
    """
    r_ie = params.r_factor / params.importance_factor

    # Section 12.8.1.3 SDS Cap evaluation
    sds_effective = params.sds
    if params.apply_sds_cap:
        eligible, _ = check_sds_cap_eligibility(params, period, num_stories=num_stories)
        if eligible:
            capped_val = max(1.0, 0.70 * params.sds)
            sds_effective = min(params.sds, capped_val)

    # Method Selection: 1 or 2
    method_val = int(params.method) if isinstance(params.method, (int, str)) and str(params.method).isdigit() else 2
    if method_val == 1:
        # Method 1 (Eq. 12.8-2): Cs = Sa / (R / Ie), Sa from the multi-period spectrum of Sec 11.4.5.1
        if params.sa_spectrum is None:
            raise ValueError(
                "Method 1 (ASCE 7-22 Eq. 12.8-2) uses the multi-period design spectrum of Section 11.4.5.1; "
                "supply sa_spectrum or use Method 2."
            )
        sa = _eval_single_sa(params, period, num_stories=num_stories)

        # ASCE 7-22 Section 12.8.1.1 Exception:
        # "Where Equation (12.8-2) is used and the period T is less than the period at which
        # Sa is maximum, the maximum value of Sa shall be used."
        if isinstance(params.sa_spectrum, dict):
            t_peak, sa_peak = max(params.sa_spectrum.items(), key=lambda kv: kv[1])
        else:
            samples = [0.01 * i for i in range(int(100 * max(params.tl or MIN_MAPPED_TL, period)) + 1)]
            t_peak, sa_peak = max(((t, float(params.sa_spectrum(t))) for t in samples), key=lambda kv: kv[1])
        if period < t_peak:
            sa = max(sa, float(sa_peak))

        cs_calc = sa / r_ie

    else:
        # Method 2 (Eq. 12.8-3): Cs = SDS / (R / Ie)
        cs_basic = sds_effective / r_ie

        # Upper bounds:
        # For T <= TL: Eq. (12.8-4) Cs = SD1 / (T * (R / Ie))
        # For T > TL:  Eq. (12.8-5) Cs = (SD1 * TL) / (T^2 * (R / Ie))
        if period <= params.long_period_transition(period):
            cs_max = params.sd1 / (period * r_ie)
        else:
            cs_max = (params.sd1 * params.tl) / ((period ** 2) * r_ie)

        cs_calc = min(cs_basic, cs_max)

    # Lower Bounds for Both Methods:
    # Eq. (12.8-6): Cs >= max(0.044 * SDS * Ie, 0.01)
    cs_min_general = max(0.044 * sds_effective * params.importance_factor, 0.01)

    # Eq. (12.8-7): For structures where S1 >= 0.6g: Cs >= 0.5 * S1 / (R / Ie). S1 is mapped site
    # data; without it the bound is not evaluated (see StoryForceResult.s1_bound_evaluated).
    if params.s1 is not None and params.s1 >= 0.6:
        cs_min_s1 = 0.5 * params.s1 / r_ie
    else:
        cs_min_s1 = 0.0

    cs_min = max(cs_min_general, cs_min_s1)
    cs = max(cs_calc, cs_min)
    return round(cs, 4)


def calculate_seismic_elf(
    stories: List[Any],
    story_weights: List[float],
    params: SeismicParameters,
    *,
    base_elevation: float,
    units: Union[str, Any, dict],
    custom_period: Optional[float] = None,
    use_story_count_formula: bool = False,
    cw: Optional[float] = None,
) -> StoryForceResult:
    """
    Perform full ASCE 7-22 Equivalent Lateral Force (ELF) analysis:
    Computes fundamental period T, seismic coefficient Cs, base shear V,
    vertical force distribution Fx, and design story shears Vx.

    Parameters
    ----------
    stories : List[Story]
        Named stories above base, sorted ascending by elevation.
    story_weights : List[float]
        Effective seismic weight wi assigned to each story level.
    params : SeismicParameters
        Seismic design parameters (SDS, SD1, R, Ie, TL, S1, site_class, method, etc.).
    base_elevation : float
        Base datum elevation from which story heights h_x are measured (ASCE 7-22 §12.8.3; no default of 0).
    units : str, Units, or dict
        Active engineering units.
    custom_period : float, optional
        Calculated fundamental period T from structural analysis (e.g. modal analysis).
        If provided, T is capped at Cu * Ta per ASCE 7-22 Section 12.8.2.
    use_story_count_formula : bool, default=False
        If True, evaluate Eq. (12.8-9): Ta = 0.1 N for moment frames <= 12 stories.
    cw : float, optional
        Cw parameter for shear wall structures per Eq. (12.8-10) and (12.8-11).

    Returns
    -------
    StoryForceResult
        Complete ELF analysis result containing base shear, Cs, period, story forces Fx,
        and story shears Vx per ASCE 7-22 Section 12.8.
    """
    if len(stories) != len(story_weights):
        raise ValueError("stories and story_weights must have the same length.")
    if len(stories) == 0:
        raise ValueError("stories and story_weights cannot be empty.")

    from struct_core import Story, parse_units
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

    active_units = parse_units(units)
    hn = heights_above_base[-1]
    num_stories = len(stories)

    # 1. Period Determination (Section 12.8.2)
    ta_approx = approximate_fundamental_period(
        total_height=hn,
        system_type=params.system_type,
        units=active_units,
        num_stories=num_stories,
        use_story_count_formula=use_story_count_formula,
        cw=cw,
    )

    cu = get_cu_coefficient(params.sd1)
    if custom_period is not None:
        t_used = min(custom_period, cu * ta_approx)
    else:
        t_used = ta_approx

    # 2. Seismic Response Coefficient Cs (Section 12.8.1.1)
    cs = calculate_seismic_response_coefficient(
        params=params,
        period=t_used,
        num_stories=num_stories,
    )

    # Track effective SDS used (considering Sec 12.8.1.3 cap)
    sds_effective = params.sds
    is_capped = False
    if params.apply_sds_cap:
        eligible, _ = check_sds_cap_eligibility(params, t_used, num_stories=num_stories)
        if eligible:
            capped_val = max(1.0, 0.70 * params.sds)
            if capped_val < params.sds:
                sds_effective = capped_val
                is_capped = True

    # 3. Seismic Base Shear V (Section 12.8.1, Eq. 12.8-1)
    w_total = sum(story_weights)
    base_shear = round(cs * w_total, 3)

    # 4. Vertical Distribution Exponent k (Section 12.8.3)
    if t_used <= 0.5:
        k = 1.0
    elif t_used >= 2.5:
        k = 2.0
    else:
        k = round(1.0 + (t_used - 0.5) / 2.0, 4)

    # 5. Vertical Distribution Factor Cvx and Lateral Force Fx (Eq. 12.8-12 & 12.8-13)
    weighted_heights = [w * (h ** k) for w, h in zip(story_weights, heights_above_base)]
    denom = sum(weighted_heights)

    story_forces: Dict[int, float] = {}
    cvx_dict: Dict[int, float] = {}
    for idx, wh in enumerate(weighted_heights):
        cvx = (wh / denom) if denom > 1e-9 else (1.0 / num_stories)
        cvx_dict[idx + 1] = round(cvx, 5)
        fx = round(cvx * base_shear, 3)
        story_forces[idx + 1] = fx

    # Ensure sum of story forces equals base shear exactly per ASCE 7
    diff = round(base_shear - sum(story_forces.values()), 3)
    if abs(diff) > 0 and len(story_forces) > 0:
        top_idx = max(story_forces.keys())
        story_forces[top_idx] = round(story_forces[top_idx] + diff, 3)

    # 6. Horizontal Story Shears Vx (Section 12.8.4, Eq. 12.8-14): Vx = sum_{i=x}^n Fi
    story_shears: Dict[int, float] = {}
    running_shear = 0.0
    for idx in sorted(story_forces.keys(), reverse=True):
        running_shear += story_forces[idx]
        story_shears[idx] = round(running_shear, 3)

    story_weights_dict = {idx + 1: round(w, 3) for idx, w in enumerate(story_weights)}

    return StoryForceResult(
        base_shear=base_shear,
        cs=cs,
        ta=ta_approx,
        total_weight=w_total,
        story_forces=story_forces,
        story_weights=story_weights_dict,
        story_shears=story_shears,
        cvx=cvx_dict,
        k=k,
        cu=cu,
        t_used=round(t_used, 4),
        sds_used=round(sds_effective, 4),
        method_used=params.method,
        is_sds_capped=is_capped,
        s1_bound_evaluated=params.s1 is not None,
    )


# ASCE 7-22 Tables 11.6-1 and 11.6-2 (p. 108): lower bound of each row -> (SDC for Risk Category I, II, or III; IV).
_SDC_BY_SDS = ((0.50, ("D", "D")), (0.33, ("C", "D")), (0.167, ("B", "C")), (0.0, ("A", "A")))
# The printed Table 11.6-2 leaves the Risk Category IV cell of the row 0.20 <= S_D1 blank. D is used: the category of
# the row 0.133 <= S_D1 < 0.20 for Risk Category IV, and the highest category either table assigns.
_SDC_BY_SD1 = ((0.20, ("D", "D")), (0.133, ("C", "D")), (0.067, ("B", "C")), (0.0, ("A", "A")))
_SDC_ORDER = "ABCDEF"


def _sdc_from_tables(sds: float, sd1: float, s1: Optional[float], risk_category_iv: bool) -> str:
    """ASCE 7-22 §11.6 (p. 108): SDC E (Risk Category I to III) or F (IV) where S1 >= 0.75, else the more severe of
    Tables 11.6-1 and 11.6-2. ``s1=None`` skips the S1 rule (the caller decides whether S1 is required)."""
    column = 1 if risk_category_iv else 0
    if s1 is not None and s1 >= 0.75:
        return "F" if risk_category_iv else "E"
    by_sds = next(row[column] for bound, row in _SDC_BY_SDS if sds >= bound)
    by_sd1 = next(row[column] for bound, row in _SDC_BY_SD1 if sd1 >= bound)
    return max(by_sds, by_sd1, key=_SDC_ORDER.index)


def determine_seismic_design_category(
    sds: float,
    sd1: float,
    risk_category: str,
    s1: Optional[float] = None,
) -> str:
    """
    Determine Seismic Design Category (SDC A through F) per ASCE 7-22 Section 11.6 (p. 108).

    Parameters
    ----------
    sds : float
        Design spectral response acceleration parameter at short periods.
    sd1 : float
        Design spectral response acceleration parameter at 1-s period.
    risk_category : str
        Risk Category ('I', 'II', 'III', or 'IV') per Table 1.5-1; any other value raises ``ValueError``.
    s1 : float, optional
        Mapped maximum considered earthquake spectral response acceleration at 1-s period. Without it the S1 >= 0.75
        rule (SDC E or F) is not evaluated; ``seismic_design_category(criteria)`` requires it.

    Returns
    -------
    str
        Seismic Design Category ('A', 'B', 'C', 'D', 'E', or 'F').
    """
    rc = str(risk_category).strip().upper()
    if rc not in ("I", "II", "III", "IV"):
        raise ValueError(
            f"Unknown Risk Category {risk_category!r}; use one of 'I', 'II', 'III', 'IV' (ASCE 7-22 Table 1.5-1)."
        )
    return _sdc_from_tables(sds, sd1, s1, risk_category_iv=rc == "IV")


@dataclass(frozen=True)
class TorsionalAmplificationResult:
    """Result of ASCE 7-22 §12.8.4.3 Eq. (12.8-15) torsional amplification factor Ax."""

    ax: float
    ax_raw: Optional[float]
    clamped: Literal["none", "min_1.0", "max_3.0", "max_3.0_reversal"]
    clause: str = "ASCE 7-22 §12.8.4.3"


@dataclass(frozen=True)
class EdgeTirResult:
    """Result of ASCE 7-22 §12.3.2.1.1 Eq. (12.3-2) TIR from opposing edge story drifts."""

    drift_max: float
    drift_avg: float
    tir: Optional[float]
    tir_unbounded: bool
    clause: str = "ASCE 7-22 §12.3.2.1.1"


def calculate_accidental_torsion(
    fx: float,
    perpendicular_dimension: float,
    ax: float = 1.0,
    eccentricity_ratio: float = 0.05,
) -> float:
    """
    Calculate accidental torsional moment Mta at a given floor level per ASCE 7-22 Section 12.8.4.2:
    Mta = Ax * (eccentricity_ratio * B) * |Fx|

    Parameters
    ----------
    fx : float
        Seismic design lateral force applied at the story level [kN or kip].
    perpendicular_dimension : float
        Building plan dimension perpendicular to the direction of applied force B [m or ft].
    ax : float, default=1.0
        Torsional amplification factor Ax in [1.0, 3.0] per Section 12.8.4.3.
    eccentricity_ratio : float, default=0.05
        Accidental eccentricity ratio (ASCE 7-22 §12.8.4.2 specifies 0.05).

    Returns
    -------
    float
        Accidental torsional moment Mta [kN*m or kip*ft] at full precision.
    """
    fx_val = float(fx)
    b_val = float(perpendicular_dimension)
    ax_val = float(ax)
    ecc_val = float(eccentricity_ratio)
    for name, val in (
        ("fx", fx_val),
        ("perpendicular_dimension", b_val),
        ("ax", ax_val),
        ("eccentricity_ratio", ecc_val),
    ):
        if not math.isfinite(val):
            raise ValueError(f"{name} must be finite, got {val!r}.")
    if b_val < 0.0:
        raise ValueError(f"perpendicular_dimension must be >= 0.0, got {perpendicular_dimension!r}.")
    if ecc_val < 0.0:
        raise ValueError(f"eccentricity_ratio must be >= 0.0, got {eccentricity_ratio!r}.")
    if ax_val < 1.0 or ax_val > 3.0:
        raise ValueError(
            f"ax must lie in [1.0, 3.0] per ASCE 7-22 §12.8.4.3, got {ax!r}."
        )
    return ax_val * ecc_val * b_val * abs(fx_val)


def calculate_torsional_amplification(
    delta_max: float,
    delta_avg: float,
) -> TorsionalAmplificationResult:
    """
    Calculate accidental torsional amplification factor Ax per ASCE 7-22 Section 12.8.4.3 Eq. (12.8-15):
    Ax = (delta_max / (1.2 * delta_avg))^2, with 1.0 <= Ax <= 3.0.

    Parameters
    ----------
    delta_max : float
        Maximum displacement at level x computed assuming Ax = 1.0 [length unit].
    delta_avg : float
        Average of displacements at extreme points at level x computed assuming Ax = 1.0 [length unit].

    Returns
    -------
    TorsionalAmplificationResult
        Full-precision clamped Ax, raw Eq. (12.8-15) value, and clamp indicator.
    """
    d_max = float(delta_max)
    d_avg = float(delta_avg)
    if not math.isfinite(d_max) or not math.isfinite(d_avg):
        raise ValueError(f"delta_max and delta_avg must be finite, got delta_max={delta_max!r}, delta_avg={delta_avg!r}.")
    if d_avg <= 0.0:
        raise ValueError(
            f"delta_avg must be strictly positive (> 0) for ASCE 7-22 §12.8.4.3 Eq. (12.8-15), got {delta_avg!r} "
            f"(for extreme twist reversal with edge displacements, use evaluate_torsional_amplification_from_edges)."
        )
    if d_max < 0.0:
        raise ValueError(f"delta_max must be >= 0.0, got {delta_max!r}.")
    if d_max < d_avg - 1e-12 * d_avg:
        raise ValueError(
            f"delta_max ({delta_max!r}) cannot be less than delta_avg ({delta_avg!r})."
        )
    ax_raw = (d_max / (1.2 * d_avg)) ** 2
    if ax_raw < 1.0:
        ax = 1.0
        clamped: Literal["none", "min_1.0", "max_3.0", "max_3.0_reversal"] = "min_1.0"
    elif ax_raw > 3.0:
        ax = 3.0
        clamped = "max_3.0"
    else:
        ax = ax_raw
        clamped = "none"
    return TorsionalAmplificationResult(ax=ax, ax_raw=ax_raw, clamped=clamped)


def evaluate_tir_from_edges(drift_edge_min: float, drift_edge_max: float) -> EdgeTirResult:
    """
    Evaluate ASCE 7-22 §12.3.2.1.1 Eq. (12.3-2) Torsional Irregularity Ratio from opposing edge
    story drifts in the applied seismic force direction.

    When extreme twist reverses an edge drift such that Delta_avg <= 0, tir is None with
    tir_unbounded=True (exceeds every finite threshold).
    """
    d1 = float(drift_edge_min)
    d2 = float(drift_edge_max)
    if not math.isfinite(d1) or not math.isfinite(d2):
        raise ValueError(f"Opposing edge story drifts must be finite, got {drift_edge_min!r} and {drift_edge_max!r}.")
    d_max = max(abs(d1), abs(d2))
    if d_max == 0.0:
        raise ValueError("Both opposing edge story drifts are zero; TIR is undefined.")
    d_avg = 0.5 * (d1 + d2)
    if d_avg <= 0.0:
        return EdgeTirResult(drift_max=d_max, drift_avg=d_avg, tir=None, tir_unbounded=True)
    return EdgeTirResult(drift_max=d_max, drift_avg=d_avg, tir=d_max / d_avg, tir_unbounded=False)


def evaluate_torsional_amplification_from_edges(
    disp_edge_min: float,
    disp_edge_max: float,
) -> TorsionalAmplificationResult:
    """
    Evaluate ASCE 7-22 §12.8.4.3 Eq. (12.8-15) Ax from opposing edge level displacements relative
    to the base in the applied seismic force direction.

    When extreme twist reverses an edge displacement such that delta_avg <= 0, ASCE 7-22 §12.8.4.3
    ('not required to exceed 3.0') caps Ax at 3.0 with clamped='max_3.0_reversal'.
    """
    u1 = float(disp_edge_min)
    u2 = float(disp_edge_max)
    if not math.isfinite(u1) or not math.isfinite(u2):
        raise ValueError(f"Opposing edge displacements must be finite, got {disp_edge_min!r} and {disp_edge_max!r}.")
    u_max = max(abs(u1), abs(u2))
    if u_max == 0.0:
        raise ValueError("Both opposing edge displacements are zero; Ax is undefined.")
    u_avg = 0.5 * (u1 + u2)
    if u_avg <= 0.0:
        return TorsionalAmplificationResult(ax=3.0, ax_raw=None, clamped="max_3.0_reversal")
    return calculate_torsional_amplification(u_max, u_avg)


def calculate_design_story_drift(
    delta_elastic_top: float,
    delta_elastic_bot: float,
    cd: float,
    importance_factor: float,
) -> float:
    """
    Design story drift Delta per ASCE 7-22 §12.8.6.5 (p. 127): the difference of the Design Earthquake
    Displacements delta_DE = Cd delta_e / Ie + delta_di (Eq. 12.8-16, §12.8.6.3, p. 126) at the top and bottom of
    the story, with the diaphragm deformation delta_di neglected as §12.8.6.5 permits:
    Delta = Cd (delta_top - delta_bot) / Ie.

    Parameters
    ----------
    delta_elastic_top, delta_elastic_bot : float
        Elastic displacements delta_xe at the top and bottom of the story (model length unit).
    cd : float
        Deflection amplification factor Cd (Table 12.2-1).
    importance_factor : float
        Seismic importance factor Ie (Table 1.5-2); must be positive.

    Returns
    -------
    float
        Design story drift Delta (same length unit), not rounded.
    """
    if not importance_factor > 0.0:
        raise ValueError(f"importance_factor Ie must be positive (ASCE 7-22 Table 1.5-2), got {importance_factor!r}.")
    return cd * abs(delta_elastic_top - delta_elastic_bot) / importance_factor


# ASCE 7-22 Table 12.12-1, Allowable story drift Delta_a / h_sx (p. 134): structure row -> (Risk Category I or II,
# III, IV). Footnote a (no limit for some single-story structures) is not represented.
ALLOWABLE_DRIFT_RATIOS: Dict[str, Tuple[float, float, float]] = {
    # Structures, other than masonry shear wall structures, four stories or less above the base (§11.2), with
    # interior walls, partitions, and ceilings designed to accommodate the drifts
    "four_stories_or_less": (0.025, 0.020, 0.015),
    # Masonry cantilever shear wall structures (footnote b)
    "masonry_cantilever_shear_wall": (0.010, 0.010, 0.010),
    "other_masonry_shear_wall": (0.007, 0.007, 0.007),
    "all_other": (0.020, 0.015, 0.010),
}
DRIFT_LIMIT_STRUCTURE_TYPES = tuple(ALLOWABLE_DRIFT_RATIOS)
_DRIFT_RISK_COLUMN: Dict[str, int] = {"I": 0, "II": 0, "III": 1, "IV": 2}


def allowable_story_drift_ratio(structure_type: str, risk_category: str) -> float:
    """
    Allowable story drift ratio Delta_a / h_sx of ASCE 7-22 Table 12.12-1 (p. 134).

    ``structure_type`` is one of :data:`DRIFT_LIMIT_STRUCTURE_TYPES` (the four rows of the table);
    ``risk_category`` is 'I', 'II', 'III', or 'IV'. Any other value raises ``ValueError``.
    """
    if structure_type not in ALLOWABLE_DRIFT_RATIOS:
        raise ValueError(
            f"Unknown Table 12.12-1 structure type {structure_type!r}; use one of {list(DRIFT_LIMIT_STRUCTURE_TYPES)}."
        )
    rc = str(risk_category).strip().upper()
    if rc not in _DRIFT_RISK_COLUMN:
        raise ValueError(f"Unknown Risk Category {risk_category!r}; use one of {list(_DRIFT_RISK_COLUMN)}.")
    return ALLOWABLE_DRIFT_RATIOS[structure_type][_DRIFT_RISK_COLUMN[rc]]


# ASCE 7-22 Table 12.2-1 (moment-resisting frame and braced frame systems used by the ecosystem):
# system key -> (R, Omega_0, Cd)
SEISMIC_SYSTEM_COEFFICIENTS: Dict[str, Tuple[float, float, float]] = {
    "rc_smf": (8.0, 3.0, 5.5),       # C.5 Special reinforced concrete moment frames
    "rc_imf": (5.0, 3.0, 4.5),       # C.6 Intermediate reinforced concrete moment frames
    "rc_omf": (3.0, 3.0, 2.5),       # C.7 Ordinary reinforced concrete moment frames
    "steel_smf": (8.0, 3.0, 5.5),    # C.1 Steel special moment frames
    "steel_imf": (4.5, 3.0, 4.0),    # C.3 Steel intermediate moment frames
    "steel_omf": (3.5, 3.0, 3.0),    # C.4 Steel ordinary moment frames
    "steel_ebf": (8.0, 2.0, 4.0),    # B.1 Steel eccentrically braced frames
    "steel_brbf": (8.0, 2.5, 5.0),   # B.26 Steel buckling-restrained braced frames
}

MOMENT_FRAME_SYSTEMS = ("rc_smf", "rc_imf", "rc_omf", "steel_smf", "steel_imf", "steel_omf")

# System keys accepted by the seismic tools: the Table 12.2-1 subset plus 'all_other' (Table 12.8-2 "all other
# structural systems", for the approximate period only)
SEISMIC_SYSTEM_TYPES = (*SEISMIC_SYSTEM_COEFFICIENTS, "all_other")


def normalize_system_type(system_type: str) -> str:
    """Canonical seismic system key (case and surrounding spaces ignored); raises ValueError for any other value."""
    key = str(system_type).strip().lower()
    if key not in SEISMIC_SYSTEM_TYPES:
        raise ValueError(f"Unknown seismic system '{system_type}'; use one of {list(SEISMIC_SYSTEM_TYPES)}.")
    return key


def seismic_system_coefficients(system_type: str) -> Tuple[float, float, float]:
    """
    Design coefficients (R, Omega_0, Cd) of a seismic force-resisting system per ASCE 7-22 Table 12.2-1.

    Raises ValueError for systems that are not tabulated here.
    """
    key = system_type.strip().lower()
    if key not in SEISMIC_SYSTEM_COEFFICIENTS:
        raise ValueError(
            f"System '{system_type}' is not in the ASCE 7-22 Table 12.2-1 subset; "
            f"use one of {sorted(SEISMIC_SYSTEM_COEFFICIENTS)}."
        )
    return SEISMIC_SYSTEM_COEFFICIENTS[key]


def allowable_story_drift(
    story_height: float,
    risk_category: str,
    structure_type: str,
    system_type: str,
    seismic_design_category: Optional[str],
    redundancy_factor: float,
) -> float:
    """
    Allowable story drift Delta_a = (Delta_a / h_sx) h_sx of ASCE 7-22 Table 12.12-1 (row ``structure_type``, see
    :func:`allowable_story_drift_ratio`), divided by rho for systems solely comprising moment frames in SDC D, E,
    or F (§12.12.1.1, p. 133). ``system_type`` (a key of ``SEISMIC_SYSTEM_COEFFICIENTS``), the SDC (None when not
    known: no division), and rho are required.
    """
    delta_a = allowable_story_drift_ratio(structure_type, risk_category) * story_height
    sdc = (seismic_design_category or "").strip().upper()
    if system_type.strip().lower() in MOMENT_FRAME_SYSTEMS and sdc in ("D", "E", "F"):
        delta_a /= redundancy_factor
    return delta_a


def stability_coefficient(px: float, delta_xe: float, vx: float, story_height: float) -> float:
    """
    Stability coefficient per ASCE 7-22 Eq. (12.8-18): theta = Px Delta_xe / (Vx hsx), with the
    elastic story drift Delta_xe under the seismic design story shear Vx.
    """
    if vx <= 0.0 or story_height <= 0.0:
        raise ValueError("Story shear Vx and story height hsx must be positive.")
    return px * abs(delta_xe) / (vx * story_height)


def max_stability_coefficient(cd: float, beta: float = 1.0) -> float:
    """theta_max = 0.5 / (beta Cd) <= 0.25 per ASCE 7-22 Eq. (12.8-19), not taken less than 0.10."""
    return max(min(0.5 / (beta * cd), 0.25), 0.10)
