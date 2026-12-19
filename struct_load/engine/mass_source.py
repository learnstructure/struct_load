"""
Mass source calculation engine for structural models.
Evaluates inertial mass distributions, effective seismic weight, and center of mass
from element geometries, material densities, assigned lumped masses, and load patterns.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple, Union

from struct_core import (
    MassSource,
    MassSourceFactor,
    Project,
    StructuralModel,
    Units,
    conversion_factor,
    get_unit_labels,
    parse_units,
)

from .geometry import (
    detect_model_dimensionality,
    detect_stories,
    resolve_base_elevation,
    resolve_vertical_axis,
)
from .generated_combinations import _SET_PATTERN
from .self_weight import (
    carries_other_mass_loads,
    calculate_self_weight,
    carries_self_weight,
    element_mass_per_length,
    shell_self_weights,
    shell_tributary,
)

# 3-point Gauss-Legendre rule on [-1, 1] (exact for polynomials up to degree 5;
# linear load intensity * cubic Timoshenko end-reaction polynomial has degree <= 4).
_GL3_XI = (-math.sqrt(3.0 / 5.0), 0.0, math.sqrt(3.0 / 5.0))
_GL3_W = (5.0 / 9.0, 8.0 / 9.0, 5.0 / 9.0)


def _beam_point_end_i_fraction(s: float, phi: float, rel_i: bool, rel_j: bool) -> float:
    """Fraction of a transverse unit point load at relative position ``s`` in [0, 1] carried to end ``i``
    by a Timoshenko/Euler-Bernoulli beam with shear parameter ``phi`` and end moment releases."""
    if rel_i and rel_j:
        return 1.0 - s
    om = 1.0 - s
    denom = 1.0 + phi
    v_i = (om * om * (1.0 + 2.0 * s) + om * phi) / denom
    if not rel_i and not rel_j:
        return v_i
    if rel_i:
        m_i = (s * om * om + 0.5 * s * om * phi) / denom
        return v_i - (6.0 / (4.0 + phi)) * m_i
    # rel_j only
    m_j = -(s * s * om + 0.5 * s * om * phi) / denom
    return v_i - (6.0 / (4.0 + phi)) * m_j


def _member_local_axes(
    ni: Any, nj: Any, *, is_2d: bool, roll_angle_deg: float = 0.0
) -> Tuple[float, Tuple[float, float, float], Tuple[float, float, float], Tuple[float, float, float]]:
    """Return ``(L, e1, e2, e3)`` matching fem2d/fem3d member local axes."""
    dx = float(nj.x) - float(ni.x)
    dy = float(nj.y) - float(ni.y)
    dz = 0.0 if is_2d else (float(getattr(nj, "z", 0.0)) - float(getattr(ni, "z", 0.0)))
    L = math.sqrt(dx * dx + dy * dy + dz * dz)
    if L <= 1e-12:
        return 0.0, (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)
    e1 = (dx / L, dy / L, dz / L)
    if is_2d:
        e2 = (-dy / L, dx / L, 0.0)
        e3 = (0.0, 0.0, 1.0)
        if abs(roll_angle_deg) > 1e-9:
            c = math.cos(math.radians(roll_angle_deg))
            e2 = (c * e2[0], c * e2[1], 0.0)
        return L, e1, e2, e3

    if dx * dx + dy * dy < 1e-12 * L * L:
        # Vertical member: fem3d default e2 = +Y, e3 = e1 x e2 (-X for +Z)
        v2 = (0.0, 1.0, 0.0)
        v3 = (
            e1[1] * v2[2] - e1[2] * v2[1],
            e1[2] * v2[0] - e1[0] * v2[2],
            e1[0] * v2[1] - e1[1] * v2[0],
        )
    else:
        # Non-vertical: v3 = normalize(e1 x +Z), v2 = v3 x e1
        c3 = (e1[1], -e1[0], 0.0)
        n3 = math.hypot(c3[0], c3[1])
        v3 = (c3[0] / n3, c3[1] / n3, 0.0)
        v2 = (
            v3[1] * e1[2] - v3[2] * e1[1],
            v3[2] * e1[0] - v3[0] * e1[2],
            v3[0] * e1[1] - v3[1] * e1[0],
        )
    if abs(roll_angle_deg) > 1e-9:
        ang = math.radians(roll_angle_deg)
        ca, sa = math.cos(ang), math.sin(ang)
        e2 = (ca * v2[0] + sa * v3[0], ca * v2[1] + sa * v3[1], ca * v2[2] + sa * v3[2])
        e3 = (-sa * v2[0] + ca * v3[0], -sa * v2[1] + ca * v3[1], -sa * v2[2] + ca * v3[2])
    else:
        e2, e3 = v2, v3
    return L, e1, e2, e3


def _member_shear_and_releases(
    elem: Any, sec: Any, mat: Any, L: float
) -> Tuple[float, float, bool, bool, bool, bool]:
    """Return ``(phi_2, phi_3, rel_i2, rel_j2, rel_i3, rel_j3)`` for a frame/truss element."""
    if str(getattr(elem, "type", "")).lower() == "truss" or L <= 1e-12:
        return 0.0, 0.0, True, True, True, True
    ri = getattr(elem, "release_i", None) or [False] * 6
    rj = getattr(elem, "release_j", None) or [False] * 6
    rel_i2 = bool(ri[5]) if len(ri) > 5 else False  # M3 at I (1-2 plane)
    rel_j2 = bool(rj[5]) if len(rj) > 5 else False  # M3 at J (1-2 plane)
    rel_i3 = bool(ri[4]) if len(ri) > 4 else False  # M2 at I (1-3 plane)
    rel_j3 = bool(rj[4]) if len(rj) > 4 else False  # M2 at J (1-3 plane)

    if not getattr(elem, "include_shear_deformation", False) or sec is None or mat is None:
        return 0.0, 0.0, rel_i2, rel_j2, rel_i3, rel_j3

    sec_type = str(getattr(sec, "type", "")).lower()
    if sec_type == "rectangular":
        b, h = float(sec.b), float(sec.h)
        I3 = b * (h ** 3) / 12.0
        I2 = h * (b ** 3) / 12.0
        As2 = (5.0 / 6.0) * b * h
        As3 = As2
    elif sec_type == "circular":
        d = float(sec.d)
        I3 = math.pi * (d ** 4) / 64.0
        I2 = I3
        As2 = 0.9 * math.pi * (d ** 2) / 4.0
        As3 = As2
    else:
        I3 = float(getattr(sec, "I3", 0.0) or 0.0)
        I2 = float(getattr(sec, "I2", 0.0) or 0.0)
        As2 = float(getattr(sec, "As2", 0.0) or 0.0)
        As3 = float(getattr(sec, "As3", 0.0) or 0.0)

    from struct_core import effective_stiffness_modifiers
    mods = effective_stiffness_modifiers(sec, elem) or {}
    I3 *= float(mods.get("I3", 1.0))
    I2 *= float(mods.get("I2", 1.0))
    As2 *= float(mods.get("As2", 1.0))
    As3 *= float(mods.get("As3", 1.0))

    nu = float(getattr(mat, "nu", 0.3) or 0.0)
    # 12 E I / (G As L^2) = 24 (1 + nu) I / (As L^2)
    phi_2 = (24.0 * (1.0 + nu) * I3 / (As2 * L * L)) if As2 > 0.0 else 0.0
    phi_3 = (24.0 * (1.0 + nu) * I2 / (As3 * L * L)) if As3 > 0.0 else 0.0
    return phi_2, phi_3, rel_i2, rel_j2, rel_i3, rel_j3


def _consistent_end_i_force_3d(
    w_vec: Tuple[float, float, float],
    s: float,
    e1: Tuple[float, float, float],
    e2: Tuple[float, float, float],
    e3: Tuple[float, float, float],
    phi_2: float,
    phi_3: float,
    rel_i2: bool,
    rel_j2: bool,
    rel_i3: bool,
    rel_j3: bool,
    *,
    is_local: bool,
) -> Tuple[Tuple[float, float, float], Tuple[float, float, float]]:
    """Consistent end-node force vectors ``(F_i, F_j)`` in global coordinates for a force ``w_vec`` at ``s``."""
    if is_local:
        w1, w2, w3 = w_vec
        w_glob = (
            w1 * e1[0] + w2 * e2[0] + w3 * e3[0],
            w1 * e1[1] + w2 * e2[1] + w3 * e3[1],
            w1 * e1[2] + w2 * e2[2] + w3 * e3[2],
        )
    else:
        w_glob = w_vec
        w1 = w_vec[0] * e1[0] + w_vec[1] * e1[1] + w_vec[2] * e1[2]
        w2 = w_vec[0] * e2[0] + w_vec[1] * e2[1] + w_vec[2] * e2[2]
        w3 = w_vec[0] * e3[0] + w_vec[1] * e3[1] + w_vec[2] * e3[2]

    f1_i = (1.0 - s) * w1
    f2_i = _beam_point_end_i_fraction(s, phi_2, rel_i2, rel_j2) * w2
    f3_i = _beam_point_end_i_fraction(s, phi_3, rel_i3, rel_j3) * w3
    F_i = (
        f1_i * e1[0] + f2_i * e2[0] + f3_i * e3[0],
        f1_i * e1[1] + f2_i * e2[1] + f3_i * e3[1],
        f1_i * e1[2] + f2_i * e2[2] + f3_i * e3[2],
    )
    F_j = (w_glob[0] - F_i[0], w_glob[1] - F_i[1], w_glob[2] - F_i[2])
    return F_i, F_j


def _grav_split_from_end_forces(
    F_i: Tuple[float, float, float],
    F_j: Tuple[float, float, float],
    v_idx: int,
) -> Tuple[float, float]:
    """Extract gravity-axis (or total magnitude when purely non-vertical) end-node weights ``(W_i, W_j)``."""
    tot_v = F_i[v_idx] + F_j[v_idx]
    if abs(tot_v) > 1e-12:
        sign = 1.0 if tot_v >= 0.0 else -1.0
        return max(0.0, sign * F_i[v_idx]), max(0.0, sign * F_j[v_idx])
    # Fallback for purely non-vertical load included in mass source: split total magnitude along end forces
    ni = math.sqrt(F_i[0] ** 2 + F_i[1] ** 2 + F_i[2] ** 2)
    nj = math.sqrt(F_j[0] ** 2 + F_j[1] ** 2 + F_j[2] ** 2)
    return ni, nj


_DIAPHRAGM_AXIS_MAP: Dict[str, Tuple[Tuple[str, str], str, Tuple[int, int], int]] = {
    "Z": (("x", "y"), "z", (0, 1), 2),
    "X": (("y", "z"), "x", (1, 2), 0),
    "Y": (("z", "x"), "y", (2, 0), 1),
}


@dataclass(frozen=True)
class DiaphragmMassSummary:
    """
    Read-only mass, center of mass, and rotational inertia summary for one rigid diaphragm.

    Matches fem3d's assembled lumped mass matrix transformed through T^T M T (including nodal
    masses, load-source masses, shell lumped masses, and half-masses of incident frame/truss
    elements).
    """

    diaphragm_id: str
    axis: str
    mass: float
    mass_1: float
    mass_2: float
    weight: float
    center_of_mass: Tuple[float, float, float]
    rotational_inertia: float
    node_masses: Dict[Any, Tuple[float, float]] = field(default_factory=dict)


@dataclass
class MassSourceResult:
    """
    Result of inertial mass source evaluation across a structural model.

    Attributes
    ----------
    nodal_masses : Dict[Any, Tuple[float, float, float]]
        Non-frame lumped translational mass (mx, my, mz) assigned to each node ID
        (vertical component zeroed when ``lateral_only=True``; out-of-plane index 2
        is ``0.0`` in 2D).
    total_seismic_weight : Dict[str, float]
        Effective seismic weight W above the base per horizontal direction in force units
        (ASCE 7-22 §12.7.2 & C12.7.2, D4 Rule R1): ``{"X": W_X, "Y": W_Y}`` in 3D,
        ``{"X": W_X}`` in 2D (vertical components and rotational inertias excluded).
        Mass lumped at the restrained base is excluded via ``story_masses_for_elevations``
        so ``total_seismic_weight[d]`` equals the sum of the above-base ELF story weights
        (falling back to whole-model horizontal mass times ``g`` on single-elevation
        horizontal models without stories above the base).
    total_mass : Dict[str, float]
        Whole assembled translational inertial mass across the entire model (including
        mass lumped at the restrained base) along each active global axis in mass units:
        ``{"X": M_X, "Y": M_Y, "Z": M_Z}`` in 3D, ``{"X": M_X, "Y": M_Y}`` in 2D.
    center_of_mass : Tuple[float, float, float]
        Global centroid of horizontal seismic mass ``(X_cm, Y_cm, Z_cm)`` where
        in 3D ``X_cm`` is weighted by Y masses and ``Y_cm`` by X masses.
    story_masses : Dict[str, Dict[float, float]]
        Lumped horizontal seismic mass mapped to each story elevation per direction
        (``{"X": {elev: m_x}, "Y": {elev: m_y}}`` in 3D, ``{"X": {elev: m_x}}`` in 2D).
    diaphragm_masses : Dict[str, DiaphragmMassSummary]
        Read-only mass, center of mass, and rotational inertia summary for each rigid diaphragm.
    mass_source : MassSource
        The source configuration used for evaluation.
    above_base_seismic_weight : bool
        ``True`` when at least one story elevation lies above the base per ASCE 7-22 §12.7.2;
        ``False`` when no elevation lies above the base (in which case ``total_seismic_weight``
        falls back to whole-model horizontal mass times ``g`` and ``messages`` records the fallback).
    """
    nodal_masses: Dict[Any, Tuple[float, float, float]] = field(default_factory=dict)
    total_seismic_weight: Dict[str, float] = field(default_factory=dict)
    total_mass: Dict[str, float] = field(default_factory=dict)
    center_of_mass: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    story_masses: Dict[str, Dict[float, float]] = field(default_factory=dict)
    diaphragm_masses: Dict[str, DiaphragmMassSummary] = field(default_factory=dict)
    mass_source: Optional[MassSource] = None
    gravity_accel: float = 9.80665
    messages: List[str] = field(default_factory=list)
    above_base_seismic_weight: bool = True

    @property
    def story_weights(self) -> Dict[str, Dict[float, float]]:
        """Effective seismic weights W_x mapped to each story elevation per horizontal direction."""
        return {
            axis: {elev: m * self.gravity_accel for elev, m in masses.items()}
            for axis, masses in self.story_masses.items()
        }


def _lumped_node_mass_xyz(
    base_m: Tuple[float, float, float],
    half_m: float,
    *,
    is_2d: bool,
    v_axis: str,
    lateral_only: bool,
) -> Tuple[float, float, float]:
    """Combine non-frame nodal mass ``base_m`` with frame/truss half-mass ``half_m`` respecting D3 and D5."""
    if is_2d:
        return (base_m[0] + half_m, 0.0 if lateral_only else base_m[1] + half_m, 0.0)
    if v_axis == "z":
        return (base_m[0] + half_m, base_m[1] + half_m, 0.0 if lateral_only else base_m[2] + half_m)
    return (base_m[0] + half_m, 0.0 if lateral_only else base_m[1] + half_m, base_m[2] + half_m)


def _element_half_masses(
    elements: Any,
    nodes_map: Dict[Any, Any],
    include_element_mass: bool,
    materials_map: Dict[Any, Any],
    sections_map: Dict[Any, Any],
    active_units: Units,
    gravity_accel: float,
) -> Dict[Any, float]:
    """Lump half of each element's self-mass to its start and end nodes (matching fem3d)."""
    half_masses: Dict[Any, float] = {nid: 0.0 for nid in nodes_map}
    for e in elements:
        if e.start_node not in nodes_map or e.end_node not in nodes_map:
            continue
        n_i = nodes_map[e.start_node]
        n_j = nodes_map[e.end_node]
        L = math.sqrt(
            (n_j.x - n_i.x) ** 2
            + (n_j.y - n_i.y) ** 2
            + (getattr(n_j, "z", 0.0) - getattr(n_i, "z", 0.0)) ** 2
        )
        if L <= 1e-12:
            continue

        e_self_m = 0.0
        if include_element_mass and str(getattr(e, "type", "")).lower() != "spring":
            sec_id = getattr(e, "section_id", None)
            sec = sections_map.get(sec_id)
            if sec is None:
                raise ValueError(f"Element {e.id!r} references missing section {sec_id!r}.")
            mat_id = getattr(sec, "material_id", None)
            mat = materials_map.get(mat_id)
            if mat is None:
                raise ValueError(f"Section {sec.id!r} on element {e.id!r} references missing material {mat_id!r}.")
            e_self_m = element_mass_per_length(e, sec, mat, active_units, gravity_accel)

        half_m = 0.5 * e_self_m * L
        if half_m > 0.0:
            half_masses[e.start_node] += half_m
            half_masses[e.end_node] += half_m
    return half_masses


