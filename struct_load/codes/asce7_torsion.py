"""
ASCE 7-22 §12.8.4 accidental torsion, §12.3.2.1.1 torsional irregularity (TIR),
§12.8.4.3 torsional amplification (Ax), §12.8.6.5 edge story drift, and §12.3.4.2
redundancy checks for 3D buildings with rigid diaphragms.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import AbstractSet, Dict, List, Literal, Mapping, Optional, Sequence, Tuple, Union

from struct_core import (
    AnalysisResult,
    Diaphragm,
    ElfRecord,
    LoadCase,
    Node,
    PointLoad,
    Project,
    ResponseSpectrumAnalysis,
    Story,
    StoryTorsionSummary,
    StructuralModel,
    TorsionCaseEvaluation,
    TorsionFinding,
    TorsionalIrregularityReport,
    node_elevation,
    rsa_accidental_torsion_errors,
)

from .asce7_seismic import (
    calculate_accidental_torsion,
    evaluate_tir_from_edges,
    evaluate_torsional_amplification_from_edges,
)
from .asce7_seismic_criteria import seismic_design_category as criteria_seismic_design_category
from ..engine.geometry import (
    detect_model_dimensionality,
    get_beam_elevation,
    is_horizontal_beam,
    resolve_base_elevation,
)


def _unwrap_project(
    model_or_project: Union[StructuralModel, Project],
) -> Tuple[StructuralModel, Optional[Project]]:
    if isinstance(model_or_project, Project):
        return model_or_project.model, model_or_project
    return model_or_project, None


def _parse_horizontal_direction(direction: Optional[str]) -> Tuple[Literal["x", "y"], float]:
    """Return ``(axis, sign)`` as ``('x'|'y', +1.0|-1.0)`` from a horizontal direction string."""
    if direction is None:
        raise ValueError("Horizontal seismic LoadCase.direction must be specified (e.g. 'x', '-x', 'y', '-y').")
    raw = str(direction).strip().lower()
    if not raw:
        raise ValueError("Horizontal seismic LoadCase.direction cannot be blank.")
    sign = -1.0 if raw.startswith("-") else 1.0
    axis = raw.lstrip("+-").strip()
    if axis == "z":
        raise ValueError("ASCE 7-22 accidental torsion applies only to horizontal ('x' or 'y') seismic directions.")
    if axis not in ("x", "y"):
        raise ValueError(f"Unrecognized horizontal seismic direction {direction!r}; expected 'x', '-x', 'y', or '-y'.")
    return axis, sign  # type: ignore[return-value]


def _diaphragm_z_levels(model: StructuralModel) -> List[Tuple[Diaphragm, float]]:
    """Return rigid Z-diaphragms ``[(diaphragm, z_elevation)]`` ordered bottom-to-top."""
    nodes_map = {n.id: n for n in (model.nodes or [])}
    out: List[Tuple[Diaphragm, float]] = []
    for d in getattr(model, "diaphragms", None) or []:
        if getattr(d, "axis", "Z") != "Z":
            continue
        zs = [float(node_elevation(model, nodes_map[nid])) for nid in d.node_ids if nid in nodes_map]
        if len(zs) < 2:
            raise ValueError(
                f"Rigid diaphragm {d.id!r} references fewer than 2 valid nodes in the model."
            )
        z_avg = sum(zs) / len(zs)
        out.append((d, z_avg))
    out.sort(key=lambda item: item[1])
    return out


def diaphragm_perpendicular_dimension(
    diaphragm: Diaphragm,
    nodes_map: Mapping[str, Node],
    force_axis: Literal["x", "y"],
) -> Tuple[float, Literal["joint_extents", "diaphragm_override"]]:
    """
    Determine building/diaphragm plan dimension perpendicular to the applied seismic force (ASCE 7-22 §12.8.4.2.2).

    Uses ``diaphragm.dimension_y`` (for X forces) or ``diaphragm.dimension_x`` (for Y forces)
    when explicitly set; otherwise computes ``max(coord) - min(coord)`` across diaphragm joints.
    """
    if force_axis not in ("x", "y"):
        raise ValueError(f"force_axis must be 'x' or 'y', got {force_axis!r}.")
    if force_axis == "x":
        if diaphragm.dimension_y is not None:
            return float(diaphragm.dimension_y), "diaphragm_override"
        coords = [float(nodes_map[nid].y) for nid in diaphragm.node_ids if nid in nodes_map]
    else:
        if diaphragm.dimension_x is not None:
            return float(diaphragm.dimension_x), "diaphragm_override"
        coords = [float(nodes_map[nid].x) for nid in diaphragm.node_ids if nid in nodes_map]

    if len(coords) < 2:
        raise ValueError(
            f"Diaphragm {diaphragm.id!r} needs at least 2 valid nodes to compute perpendicular dimension."
        )
    dim = max(coords) - min(coords)
    if dim <= 0.0:
        perp_axis = "y" if force_axis == "x" else "x"
        raise ValueError(
            f"Diaphragm {diaphragm.id!r} has zero span along perpendicular axis '{perp_axis}'; "
            f"set diaphragm.dimension_{perp_axis} explicitly if the slab has a nonzero plan width."
        )
    return float(dim), "joint_extents"


def _resolve_story_name(
    elev: float,
    stories: Sequence[Story],
    diaphragm: Diaphragm,
    elev_tol: float,
) -> str:
    for st in stories:
        if abs(float(st.elevation) - elev) <= elev_tol:
            return str(st.name)
    return diaphragm.name or diaphragm.id


def _canonical_eccentric_id(base_case_id: str, shift_axis: Literal["x", "y"], shift_sign: Literal[1, -1]) -> str:
    tag = f"{'POS' if shift_sign == 1 else 'NEG'}{shift_axis.upper()}"
    return f"{base_case_id}_ECC_{tag}"


def build_eccentric_seismic_case(
    model_or_project: Union[StructuralModel, Project],
    base_case: LoadCase,
    shift_sign: Literal[1, -1],
    *,
    eccentricity_ratio: float = 0.05,
    ax_by_diaphragm: Optional[Mapping[str, float]] = None,
    case_id: Optional[str] = None,
    name: Optional[str] = None,
) -> LoadCase:
    """
    Construct an ASCE 7-22 §12.8.4.2 eccentric ELF seismic LoadCase from a centered horizontal case.

    The accidental torsional moment at each rigid Z-diaphragm is added about +Z at a diaphragm node
    using the right-hand rule for displacing the center of mass along the perpendicular axis:
    - Force along X, COM displaced by ``shift_sign * e_y`` along Y -> ``Mz = -shift_sign * e_y * Fx``
    - Force along Y, COM displaced by ``shift_sign * e_x`` along X -> ``Mz = +shift_sign * e_x * Fy``
    where ``e = Ax * eccentricity_ratio * B_perp``. ``LoadCase.eccentricity_ratio`` stores the
    unamplified ratio per §12.8.4.2.2 item 2.
    """
    model, _ = _unwrap_project(model_or_project)
    if shift_sign not in (1, -1):
        raise ValueError(f"shift_sign must be +1 or -1, got {shift_sign!r}.")
    if not math.isfinite(eccentricity_ratio) or eccentricity_ratio <= 0.0:
        raise ValueError(f"eccentricity_ratio must be finite and > 0, got {eccentricity_ratio!r}.")
    if eccentricity_ratio > 0.15:
        raise ValueError(
            f"eccentricity_ratio must be <= 0.15 (0.05 times the ASCE 7-22 §12.8.4.3 Ax limit of 3.0); "
            f"enter 5% as 0.05, got {eccentricity_ratio!r}."
        )
    if base_case.eccentricity_ratio is not None and base_case.eccentricity_ratio > 0.0:
        raise ValueError(
            f"Base load case {base_case.id!r} already defines accidental eccentricity "
            f"(eccentricity_ratio={base_case.eccentricity_ratio!r}); pass the centered seismic case."
        )

    is_3d = detect_model_dimensionality(model) == "3d"
    z_diaphs = _diaphragm_z_levels(model)
    if not is_3d or not z_diaphs:
        raise ValueError(
            "Cannot build eccentric accidental-torsion load cases: ASCE 7-22 §12.8.4.2.1 requires a 3D model "
            "with rigid Z-diaphragm objects (unless diaphragms are explicitly declared flexible per §12.3.1.1)."
        )

    if ax_by_diaphragm is not None:
        missing_diaphs = [d.id for d, _ in z_diaphs if d.id not in ax_by_diaphragm]
        if missing_diaphs:
            raise ValueError(
                f"ax_by_diaphragm is missing rigid Z-diaphragm ID(s): {missing_diaphs}."
            )

    force_axis, dir_sign = _parse_horizontal_direction(base_case.direction)
    shift_axis: Literal["x", "y"] = "y" if force_axis == "x" else "x"
    nodes_map = {n.id: n for n in (model.nodes or [])}

    point_loads: List[PointLoad] = [pl.model_copy(deep=True) for pl in (base_case.point_loads or [])]
    applied_ax: Dict[str, float] = {}

    for diaph, _z_d in z_diaphs:
        d_nids = set(diaph.node_ids)
        b_perp, _source = diaphragm_perpendicular_dimension(diaph, nodes_map, force_axis)
        ax_val = 1.0 if ax_by_diaphragm is None else float(ax_by_diaphragm[diaph.id])
        if not math.isfinite(ax_val) or ax_val < 1.0 or ax_val > 3.0:
            raise ValueError(
                f"Ax for diaphragm {diaph.id!r} must satisfy 1.0 <= Ax <= 3.0 per ASCE 7-22 §12.8.4.3, got {ax_val!r}."
            )
        applied_ax[diaph.id] = ax_val

        f_story = sum(
            float(pl.fx if force_axis == "x" else pl.fy)
            for pl in point_loads
            if pl.node_id in d_nids
        )
        if abs(f_story) > 1e-12 and f_story * dir_sign < 0.0:
            raise ValueError(
                f"Base load case {base_case.id!r} specifies direction {base_case.direction!r}, but diaphragm "
                f"{diaph.id!r} has resultant lateral force {f_story!r} in the opposite sense."
            )
        if abs(f_story) <= 1e-15:
            continue

        m_ta_mag = calculate_accidental_torsion(
            abs(f_story),
            b_perp,
            ax=ax_val,
            eccentricity_ratio=float(eccentricity_ratio),
        )
        f_sign = 1.0 if f_story > 0.0 else -1.0
        # For X force (+fx) and +Y shift: (+j) x (+i) = -k -> negative mz
        # For Y force (+fy) and +X shift: (+i) x (+j) = +k -> positive mz
        orient = -1.0 if force_axis == "x" else 1.0
        mz = orient * float(shift_sign) * f_sign * m_ta_mag

        anchor_nid = next((nid for nid in diaph.node_ids if nid in nodes_map), None)
        if anchor_nid is None:
            raise ValueError(f"Diaphragm {diaph.id!r} has no valid node IDs in the model.")
        point_loads.append(PointLoad(node_id=anchor_nid, mz=mz))

    target_id = case_id or _canonical_eccentric_id(base_case.id, shift_axis, shift_sign)
    sign_txt = f"+{shift_axis.upper()}" if shift_sign == 1 else f"-{shift_axis.upper()}"
    target_name = name or (
        f"Seismic Load (ASCE 7 ELF - {force_axis.upper()}, COM shift {sign_txt} {eccentricity_ratio * 100.0:.2g}%)"
    )

    if base_case.elf_record is not None:
        # The generation inputs stay on the centered pattern: an eccentric pattern is rebuilt from it
        elf_rec: Optional[ElfRecord] = base_case.elf_record.model_copy(
            update={"base_case_id": str(base_case.id), "ax_by_diaphragm": dict(applied_ax), "inputs": None}
        )
    else:
        elf_rec = ElfRecord(
            direction=force_axis,
            source="struct_load",
            base_case_id=str(base_case.id),
            ax_by_diaphragm=dict(applied_ax),
        )

    return LoadCase(
        id=target_id,
        name=target_name,
        load_type="seismic",
        direction=base_case.direction,
        eccentricity_axis=shift_axis,
        eccentricity_sign=shift_sign,
        eccentricity_ratio=float(eccentricity_ratio),
        point_loads=point_loads,
        element_loads=[el.model_copy(deep=True) for el in (base_case.element_loads or [])],
        element_point_loads=[epl.model_copy(deep=True) for epl in (base_case.element_point_loads or [])],
        self_weight_multiplier=base_case.self_weight_multiplier,
        auto_load=base_case.auto_load or "ASCE 7-22",
        elf_record=elf_rec,
    )


def build_eccentric_seismic_cases(
    model_or_project: Union[StructuralModel, Project],
    base_cases: Sequence[LoadCase],
    *,
    eccentricity_ratio: float = 0.05,
    ax_by_case_and_diaphragm: Optional[Mapping[Tuple[Literal["x", "y"], Literal[1, -1]], Mapping[str, float]]] = None,
) -> List[LoadCase]:
    """Generate ``+shift`` and ``-shift`` eccentric LoadCases for each centered horizontal seismic LoadCase."""
    axes = [_parse_horizontal_direction(base.direction)[0] for base in base_cases]
    if ax_by_case_and_diaphragm is not None:
        required_keys = [(ax, s) for ax in axes for s in (1, -1)]
        missing_keys = [k for k in required_keys if k not in ax_by_case_and_diaphragm]
        if missing_keys:
            raise ValueError(
                f"ax_by_case_and_diaphragm is missing (direction, shift_sign) key(s): {missing_keys}."
            )

    out: List[LoadCase] = []
    for base, axis in zip(base_cases, axes):
        for shift_sign in (1, -1):
            ax_map = None if ax_by_case_and_diaphragm is None else ax_by_case_and_diaphragm[(axis, shift_sign)]
            out.append(
                build_eccentric_seismic_case(
                    model_or_project,
                    base,
                    shift_sign,
                    eccentricity_ratio=eccentricity_ratio,
                    ax_by_diaphragm=ax_map,
                )
            )
    return out


def extract_ax_by_shift(
    report: TorsionalIrregularityReport,
) -> Dict[Tuple[Literal["x", "y"], Literal[1, -1]], Dict[str, float]]:
    """Extract per-diaphragm ``Ax`` factors keyed by ``(direction, shift_sign)`` for D2 load regeneration."""
    out: Dict[Tuple[Literal["x", "y"], Literal[1, -1]], Dict[str, float]] = {}
    for ev in report.evaluations:
        out.setdefault((ev.direction, ev.shift_sign), {})[ev.diaphragm_id] = float(ev.ax)
    return out


def _cross2d(o: Tuple[float, float], a: Tuple[float, float], b: Tuple[float, float]) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _point_to_segment_dist(
    px: float, py: float, ax: float, ay: float, bx: float, by: float
) -> float:
    dx, dy = bx - ax, by - ay
    len_sq = dx * dx + dy * dy
    if len_sq <= 0.0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / len_sq))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _point_in_xy_footprint(
    x: float,
    y: float,
    points: Sequence[Tuple[float, float]],
    xy_tol: float,
) -> bool:
    """Return True if 2D plan point ``(x, y)`` lies inside or on the convex hull of ``points``."""
    if not points:
        return False
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    scale = max(max(xs) - min(xs), max(ys) - min(ys))
    tol = 1e-4 * scale if scale > 0.0 else xy_tol

    sorted_pts = sorted(points)
    unique: List[Tuple[float, float]] = []
    for p in sorted_pts:
        if not unique or math.hypot(p[0] - unique[-1][0], p[1] - unique[-1][1]) > 1e-9 * (scale if scale > 0.0 else xy_tol):
            unique.append(p)

    if len(unique) == 1:
        return math.hypot(x - unique[0][0], y - unique[0][1]) <= tol
    if len(unique) == 2:
        return _point_to_segment_dist(x, y, unique[0][0], unique[0][1], unique[1][0], unique[1][1]) <= tol

    lower: List[Tuple[float, float]] = []
    for p in unique:
        while len(lower) >= 2 and _cross2d(lower[-2], lower[-1], p) <= 1e-12 * scale * scale:
            lower.pop()
        lower.append(p)
    upper: List[Tuple[float, float]] = []
    for p in reversed(unique):
        while len(upper) >= 2 and _cross2d(upper[-2], upper[-1], p) <= 1e-12 * scale * scale:
            upper.pop()
        upper.append(p)
    hull = lower[:-1] + upper[:-1]

    if len(hull) < 3:
        for i in range(len(unique) - 1):
            if _point_to_segment_dist(x, y, unique[i][0], unique[i][1], unique[i + 1][0], unique[i + 1][1]) <= tol:
                return True
        return False

    n_h = len(hull)
    for i in range(n_h):
        a = hull[i]
        b = hull[(i + 1) % n_h]
        if _point_to_segment_dist(x, y, a[0], a[1], b[0], b[1]) <= tol:
            return True
    for i in range(n_h):
        a = hull[i]
        b = hull[(i + 1) % n_h]
        edge_len = math.hypot(b[0] - a[0], b[1] - a[1])
        if _cross2d(a, b, (x, y)) < -tol * edge_len:
            return False
    return True


def _diaphragm_displacement_field_and_edges(
    diaphragm: Diaphragm,
    nodes_map: Mapping[str, Node],
    result: AnalysisResult,
    force_axis: Literal["x", "y"],
) -> Tuple[float, float, float, float, List[Node], List[Node]]:
    """
    Evaluate extreme edge coordinates, rigid-diaphragm linear displacement parameters,
    and the diaphragm nodes on the min/max perpendicular edges.

    For a rigid Z-diaphragm:
    ``u(perp) = u_min + slope * (perp - perp_min)``.
    """
    pts: List[Tuple[Node, float, float]] = []
    for nid in diaphragm.node_ids:
        nd = nodes_map.get(nid)
        nr = result.node_results.get(nid)
        if nd is None or nr is None:
            continue
        perp = float(nd.y if force_axis == "x" else nd.x)
        disp = float(nr.displacement.ux if force_axis == "x" else nr.displacement.uy)
        pts.append((nd, perp, disp))

    if len(pts) < 2:
        raise ValueError(
            f"AnalysisResult {result.analysis_case_id!r} is missing nodal displacements for diaphragm {diaphragm.id!r}."
        )

    perp_vals = [p[1] for p in pts]
    perp_min = min(perp_vals)
    perp_max = max(perp_vals)
    span = perp_max - perp_min
    if span <= 0.0:
        u_avg = sum(d for _nd, _p, d in pts) / len(pts)
        nodes_all = [nd for nd, _p, _d in pts]
        return perp_min, perp_max, u_avg, 0.0, nodes_all, nodes_all

    tol = 1e-6 * span
    min_entries = [(nd, d) for nd, p, d in pts if abs(p - perp_min) <= tol]
    max_entries = [(nd, d) for nd, p, d in pts if abs(p - perp_max) <= tol]
    u_min = sum(d for _nd, d in min_entries) / len(min_entries)
    u_max = sum(d for _nd, d in max_entries) / len(max_entries)
    slope = (u_max - u_min) / span
    return (
        perp_min,
        perp_max,
        u_min,
        slope,
        [nd for nd, _d in min_entries],
        [nd for nd, _d in max_entries],
    )


def _eval_field(perp: float, perp_min: float, u_min: float, slope: float) -> float:
    return u_min + slope * (perp - perp_min)


def _resolve_torsion_story_levels(
    model: StructuralModel,
    z_diaphs: Sequence[Tuple[Diaphragm, float]],
    nodes_map: Mapping[Union[int, str], Node],
    base_z: float,
    init_tol: float,
) -> Tuple[List[Story], List[float], bool]:
    """
    Resolve elevated story levels for ASCE 7-22 §12.8.6.5 drifts and TIR without ever
    falling back to bare node elevations.

    Uses ``model.stories`` when defined; otherwise uses rigid Z-diaphragm elevations
    together with horizontal-beam levels from ``is_horizontal_beam`` / ``get_beam_elevation``.
    """
    explicit_stories = getattr(model, "stories", None)
    if explicit_stories:
        named_stories = sorted(list(explicit_stories), key=lambda s: float(s.elevation))
        raw_elevs = [float(s.elevation) for s in named_stories if float(s.elevation) > base_z + init_tol]
        story_elevs: List[float] = []
        for ev in sorted(raw_elevs):
            if not story_elevs or abs(ev - story_elevs[-1]) > init_tol:
                story_elevs.append(ev)
        return named_stories, story_elevs, True

    raw_elevs = [float(z_d) for _d, z_d in z_diaphs if float(z_d) > base_z + init_tol]
    for elem in getattr(model, "elements", None) or []:
        elem_type = str(getattr(elem, "type", "")).lower()
        if elem_type not in ("beam", "frame", ""):
            continue
        if is_horizontal_beam(elem, nodes_map, is_3d=True, tolerance=init_tol, vertical_axis="z"):
            elev = float(get_beam_elevation(elem, nodes_map, is_3d=True, vertical_axis="z"))
            if elev > base_z + init_tol:
                raw_elevs.append(elev)

    story_elevs = []
    for ev in sorted(raw_elevs):
        if not story_elevs or abs(ev - story_elevs[-1]) > init_tol:
            story_elevs.append(ev)
    return [], story_elevs, False


def _collect_undiaphragmed_story_levels(
    model: StructuralModel,
    z_diaphs: Sequence[Tuple[Diaphragm, float]],
    story_elevs: Sequence[float],
    elev_tol: float,
) -> List[Tuple[float, List[Node]]]:
    """
    Collect elevated story levels (from ``_resolve_torsion_story_levels``) that have no Z-diaphragm within ``elev_tol``.
    Bare non-story intermediate joints are never treated as story levels per ASCE 7-22 §11.2 / §12.8.6.5.
    """
    diaph_zs = [z_d for _, z_d in z_diaphs]
    out: List[Tuple[float, List[Node]]] = []
    for z_s in story_elevs:
        if any(abs(z_d - z_s) <= elev_tol for z_d in diaph_zs):
            continue
        lvl_nodes = [
            n for n in (model.nodes or []) if abs(float(node_elevation(model, n)) - z_s) <= elev_tol
        ]
        if lvl_nodes:
            out.append((z_s, lvl_nodes))
    return out


def _is_story_or_base_elevation(
    z_val: float,
    base_z: float,
    story_elevs: Sequence[float],
    elev_tol: float,
) -> bool:
    if abs(z_val - base_z) <= elev_tol:
        return True
    return any(abs(z_val - z_s) <= elev_tol for z_s in story_elevs)


def _resolve_edge_drift(
    edge_nodes: Sequence[Node],
    perp_coord: float,
    u_top_field: float,
    diaph: Diaphragm,
    z_d: float,
    z_diaphs: Sequence[Tuple[Diaphragm, float]],
    diaph_fields: Mapping[str, Tuple[float, float, float, float]],
    diaph_footprints: Mapping[str, List[Tuple[float, float]]],
    story_elevs: Sequence[float],
    undiaph_story_levels: Sequence[Tuple[float, List[Node]]],
    has_explicit_stories: bool,
    lateral_loaded_node_ids: AbstractSet[Union[int, str]],
    load_case_id: str,
    model: StructuralModel,
    fixed_base_axes: Mapping[Union[int, str], Tuple[bool, bool]],
    result: AnalysisResult,
    force_axis: Literal["x", "y"],
    dir_sign: float,
    base_z: float,
    elev_tol: float,
    xy_tol: float,
) -> float:
    """
    Compute oriented story drift ``Delta = u_top - u_lower`` for vertically aligned points
    at the top and bottom of the story along an extreme edge of ``diaph`` per ASCE 7-22 §12.8.6.5
    and §11.2.
    """
    all_nodes = model.nodes or []
    oriented_drifts: List[float] = []

    for top_node in edge_nodes:
        x_e, y_e = float(top_node.x), float(top_node.y)
        nr_top = result.node_results.get(top_node.id)
        u_top = (
            float(nr_top.displacement.ux if force_axis == "x" else nr_top.displacement.uy)
            if nr_top is not None
            else u_top_field
        )

        # 1. Highest vertically aligned joint strictly below z_d sitting at a STORY or BASE elevation,
        #    plus any vertically aligned intermediate joint whose elevation is not a known story level.
        v_nodes: List[Tuple[float, Node]] = []
        unknown_v_nodes: List[Tuple[float, Node]] = []
        for n in all_nodes:
            if n.id == top_node.id:
                continue
            z_n = float(node_elevation(model, n))
            if z_n >= z_d - elev_tol:
                continue
            if abs(float(n.x) - x_e) > xy_tol or abs(float(n.y) - y_e) > xy_tol:
                continue
            if _is_story_or_base_elevation(z_n, base_z, story_elevs, elev_tol):
                v_nodes.append((z_n, n))
            elif z_n > base_z + elev_tol:
                unknown_v_nodes.append((z_n, n))
        v_nodes.sort(key=lambda item: item[0], reverse=True)
        unknown_v_nodes.sort(key=lambda item: item[0], reverse=True)
        z_best_vnode, best_vnode = v_nodes[0] if v_nodes else (-math.inf, None)

        # 2. Highest rigid Z-diaphragm strictly below z_d whose footprint contains (x_e, y_e)
        covering_diaphs = [
            (z_l, d_l)
            for d_l, z_l in z_diaphs
            if z_l < z_d - elev_tol and _point_in_xy_footprint(x_e, y_e, diaph_footprints[d_l.id], xy_tol)
        ]
        covering_diaphs.sort(key=lambda item: item[0], reverse=True)
        z_best_diaph, best_diaph = covering_diaphs[0] if covering_diaphs else (-math.inf, None)

        # If model.stories is not defined and no covering diaphragm or known elevated story
        # lies below z_d, an aligned intermediate joint cannot be disambiguated between a
        # mid-height mesh split and an undiaphragmed story: refuse instead of picking it or 0.
        if (
            not has_explicit_stories
            and unknown_v_nodes
            and best_diaph is None
            and (best_vnode is None or abs(z_best_vnode - base_z) <= elev_tol)
        ):
            z_unk, n_unk = unknown_v_nodes[0]
            raise ValueError(
                f"Diaphragm {diaph.id!r} edge node {top_node.id!r} has vertically aligned lower joint "
                f"{n_unk.id!r} at z={z_unk:g}, which is not a defined story, rigid Z-diaphragm, or "
                f"horizontal-beam level, and no covering diaphragm or known story lies between it and "
                f"z={z_d:g} (ASCE 7-22 §12.8.6.5 / §11.2); define model.stories explicitly."
            )

        # 3. Resolve vertically aligned displacement at the bottom of the story below top_node
        if best_diaph is not None and z_best_diaph >= z_best_vnode - elev_tol:
            z_ref = z_best_diaph
            between_undiaph = [
                z_u
                for z_u, u_nodes in undiaph_story_levels
                if z_best_diaph + elev_tol < z_u < z_d - elev_tol
                and _point_in_xy_footprint(x_e, y_e, [(float(u.x), float(u.y)) for u in u_nodes], xy_tol)
            ]
            if between_undiaph:
                raise ValueError(
                    f"Diaphragm {diaph.id!r} edge node {top_node.id!r} sits above an undiaphragmed story at "
                    f"z={between_undiaph[-1]:g} without a vertically aligned joint (ASCE 7-22 §12.8.6.5); "
                    "add the vertically aligned column joint or assign a diaphragm."
                )
            low_pmin, _low_pmax, low_umin, low_slope = diaph_fields[best_diaph.id]
            u_low = _eval_field(perp_coord, low_pmin, low_umin, low_slope)
        elif best_vnode is not None:
            z_ref = z_best_vnode
            between_undiaph = [
                z_u
                for z_u, u_nodes in undiaph_story_levels
                if z_best_vnode + elev_tol < z_u < z_d - elev_tol
                and _point_in_xy_footprint(x_e, y_e, [(float(u.x), float(u.y)) for u in u_nodes], xy_tol)
            ]
            if between_undiaph:
                raise ValueError(
                    f"Diaphragm {diaph.id!r} edge node {top_node.id!r} sits above an undiaphragmed story at "
                    f"z={between_undiaph[-1]:g} without a vertically aligned joint (ASCE 7-22 §12.8.6.5); "
                    "add the vertically aligned column joint or assign a diaphragm."
                )
            nr_low = result.node_results.get(best_vnode.id)
            if nr_low is not None:
                u_low = float(nr_low.displacement.ux if force_axis == "x" else nr_low.displacement.uy)
            else:
                fx_sup, fy_sup = fixed_base_axes.get(best_vnode.id, (False, False))
                is_fixed = fx_sup if force_axis == "x" else fy_sup
                if abs(z_best_vnode - base_z) <= elev_tol and is_fixed:
                    u_low = 0.0
                else:
                    raise ValueError(
                        f"Vertically aligned lower node {best_vnode.id!r} below diaphragm {diaph.id!r} "
                        f"node {top_node.id!r} is missing displacement results in {result.analysis_case_id!r}."
                    )
        else:
            z_ref = base_z
            covering_undiaph = [
                z_u
                for z_u, u_nodes in undiaph_story_levels
                if base_z + elev_tol < z_u < z_d - elev_tol
                and _point_in_xy_footprint(x_e, y_e, [(float(u.x), float(u.y)) for u in u_nodes], xy_tol)
            ]
            if covering_undiaph:
                raise ValueError(
                    f"Diaphragm {diaph.id!r} edge node {top_node.id!r} sits above an undiaphragmed story at "
                    f"z={covering_undiaph[-1]:g} without a vertically aligned joint (ASCE 7-22 §12.8.6.5); "
                    "lower-level displacement cannot be assumed zero."
                )
            has_any_lower_story = any(base_z + elev_tol < z_s < z_d - elev_tol for z_s in story_elevs) or any(
                base_z + elev_tol < z_l < z_d - elev_tol for _, z_l in z_diaphs
            )
            if has_any_lower_story:
                raise ValueError(
                    f"No vertically aligned lower diaphragm, story joint, or direct base reference exists below "
                    f"diaphragm {diaph.id!r} edge node {top_node.id!r} (ASCE 7-22 §12.8.6.5); "
                    "cannot assume lower-level displacement is zero."
                )
            u_low = 0.0

        # 4. Any non-story aligned joint strictly between the chosen lower reference z_ref and z_d
        #    that carries added mass or a lateral point load is an unidentified floor, not a mesh split.
        for z_unk, n_unk in unknown_v_nodes:
            if not (z_ref + elev_tol < z_unk < z_d - elev_tol):
                continue
            has_mass = not n_unk.added_mass.is_zero()
            has_lat_load = n_unk.id in lateral_loaded_node_ids
            if has_mass or has_lat_load:
                signals = []
                if has_mass:
                    signals.append("added_mass")
                if has_lat_load:
                    signals.append(f"lateral point load in {load_case_id!r}")
                raise ValueError(
                    f"Diaphragm {diaph.id!r} edge node {top_node.id!r} (z={z_d:g}) has vertically aligned "
                    f"intermediate joint {n_unk.id!r} at z={z_unk:g} above lower reference z={z_ref:g} "
                    f"carrying {' and '.join(signals)}; it appears to be an unidentified floor lacking a "
                    "rigid diaphragm or horizontal floor beams (ASCE 7-22 §12.8.6.5 / §11.2); "
                    "define model.stories explicitly."
                )

        oriented_drifts.append(dir_sign * (u_top - u_low))

    return max(oriented_drifts, key=abs) if any(d < 0.0 for d in oriented_drifts) else max(oriented_drifts)


def _diaphragm_resultant_force_and_moment(
    load_case: LoadCase,
    diaphragm: Diaphragm,
    force_axis: Literal["x", "y"],
) -> Tuple[float, float]:
    """Return signed diaphragm lateral force and explicit torsional moment."""
    d_nids = set(diaphragm.node_ids)
    f_total = 0.0
    m_z_explicit = 0.0
    for pl in load_case.point_loads or []:
        if pl.node_id not in d_nids:
            continue
        f_total += float(pl.fx if force_axis == "x" else pl.fy)
        m_z_explicit += float(pl.mz)
    return f_total, m_z_explicit


def _provisions_for_type1(
    sdc: Optional[str],
    *,
    tir_gt_1_4: bool,
    tir_gt_1_4_both: bool,
) -> List[str]:
    if sdc is None or sdc == "A":
        return []
    provs: List[str] = []
    if sdc == "B":
        if tir_gt_1_4:
            provs.append("ASCE 7-22 §12.8.4.2.1 (accidental torsion in SDC B for TIR > 1.4)")
            provs.append("ASCE 7-22 §12.9.1.5 (MRSA static accidental torsion Mta required)")
        provs.append("ASCE 7-22 Table 12.3-1 Type 1 (SDC B horizontal torsional irregularity)")
        return provs
    # SDC C through F: accidental torsion is required -> always include §12.9.1.5 static Mta
    provs.append("ASCE 7-22 §12.7.3 (3D structural model with minimum 3 DOFs per level)")
    provs.append("ASCE 7-22 §12.8.4.2.1 (accidental torsion included in design)")
    provs.append("ASCE 7-22 §12.8.4.3 (torsional amplification factor Ax applied)")
    provs.append("ASCE 7-22 §12.8.6.5 (design story drift at building extreme edges)")
    provs.append("ASCE 7-22 §12.9.1.5 (MRSA static accidental torsion Mta required)")
    if sdc in ("D", "E", "F"):
        provs.append("ASCE 7-22 §12.5.1.2 / §12.5.4 (orthogonal seismic combinations)")
        provs.append("ASCE 7-22 §12.3.3.5 (+25% force increase for collectors and diaphragm connections)")
        provs.append("ASCE 7-22 §12.2.5.4 (ineligible for increased building height limits)")
        if tir_gt_1_4_both:
            provs.append("ASCE 7-22 §12.3.4.2.1 (redundancy factor rho = 1.3 required)")
    return provs


def evaluate_torsional_irregularity(
    model_or_project: Union[StructuralModel, Project],
    results_by_case: Mapping[str, AnalysisResult],
    *,
    torsion_mode: Literal["auto", "always", "off"] = "auto",
    seismic_design_category: Optional[str] = None,
    one_sided_strength_criterion: Literal["not_evaluated", "within_75pct", "exceeds_75pct"] = "not_evaluated",
    flexible_diaphragm_condition: Optional[str] = None,
    redundancy_factor: Optional[float] = None,
    ax_applied_in_design: Optional[bool] = None,
    accidental_torsion_included_in_design: Optional[bool] = None,
) -> TorsionalIrregularityReport:
    """
    Evaluate ASCE 7-22 §12.3.2.1.1 TIR, §12.8.4.2.1 accidental torsion applicability,
    §12.8.4.3 torsional amplification Ax (computed once with Ax=1.0), §12.8.6.5 vertically
    aligned story-level edge drifts, and §12.3.4.2 / §12.3.4.2.1 redundancy findings.
    """
    model, project = _unwrap_project(model_or_project)

    if torsion_mode not in ("auto", "always", "off"):
        raise ValueError(f"Invalid torsion_mode {torsion_mode!r}; expected 'auto', 'always', or 'off'.")
    if one_sided_strength_criterion not in ("not_evaluated", "within_75pct", "exceeds_75pct"):
        raise ValueError(
            f"Invalid one_sided_strength_criterion {one_sided_strength_criterion!r}."
        )

    sc = project.seismic_criteria if project is not None else None
    sdc_raw = seismic_design_category
    if sdc_raw is None and sc is not None and sc.site is not None and sc.site.s1 is not None:
        sdc_raw = criteria_seismic_design_category(sc)
    sdc: Optional[str] = None
    if sdc_raw is not None:
        sdc = str(sdc_raw).strip().upper()
        if sdc not in ("A", "B", "C", "D", "E", "F"):
            raise ValueError(f"Invalid seismic_design_category {sdc_raw!r}; expected 'A'..'F'.")

    rho_by_dir: Optional[Dict[str, float]] = None
    if redundancy_factor is not None:
        rho_val_in = float(redundancy_factor)
        rho_by_dir = {"x": rho_val_in, "y": rho_val_in}
    elif sc is not None and sc.systems:
        rho_by_dir = {d: float(sys_d.redundancy_factor) for d, sys_d in sc.systems.items()}

    # D8: Explicit user statement of ASCE 7-22 §12.3.1.1 flexible diaphragm condition -> not_applicable
    if flexible_diaphragm_condition is not None:
        cond = str(flexible_diaphragm_condition).strip()
        if not cond or "12.3.1.1" not in cond:
            raise ValueError(
                "flexible_diaphragm_condition must explicitly cite the qualifying ASCE 7-22 §12.3.1.1 condition."
            )
        return TorsionalIrregularityReport(
            status="not_applicable",
            status_reason=(
                f"Diaphragms declared flexible under {cond}; ASCE 7-22 §12.8.4.2 accidental torsion "
                "and Table 12.3-1 rigid-diaphragm torsional irregularity checks do not apply."
            ),
            torsion_mode=torsion_mode,
            seismic_design_category=sdc,
            flexible_diaphragm_condition=cond,
            type_1_status="not_applicable",
            one_sided_strength_criterion=one_sided_strength_criterion,
            accidental_torsion_required=False,
            accidental_torsion_included=False,
            ax_amplification_required=False,
            ax_amplification_applied=False,
        )

    # D9: Check 3D model & rigid diaphragms BEFORE SDC/mode logic (2D or 3D without diaphragms -> not_evaluated)
    is_3d = detect_model_dimensionality(model) == "3d"
    has_diaph = bool(getattr(model, "diaphragms", None))
    z_diaphs = _diaphragm_z_levels(model) if is_3d and has_diaph else []
    if not is_3d or not z_diaphs:
        kind_desc = "2D models" if not is_3d else "3D models without rigid Z-Diaphragm objects"
        reason = (
            f"ASCE 7-22 §12.8.4.2.1 still applies to the building unless its diaphragms qualify as flexible "
            f"under §12.3.1.1; {kind_desc} cannot evaluate torsional irregularity or accidental torsion. "
            "Define rigid Z-Diaphragm constraints on a 3D model to evaluate."
        )
        return TorsionalIrregularityReport(
            status="not_evaluated",
            status_reason=reason,
            torsion_mode=torsion_mode,
            seismic_design_category=sdc,
            type_1_status="not_evaluated",
            one_sided_strength_criterion=one_sided_strength_criterion,
            accidental_torsion_required=None,
            accidental_torsion_included=False,
            ax_amplification_required=None,
            ax_amplification_applied=False,
            messages=[reason],
        )

    # D11: Missing SDC in "auto" mode raises an explicit error (never defaults)
    if torsion_mode == "auto" and sdc is None:
        raise ValueError(
            "seismic_design_category is required when torsion_mode='auto' "
            "(ASCE 7-22 §12.8.4.2.1 screening depends on SDC; pass sdc or set project.seismic_criteria with S_1)."
        )

    # SDC A (unless overridden by torsion_mode='always'): ASCE 7-22 Chapter 12 does not apply (§11.7)
    if torsion_mode != "always" and sdc == "A":
        return TorsionalIrregularityReport(
            status="not_applicable",
            status_reason="Seismic Design Category A (§11.7): ASCE 7-22 §12.8.4.2 accidental torsion and Table 12.3-1 torsional irregularity checks do not apply.",
            torsion_mode=torsion_mode,
            seismic_design_category="A",
            type_1_status="not_applicable",
            one_sided_strength_criterion=one_sided_strength_criterion,
            accidental_torsion_required=False,
            accidental_torsion_included=False,
            ax_amplification_required=False,
            ax_amplification_applied=False,
        )

    # Collect eccentric seismic cases that have results
    ecc_cases: List[LoadCase] = []
    for lc in model.load_cases or []:
        if (
            lc.load_type == "seismic"
            and lc.eccentricity_ratio is not None
            and lc.eccentricity_ratio > 0.0
            and lc.eccentricity_axis in ("x", "y")
            and lc.eccentricity_sign in (1, -1)
            and lc.id in results_by_case
        ):
            ecc_cases.append(lc)

    screen_cases: Dict[Tuple[Literal["x", "y"], Literal[1, -1]], LoadCase] = {}
    for lc in ecc_cases:
        f_axis, _ = _parse_horizontal_direction(lc.direction)
        key = (f_axis, lc.eccentricity_sign)
        is_amplified = bool(lc.elf_record is not None and lc.elf_record.ax_amplified)
        if key not in screen_cases or not is_amplified:
            screen_cases[key] = lc

    if not screen_cases:
        raise ValueError(
            "No solved eccentric seismic LoadCase results found in results_by_case for torsional irregularity screening."
        )

    active_dirs = sorted({d for d, _s in screen_cases})
    for d in active_dirs:
        if (d, 1) not in screen_cases or (d, -1) not in screen_cases:
            raise ValueError(
                f"Both positive (+1) and negative (-1) COM shift results are required to evaluate "
                f"ASCE 7-22 torsional irregularity in the {d.upper()!r} direction."
            )

    nodes_map = {n.id: n for n in (model.nodes or [])}
    base_z = resolve_base_elevation(model)
    z_vals = [float(node_elevation(model, n)) for n in (model.nodes or [])]
    h_scale = (max(z_vals) - base_z) if z_vals else 0.0
    if h_scale <= 0.0:
        raise ValueError(
            f"Model height above base_elevation={base_z} must be positive to evaluate story drift and torsional irregularity."
        )
    init_tol = 1e-4 * h_scale
    named_stories, story_elevs, has_explicit_stories = _resolve_torsion_story_levels(
        model, z_diaphs, nodes_map, base_z, init_tol
    )
    level_ladder = [base_z] + story_elevs
    level_diffs = [
        level_ladder[i + 1] - level_ladder[i]
        for i in range(len(level_ladder) - 1)
        if level_ladder[i + 1] > level_ladder[i]
    ]
    min_story_h = min(level_diffs) if level_diffs else h_scale
    elev_tol = 1e-3 * min_story_h

    all_xs = [float(n.x) for n in (model.nodes or [])]
    all_ys = [float(n.y) for n in (model.nodes or [])]
    plan_span = max(max(all_xs) - min(all_xs), max(all_ys) - min(all_ys))
    if plan_span <= 0.0:
        raise ValueError("Model must have nonzero horizontal plan dimension for 3D torsional evaluation.")
    xy_tol = 1e-4 * plan_span

    undiaph_story_levels = _collect_undiaphragmed_story_levels(model, z_diaphs, story_elevs, elev_tol)
    fixed_base_axes: Dict[Union[int, str], Tuple[bool, bool]] = {
        s.node_id: (bool(getattr(s, "ux", False)), bool(getattr(s, "uy", False)))
        for s in (getattr(model, "supports", None) or [])
    }
    diaph_footprints: Dict[str, List[Tuple[float, float]]] = {
        d.id: [(float(nodes_map[nid].x), float(nodes_map[nid].y)) for nid in d.node_ids if nid in nodes_map]
        for d, _ in z_diaphs
    }

    evaluations: List[TorsionCaseEvaluation] = []
    summaries: List[StoryTorsionSummary] = []

    for d_axis in active_dirs:
        fields_by_sign: Dict[Literal[1, -1], Dict[str, Tuple[float, float, float, float]]] = {}
        edges_by_sign: Dict[Literal[1, -1], Dict[str, Tuple[float, float, float, float, List[Node], List[Node]]]] = {}
        for s_sign in (1, -1):
            lc = screen_cases[(d_axis, s_sign)]
            if bool(lc.elf_record is not None and lc.elf_record.ax_amplified):
                raise ValueError(
                    f"Load case {lc.id!r} includes amplified Ax != 1.0; ASCE 7-22 §12.3.2.1.1 and §12.8.4.3 "
                    "require computing TIR and Ax once from results with Ax = 1.0."
                )
            res = results_by_case[lc.id]
            f_map: Dict[str, Tuple[float, float, float, float]] = {}
            e_map: Dict[str, Tuple[float, float, float, float, List[Node], List[Node]]] = {}
            for diaph, _ in z_diaphs:
                info = _diaphragm_displacement_field_and_edges(diaph, nodes_map, res, d_axis)
                e_map[diaph.id] = info
                f_map[diaph.id] = info[:4]
            fields_by_sign[s_sign] = f_map
            edges_by_sign[s_sign] = e_map

        for diaph, z_d in z_diaphs:
            story_name = _resolve_story_name(z_d, named_stories, diaph, elev_tol)
            b_perp, b_src = diaphragm_perpendicular_dimension(diaph, nodes_map, d_axis)

            case_evals: Dict[Literal[1, -1], TorsionCaseEvaluation] = {}
            for s_sign in (1, -1):
                lc = screen_cases[(d_axis, s_sign)]
                parsed_axis, dir_sign = _parse_horizontal_direction(lc.direction)
                assert parsed_axis == d_axis
                res = results_by_case[lc.id]

                perp_min, perp_max, u_min_up, slope_up, min_edge_nodes, max_edge_nodes = edges_by_sign[s_sign][diaph.id]
                u_edge_min = _eval_field(perp_min, perp_min, u_min_up, slope_up)
                u_edge_max = _eval_field(perp_max, perp_min, u_min_up, slope_up)

                disp_edge_min = dir_sign * u_edge_min
                disp_edge_max = dir_sign * u_edge_max
                lateral_loaded_node_ids = {
                    pl.node_id
                    for pl in (lc.point_loads or [])
                    if abs(float(pl.fx)) > 0.0 or abs(float(pl.fy)) > 0.0 or abs(float(pl.mz)) > 0.0
                }
                drift_edge_min = _resolve_edge_drift(
                    min_edge_nodes,
                    perp_min,
                    u_edge_min,
                    diaph,
                    z_d,
                    z_diaphs,
                    fields_by_sign[s_sign],
                    diaph_footprints,
                    story_elevs,
                    undiaph_story_levels,
                    has_explicit_stories,
                    lateral_loaded_node_ids,
                    lc.id,
                    model,
                    fixed_base_axes,
                    res,
                    d_axis,
                    dir_sign,
                    base_z,
                    elev_tol,
                    xy_tol,
                )
                drift_edge_max = _resolve_edge_drift(
                    max_edge_nodes,
                    perp_max,
                    u_edge_max,
                    diaph,
                    z_d,
                    z_diaphs,
                    fields_by_sign[s_sign],
                    diaph_footprints,
                    story_elevs,
                    undiaph_story_levels,
                    has_explicit_stories,
                    lateral_loaded_node_ids,
                    lc.id,
                    model,
                    fixed_base_axes,
                    res,
                    d_axis,
                    dir_sign,
                    base_z,
                    elev_tol,
                    xy_tol,
                )

                tir_res = evaluate_tir_from_edges(drift_edge_min, drift_edge_max)
                ax_res = evaluate_torsional_amplification_from_edges(disp_edge_min, disp_edge_max)

                f_story, _mz_exp = _diaphragm_resultant_force_and_moment(lc, diaph, d_axis)
                if abs(f_story) > 1e-12 and f_story * dir_sign < 0.0:
                    raise ValueError(
                        f"Load case {lc.id!r} specifies direction {lc.direction!r}, but diaphragm {diaph.id!r} "
                        f"has resultant lateral force {f_story!r} in the opposite sense."
                    )

                assert lc.eccentricity_ratio is not None
                case_ratio = float(lc.eccentricity_ratio)
                m_ta_mag = calculate_accidental_torsion(
                    abs(f_story),
                    b_perp,
                    ax=1.0,
                    eccentricity_ratio=case_ratio,
                )
                f_sign = 1.0 if f_story >= 0.0 else -1.0
                orient = -1.0 if d_axis == "x" else 1.0
                m_ta_signed = orient * float(s_sign) * f_sign * m_ta_mag
                m_ta_amplified = ax_res.ax * m_ta_signed

                ev = TorsionCaseEvaluation(
                    story_name=story_name,
                    diaphragm_id=diaph.id,
                    elevation=float(z_d),
                    direction=d_axis,
                    shift_axis=lc.eccentricity_axis,  # type: ignore[arg-type]
                    shift_sign=s_sign,
                    load_case_id=lc.id,
                    perpendicular_dimension=float(b_perp),
                    perpendicular_dimension_source=b_src,
                    eccentricity_ratio=case_ratio,
                    story_force=float(f_story),
                    accidental_moment_unamplified=float(m_ta_signed),
                    drift_edge_min=float(drift_edge_min),
                    drift_edge_max=float(drift_edge_max),
                    drift_max=float(tir_res.drift_max),
                    drift_avg=float(tir_res.drift_avg),
                    tir=tir_res.tir,
                    tir_unbounded=tir_res.tir_unbounded,
                    disp_edge_min=float(disp_edge_min),
                    disp_edge_max=float(disp_edge_max),
                    disp_max=float(max(abs(disp_edge_min), abs(disp_edge_max))),
                    disp_avg=float(0.5 * (disp_edge_min + disp_edge_max)),
                    ax_raw=ax_res.ax_raw,
                    ax=ax_res.ax,
                    ax_clamped=ax_res.clamped,
                    accidental_moment_amplified=float(m_ta_amplified),
                )
                evaluations.append(ev)
                case_evals[s_sign] = ev

            ev_pos = case_evals[1]
            ev_neg = case_evals[-1]
            summary_unbounded = ev_pos.tir_unbounded or ev_neg.tir_unbounded
            if summary_unbounded:
                summary_tir_max = None
            else:
                if ev_pos.tir is None or ev_neg.tir is None:
                    raise ValueError(
                        f"Missing bounded TIR for diaphragm {diaph.id!r} ({d_axis.upper()})."
                    )
                summary_tir_max = max(float(ev_pos.tir), float(ev_neg.tir))
            summaries.append(
                StoryTorsionSummary(
                    story_name=story_name,
                    diaphragm_id=diaph.id,
                    elevation=float(z_d),
                    direction=d_axis,
                    perpendicular_dimension=float(b_perp),
                    perpendicular_dimension_source=b_src,
                    tir_pos=ev_pos.tir,
                    tir_neg=ev_neg.tir,
                    tir_max=summary_tir_max,
                    tir_unbounded=summary_unbounded,
                    ax_pos=ev_pos.ax,
                    ax_neg=ev_neg.ax,
                    ax_max=max(ev_pos.ax, ev_neg.ax),
                    ax_applied=False,
                )
            )

    def _ev_exceeds(ev: TorsionCaseEvaluation, thr: float) -> bool:
        return ev.tir_unbounded or (ev.tir is not None and ev.tir > thr)

    tir_unbounded = any(ev.tir_unbounded for ev in evaluations)
    evs_x = [ev for ev in evaluations if ev.direction == "x"]
    evs_y = [ev for ev in evaluations if ev.direction == "y"]
    tir_x = None if (not evs_x or any(ev.tir_unbounded for ev in evs_x)) else max(float(ev.tir) for ev in evs_x if ev.tir is not None)
    tir_y = None if (not evs_y or any(ev.tir_unbounded for ev in evs_y)) else max(float(ev.tir) for ev in evs_y if ev.tir is not None)
    tir_max = None if tir_unbounded else max(float(ev.tir) for ev in evaluations if ev.tir is not None)
    ax_max = max(ev.ax for ev in evaluations)

    tir_gt_1_2 = any(_ev_exceeds(ev, 1.2) for ev in evaluations)
    tir_gt_1_4 = any(_ev_exceeds(ev, 1.4) for ev in evaluations)
    tir_gt_1_6 = any(_ev_exceeds(ev, 1.6) for ev in evaluations)
    by_level: Dict[float, List[TorsionCaseEvaluation]] = {}
    for ev in evaluations:
        by_level.setdefault(round(ev.elevation, 6), []).append(ev)
    tir_gt_1_4_both = any(
        any(_ev_exceeds(ev, 1.4) for ev in grp if ev.direction == "x")
        and any(_ev_exceeds(ev, 1.4) for ev in grp if ev.direction == "y")
        for grp in by_level.values()
    )

    # D4: Type 1 classification
    if tir_gt_1_2 or one_sided_strength_criterion == "exceeds_75pct":
        type_1_status: Literal["irregular", "regular", "not_determined"] = "irregular"
    elif one_sided_strength_criterion == "within_75pct":
        type_1_status = "regular"
    else:
        type_1_status = "not_determined"

    # §12.8.4.2.1 & §12.8.4.3 requirements
    accidental_required: Optional[bool]
    ax_required: Optional[bool]
    if sdc == "A":
        accidental_required = False
        ax_required = False
    elif sdc == "B":
        accidental_required = bool(tir_gt_1_4)
        ax_required = False
    elif sdc in ("C", "D", "E", "F"):
        if type_1_status == "irregular":
            accidental_required = True
            ax_required = True
        elif type_1_status == "regular":
            accidental_required = False
            ax_required = False
        else:
            accidental_required = None
            ax_required = None
    else:
        accidental_required = None
        ax_required = None

    if accidental_torsion_included_in_design is not None:
        accidental_included = bool(accidental_torsion_included_in_design)
    elif torsion_mode == "always":
        accidental_included = True
    elif torsion_mode == "auto":
        accidental_included = accidental_required is True
    else:
        accidental_included = False

    if ax_applied_in_design is not None:
        ax_applied = bool(ax_applied_in_design)
    elif torsion_mode == "always":
        ax_applied = True
    elif torsion_mode == "auto":
        ax_applied = ax_required is True
    else:
        ax_applied = False

    updated_summaries = [s.model_copy(update={"ax_applied": ax_applied}) for s in summaries]

    triggered_provisions = (
        _provisions_for_type1(
            sdc,
            tir_gt_1_4=tir_gt_1_4,
            tir_gt_1_4_both=tir_gt_1_4_both,
        )
        if type_1_status == "irregular"
        else []
    )
    conditional_provisions = (
        _provisions_for_type1(
            sdc,
            tir_gt_1_4=False,
            tir_gt_1_4_both=False,
        )
        if type_1_status == "not_determined"
        else []
    )

    messages: List[str] = []
    findings: List[TorsionFinding] = []

    if type_1_status == "not_determined":
        messages.append(
            "Type 1 torsional irregularity is not determined (TIR <= 1.2, but the Table 12.3-1 "
            ">75% one-sided story lateral strength criterion was not evaluated)."
        )

    # Procedural Finding 2a: §12.8.4.2.1 accidental torsion required but omitted
    if accidental_required is True and not accidental_included:
        msg = (
            f"ASCE 7-22 §12.8.4.2.1 requires accidental torsion in SDC {sdc} "
            f"(torsion_mode={torsion_mode!r}, accidental_torsion_included=False), so design is non-compliant."
        )
        messages.append(msg)
        findings.append(
            TorsionFinding(
                clause="ASCE 7-22 §12.8.4.2.1",
                description="Accidental torsion required but not included in design",
                status="fail",
                message=msg,
            )
        )

    # Procedural Finding 2b: §12.8.4.3 Ax amplification required but not applied
    if ax_required is True and not ax_applied:
        msg = (
            f"ASCE 7-22 §12.8.4.3 requires torsional amplification factor Ax in SDC {sdc} for Type 1 "
            f"irregularity (torsion_mode={torsion_mode!r}, ax_amplification_applied=False), so design is non-compliant."
        )
        messages.append(msg)
        findings.append(
            TorsionFinding(
                clause="ASCE 7-22 §12.8.4.3",
                description="Torsional amplification Ax required but not applied in design",
                status="fail",
                message=msg,
            )
        )

    # Procedural Finding 2c: SDC C-F with Type 1 undetermined (one_sided_strength_criterion not evaluated)
    if (
        accidental_required is None
        and sdc in ("C", "D", "E", "F")
        and type_1_status == "not_determined"
        and not accidental_included
    ):
        msg = (
            f"ASCE 7-22 §12.8.4.2.1 accidental torsion requirement in SDC {sdc} is not determined because "
            "the Table 12.3-1 >75% one-sided strength check input (one_sided_strength_criterion) was not "
            "evaluated while TIR <= 1.2 and accidental torsion was not included."
        )
        findings.append(
            TorsionFinding(
                clause="ASCE 7-22 §12.8.4.2.1",
                description="Accidental torsion requirement not determined (one_sided_strength_criterion missing)",
                status="not_determined",
                message=msg,
            )
        )

    # Procedural Finding 2d & D12: Redundancy factor rho (§12.3.4.2.1 & §12.3.4.2) in SDC D-F
    if sdc in ("D", "E", "F"):
        if tir_gt_1_4_both:
            if rho_by_dir is None or not {"x", "y"}.issubset(rho_by_dir):
                findings.append(
                    TorsionFinding(
                        clause="ASCE 7-22 §12.3.4.2.1",
                        description="Redundancy factor rho = 1.3 required (active rho not provided)",
                        status="not_determined",
                        message=(
                            "ASCE 7-22 §12.3.4.2.1 requires rho = 1.3 in both orthogonal directions across "
                            f"the entire structure in SDC {sdc} because TIR > 1.4 in both orthogonal directions "
                            "at a level; rho = 1.3 required; active rho not provided."
                        ),
                    )
                )
            else:
                rho_x, rho_y = rho_by_dir["x"], rho_by_dir["y"]
                status_12_3_4_2_1: Literal["pass", "fail"] = (
                    "pass" if rho_x >= 1.3 - 1e-9 and rho_y >= 1.3 - 1e-9 else "fail"
                )
                rho_desc = (
                    f"active rho = {rho_x:g}"
                    if abs(rho_x - rho_y) < 1e-9
                    else f"active rho_x = {rho_x:g}, rho_y = {rho_y:g}"
                )
                msg = (
                    f"ASCE 7-22 §12.3.4.2.1 requires rho = 1.3 in both orthogonal directions across the entire "
                    f"structure when TIR > 1.4 in both orthogonal directions at any level in SDC {sdc} "
                    f"({rho_desc})."
                )
                if status_12_3_4_2_1 == "fail":
                    msg += " Do not auto-modify rho; confirm rho = 1.3 with the engineer."
                findings.append(
                    TorsionFinding(
                        clause="ASCE 7-22 §12.3.4.2.1",
                        description="Redundancy factor rho = 1.3 for TIR > 1.4 in both orthogonal directions (SDC D-F)",
                        status=status_12_3_4_2_1,
                        message=msg,
                    )
                )
        elif type_1_status == "irregular":
            irreg_dirs = [
                d for d in sorted({ev.direction for ev in evaluations})
                if any(ev.direction == d and _ev_exceeds(ev, 1.2) for ev in evaluations)
            ] or sorted({ev.direction for ev in evaluations})
            if rho_by_dir is None or any(d not in rho_by_dir for d in irreg_dirs):
                findings.append(
                    TorsionFinding(
                        clause="ASCE 7-22 §12.3.4.2",
                        description="Redundancy factor rho eligibility not determined (active rho not provided)",
                        status="not_determined",
                        message=(
                            f"Type 1 horizontal irregularity in SDC {sdc} disqualifies §12.3.4.2 Item 2 and "
                            "requires either §12.3.4.2 Item 1 verification or rho = 1.3; active rho not provided."
                        ),
                    )
                )
            else:
                low_dirs = [(d, rho_by_dir[d]) for d in irreg_dirs if rho_by_dir[d] < 1.3 - 1e-9]
                if low_dirs:
                    rho_desc = ", ".join(f"rho_{d} = {v:g}" for d, v in low_dirs)
                    msg = (
                        "Type 1 horizontal irregularity disqualifies §12.3.4.2 Item 2, leaving §12.3.4.2 Item 1 "
                        "(notional element/connection removal per Table 12.3-3, including Item 1(c) requiring the "
                        "resulting system not to have Type 1 irregularity with TIR > 1.4) as the remaining route to "
                        f"rho = 1.0 in SDC {sdc} (active {rho_desc}). Item 1 was not evaluated."
                    )
                    if tir_gt_1_4:
                        msg += (
                            " Note: TIR already exceeds 1.4 in at least one direction, which must be checked against "
                            "Item 1(c) for that direction of interest."
                        )
                    findings.append(
                        TorsionFinding(
                            clause="ASCE 7-22 §12.3.4.2",
                            description="Redundancy factor rho < 1.3 with Type 1 irregularity (Item 1 element removal not evaluated)",
                            status="not_determined",
                            message=msg,
                        )
                    )

    if accidental_required is True and not accidental_included:
        status_reason = (
            f"Evaluated under torsion_mode={torsion_mode!r} (SDC {sdc}): Type 1 irregularity triggers "
            "ASCE 7-22 §12.8.4.2.1, so omitting accidental torsion is non-compliant."
        )
    elif ax_required is True and not ax_applied:
        status_reason = (
            f"Evaluated under torsion_mode={torsion_mode!r} (SDC {sdc}): Type 1 irregularity triggers "
            "ASCE 7-22 §12.8.4.3, so omitting torsional amplification Ax is non-compliant."
        )
    elif accidental_required is True:
        status_reason = (
            f"Evaluated (SDC {sdc}): ASCE 7-22 §12.8.4.2.1 requires accidental torsion "
            f"(ax_max = {ax_max:.4f})."
        )
    elif accidental_required is False:
        status_reason = f"Evaluated (SDC {sdc}): ASCE 7-22 §12.8.4.2.1 accidental torsion is not required."
    else:
        status_reason = (
            f"Evaluated under torsion_mode={torsion_mode!r}"
            + (f" (SDC {sdc})" if sdc else "")
            + f": Type 1 status is {type_1_status!r}, ax_max = {ax_max:.4f}."
        )

    return TorsionalIrregularityReport(
        status="evaluated",
        status_reason=status_reason,
        torsion_mode=torsion_mode,
        seismic_design_category=sdc,
        type_1_status=type_1_status,
        one_sided_strength_criterion=one_sided_strength_criterion,
        tir_x=tir_x,
        tir_y=tir_y,
        tir_max=tir_max,
        tir_unbounded=tir_unbounded,
        tir_gt_1_2=tir_gt_1_2,
        tir_gt_1_4=tir_gt_1_4,
        tir_gt_1_4_both_directions_at_any_level=tir_gt_1_4_both,
        tir_gt_1_6=tir_gt_1_6,
        accidental_torsion_required=accidental_required,
        accidental_torsion_included=accidental_included,
        ax_amplification_required=ax_required,
        ax_amplification_applied=ax_applied,
        ax_max=ax_max,
        triggered_provisions=triggered_provisions,
        conditional_provisions_if_strength_irregular=conditional_provisions,
        story_summaries=updated_summaries,
        evaluations=evaluations,
        findings=findings,
        messages=messages,
    )


@dataclass
class RsaAccidentalTorsionPrep:
    """Prepared ASCE 7-22 §12.9.1.5 RSA accidental torsion inputs, provenance, and findings."""

    rsa_case: ResponseSpectrumAnalysis
    accidental_torsion_active: bool
    ax_required: Optional[bool]
    ax_by_diaphragm: Dict[str, float]
    ax_source: Optional[
        Literal["elf_m2_report_max_sign", "explicit_diaphragm_ax", "sdc_b_unity", "not_required_unity"]
    ]
    findings: List[TorsionFinding]
    messages: List[str]

    def __post_init__(self) -> None:
        valid_sources = ("elf_m2_report_max_sign", "explicit_diaphragm_ax", "sdc_b_unity", "not_required_unity")
        if self.accidental_torsion_active:
            if self.ax_source not in valid_sources:
                raise ValueError(
                    f"ax_source must be one of {valid_sources} when accidental_torsion_active=True, "
                    f"got {self.ax_source!r}."
                )
            if not self.ax_by_diaphragm:
                raise ValueError("ax_by_diaphragm must be non-empty when accidental_torsion_active=True.")
        else:
            if self.ax_source is not None:
                raise ValueError(
                    f"ax_source must be None when accidental_torsion_active=False, got {self.ax_source!r}."
                )
            if self.ax_by_diaphragm:
                raise ValueError(
                    f"ax_by_diaphragm must be empty ({{}}) when accidental_torsion_active=False, "
                    f"got {self.ax_by_diaphragm!r}."
                )


def prepare_rsa_accidental_torsion(
    model_or_project: Union[StructuralModel, Project],
    rsa_case: ResponseSpectrumAnalysis,
    torsion_report: TorsionalIrregularityReport,
    *,
    ax_policy: Literal["validate_case", "derive_from_report"],
) -> RsaAccidentalTorsionPrep:
    """
    Prepare or validate a ``ResponseSpectrumAnalysis`` case against an M2 ``TorsionalIrregularityReport``
    per ASCE 7-22 §12.9.1.5 and §12.8.4.3.
    """
    if ax_policy not in ("validate_case", "derive_from_report"):
        raise ValueError(f"ax_policy must be 'validate_case' or 'derive_from_report', got {ax_policy!r}.")

    model, _ = _unwrap_project(model_or_project)
    ecc = float(rsa_case.eccentricity_ratio)
    dir_up = str(rsa_case.direction).strip().upper()
    is_3d = detect_model_dimensionality(model) == "3d"
    z_diaphs = _diaphragm_z_levels(model) if is_3d else []

    if ecc > 0.0 and ax_policy == "derive_from_report":
        probe_ax = {d.id: 1.0 for d, _ in z_diaphs}
        probe_ax.update(dict(rsa_case.diaphragm_ax or {}))
        case_to_check = rsa_case.model_copy(update={"diaphragm_ax": probe_ax})
    else:
        case_to_check = rsa_case
    model_errs = rsa_accidental_torsion_errors(model, case_to_check)
    if model_errs:
        raise ValueError(f"ResponseSpectrumAnalysis {rsa_case.id!r}: " + "; ".join(model_errs))

    findings: List[TorsionFinding] = []
    messages: List[str] = []
    ax_req = torsion_report.ax_amplification_required

    if ecc == 0.0:
        if torsion_report.accidental_torsion_required is True:
            msg = (
                f"ASCE 7-22 §12.9.1.5 requires static accidental torsion on ResponseSpectrumAnalysis "
                f"{rsa_case.id!r} because ELF screening requires accidental torsion, but eccentricity_ratio == 0.0."
            )
            messages.append(msg)
            findings.append(
                TorsionFinding(
                    clause="ASCE 7-22 §12.9.1.5",
                    description="RSA accidental torsion required by ELF screening but eccentricity_ratio is 0",
                    status="fail",
                    message=msg,
                )
            )
        elif torsion_report.accidental_torsion_required is None:
            msg = (
                f"ASCE 7-22 §12.9.1.5 static accidental torsion requirement on ResponseSpectrumAnalysis "
                f"{rsa_case.id!r} could not be determined from the M2 torsion report "
                f"(report status={torsion_report.status!r}, type_1_status={torsion_report.type_1_status!r})."
            )
            messages.append(msg)
            findings.append(
                TorsionFinding(
                    clause="ASCE 7-22 §12.9.1.5",
                    description="RSA accidental torsion requirement undetermined in M2 report",
                    status="not_determined",
                    message=msg,
                )
            )
        return RsaAccidentalTorsionPrep(
            rsa_case=rsa_case.model_copy(deep=True),
            accidental_torsion_active=False,
            ax_required=ax_req,
            ax_by_diaphragm={},
            ax_source=None,
            findings=findings,
            messages=messages,
        )

    dir_low = dir_up.lower()
    report_ax: Dict[str, float] = {}
    for s in getattr(torsion_report, "story_summaries", []) or []:
        if s.direction == dir_low:
            report_ax[s.diaphragm_id] = float(s.ax_max)
    for ev in getattr(torsion_report, "evaluations", []) or []:
        if ev.direction == dir_low:
            prev = report_ax.get(ev.diaphragm_id)
            report_ax[ev.diaphragm_id] = float(ev.ax) if prev is None else max(prev, float(ev.ax))

    z_ids = [d.id for d, _ in z_diaphs]

    if ax_policy == "validate_case":
        case_ax = dict(rsa_case.diaphragm_ax or {})
        if ax_req is None:
            msg = (
                f"ResponseSpectrumAnalysis {rsa_case.id!r} Ax amplification requirement could not be checked "
                f"against the M2 torsion report (report status={torsion_report.status!r}, "
                f"type_1_status={torsion_report.type_1_status!r}; ASCE 7-22 §12.8.4.3); "
                f"keeping explicit diaphragm_ax."
            )
            messages.append(msg)
            findings.append(
                TorsionFinding(
                    clause="ASCE 7-22 §12.8.4.3",
                    description="RSA diaphragm Ax requirement could not be checked from M2 report",
                    status="not_determined",
                    message=msg,
                )
            )
        elif ax_req:
            missing_rep = [did for did in z_ids if did not in report_ax]
            if missing_rep:
                raise ValueError(
                    f"TorsionalIrregularityReport is missing {dir_up}-direction Ax values for diaphragm(s) "
                    f"{missing_rep}."
                )
            for did in z_ids:
                got_ax = float(case_ax[did])
                req_ax = float(report_ax[did])
                if got_ax < req_ax - 1e-9:
                    msg = (
                        f"ResponseSpectrumAnalysis {rsa_case.id!r} diaphragm '{did}' has Ax={got_ax:.4g} < "
                        f"required max(Ax(+), Ax(-))={req_ax:.4g} from ELF screening (ASCE 7-22 §12.8.4.3)."
                    )
                    messages.append(msg)
                    findings.append(
                        TorsionFinding(
                            clause="ASCE 7-22 §12.8.4.3",
                            description=f"RSA diaphragm '{did}' Ax below required ELF screening Ax",
                            status="fail",
                            message=msg,
                        )
                    )
                elif got_ax > req_ax + 1e-9:
                    messages.append(
                        f"ResponseSpectrumAnalysis {rsa_case.id!r} diaphragm '{did}' uses conservative "
                        f"Ax={got_ax:.4g} > ELF screening max(Ax(+), Ax(-))={req_ax:.4g}."
                    )
        return RsaAccidentalTorsionPrep(
            rsa_case=rsa_case.model_copy(deep=True),
            accidental_torsion_active=True,
            ax_required=ax_req,
            ax_by_diaphragm=case_ax,
            ax_source="explicit_diaphragm_ax",
            findings=findings,
            messages=messages,
        )

    # ax_policy == "derive_from_report"
    if ax_req is None:
        raise ValueError(
            f"Cannot derive diaphragm_ax for ResponseSpectrumAnalysis {rsa_case.id!r} under "
            f"ASCE 7-22 §12.8.4.3 because torsion_report.ax_amplification_required is None "
            f"(report status={torsion_report.status!r}, type_1_status={torsion_report.type_1_status!r})."
        )
    if ax_req:
        missing_rep = [did for did in z_ids if did not in report_ax]
        if missing_rep:
            raise ValueError(
                f"TorsionalIrregularityReport is missing {dir_up}-direction Ax values for diaphragm(s) "
                f"{missing_rep}."
            )
        derived_ax = {did: float(report_ax[did]) for did in z_ids}
        ax_source: Literal["elf_m2_report_max_sign", "explicit_diaphragm_ax", "sdc_b_unity", "not_required_unity"] = (
            "elf_m2_report_max_sign"
        )
    else:
        derived_ax = {did: 1.0 for did in z_ids}
        sdc = (torsion_report.seismic_design_category or "").strip().upper()
        if sdc == "B":
            ax_source = "sdc_b_unity"
            messages.append(
                f"SDC B: ASCE 7-22 §12.8.4.3 torsional amplification Ax applies to SDC C-F only; "
                f"set Ax = 1.0 explicitly for all {len(z_ids)} rigid axis='Z' diaphragm(s) on {rsa_case.id!r}."
            )
        else:
            ax_source = "not_required_unity"
            messages.append(
                f"ASCE 7-22 §12.8.4.3 torsional amplification Ax is not required; set Ax = 1.0 explicitly "
                f"for all {len(z_ids)} rigid axis='Z' diaphragm(s) on {rsa_case.id!r}."
            )

    updated_case = rsa_case.model_copy(update={"diaphragm_ax": derived_ax})
    return RsaAccidentalTorsionPrep(
        rsa_case=updated_case,
        accidental_torsion_active=True,
        ax_required=ax_req,
        ax_by_diaphragm=derived_ax,
        ax_source=ax_source,
        findings=findings,
        messages=messages,
    )


__all__ = [
    "diaphragm_perpendicular_dimension",
    "build_eccentric_seismic_case",
    "build_eccentric_seismic_cases",
    "extract_ax_by_shift",
    "evaluate_torsional_irregularity",
    "RsaAccidentalTorsionPrep",
    "prepare_rsa_accidental_torsion",
]
