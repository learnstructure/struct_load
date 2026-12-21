"""
High-level LoadGenerator orchestrating automated load determination on structural models.
Supports 2D and 3D frames, unit auto-inference, exact model-derived seismic weights,
multi-directional lateral loads, roof snow and live loads, and area load distribution.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Literal, Dict, List, Optional, Set, Tuple, Union
from struct_core import (
    DistributedLoad,
    ElfRecord,
    LoadCase,
    LoadCaseFactor,
    LoadCombination,
    Node,
    PointLoad,
    Project,
    RoofThermalCondition,
    SnowRecord,
    Story,
    StructuralModel,
    Units,
    conversion_factor,
    criteria_hash,
    get_unit_labels,
    normalize_risk_category,
    parse_units,
)

from .codes.asce7_combinations import COMBINATION_GENERATOR, _resolve_ev, generate_asce7_combinations, generate_asce7_seismic_combinations
from .codes.asce7_torsion import build_eccentric_seismic_cases
from .codes.asce7_seismic import (
    SeismicParameters,
    StoryForceResult,
    calculate_seismic_elf,
)
from .codes.asce7_seismic_criteria import (
    criteria_system,
    seismic_design_category as criteria_seismic_design_category,
    seismic_parameters,
)
from .codes.asce7_snow import (
    MinimumSnowLoadResult,
    ROOF_THERMAL_CONDITIONS,
    RoofLiveLoadResult,
    SnowParameters,
    ThermalFactorResult,
    calculate_flat_roof_snow_load,
    calculate_minimum_roof_snow_load,
    calculate_roof_live_load,
    calculate_thermal_factor,
)
from .codes.asce7_tables import (
    get_occupancy_live_load,
    lookup_occupancy,
    minimum_seismic_partition_weight,
    partition_exception_live_load,
)
from .codes.asce7_wind import (
    StoryWindResult,
    WindParameters,
    calculate_wind_forces,
)
from .engine.generated_combinations import (
    CombinationMerge,
    STRENGTH_ENVELOPE_ID,
    check_generated_combination_types,
    check_combination_patterns,
    combination_term,
    lateral_axis,
    merge_generated_combinations,
    merge_messages,
)
from .engine.geometry import (
    detect_model_dimensionality,
    detect_stories,
    get_beam_elevation,
    get_beam_length,
    horizontal_plan_extents,
    is_horizontal_beam,
    resolve_base_elevation,
    resolve_vertical_axis,
    wind_plan_dimensions,
)
from .engine.mass_source import (
    MassSourceResult,
    calculate_mass_source,
    create_asce7_mass_source,
    nodal_lumped_masses,
    resolve_mass_base_elevation,
    story_masses_for_elevations,
)
from .engine.self_weight import (
    calculate_section_area,
    _weight_loads,
    check_self_weight_target,
    element_mass_per_length,
    shell_self_weights,
    shell_tributary,
)
from .engine.target_patterns import (
    Target,
    check_target_patterns,
    _owns_weight,
    directional_case_ids,
    mark_generated,
    seismic_targets,
    wind_targets,
)
from .engine.tributary import (
    AreaLoadDistribution,
    apply_floor_load_to_frame,
    distribute_area_loads_with_report,
)


def _distribute_elf_story_forces(
    model: StructuralModel,
    elev: float,
    story_force: float,
    axis_dir: str,
    *,
    v_axis: str,
    dist_choice: str,
    nodes_map: Dict[Any, Node],
    diaphs_by_elev: List[Tuple[Any, float]],
    node_tot_masses: Optional[Dict[Any, Tuple[float, float, float]]],
    messages: List[str],
) -> List[PointLoad]:
    """Distribute one ELF story force to floor nodes (mass-weighted on rigid Z-diaphragms per §12.8.4.1, else face/uniform)."""
    floor_nodes = [
        n for n in model.nodes
        if abs((getattr(n, "z", 0.0) if v_axis == "z" else n.y) - elev) <= 0.1
    ]
    story_diaphs = [d for d, z_d in diaphs_by_elev if abs(z_d - elev) <= 0.1]
    kw_name = "fx" if axis_dir == "X" else "fy"
    if not story_diaphs:
        if not floor_nodes:
            return []
        if dist_choice == "face":
            min_coord = min(n.x if axis_dir == "X" else n.y for n in floor_nodes)
            targets = [n for n in floor_nodes if abs((n.x if axis_dir == "X" else n.y) - min_coord) <= 0.05]
        else:
            targets = floor_nodes
        f_node = story_force / len(targets)
        return [PointLoad(node_id=nd.id, **{kw_name: round(f_node, 4)}) for nd in targets]

    seen_ids = {n.id for n in floor_nodes}
    target_nodes = list(floor_nodes)
    for d in story_diaphs:
        for nid in d.node_ids:
            if nid in nodes_map and nid not in seen_ids:
                seen_ids.add(nid)
                target_nodes.append(nodes_map[nid])
    if not target_nodes:
        return []

    axis_idx = 0 if axis_dir == "X" else 1
    weights = [
        max(0.0, float((node_tot_masses or {}).get(nd.id, (0.0, 0.0, 0.0))[axis_idx]))
        for nd in target_nodes
    ]
    w_sum = sum(weights)
    if w_sum > 1e-12:
        return [
            PointLoad(node_id=nd.id, **{kw_name: float(story_force) * (w_i / w_sum)})
            for nd, w_i in zip(target_nodes, weights)
            if w_i > 0.0
        ]

    f_node = float(story_force) / len(target_nodes)
    fallback_msg = (
        f"Story at elevation {elev:g} has rigid diaphragm(s) {[d.id for d in story_diaphs]} with zero "
        f"nodal mass; distributed ELF force uniformly across {len(target_nodes)} floor nodes."
    )
    if fallback_msg not in messages:
        messages.append(fallback_msg)
    return [PointLoad(node_id=nd.id, **{kw_name: f_node}) for nd in target_nodes]


def _story_weights_from_mass_source_impl(
    model: StructuralModel,
    ms_res: MassSourceResult,
    elevations: List[float],
    active_units: Units,
    *,
    base_elevation: Optional[float] = None,
    messages: Optional[List[str]] = None,
) -> Dict[str, List[float]]:
    node_tot = nodal_lumped_masses(model, ms_res, units=active_units, gravity_accel=ms_res.gravity_accel)
    masses = story_masses_for_elevations(
        model, node_tot, elevations, base_elevation=base_elevation, messages=messages
    )
    return {label: [round(m * ms_res.gravity_accel, 2) for m in ms_list] for label, ms_list in masses.items()}


def _resolve_elf_weights(
    model: StructuralModel,
    active_dirs: List[str],
    active_units: Units,
    elevations: List[float],
    base_elev: float,
    *,
    story_weights: Optional[Union[List[float], Dict[str, List[float]]]],
    mass_source: Optional[Union[Any, str]],
    storage_live_cases: Optional[List[str]],
    partition_cases: Optional[List[str]],
    snow_cases: Optional[List[str]],
    flat_roof_snow_pressure: Optional[float],
    equipment_cases: Optional[List[str]],
    messages: List[str],
) -> Tuple[Optional[MassSourceResult], Dict[str, List[float]]]:
    """Resolve directional story weights from explicit input, the given mass source, or ASCE 7-22 §12.7.2.

    ``mass_source=None`` builds the automatic §12.7.2 source from the load types and the pattern lists; the model's
    active mass source is not read. A given mass source that yields zero W in a direction is refused (no switch to
    the automatic source)."""
    ms_res: Optional[MassSourceResult] = None
    if story_weights is not None:
        if isinstance(story_weights, dict):
            sw_upper = {str(k).upper(): list(v) for k, v in story_weights.items()}
            missing_dirs = [d for d in active_dirs if d not in sw_upper]
            if missing_dirs:
                raise ValueError(f"story_weights dict is missing direction(s) {missing_dirs}.")
            weights_by_dir: Dict[str, List[float]] = {d: sw_upper[d] for d in active_dirs}
        else:
            weights_by_dir = {d: list(story_weights) for d in active_dirs}
    else:
        if mass_source is not None:
            ms_res = calculate_mass_source(model, mass_source=mass_source, units=active_units, base_elevation=base_elev)
            if not ms_res.above_base_seismic_weight:
                raise ValueError(
                    "ASCE 7-22 §12.7.2 effective seismic weight W above the base is not defined for this model "
                    "(no elevation lies above the base)."
                )
            weights_by_dir = _story_weights_from_mass_source_impl(
                model, ms_res, elevations, active_units, base_elevation=base_elev, messages=messages
            )
            zero = [d for d in active_dirs if sum(weights_by_dir.get(d, [])) <= 1e-3]
            if zero:
                label = mass_source if isinstance(mass_source, str) else getattr(mass_source, "id", "given")
                raise ValueError(
                    f"Mass source {label!r} gives zero effective seismic weight W (ASCE 7-22 §12.7.2) in direction(s) "
                    f"{zero}. Give it the dead load patterns and element mass, or leave the mass source out to use the "
                    "automatic §12.7.2 source."
                )
        else:
            asce7_ms = create_asce7_mass_source(
                model,
                storage_live_case_ids=storage_live_cases,
                partition_load_case_ids=partition_cases,
                snow_load_case_ids=snow_cases,
                flat_roof_snow_pressure=flat_roof_snow_pressure,
                equipment_case_ids=equipment_cases,
                include_element_mass=True,
                include_added_mass=True,
                units=active_units,
                messages=messages,
            )
            ms_res = calculate_mass_source(model, mass_source=asce7_ms, units=active_units, base_elevation=base_elev)
            if not ms_res.above_base_seismic_weight:
                raise ValueError(
                    "ASCE 7-22 §12.7.2 effective seismic weight W above the base is not defined for this model "
                    "(no elevation lies above the base)."
                )
            weights_by_dir = _story_weights_from_mass_source_impl(
                model, ms_res, elevations, active_units, base_elevation=base_elev, messages=messages
            )
    for d in active_dirs:
        if sum(weights_by_dir.get(d, [])) <= 1e-3:
            raise ValueError(
                f"Model has zero effective seismic weight W in direction '{d}'. "
                "Ensure dead load cases, nodal added_mass, member sections, or materials are defined."
            )
    return ms_res, weights_by_dir


def _resolve_diaphragm_masses(
    model: StructuralModel,
    nodes_map: Dict[Any, Node],
    elevations: List[float],
    active_units: Units,
    base_elev: float,
    is_3d: bool,
    v_axis: str,
    ms_res: Optional[MassSourceResult],
    *,
    mass_source: Optional[Union[Any, str]],
    storage_live_cases: Optional[List[str]],
    partition_cases: Optional[List[str]],
    snow_cases: Optional[List[str]],
    flat_roof_snow_pressure: Optional[float],
    equipment_cases: Optional[List[str]],
    messages: List[str],
) -> Tuple[List[Tuple[Any, float]], Optional[Dict[Any, Tuple[float, float, float]]]]:
    """Collect rigid Z-diaphragm elevations and nodal lumped seismic masses when rigid diaphragms exist."""
    diaphs_by_elev: List[Tuple[Any, float]] = []
    if is_3d and v_axis == "z":
        for d in getattr(model, "diaphragms", None) or []:
            if getattr(d, "axis", "Z") != "Z":
                continue
            zs_d = [float(getattr(nodes_map[nid], "z", 0.0)) for nid in d.node_ids if nid in nodes_map]
            if zs_d:
                diaphs_by_elev.append((d, sum(zs_d) / len(zs_d)))
    if not diaphs_by_elev:
        return diaphs_by_elev, None

    diaph_ms_res = ms_res
    if diaph_ms_res is None:
        ms_target = mass_source  # None: the automatic §12.7.2 source, as for the story weights
        if ms_target is None:
            ms_target = create_asce7_mass_source(
                model,
                storage_live_case_ids=storage_live_cases,
                partition_load_case_ids=partition_cases,
                snow_load_case_ids=snow_cases,
                flat_roof_snow_pressure=flat_roof_snow_pressure,
                equipment_case_ids=equipment_cases,
                include_element_mass=True,
                include_added_mass=True,
                units=active_units,
                messages=messages,
            )
        diaph_ms_res = calculate_mass_source(model, mass_source=ms_target, units=active_units, base_elevation=base_elev)
    node_tot_masses = nodal_lumped_masses(
        model, diaph_ms_res, units=active_units, gravity_accel=diaph_ms_res.gravity_accel
    )
    diaph_story_ids = sorted({d.id for elev in elevations for d, z_d in diaphs_by_elev if abs(z_d - elev) <= 0.1})
    if diaph_story_ids:
        messages.append(
            f"Rigid diaphragm floor(s) {diaph_story_ids} distributed ELF story forces in proportion "
            "to nodal seismic mass so the resultant acts at the center of mass (ASCE 7-22 §12.8.4.1)."
        )
    return diaphs_by_elev, node_tot_masses


def _build_elf_load_cases(
    model: StructuralModel,
    active_dirs: List[str],
    elevations: List[float],
    elf_by_dir: Dict[str, StoryForceResult],
    *,
    case_id_by_dir: Dict[str, str],
    v_axis: str,
    dist_choice: str,
    nodes_map: Dict[Any, Node],
    diaphs_by_elev: List[Tuple[Any, float]],
    node_tot_masses: Optional[Dict[Any, Tuple[float, float, float]]],
    record_builder: Optional[Any],
    messages: List[str],
) -> List[LoadCase]:
    cases_created: List[LoadCase] = []
    for axis_dir in active_dirs:
        cid = case_id_by_dir[axis_dir]
        elf_dir = elf_by_dir[axis_dir]
        pts: List[PointLoad] = []
        for idx, elev in enumerate(elevations):
            pts.extend(_distribute_elf_story_forces(
                model, elev, elf_dir.story_forces[idx + 1], axis_dir,
                v_axis=v_axis, dist_choice=dist_choice, nodes_map=nodes_map,
                diaphs_by_elev=diaphs_by_elev, node_tot_masses=node_tot_masses,
                messages=messages,
            ))
        rec = None if record_builder is None else record_builder(axis_dir, elf_dir)
        case_obj = LoadCase(
            id=cid,
            name=f"Seismic Load (ASCE 7 ELF - {axis_dir})",
            load_type="seismic",
            direction=axis_dir,
            point_loads=pts,
            auto_load="ASCE 7-22",
            elf_record=rec,
        )
        model.load_cases = [lc for lc in model.load_cases if lc.id != cid]
        model.load_cases.append(mark_generated(case_obj, "seismic"))
        cases_created.append(case_obj)
    return cases_created


def _validate_elf_directions(params_by_direction: Dict[str, SeismicParameters]) -> List[str]:
    if not params_by_direction:
        raise ValueError("params_by_direction must name at least one horizontal direction ('X' or 'Y').")
    active_dirs = [str(d).upper().strip() for d in params_by_direction]
    if any(d not in ("X", "Y") for d in active_dirs):
        raise ValueError(f"Unsupported ELF direction(s) {active_dirs}; use 'X' and/or 'Y'.")
    return active_dirs


def _validate_elf_options(
    *,
    distribution: str,
    include_accidental_torsion: bool,
    eccentricity_ratio: Optional[float],
    ax_by_shift: Optional[Dict[Tuple[str, int], Dict[str, float]]],
) -> str:
    dist_choice = distribution.lower().strip()
    if dist_choice not in ("face", "uniform"):
        raise ValueError(f"Invalid distribution '{distribution}'. Must be 'face' or 'uniform'.")
    if ax_by_shift is not None and not include_accidental_torsion:
        raise ValueError("ax_by_shift requires include_accidental_torsion=True.")
    if include_accidental_torsion and eccentricity_ratio is None:
        raise ValueError("eccentricity_ratio is required when include_accidental_torsion=True (ASCE 7-22 §12.8.4.2).")
    return dist_choice


def _elf_geometry(
    model: StructuralModel,
    *,
    stories: Optional[List[Story]],
    base_elevation: Optional[float],
    msg_log: List[str],
) -> Tuple[bool, str, float, List[Story], List[float]]:
    is_3d = detect_model_dimensionality(model) == "3d"
    v_axis = resolve_vertical_axis(model, is_3d=is_3d)
    base_elev = float(base_elevation) if base_elevation is not None else resolve_base_elevation(model, messages=msg_log)
    story_list = list(stories) if stories else detect_stories(model, messages=msg_log)
    if not story_list or not any(float(s.elevation) > base_elev + 1e-9 for s in story_list):
        raise ValueError(
            f"No story elevation lies above base_elevation={base_elev}; ASCE 7-22 §12.7.2 effective seismic "
            "weight W above the base and §12.8.3 ELF heights h_x are not defined."
        )
    node_elevs = [float(getattr(n, "z", 0.0)) if v_axis == "z" else float(n.y) for n in model.nodes]
    if not node_elevs or max(node_elevs) <= base_elev + 1e-9:
        raise ValueError(
            f"No model elevation lies above base_elevation={base_elev}; ASCE 7-22 §12.7.2 effective seismic "
            "weight W above the base is not defined for a single-elevation model."
        )
    return is_3d, v_axis, base_elev, story_list, [float(s.elevation) for s in story_list]


@dataclass(frozen=True)
class ElfStoryForces:
    """The ELF story forces of ``calculate_elf_story_forces``, by direction, and what they were computed from."""

    by_direction: Dict[str, StoryForceResult]
    stories: List[Story]
    base_elevation: float
    is_3d: bool
    vertical_axis: str
    mass_source_result: Optional[MassSourceResult]

    @property
    def elevations(self) -> List[float]:
        return [float(s.elevation) for s in self.stories]


def calculate_elf_story_forces(
    model: StructuralModel,
    params_by_direction: Dict[str, SeismicParameters],
    *,
    units: Units,
    stories: Optional[List[Story]] = None,
    base_elevation: Optional[float] = None,
    mass_source: Optional[Union[Any, str]] = None,
    story_weights: Optional[Union[List[float], Dict[str, List[float]]]] = None,
    custom_period: Optional[float] = None,
    storage_live_cases: Optional[List[str]] = None,
    partition_cases: Optional[List[str]] = None,
    snow_cases: Optional[List[str]] = None,
    flat_roof_snow_pressure: Optional[float] = None,
    equipment_cases: Optional[List[str]] = None,
    messages: Optional[List[str]] = None,
) -> ElfStoryForces:
    """ASCE 7-22 ELF base shear V = C_s W and story forces F_x (§12.8.1, §12.8.3) of each direction, without writing
    load patterns: the computation of ``apply_elf_seismic_loads``, which calls this function.

    The base is ``base_elevation``, else ``resolve_base_elevation``; the stories are ``stories``, else
    ``detect_stories`` (above the base), so h_n is the height of the top story above the base. W is the sum of the
    story weights above the base from ``story_weights``, else ``mass_source``, else the automatic §12.7.2 source.
    ``custom_period`` is the computed period T, limited to C_u T_a (§12.8.2); None uses T_a. The response spectrum
    scaling of §12.9.1.4 computes its V here, so that it equals the ELF V for the same W and T.
    """
    msg_log = messages if messages is not None else []
    active_dirs = _validate_elf_directions(params_by_direction)
    is_3d, v_axis, base_elev, story_list, elevations = _elf_geometry(
        model, stories=stories, base_elevation=base_elevation, msg_log=msg_log,
    )
    ms_res, weights_by_dir = _resolve_elf_weights(
        model, active_dirs, units, elevations, base_elev,
        story_weights=story_weights, mass_source=mass_source,
        storage_live_cases=storage_live_cases, partition_cases=partition_cases,
        snow_cases=snow_cases, flat_roof_snow_pressure=flat_roof_snow_pressure,
        equipment_cases=equipment_cases, messages=msg_log,
    )
    norm_params = {str(k).upper().strip(): v for k, v in params_by_direction.items()}
    by_direction: Dict[str, StoryForceResult] = {
        d: calculate_seismic_elf(
            stories=story_list, story_weights=weights_by_dir[d], params=norm_params[d],
            base_elevation=base_elev, units=units, custom_period=custom_period,
        )
        for d in active_dirs
    }
    return ElfStoryForces(
        by_direction=by_direction, stories=story_list, base_elevation=base_elev, is_3d=is_3d,
        vertical_axis=v_axis, mass_source_result=ms_res,
    )


def apply_elf_seismic_loads(
    model: StructuralModel,
    params_by_direction: Dict[str, SeismicParameters],
    *,
    units: Units,
    distribution: str,
    include_accidental_torsion: bool,
    seismic_case_id: Optional[str] = None,
    stories: Optional[List[Story]] = None,
    base_elevation: Optional[float] = None,
    mass_source: Optional[Union[Any, str]] = None,
    story_weights: Optional[Union[List[float], Dict[str, List[float]]]] = None,
    custom_period: Optional[float] = None,
    storage_live_cases: Optional[List[str]] = None,
    partition_cases: Optional[List[str]] = None,
    snow_cases: Optional[List[str]] = None,
    flat_roof_snow_pressure: Optional[float] = None,
    equipment_cases: Optional[List[str]] = None,
    eccentricity_ratio: Optional[float] = None,
    ax_by_shift: Optional[Dict[Tuple[str, int], Dict[str, float]]] = None,
    record_builder: Optional[Any] = None,
    messages: Optional[List[str]] = None,
    existing_loads: Optional[str] = None,
    deleted_loads: Optional[dict] = None,
) -> Tuple[List[LoadCase], Dict[str, StoryForceResult]]:
    """Single ELF load-generation path for ``LoadGenerator.apply_lateral_seismic`` and CSI importers."""
    msg_log = messages if messages is not None else []
    active_dirs = _validate_elf_directions(params_by_direction)
    dist_choice = _validate_elf_options(
        distribution=distribution, include_accidental_torsion=include_accidental_torsion,
        eccentricity_ratio=eccentricity_ratio, ax_by_shift=ax_by_shift,
    )
    elf = calculate_elf_story_forces(
        model, params_by_direction, units=units, stories=stories, base_elevation=base_elevation,
        mass_source=mass_source, story_weights=story_weights, custom_period=custom_period,
        storage_live_cases=storage_live_cases, partition_cases=partition_cases, snow_cases=snow_cases,
        flat_roof_snow_pressure=flat_roof_snow_pressure, equipment_cases=equipment_cases, messages=msg_log,
    )
    elf_by_dir = elf.by_direction
    elevations = elf.elevations
    nodes_map = {n.id: n for n in model.nodes}
    diaphs_by_elev, node_tot_masses = _resolve_diaphragm_masses(
        model, nodes_map, elevations, units, elf.base_elevation, elf.is_3d, elf.vertical_axis,
        elf.mass_source_result,
        mass_source=mass_source, storage_live_cases=storage_live_cases,
        partition_cases=partition_cases, snow_cases=snow_cases,
        flat_roof_snow_pressure=flat_roof_snow_pressure, equipment_cases=equipment_cases, messages=msg_log,
    )
    case_id_by_dir = directional_case_ids(seismic_case_id, "EQ", active_dirs)
    plan = check_target_patterns(model, seismic_targets(case_id_by_dir, include_accidental_torsion),
                                 ignore_case=False, existing_loads=existing_loads)
    cases_created = _build_elf_load_cases(
        model, active_dirs, elevations, elf_by_dir,
        case_id_by_dir=case_id_by_dir, v_axis=elf.vertical_axis, dist_choice=dist_choice,
        nodes_map=nodes_map, diaphs_by_elev=diaphs_by_elev, node_tot_masses=node_tot_masses,
        record_builder=record_builder, messages=msg_log,
    )
    if include_accidental_torsion:
        norm_ax = {(str(k[0]).strip().lower(), int(k[1])): v for k, v in ax_by_shift.items()} if ax_by_shift is not None else None
        ecc_cases = [
            mark_generated(ec, "seismic")
            for ec in build_eccentric_seismic_cases(
                model, cases_created, eccentricity_ratio=float(eccentricity_ratio), ax_by_case_and_diaphragm=norm_ax,
            )
        ]
        ecc_ids = {ec.id for ec in ecc_cases}
        model.load_cases = [lc for lc in model.load_cases if lc.id not in ecc_ids]
        model.load_cases.extend(ecc_cases)
        cases_created.extend(ecc_cases)
    for case in cases_created:
        plan.merge(case)
    if deleted_loads is not None:
        deleted_loads.update(plan.deleted)
    if messages is not None and plan.deleted:
        messages.append(f"Deleted loads by pattern: {plan.deleted}")
    return cases_created, elf_by_dir


@dataclass(frozen=True)
class GravityLiveLoadResult:
    """Resolved live-load pressure and source from ``apply_gravity_loads``."""

    value: float
    source: str


@dataclass(frozen=True)
class PartitionWeightResult:
    """Resolved seismic partition weight (ASCE 7-22 §12.7.2 item 2) and its reason."""

    value: Optional[float]
    reason: str


def _seismic_partition_pressure(
    occupancy: str,
    partition_weight: Optional[float],
    specified_live_load: float,
    specified_live_load_source: str,
    units: Units,
    messages: List[str],
) -> PartitionWeightResult:
    """Partition pressure for the effective seismic weight (ASCE 7-22 §12.7.2 item 2), model pressure unit.

    Item 2 applies where provision for partitions is made or is required by §4.3.2. A given
    ``partition_weight`` > 0 is a provision made. §4.3.2 requires one for an occupancy with the table's
    partition allowance whose ``specified_live_load`` (Table 4.3-1, without the partition allowance, or the
    given ``custom_live_load``; model pressure unit) is below 80 psf (3.83 kPa, the §4.3.2 Exception);
    ``specified_live_load_source`` names that source in the message. Where item 2 applies, the pressure is
    the greater of ``partition_weight`` and the 10 psf (0.48 kPa) minimum, and ``messages`` reports when the
    minimum is used. Otherwise value is None with the corresponding reason.
    """
    if partition_weight is not None and partition_weight < 0.0:
        raise ValueError(f"partition_weight = {partition_weight:g} is negative; give the partition weight "
                         "(ASCE 7-22 §12.7.2 item 2) as a downward pressure magnitude in the model pressure unit.")
    unit = get_unit_labels(units).pressure
    if partition_weight is not None and partition_weight > 0.0:
        reason = "a partition weight is given, so provision for partitions is made"
    else:
        exception = partition_exception_live_load(units)
        if lookup_occupancy(occupancy).partition_psf <= 0.0:
            return PartitionWeightResult(value=None, reason="not required")
        if specified_live_load > exception or math.isclose(specified_live_load, exception, rel_tol=1e-9):
            return PartitionWeightResult(value=None, reason="ASCE 7-22 §4.3.2 Exception (no partition load)")
        reason = (f"§4.3.2 requires provision for partitions: {occupancy!r} occupancy, specified live load "
                  f"({specified_live_load_source}) {specified_live_load:g} {unit} below "
                  f"{exception:g} {unit}")
    minimum = minimum_seismic_partition_weight(units)
    clause = f"the ASCE 7-22 §12.7.2 item 2 minimum of {minimum:g} {unit} of floor area ({reason})"
    if partition_weight is None:
        messages.append(f"partition_weight was not given: {clause} is used for the effective seismic weight.")
        return PartitionWeightResult(value=minimum, reason="ASCE 7-22 §12.7.2 item 2 minimum")
    if partition_weight < minimum and not math.isclose(partition_weight, minimum, rel_tol=1e-9):
        messages.append(f"partition_weight = {partition_weight:g} {unit} is below {clause}; {minimum:g} {unit} "
                        "is used for the effective seismic weight.")
        return PartitionWeightResult(value=minimum, reason="ASCE 7-22 §12.7.2 item 2 minimum")
    return PartitionWeightResult(value=float(partition_weight), reason="given")


class LoadGenerator:
    """
    Automated building load determination engine.
    Translates architectural and environmental criteria into deterministic, code-compliant
    struct_core.LoadCase and struct_core.LoadCombination instances.
    """

    def __init__(self, units: Optional[Union[str, Units, dict]] = None):
        """
        Initialize LoadGenerator.

        Parameters
        ----------
        units : str, Units, or dict, optional
            Units specification (e.g. 'kN, m' or 'kip, in'). If None, automatically inferred
            from model or project units, or defaults to 'kN, m'.
        """
        self._units = parse_units(units) if units is not None else None
        self.messages: List[str] = []
        # The combination IDs created, replaced, and kept by the latest generate_combinations run
        self.combination_merge: Optional[CombinationMerge] = None
        # The pattern IDs created and replaced by the latest distribute_area_loads run
        self.area_load_distribution: Optional[AreaLoadDistribution] = None
        # The Table 7.3-2 / 7.3-3 thermal factor citation from the latest apply_roof_loads run (None when stated)
        self.snow_thermal_result: Optional[ThermalFactorResult] = None
        # The Table 7.3-4 minimum snow load result and resolved L_r from the latest apply_roof_loads run
        self.snow_minimum_result: Optional[MinimumSnowLoadResult] = None
        self.roof_live_result: Optional[RoofLiveLoadResult] = None
        # Resolved live load and partition weight from the latest apply_gravity_loads run
        self.gravity_live_load: Optional[GravityLiveLoadResult] = None
        self.gravity_partition_weight: Optional[PartitionWeightResult] = None

    @property
    def units(self) -> Optional[Units]:
        """Active or default Units."""
        return self._units

    def get_units(self, model_or_project: Union[StructuralModel, Project]) -> Units:
        """Resolve effective Units for a model or project."""
        if self._units:
            return self._units

        if isinstance(model_or_project, Project):
            if getattr(model_or_project, "units", None) is not None:
                return parse_units(model_or_project.units)
            meta = getattr(model_or_project, "metadata", None)
            u = getattr(meta, "units", None) if meta else None
            if u:
                return parse_units(u)
            if model_or_project.model and getattr(model_or_project.model, "units", None) is not None:
                return parse_units(model_or_project.model.units)
        elif hasattr(model_or_project, "units") and model_or_project.units is not None:
            return parse_units(model_or_project.units)

        raise ValueError("Units unknown: pass units= or use a Project")

    @staticmethod
    def _unwrap_model(model_or_project: Union[StructuralModel, Project]) -> StructuralModel:
        if isinstance(model_or_project, Project):
            if model_or_project.model is None:
                raise ValueError("Project contains no structural model.")
            return model_or_project.model
        return model_or_project

    def apply_gravity_loads(
        self,
        model_or_project: Union[StructuralModel, Project],
        *,
        occupancy: str,
        superimposed_dead: float,
        tributary_width: Optional[float] = None,
        one_way_span: Optional[Literal["x", "y"]] = None,
        include_self_weight: bool = True,
        custom_live_load: Optional[float] = None,
        dead_case_id: str = "Dead",
        live_case_id: str = "Live",
        two_way: Optional[bool] = None,
        partition_weight: Optional[float] = None,
        partition_case_id: str = "PartitionWeight",
        allow_partial_floor: bool = False,
        super_dead_case_id: Optional[str] = None,
        existing_loads: Optional[str] = None,
    ) -> Tuple[LoadCase, LoadCase]:
        """
        Calculate and assign realistic Dead and Live load cases to the structural model.
        Automatically senses 2D (wy along -Y) vs 3D (wz along -Z) geometry.
        In 3D, defaults to two-way floor panel yield-line distribution unless tributary_width is explicitly provided;
        one-way distribution (every 2D frame) needs ``tributary_width`` (model length unit).

        ``occupancy`` selects the live load (ASCE 7-22 Table 4.3-1) unless ``custom_live_load`` is given;
        ``superimposed_dead`` is the floor dead load in the model pressure unit (0 for none). Neither is assumed.

        A separate ``partition_case_id`` case carries the partition weight of the effective seismic
        weight (ASCE 7-22 §12.7.2 item 2), which applies where provision for partitions is made (a given
        ``partition_weight`` > 0, model pressure unit) or required by §4.3.2 (an occupancy with the table's
        partition allowance, e.g. offices, whose specified live load (Table 4.3-1, without the partition
        allowance, or ``custom_live_load``) is below 80 psf / 3.83 kPa). There the case carries the greater
        of ``partition_weight`` and the 10 psf (0.48 kPa) minimum, and ``self.messages`` reports when the
        minimum is used; elsewhere no case is made. The case is a seismic-weight case only; load
        combinations do not include it.

        ``super_dead_case_id`` names the pattern of the superimposed dead load (load type 'super_dead'), created
        or replaced as the other targets and stored as ``self.super_dead_case``; the dead pattern then carries
        only the member self-weight. None puts the superimposed dead load in the dead pattern with the
        self-weight (``self.super_dead_case`` is None).

        ``dead_case_id``, ``live_case_id``, and ``partition_case_id`` name the target patterns. A new ID
        creates a pattern of the right load type. An existing pattern (matched case-insensitively) must
        have that type (dead loads may also go into a 'super_dead' pattern, which keeps its type).
        Other loads require existing_loads="add" or "replace". Two targets with
        the same ID are refused, and so is self-weight when another pattern already carries it. The
        partition case created, if any, is ``self.partition_case``.
        """
        self.messages = []
        model = self._unwrap_model(model_or_project)
        targets = [Target("dead_case_id", dead_case_id, "dead", None, "gravity"),
                   Target("live_case_id", live_case_id, "live", None, "gravity"),
                   Target("partition_case_id", partition_case_id, "partition", None, "gravity")]
        if super_dead_case_id is not None:
            targets.append(Target("super_dead_case_id", super_dead_case_id, "super_dead", None, "gravity"))
        plan = check_target_patterns(model, targets, ignore_case=True, existing_loads=existing_loads,
                                     self_weight_id=dead_case_id if include_self_weight else None)
        self.deleted_loads = plan.deleted
        target_types = plan.types
        if include_self_weight:
            check_self_weight_target(model, dead_case_id)
            if target_types[dead_case_id] != "dead":
                raise ValueError(f"Self-weight goes into a dead pattern only; {dead_case_id!r} is not dead.")
        active_units = self.get_units(model_or_project)
        from struct_core import vertical_axis as get_vertical_axis
        v_axis = get_vertical_axis(model)
        is_3d = detect_model_dimensionality(model) == "3d"
        direction = "-z" if (is_3d or v_axis == "z") else "-y"

        if two_way is None:
            use_two_way = is_3d and (one_way_span is None and tributary_width is None)
        else:
            use_two_way = two_way

        if is_3d:
            if tributary_width is not None and not use_two_way:
                raise ValueError("tributary_width is for 2D frames only; in 3D specify one_way_span ('x' or 'y') or use two_way=True.")
            if not use_two_way and one_way_span is None:
                raise ValueError("one_way_span ('x' or 'y') is required for 3D one-way floor load distribution.")
        else:
            if tributary_width is None:
                raise ValueError("tributary_width (model length unit) is required for 2D floor load distribution.")

        # 1. Live Load from ASCE 7 table
        if custom_live_load is not None:
            ll_pressure = custom_live_load
            ll_source = "custom"
        else:
            occ_entry = lookup_occupancy(occupancy)
            ll_pressure = get_occupancy_live_load(
                occupancy, include_partitions=True, units=active_units
            )
            allowance = "with partition allowance" if occ_entry.partition_psf > 0.0 else "without partition allowance"
            ll_source = f"Table 4.3-1 {occupancy!r} ({allowance})"
        self.gravity_live_load = GravityLiveLoadResult(value=float(ll_pressure), source=ll_source)
        # Partition pressure (ASCE 7-22 §12.7.2 item 2), checked before any load is applied. The §4.3.2
        # Exception compares the specified live load: the table value without the partition allowance
        if custom_live_load is not None:
            specified_live_load, specified_source = custom_live_load, "custom_live_load"
        else:
            specified_live_load = get_occupancy_live_load(occupancy, include_partitions=False, units=active_units)
            specified_source = "Table 4.3-1, without the partition allowance"
        partition_res = _seismic_partition_pressure(
            occupancy, partition_weight, specified_live_load, specified_source, active_units, self.messages
        )
        self.gravity_partition_weight = partition_res
        partition_weight = partition_res.value

        live_case = apply_floor_load_to_frame(
            model=model,
            pressure=ll_pressure,
            tributary_width=tributary_width,
            one_way_span=one_way_span,
            target_case_id=live_case_id,
            case_name=f"Live Load ({occupancy.title()})",
            direction=direction,
            two_way=use_two_way,
            load_type="live",
            allow_partial_floor=allow_partial_floor,
        )

        # 2. Dead Load: Superimposed (in its own pattern when super_dead_case_id is given) + Self-Weight
        sdl_case = apply_floor_load_to_frame(
            model=model,
            pressure=superimposed_dead,
            tributary_width=tributary_width,
            one_way_span=one_way_span,
            target_case_id=super_dead_case_id or dead_case_id,
            case_name="Superimposed Dead Load" if super_dead_case_id is not None else "Dead Load",
            direction=direction,
            two_way=use_two_way,
            allow_partial_floor=allow_partial_floor,
        )
        super_dead_case = None
        if super_dead_case_id is not None:
            super_dead_case = LoadCase(
                id=super_dead_case_id,
                name="Superimposed Dead Load",
                load_type=target_types[super_dead_case_id],
                element_loads=list(sdl_case.element_loads),
            )

        # Self-weight and SDL stay as separate entries so downstream consumers (e.g. mass
        # sources with include_element_mass=True) can tell member self-weight apart via is_self_weight.
        dead_loads: List[DistributedLoad] = [] if super_dead_case is not None else list(sdl_case.element_loads)
        if include_self_weight:
            # A checked generator option requests full weight on a new or empty target.
            # Preserve the scale when refreshing a previously generated pattern.
            existing = next((p for p in model.load_cases if str(p.id).lower() == dead_case_id.lower()), None)
            scale = (existing.self_weight_multiplier
                     if existing is not None and _owns_weight(existing, "gravity")
                     and existing.self_weight_multiplier > 0 else 1.0)
            sw_case = _weight_loads(model, dead_case_id, scale, None, active_units, direction)
            dead_loads.extend(sw_case.element_loads)

        if super_dead_case is not None:
            dead_name = "Dead Load (Self-Weight)" if include_self_weight else "Dead Load"
        else:
            dead_name = "Dead Load (Self-Weight + SDL)" if include_self_weight else "Dead Load (SDL)"
        final_dead_case = LoadCase(
            id=dead_case_id,
            name=dead_name,
            load_type=target_types[dead_case_id],
            element_loads=dead_loads,
            shell_loads=sw_case.shell_loads if include_self_weight else [],
            self_weight_multiplier=sw_case.self_weight_multiplier if include_self_weight else 0.0,
        )

        # 3. Partition weight for the effective seismic weight (ASCE 7-22 §12.7.2 item 2)
        partition_case = None
        if partition_weight is not None and partition_weight > 0.0:
            partition_case = apply_floor_load_to_frame(
                model=model,
                pressure=partition_weight,
                tributary_width=tributary_width,
                one_way_span=one_way_span,
                target_case_id=partition_case_id,
                case_name="Partition weight (ASCE 7-22 §12.7.2 item 2, seismic weight only)",
                direction=direction,
                two_way=use_two_way,
                load_type="partition",
                allow_partial_floor=allow_partial_floor,
            )

        # Attach / replace in model (case-insensitive ID match)
        target_ids = {dead_case_id.lower(), live_case_id.lower(), partition_case_id.lower()}
        if super_dead_case is not None:
            target_ids.add(super_dead_case_id.lower())
        model.load_cases = [
            lc for lc in model.load_cases if str(lc.id).lower() not in target_ids
        ]
        generated = ([final_dead_case] + ([super_dead_case] if super_dead_case else []) + [live_case]
                     + ([partition_case] if partition_case else []))
        model.load_cases.extend(plan.merge(mark_generated(case, "gravity")) for case in generated)
        if partition_case is None and partition_case_id in plan.kept:
            model.load_cases.append(plan.kept[partition_case_id])

        self.partition_case = partition_case
        self.super_dead_case = super_dead_case
        self.loaded_floor_area = getattr(live_case, "loaded_floor_area", {})
        self.unloaded_beams = getattr(live_case, "unloaded_beams", [])
        final_dead_case.loaded_floor_area = getattr(sdl_case, "loaded_floor_area", {})
        final_dead_case.unloaded_beams = getattr(sdl_case, "unloaded_beams", [])

        return final_dead_case, live_case

    @staticmethod
    def _resolve_roof_snow_params(
        model_or_project: Union[StructuralModel, Project],
        *,
        active_units: Units,
        ground_snow_load: Optional[float],
        exposure_factor_ce: Optional[float],
        thermal_condition: Optional[str],
        roof_r_value: Optional[float],
        thermal_factor_ct: Optional[float],
        risk_category: Optional[str],
    ) -> Optional[Tuple[float, float, Optional[RoofThermalCondition], Optional[float], str, Optional[ThermalFactorResult]]]:
        """Validate and resolve roof snow inputs (no silent C_t/risk defaults; checks seismic_criteria)."""
        if ground_snow_load is not None:
            pg = float(ground_snow_load)
            if not (math.isfinite(pg) and pg >= 0.0):
                raise ValueError(f"ground_snow_load must be non-negative and finite, got {ground_snow_load!r}.")
        stored_rc = (
            model_or_project.seismic_criteria.risk_category
            if isinstance(model_or_project, Project) and model_or_project.seismic_criteria is not None
            else None
        )
        if risk_category is not None:
            rc: Optional[str] = normalize_risk_category(risk_category)
            if stored_rc is not None and rc != stored_rc:
                raise ValueError(
                    f"risk_category={rc!r} differs from Project.seismic_criteria.risk_category={stored_rc!r} "
                    "(ASCE 7-22 Table 1.5-1). Omit risk_category to use the stored value, or update seismic_criteria."
                )
        else:
            rc = stored_rc

        if thermal_condition is not None and thermal_factor_ct is not None:
            raise ValueError(
                "Give thermal_condition or thermal_factor_ct, not both (ASCE 7-22 Tables 7.3-2 and 7.3-3)."
            )
        norm_tc: Optional[RoofThermalCondition] = None
        if thermal_condition is not None:
            key = str(thermal_condition).strip().lower()
            if key not in ROOF_THERMAL_CONDITIONS:
                raise ValueError(f"thermal_condition must be one of {ROOF_THERMAL_CONDITIONS}, got {thermal_condition!r}.")
            norm_tc = key  # type: ignore[assignment]
            if norm_tc != "heated_unventilated" and roof_r_value is not None:
                raise ValueError(
                    f"roof_r_value applies only to thermal_condition='heated_unventilated' (Table 7.3-3), "
                    f"got {norm_tc!r}."
                )
        elif roof_r_value is not None:
            raise ValueError("Omit roof_r_value when stating thermal_factor_ct directly or omitting thermal_condition.")

        has_snow = ground_snow_load is not None and float(ground_snow_load) > 0.0
        if not has_snow:
            return None
        if rc is None:
            raise ValueError(
                "risk_category is required for ASCE 7-22 Chapter 7 snow loads (Table 7.3-4) when "
                "Project.seismic_criteria.risk_category is not set."
            )
        if exposure_factor_ce is None:
            raise ValueError(
                "exposure_factor_ce (C_e, ASCE 7-22 Table 7.3-1) is required when ground_snow_load is given."
            )
        ce = float(exposure_factor_ce)
        if not (math.isfinite(ce) and ce > 0.0):
            raise ValueError(f"exposure_factor_ce must be positive and finite, got C_e={exposure_factor_ce!r}.")

        if thermal_factor_ct is not None:
            ct = float(thermal_factor_ct)
            if not (math.isfinite(ct) and ct > 0.0):
                raise ValueError(f"thermal_factor_ct must be positive and finite, got C_t={thermal_factor_ct!r}.")
            return ce, ct, None, None, rc, None
        if norm_tc is not None:
            t_res = calculate_thermal_factor(
                norm_tc, pg=float(ground_snow_load), roof_r_value=roof_r_value, units=active_units
            )
            r_stored = None if roof_r_value is None else float(roof_r_value)
            return ce, t_res.ct, norm_tc, r_stored, rc, t_res
        raise ValueError(
            "thermal_condition ('heated_unventilated' with roof_r_value, 'unheated', 'freezer', or 'greenhouse' "
            "per ASCE 7-22 Tables 7.3-2 and 7.3-3) or an explicit thermal_factor_ct is required when "
            "ground_snow_load is given (no default for C_t)."
        )

    def apply_roof_loads(
        self,
        model_or_project: Union[StructuralModel, Project],
        *,
        tributary_width: Optional[float] = None,
        one_way_span: Optional[Literal["x", "y"]] = None,
        two_way: Optional[bool] = None,
        ground_snow_load: Optional[float] = None,
        roof_live_load: Optional[float] = None,
        tributary_area: Optional[float] = None,
        exposure_factor_ce: Optional[float] = None,
        thermal_condition: Optional[RoofThermalCondition] = None,
        roof_r_value: Optional[float] = None,
        thermal_factor_ct: Optional[float] = None,
        risk_category: Optional[str] = None,
        snow_case_id: str = "Snow",
        roof_live_case_id: str = "RoofLive",
        existing_loads: Optional[str] = None,
    ) -> Dict[str, LoadCase]:
        """
        Calculate and assign ASCE 7-22 Snow and/or Roof Live load cases to roof level beams.

        ``ground_snow_load`` and ``roof_live_load`` are pressures in the model's pressure unit;
        ``tributary_width`` is the loaded width of the roof beams (model length unit); ``risk_category`` selects the
        minimum low-slope roof snow load (Table 7.3-4) or is read from ``Project.seismic_criteria.risk_category``.
        When ``ground_snow_load`` is positive, ``exposure_factor_ce``, ``risk_category``, and either
        ``thermal_condition`` (with ``roof_r_value`` for ``'heated_unventilated'``, ASCE 7-22 Tables 7.3-2 and 7.3-3)
        or an overriding ``thermal_factor_ct`` are required (no silent default for C_t) and recorded on the snow
        pattern's ``LoadCase.snow_record``. Without ``roof_live_load`` the code minimum Lr applies, reduced for
        ``tributary_area`` (model area unit, Eq. 4.8-1) when it is given, else unreduced (R1 = 1).

        ``snow_case_id`` and ``roof_live_case_id`` name the target patterns: a new ID creates a 'snow' or
        'roof_live' pattern; an existing pattern with the same ID must have that type and requires
        existing_loads="add" or "replace" if it holds other loads.
        """
        model = self._unwrap_model(model_or_project)
        active_units = self.get_units(model_or_project)
        snow_params = self._resolve_roof_snow_params(
            model_or_project,
            active_units=active_units,
            ground_snow_load=ground_snow_load,
            exposure_factor_ce=exposure_factor_ce,
            thermal_condition=thermal_condition,
            roof_r_value=roof_r_value,
            thermal_factor_ct=thermal_factor_ct,
            risk_category=risk_category,
        )
        has_snow = snow_params is not None
        plan = check_target_patterns(
            model,
            ([Target("snow_case_id", snow_case_id, "snow", None, "roof")] if has_snow else [])
            + [Target("roof_live_case_id", roof_live_case_id, "roof_live", None, "roof")],
            ignore_case=False, existing_loads=existing_loads,
        )
        self.deleted_loads = plan.deleted
        from struct_core import vertical_axis as get_vertical_axis
        v_axis = get_vertical_axis(model)
        is_3d = detect_model_dimensionality(model) == "3d"
        direction = "-z" if (is_3d or v_axis == "z") else "-y"

        stories = self.detect_stories(model)
        if not stories:
            raise ValueError(
                "No stories detected in model. Ensure horizontal beams or floor nodes exist."
            )
        roof_story = stories[-1]

        if two_way is None:
            use_two_way = is_3d and (one_way_span is None and tributary_width is None)
        else:
            use_two_way = two_way

        if is_3d:
            if tributary_width is not None and not use_two_way:
                raise ValueError("tributary_width is for 2D frames only; in 3D specify one_way_span ('x' or 'y') or use two_way=True.")
            if not use_two_way and one_way_span is None:
                raise ValueError("one_way_span ('x' or 'y') is required for 3D one-way floor load distribution.")
        else:
            if tributary_width is None:
                raise ValueError("tributary_width (model length unit) is required for 2D floor load distribution.")

        created_cases: Dict[str, LoadCase] = {}
        self.snow_thermal_result = None
        self.snow_minimum_result = None
        self.roof_live_result = None

        # 1. Snow Load
        if snow_params is not None:
            ce, ct, norm_tc, r_stored, rc, t_res = snow_params
            self.snow_thermal_result = t_res
            min_snow = calculate_minimum_roof_snow_load(
                pg=float(ground_snow_load),
                units=active_units,
                ce=ce,
                ct=ct,
                risk_category=rc,
            )
            self.snow_minimum_result = min_snow
            pf = max(min_snow.pf_basic, min_snow.value)
            snow_case = apply_floor_load_to_frame(
                model=model,
                pressure=pf,
                tributary_width=tributary_width,
                one_way_span=one_way_span,
                two_way=use_two_way,
                target_case_id=snow_case_id,
                case_name="Snow Load (ASCE 7 Ch 7)",
                stories=[roof_story],
                direction=direction,
                load_type="snow",
            )
            snow_case.snow_record = SnowRecord(
                flat_roof_snow_load=pf,
                ground_snow_load=float(ground_snow_load),
                exposure_factor_ce=ce,
                thermal_factor_ct=ct,
                thermal_condition=norm_tc,
                roof_r_value=r_stored,
                risk_category=rc,
            )
            model.load_cases = [lc for lc in model.load_cases if lc.id != snow_case_id]
            model.load_cases.append(plan.merge(mark_generated(snow_case, "roof")))
            created_cases["snow"] = snow_case

        # 2. Roof Live Load
        if roof_live_load is not None and roof_live_load > 0.0:
            lr_pressure = float(roof_live_load)
            self.roof_live_result = RoofLiveLoadResult(value=lr_pressure, source="given")
        else:
            # Code minimum
            lr_pressure = calculate_roof_live_load(
                tributary_area=tributary_area if tributary_area is not None else 0.0,
                slope_rise_over_12=0.0,
                units=active_units,
            )
            if tributary_area is not None and tributary_area > 0.0:
                area_unit = f"{active_units.length}²"
                lr_source = f"Eq. 4.8-1 with A_t = {float(tributary_area):g} {area_unit}"
                self.roof_live_result = RoofLiveLoadResult(
                    value=float(lr_pressure),
                    source=lr_source,
                    tributary_area=float(tributary_area),
                )
            else:
                self.roof_live_result = RoofLiveLoadResult(
                    value=float(lr_pressure),
                    source="minimum (ASCE 7-22 §4.8.2)",
                )

        roof_live_case = apply_floor_load_to_frame(
            model=model,
            pressure=lr_pressure,
            tributary_width=tributary_width,
            one_way_span=one_way_span,
            two_way=use_two_way,
            target_case_id=roof_live_case_id,
            case_name="Roof Live Load (ASCE 7 Sec 4.5)",
            stories=[roof_story],
            direction=direction,
            load_type="roof_live",
        )
        model.load_cases = [lc for lc in model.load_cases if lc.id != roof_live_case_id]
        model.load_cases.append(plan.merge(mark_generated(roof_live_case, "roof")))
        created_cases["roof_live"] = roof_live_case

        return created_cases

    def distribute_area_loads(
        self,
        model_or_project: Union[StructuralModel, Project],
        target_case_id: Optional[str] = None,
        load_type_filter: Optional[str] = None,
        design_action: str = "moment",
        tolerance: float = 0.05,
        existing_loads: Optional[str] = None,
    ) -> int:
        """
        Distribute surface pressure from AreaLoads onto bounding beam elements.

        One-way panels emit uniform tributary strip line loads (``q * L / 2``) on beams
        perpendicular to ``span_direction_axis``. Two-way panels emit equivalent uniform line
        loads from 45-degree yield-line tributary regions (``design_action`` ``'moment'`` or
        ``'shear'``). Stores ``self.area_load_distribution`` (created and replaced pattern IDs).
        """
        model = self._unwrap_model(model_or_project)
        count, dist = distribute_area_loads_with_report(
            existing_loads=existing_loads,
            model=model,
            target_case_id=target_case_id,
            load_type_filter=load_type_filter,
            design_action=design_action,
            tolerance=tolerance,
        )
        self.deleted_loads = dist.deleted_loads
        self.area_load_distribution = dist
        return count

    def _story_weights_from_mass_source(
        self,
        model: StructuralModel,
        ms_res: MassSourceResult,
        elevations: List[float],
        *,
        base_elevation: Optional[float] = None,
    ) -> Dict[str, List[float]]:
        """Aggregate nodal seismic weights from ``ms_res`` onto ``elevations`` per horizontal
        direction (ASCE 7-22 §12.7.2, D4 Rule R1) using ``story_masses_for_elevations``.
        """
        return _story_weights_from_mass_source_impl(
            model, ms_res, elevations, self.get_units(model), base_elevation=base_elevation, messages=self.messages
        )

    def calculate_model_seismic_weight(
        self,
        model: StructuralModel,
        elevations: List[float],
        tolerance: float = 0.1,
        storage_live_cases: Optional[List[str]] = None,
        partition_cases: Optional[List[str]] = None,
        snow_cases: Optional[List[str]] = None,
        flat_roof_snow_pressure: Optional[float] = None,
        equipment_cases: Optional[List[str]] = None,
        include_general_live: bool = False,
        general_live_cases: Optional[List[str]] = None,
        general_live_factor: float = 0.0,
        base_elevation: Optional[float] = None,
    ) -> Dict[str, List[float]]:
        """
        Compute deterministic story seismic weights W_x per horizontal direction per ASCE 7-22
        Section 12.7.2 (D4 Rule R1) using the same seismic mass definition as
        ``create_asce7_mass_source`` and ``calculate_mass_source``.

        Returns ``{"X": [...], "Y": [...]}`` for 3D models and ``{"X": [...]}`` for 2D models.
        Mass lumped at the restrained base carries no seismic inertia force and is excluded from
        above-base story weights (unless ``base_elevation`` is itself included in ``elevations``).
        """
        is_2d = detect_model_dimensionality(model) == "2d"
        if not elevations:
            return {"X": []} if is_2d else {"X": [], "Y": []}

        active_units = self.get_units(model)
        base_elev_val = resolve_mass_base_elevation(
            model, base_elevation=base_elevation, messages=self.messages
        )

        asce7_ms = create_asce7_mass_source(
            model,
            storage_live_case_ids=storage_live_cases,
            partition_load_case_ids=partition_cases,
            snow_load_case_ids=snow_cases,
            flat_roof_snow_pressure=flat_roof_snow_pressure,
            equipment_case_ids=equipment_cases,
            include_general_live=include_general_live,
            general_live_case_ids=general_live_cases,
            general_live_factor=general_live_factor,
            include_element_mass=True,
            include_added_mass=True,
            units=active_units,
            messages=self.messages,
        )
        ms_res = calculate_mass_source(
            model,
            mass_source=asce7_ms,
            units=active_units,
            base_elevation=base_elev_val,
        )
        return self._story_weights_from_mass_source(
            model, ms_res, elevations, base_elevation=base_elev_val
        )

    def apply_lateral_seismic(
        self,
        model_or_project: Project,
        direction: str = "both",
        seismic_case_id: Optional[str] = None,
        stories: Optional[List[Story]] = None,
        base_elevation: Optional[float] = None,
        mass_source: Optional[Union[Any, str]] = None,
        story_weights: Optional[Union[List[float], Dict[str, List[float]]]] = None,
        custom_period: Optional[float] = None,
        distribution: str = "face",
        storage_live_cases: Optional[List[str]] = None,
        partition_cases: Optional[List[str]] = None,
        snow_cases: Optional[List[str]] = None,
        flat_roof_snow_pressure: Optional[float] = None,
        equipment_cases: Optional[List[str]] = None,
        include_accidental_torsion: bool = False,
        eccentricity_ratio: float = 0.05,
        ax_by_shift: Optional[Dict[Tuple[str, int], Dict[str, float]]] = None,
        existing_loads: Optional[str] = None,
    ) -> Tuple[Union[LoadCase, List[LoadCase]], Union[StoryForceResult, Dict[str, StoryForceResult]]]:
        """
        Apply ASCE 7-22 Equivalent Lateral Force (ELF) seismic loads to floor joints using ``Project.seismic_criteria``.

        Computes exact directional story seismic weights per ASCE 7-22 §12.7.2 (W_X and W_Y),
        base shear V = Cs * W (§12.8.1), and vertical distribution Fx (§12.8.3) independently for each
        requested horizontal direction using that direction's system in ``Project.seismic_criteria``.

        Parameters
        ----------
        model_or_project : Project
            Target Project with ``seismic_criteria`` set (bare ``StructuralModel`` is refused).
        direction : str, optional
            Seismic loading direction: ``'X'``, ``'Y'``, or ``'both'`` (default: ``'both'``).
        seismic_case_id : str, optional
            Target pattern ID (defaults to ``'EQ_X'`` / ``'EQ_Y'``).
        stories : List[Story], optional
            Named stories above base. Inferred automatically from geometry if None.
        base_elevation : float, optional
            Base datum elevation for ASCE 7-22 §12.8.3 ``h_x`` measurements.
        mass_source : MassSource, dict, or str, optional
            Mass source specification defining load multipliers and element self-mass.
        story_weights : List[float] or Dict[str, List[float]], optional
            Directly specified story seismic weights ``W_i``.
        custom_period : float, optional
            Calculated or modal fundamental period ``T`` (s), capped at ``Cu * Ta`` (§12.8.2).
        distribution : str, optional
            Horizontal distribution across floor nodes without rigid diaphragms: ``'face'`` or ``'uniform'``.
        storage_live_cases, partition_cases, snow_cases, flat_roof_snow_pressure, equipment_cases :
            ASCE 7-22 §12.7.2 mass-source load case IDs and flat roof snow pressure.
        include_accidental_torsion, eccentricity_ratio, ax_by_shift :
            ASCE 7-22 §12.8.4.2 / §12.8.4.3 accidental torsion options.
        """
        if not isinstance(model_or_project, Project):
            raise ValueError(
                "The seismic criteria are on the Project: pass a Project with seismic_criteria to "
                "apply_lateral_seismic (call set_seismic_criteria first)."
            )
        criteria = model_or_project.seismic_criteria
        if criteria is None:
            raise ValueError(
                "Project.seismic_criteria is not set; call set_seismic_criteria before generating ELF seismic loads "
                "(ASCE 7-22 §11.4, §12.2.1)."
            )
        if criteria.site is None:
            raise ValueError(
                "Project.seismic_criteria.site is not set (S_DS and S_D1 are required for ELF, ASCE 7-22 §11.4.4, "
                "§12.8.1.1); call set_seismic_criteria with sds and sd1."
            )
        model = self._unwrap_model(model_or_project)
        active_units = self.get_units(model_or_project)
        is_3d = detect_model_dimensionality(model) == "3d"
        dir_choice = direction.upper().strip()
        do_x = dir_choice in ("X", "BOTH")
        do_y = dir_choice in ("Y", "BOTH")
        if do_y and not is_3d:
            if dir_choice == "Y":
                raise ValueError(
                    "Y-direction lateral seismic load is not applicable to 2D models where Y is the vertical gravity axis."
                )
            do_y = False
        if not do_x and not do_y:
            raise ValueError(f"Invalid direction '{direction}'. Must be 'X', 'Y', or 'both'.")
        active_dirs: List[str] = (["X"] if do_x else []) + (["Y"] if do_y else [])

        self.messages = []
        params_by_dir = {d: seismic_parameters(criteria, d) for d in active_dirs}
        systems_by_dir = {d: criteria_system(criteria, d) for d in active_dirs}

        def _make_record(axis_dir: str, elf_dir: StoryForceResult) -> ElfRecord:
            sys_dir = systems_by_dir[axis_dir]
            return ElfRecord(
                direction=axis_dir.lower(),
                source="struct_load",
                method=int(elf_dir.method_used),
                r_factor=float(sys_dir.r_factor),
                omega_0=float(sys_dir.omega_0),
                cd=float(sys_dir.cd),
                period_used=float(elf_dir.t_used if elf_dir.t_used is not None else elf_dir.ta),
                cs_used=float(elf_dir.cs),
                seismic_weight=float(elf_dir.total_weight),
                base_shear=float(elf_dir.base_shear),
                criteria_hash=criteria_hash(criteria, axis_dir),
            )

        self.deleted_loads = {}
        cases_created, elf_by_dir = apply_elf_seismic_loads(
            model,
            params_by_dir,
            existing_loads=existing_loads, deleted_loads=self.deleted_loads,
            units=active_units,
            distribution=distribution,
            include_accidental_torsion=include_accidental_torsion,
            seismic_case_id=seismic_case_id,
            stories=stories,
            base_elevation=base_elevation,
            mass_source=mass_source,
            story_weights=story_weights,
            custom_period=custom_period,
            storage_live_cases=storage_live_cases,
            partition_cases=partition_cases,
            snow_cases=snow_cases,
            flat_roof_snow_pressure=flat_roof_snow_pressure,
            equipment_cases=equipment_cases,
            eccentricity_ratio=eccentricity_ratio,
            ax_by_shift=ax_by_shift,
            record_builder=_make_record,
            messages=self.messages,
        )
        if include_accidental_torsion:
            return cases_created, elf_by_dir if len(active_dirs) > 1 else elf_by_dir[active_dirs[0]]
        if len(cases_created) == 1:
            return cases_created[0], elf_by_dir[active_dirs[0]]
        return cases_created, elf_by_dir

    def apply_lateral_wind(
        self,
        model_or_project: Union[StructuralModel, Project],
        *,
        basic_wind_speed: float,
        tributary_width: float,
        topographic_factor_kzt: float,
        ground_elevation_factor_ke: float,
        exposure_category: str = "B",
        direction: str = "X",
        building_width: Optional[float] = None,
        wind_case_id: Optional[str] = None,
        stories: Optional[List[Story]] = None,
        base_elevation: Optional[float] = None,
        existing_loads: Optional[str] = None,
    ) -> Tuple[Union[LoadCase, List[LoadCase]], Union[StoryWindResult, Dict[str, StoryWindResult]]]:
        """
        Apply ASCE 7 wind lateral forces to the building frame.
        Supports directional wind ('X', 'Y', or 'both'). ``basic_wind_speed`` (the site's mapped V, in the unit of
        ``wind_speed_unit(units)``: m/s with SI lengths, mi/h otherwise), ``tributary_width`` (the loaded width of
        the frame, model length unit), ``topographic_factor_kzt`` (K_zt, §26.8.2), and ``ground_elevation_factor_ke``
        (K_e, §26.9) are required. L/B of the leeward wall C_p (Fig. 27.3-1) is computed per direction by
        ``wind_plan_dimensions``: from the node extents on 3D plans, or with ``building_width`` (required, normal to
        the frame's plane) on planar models; ``building_width`` is refused for 3D plans with extent in both horizontal
        directions.
        Returns the created pattern and its ``StoryWindResult`` for one direction, or the list of patterns and the
        results by direction (``{"X": ..., "Y": ...}``) for 'both' in 3D.
        ``wind_case_id`` names the target pattern (default ``'Wind_X'`` or ``'Wind_Y'``); with
        ``direction='both'`` it gets the suffixes ``'_X'`` and ``'_Y'``, as ``seismic_case_id`` does in
        ``apply_lateral_seismic``. An existing pattern with a target ID must be a wind pattern of the same
        direction. Other loads require existing_loads="add" or "replace".
        """
        model = self._unwrap_model(model_or_project)
        active_units = self.get_units(model_or_project)
        is_3d = detect_model_dimensionality(model) == "3d"
        v_axis = resolve_vertical_axis(model, is_3d=is_3d)

        self.messages = []
        base_elev = (
            float(base_elevation)
            if base_elevation is not None
            else resolve_base_elevation(model, messages=self.messages)
        )
        story_list = list(stories) if stories else self.detect_stories(model)
        if not story_list:
            raise ValueError(
                "No stories detected in model. Specify stories or ensure model geometry has defined floor levels."
            )
        elevations = [float(s.elevation) for s in story_list]

        story_heights = []
        prev_h = base_elev
        for elev in elevations:
            story_heights.append(elev - prev_h)
            prev_h = elev

        def direction_result(axis: str) -> StoryWindResult:
            length, width = wind_plan_dimensions(
                model, axis, vertical_axis=v_axis, building_width=building_width
            )
            params = WindParameters(
                basic_wind_speed=basic_wind_speed,
                kzt=topographic_factor_kzt,
                ke=ground_elevation_factor_ke,
                l_over_b=length / width,
                exposure_category=exposure_category,
            )
            result = calculate_wind_forces(
                stories=story_list,
                tributary_widths=[tributary_width] * len(elevations),
                story_heights=story_heights,
                params=params,
                base_elevation=base_elev,
                units=active_units,
            )
            result.plan_length, result.plan_width = length, width
            return result

        dir_choice = direction.upper().strip()
        if dir_choice not in ("X", "Y", "BOTH"):
            raise ValueError(f"Invalid direction {direction!r}. Must be 'X', 'Y', or 'both'.")
        if dir_choice == "Y" and not is_3d:
            raise ValueError("Y-direction wind load is not applicable to 2D models where Y is the vertical gravity axis.")
        do_x = dir_choice in ("X", "BOTH")
        do_y = dir_choice in ("Y", "BOTH") and is_3d
        if dir_choice == "BOTH" and is_3d:
            ext = horizontal_plan_extents(model, vertical_axis=v_axis)
            if ext and ext["x"] > 1e-9 and ext["y"] <= 1e-9:
                do_y = False
            elif ext and ext["y"] > 1e-9 and ext["x"] <= 1e-9:
                do_x = False
        case_id_by_dir = directional_case_ids(
            wind_case_id, "Wind", (["X"] if do_x else []) + (["Y"] if do_y else [])
        )
        plan = check_target_patterns(model, wind_targets(case_id_by_dir), ignore_case=False, existing_loads=existing_loads)
        self.deleted_loads = plan.deleted
        result_by_dir = {axis: direction_result(axis) for axis in case_id_by_dir}

        cases_created: List[LoadCase] = []

        if do_x:
            case_id = case_id_by_dir["X"]
            point_loads_x: List[PointLoad] = []
            for idx, elev in enumerate(elevations):
                fw = result_by_dir["X"].story_forces[idx + 1]
                floor_nodes = [
                    n for n in model.nodes
                    if abs((getattr(n, "z", 0.0) if v_axis == "z" else n.y) - elev) <= 0.1
                ]
                if not floor_nodes:
                    continue
                target_node = min(floor_nodes, key=lambda n: n.x)
                point_loads_x.append(PointLoad(node_id=target_node.id, fx=round(fw, 3)))

            case_x = LoadCase(
                id=case_id,
                name="Wind Load (ASCE 7 MWFRS - X)",
                load_type="wind",
                direction="X",
                point_loads=point_loads_x,
            )
            model.load_cases = [lc for lc in model.load_cases if lc.id != case_id]
            model.load_cases.append(plan.merge(mark_generated(case_x, "wind")))
            cases_created.append(case_x)

        if do_y:
            case_id = case_id_by_dir["Y"]
            point_loads_y: List[PointLoad] = []
            for idx, elev in enumerate(elevations):
                fw = result_by_dir["Y"].story_forces[idx + 1]
                floor_nodes = [
                    n for n in model.nodes
                    if abs((getattr(n, "z", 0.0) if v_axis == "z" else n.y) - elev) <= 0.1
                ]
                if not floor_nodes:
                    continue
                target_node = min(floor_nodes, key=lambda n: n.y)
                point_loads_y.append(PointLoad(node_id=target_node.id, fy=round(fw, 3)))

            case_y = LoadCase(
                id=case_id,
                name="Wind Load (ASCE 7 MWFRS - Y)",
                load_type="wind",
                direction="Y",
                point_loads=point_loads_y,
            )
            model.load_cases = [lc for lc in model.load_cases if lc.id != case_id]
            model.load_cases.append(plan.merge(mark_generated(case_y, "wind")))
            cases_created.append(case_y)

        if len(cases_created) == 1:
            return cases_created[0], next(iter(result_by_dir.values()))
        return cases_created, result_by_dir

    def check_lateral_targets(
        self,
        model_or_project: Union[StructuralModel, Project],
        *,
        direction: str,
        seismic_case_id: Optional[str],
        wind_case_id: Optional[str],
        include_accidental_torsion: bool,
        existing_loads: Optional[str] = None,
    ) -> None:
        """Check the seismic and wind target patterns of one request together, before either is applied.

        Uses the pattern IDs that ``apply_lateral_seismic`` and ``apply_lateral_wind`` would create for
        ``direction``, and raises ValueError when two of them coincide or one names an existing pattern
        of another load type.
        """
        model = self._unwrap_model(model_or_project)
        dir_choice = direction.upper().strip()
        is_3d = detect_model_dimensionality(model) == "3d"
        dirs = (["X"] if dir_choice in ("X", "BOTH") else []) + (
            ["Y"] if dir_choice in ("Y", "BOTH") and is_3d else []
        )
        if not dirs:
            return
        seismic_ids = directional_case_ids(seismic_case_id, "EQ", dirs)
        wind_ids = directional_case_ids(wind_case_id, "Wind", dirs)
        check_target_patterns(
            model, seismic_targets(seismic_ids, include_accidental_torsion) + wind_targets(wind_ids), ignore_case=False, existing_loads=existing_loads
        )

    @staticmethod
    def _seismic_combination_inputs(
        model_or_project: Union[StructuralModel, Project],
        active_dirs: List[str],
        include_overstrength: bool,
    ) -> Tuple[Optional[float], Dict[str, float], Optional[Dict[str, float]], Optional[str], Optional[str], Optional[str]]:
        """Read S_DS, per-direction rho and Omega_0, SDC, and E_v policy from Project.seismic_criteria."""
        if not isinstance(model_or_project, Project) or model_or_project.seismic_criteria is None:
            raise ValueError(
                "Seismic load cases require Project.seismic_criteria (ASCE 7-22 §12.3.4, §12.4.2); "
                "pass a Project after calling set_seismic_criteria."
            )
        sc = model_or_project.seismic_criteria
        rho_by_dir: Dict[str, float] = {}
        omega_by_dir: Optional[Dict[str, float]] = {} if include_overstrength else None
        for d in active_dirs:
            sys_d = criteria_system(sc, d)
            if sys_d.redundancy_factor is None:
                raise ValueError(
                    f"redundancy_factor (rho) for direction '{d}' on Project.seismic_criteria is missing "
                    "(ASCE 7-22 §12.3.4)."
                )
            rho_by_dir[d] = float(sys_d.redundancy_factor)
            if omega_by_dir is not None:
                if sys_d.omega_0 is None:
                    raise ValueError(
                        f"include_overstrength=True requires Omega_0 for direction '{d}' (ASCE 7-22 §12.4.3, "
                        "Table 12.2-1); no seismic force-resisting system is stated on Project.seismic_criteria."
                    )
                omega_by_dir[d] = float(sys_d.omega_0)
        sds_val = float(sc.site.sds) if sc.site is not None else None
        sdc_val = criteria_seismic_design_category(sc) if (sc.site is not None and sc.site.s1 is not None) else None
        vse = sc.vertical_seismic_effect
        _, ev_msg = _resolve_ev(sds_val, sdc_val, vse)
        return sds_val, rho_by_dir, omega_by_dir, sdc_val, vse, ev_msg

    def generate_combinations(
        self,
        model_or_project: Union[StructuralModel, Project],
        design_method: str = "LRFD",
        orthogonal_seismic: bool = True,
        include_overstrength: bool = False,
        reduce_live_in_seismic: bool = False,
        include_eccentric_seismic: Optional[bool] = None,
    ) -> List[LoadCombination]:
        """
        Detect present load cases on the model and generate standard ASCE 7 / ACI 318 combinations.
        Identifies Dead, Live, Roof Live, Snow, and multi-directional Wind / Seismic cases by their
        ``load_type``, whatever their IDs, and the direction of a wind or seismic case by its ``direction``
        ('x' or 'y'). Neither is guessed from the pattern ID or name: an untyped pattern, or a wind or seismic
        pattern without a horizontal direction, is refused. All dead-type cases ('dead' and 'super_dead')
        receive the dead-load factor. Seismic parameters (S_DS, per-direction rho and Omega_0, SDC, and
        vertical_seismic_effect) are read from ``Project.seismic_criteria`` per ASCE 7-22 Section 12.4.

        The new combinations carry ``generated_by='combinations'``. They replace the combinations of an
        earlier run and keep every other combination of the model; a new ID equal to a kept one (without
        letter case) is refused before the model changes. ``self.combination_merge`` holds the IDs created,
        replaced, and kept; ``self.messages`` reports the kept and replaced ones.
        """
        model = self._unwrap_model(model_or_project)
        self.messages = []
        self.combination_merge = None
        check_generated_combination_types(model)
        check_combination_patterns(model, need_directions=True)

        ordered_cases = list(model.load_cases)

        # Categorize load cases by their stated load type; record every omitted case in self.messages
        dead_ids: List[Any] = []
        fluid_ids: List[str] = []
        live_ids: List[Any] = []
        roof_live_id: Optional[Any] = None
        snow_id: Optional[Any] = None
        wind_x_id: Optional[Any] = None
        wind_y_id: Optional[Any] = None
        eq_x_id: Optional[Any] = None
        eq_y_id: Optional[Any] = None
        eq_x_ecc_ids: List[Any] = []
        eq_y_ecc_ids: List[Any] = []
        eq_x_ecc_by_sign: Dict[int, Any] = {}
        eq_y_ecc_by_sign: Dict[int, Any] = {}

        ecc_seismic_ids: List[Any] = []
        for lc in ordered_cases:
            if lc.load_type == "seismic":
                ecc_ratio = getattr(lc, "eccentricity_ratio", None)
                ecc_axis = getattr(lc, "eccentricity_axis", None)
                ecc_sign = getattr(lc, "eccentricity_sign", None)
                if (
                    ecc_ratio is not None
                    and ecc_ratio > 0.0
                    and ecc_axis in ("x", "y")
                    and ecc_sign in (1, -1)
                ):
                    ecc_seismic_ids.append(lc.id)

        if ecc_seismic_ids and include_eccentric_seismic is None:
            raise ValueError(
                f"Model contains eccentric seismic load case(s) {ecc_seismic_ids}; "
                "specify include_eccentric_seismic=True or False explicitly."
            )

        for lc in ordered_cases:
            cat = lc.load_type
            term = combination_term(lc)

            if term == "D":
                dead_ids.append(lc.id)
            elif term == "F":
                fluid_ids.append(str(lc.id))
            elif term == "L":
                live_ids.append(lc.id)
            elif term == "Lr":
                if roof_live_id is None:
                    roof_live_id = lc.id
                else:
                    self.messages.append(
                        f"Load case {lc.id!r} (type 'roof_live') was left out of the generated combinations: "
                        f"only one roof_live case is supported (already using {roof_live_id!r})."
                    )
            elif term == "S":
                if snow_id is None:
                    snow_id = lc.id
                else:
                    self.messages.append(
                        f"Load case {lc.id!r} (type 'snow') was left out of the generated combinations: "
                        f"only one snow case is supported (already using {snow_id!r})."
                    )
            elif term == "W":
                is_y = lateral_axis(lc) == "Y"
                if is_y:
                    if wind_y_id is None:
                        wind_y_id = lc.id
                    else:
                        self.messages.append(
                            f"Load case {lc.id!r} (type 'wind') was left out of the generated combinations: "
                            f"only one wind case per direction is supported (already using {wind_y_id!r} for Y)."
                        )
                else:
                    if wind_x_id is None:
                        wind_x_id = lc.id
                    else:
                        self.messages.append(
                            f"Load case {lc.id!r} (type 'wind') was left out of the generated combinations: "
                            f"only one wind case per direction is supported (already using {wind_x_id!r} for X)."
                        )
            elif term == "E":
                ecc_ratio = getattr(lc, "eccentricity_ratio", None)
                ecc_axis = getattr(lc, "eccentricity_axis", None)
                ecc_sign = getattr(lc, "eccentricity_sign", None)
                has_ecc = (
                    ecc_ratio is not None
                    and ecc_ratio > 0.0
                    and ecc_axis in ("x", "y")
                    and ecc_sign in (1, -1)
                )
                is_y = lateral_axis(lc) == "Y"

                if has_ecc:
                    if include_eccentric_seismic is False:
                        self.messages.append(
                            f"Eccentric seismic load case {lc.id!r} was left out of the generated combinations "
                            f"because include_eccentric_seismic=False."
                        )
                        continue
                    s_sign = int(ecc_sign)
                    if is_y:
                        if s_sign not in eq_y_ecc_by_sign:
                            eq_y_ecc_by_sign[s_sign] = lc.id
                            eq_y_ecc_ids.append(lc.id)
                        else:
                            self.messages.append(
                                f"Eccentric load case {lc.id!r} was left out of the generated combinations: "
                                f"sign {s_sign:+d} for Y seismic already uses {eq_y_ecc_by_sign[s_sign]!r}."
                            )
                    else:
                        if s_sign not in eq_x_ecc_by_sign:
                            eq_x_ecc_by_sign[s_sign] = lc.id
                            eq_x_ecc_ids.append(lc.id)
                        else:
                            self.messages.append(
                                f"Eccentric load case {lc.id!r} was left out of the generated combinations: "
                                f"sign {s_sign:+d} for X seismic already uses {eq_x_ecc_by_sign[s_sign]!r}."
                            )
                else:
                    if is_y:
                        if eq_y_id is None:
                            eq_y_id = lc.id
                        else:
                            self.messages.append(
                                f"Load case {lc.id!r} (type 'seismic') was left out of the generated combinations: "
                                f"only one seismic case per direction is supported (already using {eq_y_id!r} for Y)."
                            )
                    else:
                        if eq_x_id is None:
                            eq_x_id = lc.id
                        else:
                            self.messages.append(
                                f"Load case {lc.id!r} (type 'seismic') was left out of the generated combinations: "
                                f"only one seismic case per direction is supported (already using {eq_x_id!r} for X)."
                            )
            elif cat == "partition":
                self.messages.append(
                    f"Pattern {lc.id!r} (partition): mass only (ASCE 7-22 §12.7.2); "
                    "the §4.3.2 partition allowance belongs in the live load."
                )
            else:
                self.messages.append(
                    f"Load case {lc.id!r} (type {cat!r}) was left out of the generated combinations: "
                    f"ASCE 7-22 §2.3/§2.4 combination generation does not include load type {cat!r}; "
                    f"assign its load_type or add it to combinations explicitly."
                )

        if not dead_ids:
            raise ValueError(
                "Dead load case not found. ASCE 7 / ACI 318 combinations require at least one load pattern of "
                "load_type 'dead' or 'super_dead'."
            )

        # Detect design-level horizontal ResponseSpectrumAnalysis cases in model.analysis_cases
        load_case_id_strs = {str(lc.id) for lc in ordered_cases}
        rsa_x_id: Optional[str] = None
        rsa_y_id: Optional[str] = None
        for ac in getattr(model, "analysis_cases", None) or []:
            if getattr(ac, "type", None) != "response_spectrum" or not getattr(ac, "design_level", False):
                continue
            ac_dir = str(getattr(ac, "direction", "")).strip().upper()
            if ac_dir not in ("X", "Y"):
                continue
            ac_id = str(ac.id)
            if ac_id in load_case_id_strs:
                raise ValueError(
                    f"ResponseSpectrumAnalysis {ac_id!r} shares its ID with a static load pattern; "
                    "rename one before generating load combinations."
                )
            if ac_dir == "Y":
                if rsa_y_id is None:
                    rsa_y_id = ac_id
                else:
                    self.messages.append(
                        f"Design-level ResponseSpectrumAnalysis {ac_id!r} (direction 'Y') was left out of the "
                        f"generated combinations: only one RSA case per direction is supported (already using {rsa_y_id!r})."
                    )
            else:
                if rsa_x_id is None:
                    rsa_x_id = ac_id
                else:
                    self.messages.append(
                        f"Design-level ResponseSpectrumAnalysis {ac_id!r} (direction 'X') was left out of the "
                        f"generated combinations: only one RSA case per direction is supported (already using {rsa_x_id!r})."
                    )

        use_ecc_x = eq_x_ecc_ids if include_eccentric_seismic else []
        use_ecc_y = eq_y_ecc_ids if include_eccentric_seismic else []
        active_dirs = sorted(
            ({d for d, present in (("x", eq_x_id is not None or use_ecc_x or rsa_x_id is not None),
                                    ("y", eq_y_id is not None or use_ecc_y or rsa_y_id is not None)) if present})
        )
        sds_val: Optional[float] = None
        rho_val: Optional[Dict[str, float]] = None
        omega_val: Optional[Dict[str, float]] = None
        sdc_val: Optional[str] = None
        vse_val: Optional[str] = None
        if active_dirs:
            sds_val, rho_val, omega_val, sdc_val, vse_val, ev_msg = self._seismic_combination_inputs(
                model_or_project, active_dirs, include_overstrength
            )
            if ev_msg is not None:
                self.messages.append(ev_msg)

        combs = generate_asce7_combinations(
            dead_case_id=dead_ids,
            fluid_case_ids=fluid_ids,
            live_case_id=live_ids if live_ids else None,
            wind_case_id=wind_x_id,
            wind_y_case_id=wind_y_id,
            seismic_case_id=eq_x_id,
            seismic_y_case_id=eq_y_id,
            roof_live_case_id=roof_live_id,
            snow_case_id=snow_id,
            orthogonal_combinations=orthogonal_seismic,
            design_method=design_method,
            sds=sds_val,
            rho=rho_val,
            include_overstrength=include_overstrength,
            omega_0=omega_val,
            seismic_design_category=sdc_val,
            reduce_live_in_seismic=reduce_live_in_seismic,
            seismic_x_eccentric_ids=use_ecc_x or None,
            seismic_y_eccentric_ids=use_ecc_y or None,
            vertical_seismic_effect=vse_val,
        )

        if rsa_x_id is not None or rsa_y_id is not None:
            rsa_combs = generate_asce7_seismic_combinations(
                dead_case_id=dead_ids,
                fluid_case_ids=fluid_ids,
                live_case_id=live_ids if live_ids else None,
                seismic_case_id=rsa_x_id,
                seismic_y_case_id=rsa_y_id,
                snow_case_id=snow_id,
                orthogonal_combinations=orthogonal_seismic,
                design_method=design_method,
                sds=sds_val,
                rho=rho_val,
                include_overstrength=include_overstrength,
                omega_0=omega_val,
                seismic_design_category=sdc_val,
                reduce_live_in_seismic=reduce_live_in_seismic,
                vertical_seismic_effect=vse_val,
            )
            existing_ids = {str(c.id).lower(): str(c.id) for c in combs}
            for rc in rsa_combs:
                if str(rc.id).lower() in existing_ids:
                    raise ValueError(
                        f"Generated RSA combination ID {rc.id!r} collides with static/ELF combination ID "
                        f"{existing_ids[str(rc.id).lower()]!r}."
                    )
                existing_ids[str(rc.id).lower()] = str(rc.id)
                combs.append(rc)

        if design_method.upper() == "LRFD":
            lrfd_strength = [
                c for c in combs
                if c.kind == "strength" and c.method == "LRFD" and c.combination_type == "linear_add"
            ]
            if lrfd_strength:
                env_id = STRENGTH_ENVELOPE_ID
                existing_ids = {str(c.id).lower(): str(c.id) for c in combs}
                if env_id.lower() in existing_ids:
                    raise ValueError(
                        f"Generated envelope combination ID {env_id!r} collides with combination ID "
                        f"{existing_ids[env_id.lower()]!r}."
                    )
                combs.append(
                    LoadCombination(
                        id=env_id,
                        name="Strength Envelope (LRFD)",
                        combination_type="envelope",
                        factors=[LoadCaseFactor(load_case_id=c.id, factor=1.0) for c in lrfd_strength],
                        kind="strength",
                        method="LRFD",
                        generated_by=COMBINATION_GENERATOR,
                    )
                )

        self.combination_merge = merge_generated_combinations(model, combs)
        self.messages.extend(merge_messages(self.combination_merge))
        return combs

    @staticmethod
    def detect_stories(
        model: StructuralModel,
        tolerance: float = 0.05,
        *,
        messages: Optional[List[str]] = None,
    ) -> List[Story]:
        """
        Inspect model nodes and horizontal beams to identify named floor stories above base.
        """
        return detect_stories(model, tolerance=tolerance, messages=messages)