def nodal_lumped_masses(
    model: Union[StructuralModel, Project],
    mass_source_result: Optional[MassSourceResult] = None,
    *,
    units: Optional[Union[str, Units, dict]] = None,
    gravity_accel: Optional[float] = None,
) -> Dict[Any, Tuple[float, float, float]]:
    """
    Return total assembled lumped mass ``(mx, my, mz)`` at each node ID, combining
    ``MassSourceResult.nodal_masses`` with incident frame/truss element half-masses
    and enforcing ``lateral_only`` per D5 (zeroing vertical half-masses too).
    """
    raw_model = model.model if isinstance(model, Project) else model
    if units is None:
        if isinstance(model, Project):
            units = getattr(model, "units", None) or getattr(getattr(model, "metadata", None), "units", None)
        if units is None:
            units = getattr(raw_model, "units", None)
    active_units = parse_units(units)
    if gravity_accel is None:
        gravity_accel = mass_source_result.gravity_accel if mass_source_result is not None else active_units.gravity_acceleration
    if mass_source_result is None:
        mass_source_result = calculate_mass_source(raw_model, gravity_accel=gravity_accel, units=active_units)

    is_2d = detect_model_dimensionality(raw_model) == "2d"
    v_axis = resolve_vertical_axis(raw_model, is_3d=not is_2d)
    nodes_map = {n.id: n for n in raw_model.nodes}
    materials_map = {m.id: m for m in raw_model.materials}
    sections_map = {s.id: s for s in raw_model.sections}
    ms = mass_source_result.mass_source
    include_elem = bool(ms.include_element_mass) if ms is not None else True
    lateral_only = bool(ms.lateral_only) if ms is not None else False

    half_masses = _element_half_masses(
        raw_model.elements,
        nodes_map,
        include_elem,
        materials_map,
        sections_map,
        active_units,
        gravity_accel,
    )
    out: Dict[Any, Tuple[float, float, float]] = {}
    for nid in nodes_map:
        base_m = mass_source_result.nodal_masses.get(nid, (0.0, 0.0, 0.0))
        hm = half_masses.get(nid, 0.0)
        out[nid] = _lumped_node_mass_xyz(
            base_m, hm, is_2d=is_2d, v_axis=v_axis, lateral_only=lateral_only
        )
    return out


def resolve_mass_base_elevation(
    model: StructuralModel,
    *,
    base_elevation: Optional[float] = None,
    messages: Optional[List[str]] = None,
) -> Optional[float]:
    """Return the base datum elevation when explicit or inferable from supports, else None."""
    if base_elevation is not None:
        return float(base_elevation)
    if getattr(model, "base_elevation", None) is not None:
        return float(model.base_elevation)
    if getattr(model, "supports", None):
        return resolve_base_elevation(model, messages=messages)
    return None


def story_masses_for_elevations(
    model: StructuralModel,
    node_lumped: Dict[Any, Tuple[float, float, float]],
    elevations: List[float],
    *,
    base_elevation: Optional[float] = None,
    messages: Optional[List[str]] = None,
) -> Dict[str, List[float]]:
    """Aggregate assembled nodal lumped masses onto ``elevations`` per horizontal direction,
    excluding mass at the restrained base (ASCE 7-22 §12.7.2, D4 Rule R1) unless
    ``base_elevation`` is explicitly present in ``elevations``.
    """
    is_2d = detect_model_dimensionality(model) == "2d"
    v_axis = resolve_vertical_axis(model, is_3d=not is_2d)
    lateral_axes: Tuple[Tuple[str, int], ...] = (
        (("X", 0),) if is_2d else ((("X", 0), ("Y", 1)) if v_axis == "z" else (("X", 0), ("Z", 2)))
    )
    if not elevations:
        return {label: [] for label, _ in lateral_axes}

    base_elev_val = resolve_mass_base_elevation(
        model, base_elevation=base_elevation, messages=messages
    )
    exclude_base_bucket = (
        base_elev_val is not None
        and not any(abs(e - base_elev_val) <= 1e-9 for e in elevations)
    )

    out: Dict[str, List[float]] = {label: [0.0] * len(elevations) for label, _ in lateral_axes}
    for nd in model.nodes:
        m_vec = node_lumped.get(nd.id, (0.0, 0.0, 0.0))
        if not any(float(m_vec[idx_a]) > 0.0 for _, idx_a in lateral_axes):
            continue
        z_val = float(getattr(nd, "z", 0.0)) if v_axis == "z" else float(nd.y)
        diffs = [abs(z_val - elev) for elev in elevations]
        min_diff = min(diffs)
        if exclude_base_bucket and abs(z_val - base_elev_val) <= min_diff + 1e-12:
            continue
        idx = int(diffs.index(min_diff))
        for label, idx_a in lateral_axes:
            m_dir = float(m_vec[idx_a])
            if m_dir > 0.0:
                out[label][idx] += m_dir
    return out


def calculate_mass_source(
    model: Union[StructuralModel, Project],
    mass_source: Optional[Union[MassSource, Dict[str, Any], str]] = None,
    gravity_accel: Optional[float] = None,
    units: Optional[Union[str, Units, dict]] = None,
    *,
    base_elevation: Optional[float] = None,
    messages: Optional[List[str]] = None,
) -> MassSourceResult:
    """
    Calculate inertial mass distribution and effective seismic weight for a model.

    Parameters
    ----------
    model : StructuralModel or Project
        The structural model or project containing nodes, elements, materials, and loads.
    mass_source : MassSource, dict, str, or None, optional
        Mass source specification. If None, uses `model.mass_source` or a default
        configuration (100% element self-mass and added mass).
        If str, looks up the mass source ID in `model.mass_sources`.
    gravity_accel : float, optional
        Acceleration due to gravity. Defaults to `active_units.gravity_acceleration`.
    units : str, Units, or dict, optional
        Units specification (e.g. 'kN, m' or 'kip, in'). Inferred automatically from model if None.

    Returns
    -------
    MassSourceResult
        Dataclass containing nodal masses, element distributed masses, total weight,
        total mass, center of mass, and story mass distribution.
    """
    if isinstance(model, Project):
        proj = model
        if proj.model is None:
            raise ValueError("Project contains no structural model.")
        if units is None and getattr(proj, "units", None) is not None:
            units = proj.units
        elif units is None and getattr(proj, "metadata", None) and getattr(proj.metadata, "units", None):
            units = proj.metadata.units
        model = proj.model
    elif hasattr(model, "units") and units is None and model.units is not None:
        units = model.units

    if units is None:
        raise ValueError("Units unknown: pass units= or use a Project")

    active_units = parse_units(units)

    if gravity_accel is None:
        gravity_accel = active_units.gravity_acceleration

    # 1. Resolve MassSource object
    ms: MassSource
    if mass_source is None:
        if getattr(model, "mass_source", None) is not None:
            ms = model.mass_source
        else:
            ms = MassSource(
                id="MS_DEFAULT",
                name="Default Mass Source",
                include_element_mass=True,
                include_added_mass=True,
                factors=[],
            )
    elif isinstance(mass_source, str):
        found = None
        for s in getattr(model, "mass_sources", []):
            if s.id == mass_source:
                found = s
                break
        if found is None and getattr(model, "mass_source", None) and model.mass_source.id == mass_source:
            found = model.mass_source
        if found is None:
            raise ValueError(f"Mass source with ID '{mass_source}' not found in model.")
        ms = found
    elif isinstance(mass_source, dict):
        ms = MassSource(**mass_source)
    elif isinstance(mass_source, MassSource):
        ms = mass_source
    else:
        raise TypeError(f"Unsupported mass_source type: {type(mass_source)}")

    dim = detect_model_dimensionality(model)
    is_2d = dim == "2d"
    v_axis = resolve_vertical_axis(model, is_3d=not is_2d)

    # Fast node lookup
    nodes_map = {n.id: n for n in model.nodes}
    elements_map = {e.id: e for e in model.elements}
    materials_map = {m.id: m for m in model.materials}
    sections_map = {s.id: s for s in model.sections}
    load_cases_map = {lc.id: lc for lc in model.load_cases}

    nodal_masses: Dict[Any, List[float]] = {n.id: [0.0, 0.0, 0.0] for n in model.nodes}
    vert_idx = 2 if v_axis == "z" else 1

    # D3: 2D models (X-Y plane, Y vertical) carry UX, UY, RZ only; out-of-plane added mass is invalid
    if is_2d:
        for n in model.nodes:
            am = n.added_mass
            out_of_plane = [c for c in ("uz", "rx", "ry") if getattr(am, c) != 0.0]
            if out_of_plane:
                raise ValueError(
                    f"Node {n.id!r} has added mass on {out_of_plane}; a 2D model (X-Y plane, Y vertical) has the "
                    f"DOFs UX, UY, and RZ only, so only added_mass.ux, uy, and rz apply."
                )

    # 3. Incorporate user-assigned added mass (struct_core stores Node.added_mass in active_units.mass;
    # convert to consistent solver mass units F*T^2/L via active_units.consistent_mass_factor)
    mass_factor = active_units.consistent_mass_factor
    if ms.include_added_mass:
        for n in model.nodes:
            am = n.added_mass
            comps = (am.ux, am.uy, 0.0) if is_2d else (am.ux, am.uy, am.uz)
            for idx_c, m_val in enumerate(comps):
                if m_val > 0.0 and not (ms.lateral_only and idx_c == vert_idx):
                    nodal_masses[n.id][idx_c] += float(m_val) * mass_factor

    # 3b. Shell elements: mass lumped at their nodes in proportion to the diagonal of the consistent mass matrix,
    # on the three translations (CSI Analysis Reference Manual §10.11). Self-mass from the section (CSI §10.12
    # weight / g) when element mass is included; uniform shell loads of the mass-source patterns below.
    def _add_node_mass(nid: Any, m_equiv: float) -> None:
        if is_2d:
            nodal_masses[nid][0] += m_equiv
            if not ms.lateral_only:
                nodal_masses[nid][1] += m_equiv
        elif ms.lateral_only:
            if v_axis == "z":
                nodal_masses[nid][0] += m_equiv
                nodal_masses[nid][1] += m_equiv
            else:
                nodal_masses[nid][0] += m_equiv
                nodal_masses[nid][2] += m_equiv
        else:
            nodal_masses[nid][0] += m_equiv
            nodal_masses[nid][1] += m_equiv
            nodal_masses[nid][2] += m_equiv

    shell_trib = shell_tributary(model) if model.shell_elements else {}
    if ms.include_element_mass and shell_trib:
        for eid, w_area in shell_self_weights(model, active_units).items():
            area, shares = shell_trib[eid]
            for nid, frac in shares:
                _add_node_mass(nid, w_area * area * frac / gravity_accel)

    # 4. Incorporate applied load patterns (m = c_k * W_k / g)
    for factor_item in ms.factors:
        cid = factor_item.load_case_id
        c_scale = float(factor_item.factor)
        if cid not in load_cases_map or c_scale == 0.0:
            continue
        lc = load_cases_map[cid]

        # CSI Analysis Reference Manual §17.21.1. Without element mass, convert the
        # same gravity loads as the static case, including member end releases.
        frame_loads = lc.explicit_element_loads()
        shell_loads = lc.explicit_shell_loads()
        if not ms.include_element_mass and lc.self_weight_multiplier:
            weight = calculate_self_weight(model, lc.id, gravity_accel, active_units, f"-{v_axis}")
            frame_loads.extend(weight.element_loads)
            shell_loads.extend(weight.shell_loads)

        # 4a. Point loads
        for pl in lc.point_loads:
            nid = pl.node_id
            if nid not in nodal_masses:
                continue

            # Gravity force magnitude
            if v_axis == "z":
                f_grav = abs(pl.fz) if pl.fz != 0.0 else math.sqrt(pl.fx**2 + pl.fy**2 + pl.fz**2)
            else:
                f_grav = abs(pl.fy) if pl.fy != 0.0 else math.sqrt(pl.fx**2 + pl.fy**2)

            if f_grav <= 0.0:
                continue

            # In SI: force is in kN, gravity in m/s^2 -> mass in tonnes (kN / (m/s^2) = 1000 N / 9.81 = tonnes)
            # In US: force is in kips, gravity in in/s^2 -> mass in kip*s^2/in
            _add_node_mass(nid, (f_grav * c_scale) / gravity_accel)

        # 4b. Distributed element loads -> lumped to end nodes using the element's consistent static end
        #     reactions (matching SAP2000's load-to-mass conversion, including Timoshenko shear and end releases).
        v_idx = 2 if v_axis == "z" else 1
        for dl in frame_loads:
            eid = dl.element_id
            el_obj = elements_map.get(eid)
            if el_obj is None:
                continue
            if ms.include_element_mass and dl.is_self_weight:
                continue
            if el_obj.start_node not in nodes_map or el_obj.end_node not in nodes_map:
                continue

            a = float(getattr(dl, "start", 0.0))
            b = float(getattr(dl, "end", 1.0))
            span_frac = b - a
            if span_frac <= 0.0:
                continue

            ni, nj = nodes_map[el_obj.start_node], nodes_map[el_obj.end_node]
            L, e1, e2, e3 = _member_local_axes(
                ni, nj, is_2d=is_2d, roll_angle_deg=float(getattr(el_obj, "roll_angle", 0.0) or 0.0)
            )
            if L <= 1e-12:
                continue

            sec = sections_map.get(getattr(el_obj, "section_id", None))
            mat = materials_map.get(getattr(sec, "material_id", None)) if sec is not None else None
            phi_2, phi_3, rel_i2, rel_j2, rel_i3, rel_j3 = _member_shear_and_releases(el_obj, sec, mat, L)

            is_loc = bool(getattr(dl, "is_local", False))
            if is_loc:
                w_start = (float(dl.w1), float(dl.w2), float(dl.w3))
                w_end = (
                    float(dl.w1_end) if dl.w1_end is not None else w_start[0],
                    float(dl.w2_end) if dl.w2_end is not None else w_start[1],
                    float(dl.w3_end) if dl.w3_end is not None else w_start[2],
                )
            else:
                w_start = (float(dl.wx), float(dl.wy), 0.0 if is_2d else float(dl.wz))
                w_end = (
                    float(dl.wx_end) if dl.wx_end is not None else w_start[0],
                    float(dl.wy_end) if dl.wy_end is not None else w_start[1],
                    0.0 if is_2d else (float(dl.wz_end) if dl.wz_end is not None else w_start[2]),
                )

            if all(abs(v) <= 1e-15 for v in w_start + w_end):
                continue

            # Exact 3-point Gauss-Legendre integration over [a, b] (integrand degree <= 4)
            Fi_sum = [0.0, 0.0, 0.0]
            Fj_sum = [0.0, 0.0, 0.0]
            half_len = 0.5 * span_frac * L
            for xi, gw in zip(_GL3_XI, _GL3_W):
                t = 0.5 * (xi + 1.0)
                s = a + t * span_frac
                w_s = (
                    w_start[0] + t * (w_end[0] - w_start[0]),
                    w_start[1] + t * (w_end[1] - w_start[1]),
                    w_start[2] + t * (w_end[2] - w_start[2]),
                )
                fi_s, fj_s = _consistent_end_i_force_3d(
                    w_s, s, e1, e2, e3, phi_2, phi_3, rel_i2, rel_j2, rel_i3, rel_j3, is_local=is_loc
                )
                wt = gw * half_len
                for k in range(3):
                    Fi_sum[k] += wt * fi_s[k]
                    Fj_sum[k] += wt * fj_s[k]

            wi_grav, wj_grav = _grav_split_from_end_forces(
                (Fi_sum[0], Fi_sum[1], Fi_sum[2]),
                (Fj_sum[0], Fj_sum[1], Fj_sum[2]),
                v_idx,
            )
            if wi_grav > 0.0:
                _add_node_mass(el_obj.start_node, (wi_grav * c_scale) / gravity_accel)
            if wj_grav > 0.0:
                _add_node_mass(el_obj.end_node, (wj_grav * c_scale) / gravity_accel)

        # 4b-2. Element point loads -> lumped to end nodes using consistent static end reactions
        for epl in getattr(lc, "element_point_loads", []):
            eid = epl.element_id
            el_obj = elements_map.get(eid)
            if el_obj is None:
                continue
            if el_obj.start_node not in nodes_map or el_obj.end_node not in nodes_map:
                continue
            ni, nj = nodes_map[el_obj.start_node], nodes_map[el_obj.end_node]
            L, e1, e2, e3 = _member_local_axes(
                ni, nj, is_2d=is_2d, roll_angle_deg=float(getattr(el_obj, "roll_angle", 0.0) or 0.0)
            )
            if L <= 1e-12:
                continue

            is_loc = bool(getattr(epl, "is_local", False))
            p_vec = (float(epl.fx), float(epl.fy), 0.0 if (is_2d and not is_loc) else float(epl.fz))
            if all(abs(v) <= 1e-15 for v in p_vec):
                continue

            sec = sections_map.get(getattr(el_obj, "section_id", None))
            mat = materials_map.get(getattr(sec, "material_id", None)) if sec is not None else None
            phi_2, phi_3, rel_i2, rel_j2, rel_i3, rel_j3 = _member_shear_and_releases(el_obj, sec, mat, L)
            s = float(getattr(epl, "position", 0.5))
            fi_p, fj_p = _consistent_end_i_force_3d(
                p_vec, s, e1, e2, e3, phi_2, phi_3, rel_i2, rel_j2, rel_i3, rel_j3, is_local=is_loc
            )
            wi_grav, wj_grav = _grav_split_from_end_forces(fi_p, fj_p, v_idx)
            if wi_grav > 0.0:
                _add_node_mass(el_obj.start_node, (wi_grav * c_scale) / gravity_accel)
            if wj_grav > 0.0:
                _add_node_mass(el_obj.end_node, (wj_grav * c_scale) / gravity_accel)

        # 4b-3. Uniform loads on shell elements
        for sl in shell_loads:
            if ms.include_element_mass and sl.is_self_weight:
                continue
            press = abs(float(sl.pressure))
            if press <= 0.0:
                continue
            for eid in sl.element_ids:
                if eid not in shell_trib:
                    raise ValueError(f"Shell load in load case {cid!r} references missing shell element {eid!r}.")
                area, shares = shell_trib[eid]
                for nid, frac in shares:
                    _add_node_mass(nid, press * area * frac * c_scale / gravity_accel)

        # 4c. Area loads (projected to bounding nodes or elevation)
        for al in getattr(lc, "area_loads", []):
            press = float(getattr(al, "pressure", 0.0) or 0.0)
            if press <= 0.0:
                continue
            b_nodes = getattr(al, "node_ids", [])
            trib_w = getattr(al, "tributary_width", None)

            if b_nodes and len(b_nodes) >= 3:
                # Polygon area
                pts = [nodes_map[nid] for nid in b_nodes if nid in nodes_map]
                if len(pts) >= 3:
                    area_poly = 0.5 * abs(
                        sum(
                            pts[i].x * (pts[(i + 1) % len(pts)].y - pts[i - 1].y)
                            for i in range(len(pts))
                        )
                    )
                    tot_force = press * area_poly
                    m_per_node = (tot_force * c_scale) / (len(pts) * gravity_accel)
                    for pt in pts:
                        _add_node_mass(pt.id, m_per_node)

    # 5. Compute total mass per axis, directional seismic weights W (D4 Rule R1), and Center of Mass
    total_m_x = 0.0
    total_m_y = 0.0
    total_m_z = 0.0
    wx_num = 0.0
    wy_num = 0.0
    wz_num = 0.0

    # Nodal mass contributions
    for nid, m_vec in nodal_masses.items():
        nd = nodes_map[nid]
        nz = getattr(nd, "z", 0.0)
        total_m_x += m_vec[0]
        total_m_y += m_vec[1]
        total_m_z += m_vec[2]
        if is_2d:
            wx_num += m_vec[0] * nd.x
            wy_num += m_vec[0] * nd.y
        elif v_axis == "z":
            # In 3D (Z vertical): X_cm is weighted by m_y, Y_cm by m_x (matches fem3d/diaphragm.py)
            wx_num += m_vec[1] * nd.x
            wy_num += m_vec[0] * nd.y
            wz_num += (m_vec[0] + m_vec[1]) * nz
        else:
            wx_num += m_vec[2] * nd.x
            wz_num += m_vec[0] * nz
            wy_num += (m_vec[0] + m_vec[2]) * nd.y

    # Element self-mass contributions
    for e in model.elements:
        if e.start_node not in nodes_map or e.end_node not in nodes_map:
            continue
        n_i = nodes_map[e.start_node]
        n_j = nodes_map[e.end_node]
        L = math.sqrt(
            (n_j.x - n_i.x) ** 2
            + (n_j.y - n_i.y) ** 2
            + (getattr(n_j, "z", 0.0) - getattr(n_i, "z", 0.0)) ** 2
        )
        if L <= 1e-12:
            continue

        e_self_m = 0.0

        if ms.include_element_mass and str(getattr(e, "type", "")).lower() != "spring":
            sec_id = getattr(e, "section_id", None)
            sec = sections_map.get(sec_id)
            if sec is None:
                raise ValueError(f"Element {e.id!r} references missing section {sec_id!r}.")
            mat_id = getattr(sec, "material_id", None)
            mat = materials_map.get(mat_id)  # the section owns the material
            if mat is None:
                raise ValueError(f"Section {sec.id!r} on element {e.id!r} references missing material {mat_id!r}.")
            e_self_m = element_mass_per_length(e, sec, mat, active_units, gravity_accel)

        total_elem_m = e_self_m * L
        mid_x = 0.5 * (n_i.x + n_j.x)
        mid_y = 0.5 * (n_i.y + n_j.y)
        mid_z = 0.5 * (getattr(n_i, "z", 0.0) + getattr(n_j, "z", 0.0))

        total_m_x += total_elem_m
        if not (ms.lateral_only and vert_idx == 1):
            total_m_y += total_elem_m
        if not is_2d and not (ms.lateral_only and vert_idx == 2):
            total_m_z += total_elem_m

        if is_2d:
            wx_num += total_elem_m * mid_x
            wy_num += total_elem_m * mid_y
        elif v_axis == "z":
            wx_num += total_elem_m * mid_x
            wy_num += total_elem_m * mid_y
            wz_num += 2.0 * total_elem_m * mid_z
        else:
            wx_num += total_elem_m * mid_x
            wz_num += total_elem_m * mid_z
            wy_num += 2.0 * total_elem_m * mid_y

    if is_2d:
        total_mass_dict: Dict[str, float] = {"X": total_m_x, "Y": total_m_y}
        cm_x = wx_num / total_m_x if total_m_x > 1e-12 else 0.0
        cm_y = wy_num / total_m_x if total_m_x > 1e-12 else 0.0
        cm_z = 0.0
    elif v_axis == "z":
        total_mass_dict = {"X": total_m_x, "Y": total_m_y, "Z": total_m_z}
        cm_x = wx_num / total_m_y if total_m_y > 1e-12 else 0.0
        cm_y = wy_num / total_m_x if total_m_x > 1e-12 else 0.0
        m_xy = total_m_x + total_m_y
        cm_z = wz_num / m_xy if m_xy > 1e-12 else 0.0
    else:
        total_mass_dict = {"X": total_m_x, "Y": total_m_y, "Z": total_m_z}
        cm_x = wx_num / total_m_z if total_m_z > 1e-12 else 0.0
        cm_z = wz_num / total_m_x if total_m_x > 1e-12 else 0.0
        m_xz = total_m_x + total_m_z
        cm_y = wy_num / m_xz if m_xz > 1e-12 else 0.0

    # Clean dict output for nodal masses (tuple format) and assembled node lumped masses (with element half-masses)
    nodal_tuples = {nid: (vec[0], vec[1], vec[2]) for nid, vec in nodal_masses.items()}
    half_masses = _element_half_masses(
        model.elements,
        nodes_map,
        bool(ms.include_element_mass),
        materials_map,
        sections_map,
        active_units,
        gravity_accel,
    )
    node_lumped = {
        nid: _lumped_node_mass_xyz(
            nodal_tuples[nid],
            half_masses.get(nid, 0.0),
            is_2d=is_2d,
            v_axis=v_axis,
            lateral_only=bool(ms.lateral_only),
        )
        for nid in nodes_map
    }

    # 6. Story mass aggregation & ASCE 7-22 §12.7.2 effective seismic weight above the base
    # (mass at the restrained base lands in the base story_masses bucket and is excluded from W)
    ms_messages: List[str] = [] if messages is None else messages
    stories_list = list(getattr(model, "stories", None) or [])
    if not stories_list:
        stories_list = detect_stories(model)

    base_elev_val = resolve_mass_base_elevation(
        model, base_elevation=base_elevation, messages=ms_messages
    )

    story_elevs: List[float] = []
    for st in stories_list:
        ev = float(st.elevation)
        if not any(abs(ev - existing) <= 1e-9 for existing in story_elevs):
            story_elevs.append(ev)
    story_elevs.sort()

    above_base_elevs = [
        ev for ev in story_elevs if base_elev_val is None or ev > base_elev_val + 1e-9
    ]
    all_elevs: List[float] = []
    if base_elev_val is not None:
        all_elevs.append(base_elev_val)
    for ev in story_elevs:
        if not any(abs(ev - existing) <= 1e-9 for existing in all_elevs):
            all_elevs.append(ev)
    all_elevs.sort()

    lateral_axes: Tuple[Tuple[str, int], ...] = (
        (("X", 0),) if is_2d else ((("X", 0), ("Y", 1)) if v_axis == "z" else (("X", 0), ("Z", 2)))
    )
    if all_elevs:
        sm_lists = story_masses_for_elevations(
            model, node_lumped, all_elevs, base_elevation=base_elev_val
        )
        story_masses: Dict[str, Dict[float, float]] = {
            label: {elev: val for elev, val in zip(all_elevs, sm_lists[label])}
            for label, _ in lateral_axes
        }
    else:
        story_masses = {label: {} for label, _ in lateral_axes}

    if above_base_elevs:
        has_above_base = True
        above_lists = story_masses_for_elevations(
            model, node_lumped, above_base_elevs, base_elevation=base_elev_val
        )
        total_seismic_weight: Dict[str, float] = {
            label: sum(above_lists[label]) * gravity_accel for label, _ in lateral_axes
        }
    else:
        has_above_base = False
        ms_messages.append(
            "No elevation lies above the base; ASCE 7-22 §12.7.2 effective seismic weight W above the base "
            "is not defined for this model, so total_seismic_weight falls back to whole-model horizontal mass times g."
        )
        total_seismic_weight = {
            label: total_mass_dict[label] * gravity_accel for label, _ in lateral_axes
        }

    # 7. Read-only rigid diaphragm mass, COM, and rotational inertia summaries (T^T M T)
    diaphragm_masses: Dict[str, DiaphragmMassSummary] = {}
    diaphragms = getattr(model, "diaphragms", None) or []
    if diaphragms:
        for d in diaphragms:
            axis = str(getattr(d, "axis", "Z")).upper()
            if axis not in _DIAPHRAGM_AXIS_MAP:
                continue
            (a_attr, b_attr), n_attr, (i1, i2), rot_idx = _DIAPHRAGM_AXIS_MAP[axis]
            valid_nids = [nid for nid in dict.fromkeys(d.node_ids) if nid in nodes_map]
            if not valid_nids:
                continue

            x1_vals: List[float] = []
            x2_vals: List[float] = []
            x3_vals: List[float] = []
            m1_vals: List[float] = []
            m2_vals: List[float] = []
            iz_vals: List[float] = []
            node_mass_map: Dict[Any, Tuple[float, float]] = {}

            for nid in valid_nids:
                nd = nodes_map[nid]
                x1_vals.append(float(getattr(nd, a_attr)))
                x2_vals.append(float(getattr(nd, b_attr)))
                x3_vals.append(float(getattr(nd, n_attr)))

                base_m = nodal_tuples.get(nid, (0.0, 0.0, 0.0))
                hm = half_masses.get(nid, 0.0)
                tot_xyz = _lumped_node_mass_xyz(
                    base_m, hm, is_2d=is_2d, v_axis=v_axis, lateral_only=bool(ms.lateral_only)
                )
                m1_i = tot_xyz[i1]
                m2_i = tot_xyz[i2]
                m1_vals.append(m1_i)
                m2_vals.append(m2_i)
                node_mass_map[nid] = (m1_i, m2_i)

                am = nd.added_mass
                # Under lateral_only=True (D5), only rotation about the vertical axis (RZ for Z-up) carries inertia
                rot_allowed = ms.include_added_mass and not (ms.lateral_only and rot_idx != vert_idx)
                it_raw = (am.rx, am.ry, am.rz)[rot_idx] if rot_allowed else 0.0
                iz_vals.append(it_raw * mass_factor)

            mass_1 = sum(m1_vals)
            mass_2 = sum(m2_vals)
            n_pts = len(valid_nids)
            x1_cm = sum(m2 * x1 for m2, x1 in zip(m2_vals, x1_vals)) / mass_2 if mass_2 > 0.0 else sum(x1_vals) / n_pts
            x2_cm = sum(m1 * x2 for m1, x2 in zip(m1_vals, x2_vals)) / mass_1 if mass_1 > 0.0 else sum(x2_vals) / n_pts
            x3_cm = sum(x3_vals) / n_pts

            rot_inertia = sum(
                iz + m1 * ((x2 - x2_cm) ** 2) + m2 * ((x1 - x1_cm) ** 2)
                for iz, m1, m2, x1, x2 in zip(iz_vals, m1_vals, m2_vals, x1_vals, x2_vals)
            )
            if axis == "Z":
                d_cm = (x1_cm, x2_cm, x3_cm)
            elif axis == "X":
                d_cm = (x3_cm, x1_cm, x2_cm)
            else:  # "Y"
                d_cm = (x2_cm, x3_cm, x1_cm)

            eff_mass = 0.5 * (mass_1 + mass_2)
            diaphragm_masses[str(d.id)] = DiaphragmMassSummary(
                diaphragm_id=str(d.id),
                axis=axis,
                mass=eff_mass,
                mass_1=mass_1,
                mass_2=mass_2,
                weight=eff_mass * gravity_accel,
                center_of_mass=d_cm,
                rotational_inertia=rot_inertia,
                node_masses=node_mass_map,
            )

    return MassSourceResult(
        nodal_masses=nodal_tuples,
        total_seismic_weight=total_seismic_weight,
        total_mass=total_mass_dict,
        center_of_mass=(cm_x, cm_y, cm_z),
        story_masses=story_masses,
        diaphragm_masses=diaphragm_masses,
        mass_source=ms,
        gravity_accel=gravity_accel,
        messages=list(ms_messages),
        above_base_seismic_weight=has_above_base,
    )


# Load types outside the effective seismic weight W of ASCE 7-22 §12.7.2, with the reason reported for each
_NOT_IN_W_REASONS: Dict[str, str] = {
    "live": (
        "general floor live load is not part of W; §12.7.2 item 1 includes floor live load only in areas used "
        "for storage, load type storage_live"
    ),
    "roof_live": "roof live load is not part of W under §12.7.2",
    "wind": "wind load is not part of W under §12.7.2",
    "seismic": "seismic load is not part of W under §12.7.2",
    "temperature": "temperature load is not part of W under §12.7.2",
    "soil": "soil load is not part of W under §12.7.2",
    "other": (
        "load type 'other' is not part of W under §12.7.2; name the pattern in equipment_case_ids (item 3) "
        "or roof_garden_case_ids (item 5) if it is one of those"
    ),
}


# A dead-type pattern that carries only member self-weight is left out of a source with element mass
SELF_WEIGHT_ONLY_REASON = (
    "member self-weight only: with element mass included, its mass is the element self-mass, and listing the pattern "
    "would count the self-weight twice in SAP2000 and ETABS (CSI Analysis Reference Manual §17.21.1)"
)


def self_weight_only_pattern(case: Any) -> bool:
    """Whether the dead-type load pattern ``case`` carries member self-weight (the ``self_weight_multiplier`` or
    ``is_self_weight`` loads) and no other load that a mass source turns into mass."""
    return carries_self_weight(case) and not carries_other_mass_loads(case)


def mixed_self_weight_patterns(model: Union[StructuralModel, Project]) -> List[str]:
    """IDs of the dead-type load patterns (dead, super_dead) that carry member self-weight and also other loads that
    a mass source turns into mass. ``create_asce7_mass_source`` lists such a pattern (its other loads are part of W);
    with element mass off, its assigned self-weight and multiplier enter through the pattern too."""
    raw = model.model if isinstance(model, Project) else model
    return [
        str(lc.id)
        for lc in getattr(raw, "load_cases", None) or []
        if lc.load_type in ("dead", "super_dead") and carries_self_weight(lc) and carries_other_mass_loads(lc)
    ]


def _resolve_mass_source_units(
    model: Optional[Union[StructuralModel, Project]],
    raw_model: Optional[StructuralModel],
    units: Optional[Union[str, Units, dict]],
) -> Units:
    """Resolve explicit or model engineering units; refuse unknown or missing units (no silent fallback)."""
    raw_units = units
    if raw_units is None and model is not None:
        meta = getattr(model, "metadata", None)
        raw_units = getattr(meta, "units", None) if meta is not None else None
    if raw_units is None and raw_model is not None:
        meta = getattr(raw_model, "metadata", None)
        raw_units = (getattr(meta, "units", None) if meta is not None else None) or getattr(raw_model, "units", None)
    if raw_units is None:
        raise ValueError(
            "Units are required to construct an ASCE 7-22 §12.7.2 mass source (needed for the 45 psf = 2.16 kN/m² "
            "snow threshold of item 4): pass units= or a Project/StructuralModel with units set."
        )
    return parse_units(raw_units)


def _resolve_snow_mass_factor(
    snow_ids: List[Any],
    by_id: Dict[str, Any],
    raw_model: Optional[StructuralModel],
    flat_roof_snow_pressure: Optional[float],
    active_units: Units,
) -> Tuple[float, Optional[str], Optional[str]]:
    """Evaluate ASCE 7-22 §12.7.2 item 4 (p. 123): 15% of snow load when p_f > 45 psf, else excluded.

    Reads ``LoadCase.snow_record.flat_roof_snow_load`` (largest when several) when ``flat_roof_snow_pressure`` is
    None; refuses a snow pattern without a record unless ``flat_roof_snow_pressure`` is stated.
    """
    if flat_roof_snow_pressure is not None:
        try:
            pf_given = float(flat_roof_snow_pressure)
        except (TypeError, ValueError):
            raise ValueError(
                f"flat_roof_snow_pressure must be a non-negative finite number in the model pressure unit, "
                f"got {flat_roof_snow_pressure!r}."
            )
        if not (math.isfinite(pf_given) and pf_given >= 0.0):
            raise ValueError(
                f"flat_roof_snow_pressure must be non-negative and finite, got {flat_roof_snow_pressure!r}."
            )
    if not snow_ids:
        return 0.0, None, None

    threshold = 45.0 * conversion_factor("lb, ft", active_units, "pressure")
    unit = get_unit_labels(active_units).pressure
    if flat_roof_snow_pressure is not None:
        pf = float(flat_roof_snow_pressure)
        source_desc = "stated"
    else:
        if raw_model is None:
            raise ValueError(
                f"ASCE 7-22 §12.7.2 item 4: snow_load_case_ids={[str(c) for c in snow_ids]} requires "
                "flat_roof_snow_pressure when no model with LoadCase.snow_record is provided."
            )
        snow_lcs = [by_id[str(cid)] for cid in snow_ids]
        missing_rec = [str(lc.id) for lc in snow_lcs if getattr(lc, "snow_record", None) is None]
        if missing_rec:
            raise ValueError(
                f"ASCE 7-22 §12.7.2 item 4 effective seismic weight W: snow pattern(s) {missing_rec} have no "
                "recorded flat roof snow load p_f (LoadCase.snow_record is None) and flat_roof_snow_pressure was not "
                "stated. Generate snow loads with apply_roof_loads, state flat_roof_snow_pressure explicitly, or "
                "omit the pattern via snow_cases / snow_load_case_ids."
            )
        records = [(str(lc.id), float(lc.snow_record.flat_roof_snow_load)) for lc in snow_lcs]
        gov_id, pf = max(records, key=lambda pair: pair[1])
        if len(records) == 1:
            source_desc = f"from snow pattern {gov_id!r} record"
        else:
            detail = ", ".join(f"{cid}={val:g} {unit}" for cid, val in records)
            source_desc = f"largest of snow records ({detail}; governing {gov_id!r})"

    if pf > threshold * (1.0 + 1e-12):
        included_msg = (
            f"Snow pattern(s) {[str(c) for c in snow_ids]} included in ASCE 7-22 §12.7.2 W at 15% (item 4): "
            f"p_f = {pf:g} {unit} ({source_desc}) exceeds 45 psf ({threshold:.4g} {unit})."
        )
        return 0.15, included_msg, None
    excluded_reason = (
        f"p_f = {pf:g} {unit} ({source_desc}) does not exceed 45 psf ({threshold:.4g} {unit}), "
        "so snow is not part of W (§12.7.2 item 4)"
    )
    return 0.0, None, excluded_reason


def create_asce7_mass_source(
    model: Optional[Union[StructuralModel, Project]] = None,
    dead_load_case_ids: Optional[List[str]] = None,
    storage_live_case_ids: Optional[List[str]] = None,
    general_live_case_ids: Optional[List[str]] = None,
    include_general_live: bool = False,
    general_live_factor: float = 0.0,
    snow_load_case_ids: Optional[List[str]] = None,
    flat_roof_snow_pressure: Optional[float] = None,
    partition_load_case_ids: Optional[List[str]] = None,
    equipment_case_ids: Optional[List[str]] = None,
    roof_garden_case_ids: Optional[List[str]] = None,
    fluid_case_ids: Optional[List[str]] = None,
    include_element_mass: bool = True,
    include_added_mass: bool = True,
    lateral_only: bool = False,
    units: Optional[Union[str, Units, dict]] = None,
    source_id: str = "MS_ASCE7",
    name: str = "ASCE 7-22 Effective Seismic Weight",
    messages: Optional[List[str]] = None,
) -> MassSource:
    """
    Construct a MassSource for the effective seismic weight W of ASCE 7-22 §12.7.2.

    Factors by ``LoadCase.load_type`` (ASCE 7-22 §12.7.2):

    - dead, super_dead: 1.0 (the dead load above the base). With ``include_element_mass=True``, a dead-type
      pattern selected by its load type that carries only member self-weight (``self_weight_only_pattern``) is
      left out: its mass is the element self-mass (decision D17).
    - storage_live: 0.25 (item 1, a minimum of 25 % of the floor live load in areas used for storage).
    - partition: 1.0 (item 2).
    - equipment, IDs only: 1.0 (item 3, total operating weight).
    - snow: 0.15 where p_f exceeds 45 psf, otherwise left out (item 4).
    - roof garden, IDs only: 1.0 (item 5, landscaping and similar areas, §3.1.4).
    - fluid: 1.0 (item 6).
    - live: not part of W (``general_live_factor`` applies only with ``include_general_live=True``).
    - roof_live, wind, seismic, temperature, soil, other: not part of W.

    With a ``model``, every category not given as an ID list takes the patterns of its load type. No pattern ID
    or name is read to find a type. Equipment (item 3) and roof gardens (item 5) have no load type, so they come
    only from ``equipment_case_ids`` and ``roof_garden_case_ids``. A category given as an ID list uses exactly
    those IDs, and a pattern named in any list is not selected again by its type. Refused, before anything is
    built: an ID that names no pattern of the model, an ID given twice (it would be counted twice), and a pattern
    without a ``load_type`` that no list names.

    Each pattern left out of W (general live, the types not part of W, snow at p_f <= 45 psf, and a typed pattern
    that a given list leaves out) is reported in ``messages`` with the reason, when a list is passed.

    Member self-weight is counted once. With ``include_element_mass=True`` the element mass comes from the
    material density: a dead-type pattern that carries only self-weight is not listed (SAP2000 and ETABS would add
    its self-weight to the element mass, CSI Analysis Reference Manual §17.21.1), and ``calculate_mass_source``
    skips both assigned self-weight and the multiplier. With element mass off all dead patterns are listed
    and both contributions enter through the factored gravity loads. ``mixed_self_weight_patterns`` names
    the patterns that carry self-weight and other loads (listed).

    The permissive exceptions of §12.7.2 are not applied: (a) items 1, 3, 5, and 6 at most 5 % of the weight
    at a level, (b) floor live load in public garages and open parking structures (a garage pattern typed
    storage_live is included; leave it out with an explicit ``storage_live_case_ids``), and (c) fluid weight
    reduced by a fluid-structure interaction analysis.

    Parameters
    ----------
    model : StructuralModel or Project, optional
        Model whose patterns are selected by load type for the categories not given as IDs. Without a model,
        only the given IDs are used and nothing is checked or reported.
    dead_load_case_ids : List[str], optional
        Dead load patterns (factor 1.0). Default: the dead and super_dead patterns.
    storage_live_case_ids : List[str], optional
        Storage live patterns (factor 0.25, item 1). Default: the storage_live patterns.
    general_live_case_ids : List[str], optional
        General floor live patterns. Default: the live patterns. They enter W only with
        ``include_general_live=True`` and ``general_live_factor`` > 0.
    include_general_live : bool, default=False
        Whether to include general floor live load in W (not required by §12.7.2).
    general_live_factor : float, default=0.0
        Factor for general floor live load when ``include_general_live`` is True.
    snow_load_case_ids : List[str], optional
        Snow patterns. Default: the snow patterns.
    flat_roof_snow_pressure : float, optional
        Flat roof snow load p_f in the model pressure unit. Where it exceeds 45 psf (converted to that unit),
        the snow patterns get 0.15 (item 4); otherwise they are left out. When None (omitted) and snow patterns are
        selected, p_f is read from their recorded ``LoadCase.snow_record`` (largest when several); a selected snow
        pattern without a record is refused.
    partition_load_case_ids : List[str], optional
        Partition patterns (factor 1.0, item 2). Default: the partition patterns.
    equipment_case_ids : List[str], optional
        Permanent equipment patterns (factor 1.0, item 3). No load type: only these IDs.
    roof_garden_case_ids : List[str], optional
        Roof garden and landscaping patterns (factor 1.0, item 5). No load type: only these IDs.
    fluid_case_ids : List[str], optional
        Fluid and bulk material patterns (factor 1.0, item 6). Default: the fluid patterns.
    include_element_mass : bool, default=True
        Whether to calculate element self-mass from geometry and density.
    include_added_mass : bool, default=True
        Whether to include user-assigned lumped nodal and element masses.
    lateral_only : bool, default=False
        Whether dynamic mass participates only in lateral degrees of freedom.
    units : str, Units, or dict, optional
        Active units specification.
    source_id : str, default="MS_ASCE7"
        Identifier for the MassSource instance.
    name : str, default="ASCE 7-22 Effective Seismic Weight"
        Human-readable description.
    messages : List[str], optional
        Receives the report of the patterns left out of W.

    Returns
    -------
    MassSource
        Configured MassSource object.
    """
    raw_model = model.model if isinstance(model, Project) else model
    load_cases = list(getattr(raw_model, "load_cases", None) or []) if raw_model is not None else []
    active_units = _resolve_mass_source_units(model, raw_model, units)

    given: Dict[str, Optional[List[str]]] = {
        "dead_load_case_ids": dead_load_case_ids,
        "storage_live_case_ids": storage_live_case_ids,
        "partition_load_case_ids": partition_load_case_ids,
        "equipment_case_ids": equipment_case_ids,
        "snow_load_case_ids": snow_load_case_ids,
        "roof_garden_case_ids": roof_garden_case_ids,
        "fluid_case_ids": fluid_case_ids,
        "general_live_case_ids": general_live_case_ids,
    }
    gen_factor = general_live_factor if include_general_live else 0.0

    selected: Dict[str, List[Any]] = {arg: list(ids or []) for arg, ids in given.items()}
    self_weight_only: set = set()
    left_out: Dict[str, List[str]] = {}
    by_id: Dict[str, Any] = {}
    named: Dict[str, List[str]] = {}
    category_types: List[Tuple[str, Tuple[str, ...]]] = [
        ("dead_load_case_ids", ("dead", "super_dead")),
        ("storage_live_case_ids", ("storage_live",)),
        ("partition_load_case_ids", ("partition",)),
        ("equipment_case_ids", ()),
        ("snow_load_case_ids", ("snow",)),
        ("roof_garden_case_ids", ()),
        ("fluid_case_ids", ("fluid",)),
        ("general_live_case_ids", ("live",)),
    ]
    if raw_model is not None:
        by_id = {str(lc.id): lc for lc in load_cases}
        missing = [f"{arg}: {cid!r}" for arg, ids in given.items() for cid in (ids or []) if str(cid) not in by_id]
        if missing:
            raise ValueError(
                "ASCE 7-22 §12.7.2 effective seismic weight W: no load pattern has the given ID(s) "
                f"{missing} (IDs are matched exactly, letter case included)."
            )
        for arg, ids in given.items():
            for cid in ids or []:
                named.setdefault(str(cid), []).append(arg)
        twice = {cid: args for cid, args in named.items() if len(args) > 1}
        if twice:
            raise ValueError(
                "ASCE 7-22 §12.7.2 effective seismic weight W: load pattern(s) given more than once would be "
                f"counted twice: {twice}. Name each pattern in one list only."
            )
        untyped = [str(lc.id) for lc in load_cases if lc.load_type is None and str(lc.id) not in named]
        if untyped:
            raise ValueError(
                "The ASCE 7-22 §12.7.2 effective seismic weight W reads each pattern's load type and does not "
                f"guess it from the pattern ID or name; load patterns without a load_type: {untyped}. Name them "
                f"in one of the *_case_ids arguments, or {_SET_PATTERN[0].lower()}{_SET_PATTERN[1:]}"
            )
        # The model's own IDs, so the factors match the patterns exactly
        selected = {arg: [by_id[str(cid)].id for cid in ids] for arg, ids in selected.items()}
        for arg, types in category_types:
            if given[arg] is None:
                selected[arg] = [lc.id for lc in load_cases if lc.load_type in types and str(lc.id) not in named]
        if include_element_mass and given["dead_load_case_ids"] is None:
            self_weight_only = {str(lc.id) for lc in load_cases
                                if str(lc.id) in {str(c) for c in selected["dead_load_case_ids"]}
                                and self_weight_only_pattern(lc)}
            selected["dead_load_case_ids"] = [c for c in selected["dead_load_case_ids"]
                                              if str(c) not in self_weight_only]

    snow_factor, snow_included_msg, snow_reason = _resolve_snow_mass_factor(
        selected["snow_load_case_ids"], by_id, raw_model, flat_roof_snow_pressure, active_units
    )
    if messages is not None and snow_included_msg is not None:
        messages.append(snow_included_msg)

    categories: List[Tuple[str, Tuple[str, ...], float]] = [
        ("dead_load_case_ids", ("dead", "super_dead"), 1.0),
        ("storage_live_case_ids", ("storage_live",), 0.25),
        ("partition_load_case_ids", ("partition",), 1.0),
        ("equipment_case_ids", (), 1.0),
        ("snow_load_case_ids", ("snow",), snow_factor),
        ("roof_garden_case_ids", (), 1.0),
        ("fluid_case_ids", ("fluid",), 1.0),
        ("general_live_case_ids", ("live",), gen_factor),
    ]

    if raw_model is not None:
        live_reason = _NOT_IN_W_REASONS["live"] + (
            "" if include_general_live else "; include_general_live is False"
        )
        selected_snow = {str(cid) for cid in selected["snow_load_case_ids"]}
        in_w = {
            str(cid)
            for arg, _, factor in categories
            if factor > 0.0
            for cid in selected[arg]
        }
        for lc in load_cases:
            cid = str(lc.id)
            if cid in in_w:
                continue
            if cid in named:
                arg = named[cid][0]
                reason = snow_reason if arg == "snow_load_case_ids" else live_reason
            elif cid in selected_snow:
                reason = snow_reason
            elif cid in self_weight_only:
                reason = SELF_WEIGHT_ONLY_REASON
            elif lc.load_type == "live":
                reason = live_reason
            elif lc.load_type in _NOT_IN_W_REASONS:
                reason = _NOT_IN_W_REASONS[lc.load_type]
            else:
                owner = next(arg for arg, types, _ in categories if lc.load_type in types)
                reason = f"load type {lc.load_type!r}, but {owner} was given without it"
            left_out.setdefault(reason, []).append(cid)
        if messages is not None and left_out:
            groups = "; ".join(f"{ids} ({reason})" for reason, ids in left_out.items())
            messages.append(
                f"Load pattern(s) left out of the ASCE 7-22 §12.7.2 effective seismic weight W (mass source "
                f"{source_id!r}): {groups}."
            )

    factors = [
        MassSourceFactor(load_case_id=cid, factor=factor)
        for arg, _, factor in categories
        if factor > 0.0
        for cid in selected[arg]
    ]
    return MassSource(
        id=source_id,
        name=name,
        factors=factors,
        include_element_mass=include_element_mass,
        include_added_mass=include_added_mass,
        lateral_only=lateral_only,
    )
