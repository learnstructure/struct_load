"""
Tributary load distribution engine.
Translates floor area surface loads (kPa or psf) onto supporting beam elements (kN/m or kip/ft).
Supports both 2D plane frames (gravity along -Y) and 3D space frames (gravity along -Z).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Literal, Dict, List, Optional, Sequence, Set, Tuple, Union
from struct_core import (
    AreaLoad,
    DistributedLoad,
    LoadPattern,
    LoadType,
    StructuralModel,
)

from .geometry import (
    cluster_coordinates,
    coordinate_index,
    detect_model_dimensionality,
    detect_stories,
    get_beam_elevation,
    get_beam_length,
    get_beam_span_and_orientation,
    is_horizontal_beam,
)


def distribute_tributary_load(
    pressure: float,
    tributary_width: float,
    direction: str = "-z",
) -> Tuple[float, float, float]:
    """
    Compute 3D distributed line load vector (wx, wy, wz) from surface pressure and tributary width:
    w = pressure * tributary_width

    Parameters
    ----------
    pressure : float
        Surface pressure (force/area, e.g. kPa or psf).
    tributary_width : float
        Tributary width (m or ft).
    direction : str
        Global load direction ('-z', '+z', '-y', '+y', '-x', '+x').

    Returns
    -------
    Tuple[float, float, float]
        (wx, wy, wz)
    """
    mag = float(pressure * tributary_width)
    d = direction.lower().strip()
    if d in ("-z", "z-", "down_z", "gravity"):
        return 0.0, 0.0, -mag
    elif d in ("+z", "z+"):
        return 0.0, 0.0, mag
    elif d in ("-y", "y-", "down_y"):
        return 0.0, -mag, 0.0
    elif d in ("+y", "y+"):
        return 0.0, mag, 0.0
    elif d in ("-x", "x-"):
        return -mag, 0.0, 0.0
    elif d in ("+x", "x+"):
        return mag, 0.0, 0.0
    raise ValueError(
        f"Invalid load direction: '{direction}'. Expected '-z', '+z', '-y', '+y', '-x', or '+x'."
    )


def distribute_1d_tributary(
    pressure: float,
    tributary_width: float,
    direction: str = "-y",
    return_3d: bool = False,
) -> Union[Tuple[float, float], Tuple[float, float, float]]:
    """
    Compute equivalent line load intensity from surface pressure and tributary width.
    Retains backwards-compatibility returning (wx, wy) for 2D, or (wx, wy, wz) if 3D requested.

    Parameters
    ----------
    pressure : float
        Surface pressure intensity.
    tributary_width : float
        Tributary framing width.
    direction : str
        Direction of applied load.
    return_3d : bool
        If True, returns a 3-element tuple (wx, wy, wz).

    Returns
    -------
    Tuple[float, float] or Tuple[float, float, float]
    """
    wx, wy, wz = distribute_tributary_load(pressure, tributary_width, direction=direction)
    if return_3d or "z" in direction.lower():
        return wx, wy, wz
    return wx, wy


def distribute_two_way_slab(
    pressure: float,
    short_span: float,
    long_span: float,
    design_action: str = "moment",
) -> Tuple[float, float, float]:
    """
    Two-way 45-degree tributary distribution (yield-line theory / ACI 318):
    - Short beam receives triangular load:
      peak w_peak = pressure * (short_span / 2)
      Moment equivalent: w_eq = pressure * (short_span / 3)
      Shear equivalent:  w_eq = pressure * (short_span / 4)
    - Long beam receives trapezoidal load:
      peak w_peak = pressure * (short_span / 2)
      Moment equivalent: w_eq = w_peak * (1 - 1 / (3 * m^2)) where m = long_span / short_span.
      Shear equivalent:  w_eq = w_peak * (1 - 1 / (2 * m))

    Parameters
    ----------
    pressure : float
        Surface pressure intensity.
    short_span : float
        Clear span of short side of the panel S.
    long_span : float
        Clear span of long side of the panel L.
    design_action : str
        'moment' (for maximum flexural design) or 'shear' (for maximum support reaction/shear).

    Returns
    -------
    Tuple[w_peak, w_eq_short, w_eq_long]
    """
    s = min(short_span, long_span)
    l = max(short_span, long_span)
    m = max(1.0, l / s) if s > 1e-6 else 1.0

    w_peak = pressure * (s / 2.0)
    action = design_action.lower()

    if "shear" in action:
        w_eq_short = pressure * (s / 4.0)
        w_eq_long = w_peak * (1.0 - (1.0 / (2.0 * m)))
    else:  # "moment" default
        w_eq_short = pressure * (s / 3.0)
        w_eq_long = w_peak * (1.0 - (1.0 / (3.0 * (m ** 2))))

    return w_peak, w_eq_short, w_eq_long


def _distribute_3d_floor_panels(
    model: StructuralModel,
    pressure: float,
    stories: Sequence[Any],
    direction: str = "-z",
    design_action: str = "shear",
    tolerance: float = 0.05,
    allow_partial_floor: bool = False,
) -> Tuple[Dict[Union[int, str], float], Dict[float, float], List[Union[int, str]]]:
    """
    Detect rectangular panels in a 3D building frame at each story elevation,
    and compute equivalent uniform line loads on bounding beams using two-way
    yield-line theory (distribute_two_way_slab with shear equilibrium).
    Returns a dict mapping element_id -> line_load_magnitude.
    """
    nodes_map = {n.id: n for n in model.nodes}
    beam_loads: Dict[Union[int, str], float] = {}
    loaded_areas_by_elev: Dict[float, float] = {}
    unloaded_beams: List[Union[int, str]] = []

    for story in stories:
        elev = float(story.elevation)
        elev_beams = []
        for elem in getattr(model, "elements", []):
            elem_type = str(getattr(elem, "type", "")).lower()
            if elem_type not in ("beam", "frame", ""):
                continue
            if not is_horizontal_beam(elem, nodes_map, is_3d=True, tolerance=tolerance):
                continue
            be = get_beam_elevation(elem, nodes_map, is_3d=True)
            if abs(be - elev) <= tolerance:
                elev_beams.append(elem)

        if not elev_beams:
            continue

        # Plan grid lines: beam end coordinates grouped within ``tolerance`` (model length unit).
        # Beams are keyed by grid-line indices, so the grouping does not depend on the unit.
        end_nodes = []
        for b in elev_beams:
            n1 = nodes_map.get(b.start_node)
            n2 = nodes_map.get(b.end_node)
            if n1 and n2:
                end_nodes.append((b, n1, n2))
        sorted_x = cluster_coordinates([float(n.x) for _, n1, n2 in end_nodes for n in (n1, n2)], tolerance)
        sorted_y = cluster_coordinates([float(n.y) for _, n1, n2 in end_nodes for n in (n1, n2)], tolerance)

        x_beams: Dict[Tuple[int, int, int], Any] = {}
        y_beams: Dict[Tuple[int, int, int], Any] = {}
        for b, n1, n2 in end_nodes:
            ix1 = coordinate_index(float(n1.x), sorted_x, tolerance)
            ix2 = coordinate_index(float(n2.x), sorted_x, tolerance)
            iy1 = coordinate_index(float(n1.y), sorted_y, tolerance)
            iy2 = coordinate_index(float(n2.y), sorted_y, tolerance)
            if iy1 == iy2 and ix1 != ix2:
                x_beams[(iy1, min(ix1, ix2), max(ix1, ix2))] = b
            elif ix1 == ix2 and iy1 != iy2:
                y_beams[(ix1, min(iy1, iy2), max(iy1, iy2))] = b

        loaded_area_level = 0.0
        outline_area_level = 0.0
        loaded_beams_at_level = set()

        for ix in range(len(sorted_x) - 1):
            x_left = sorted_x[ix]
            x_right = sorted_x[ix + 1]
            lx = x_right - x_left

            for iy in range(len(sorted_y) - 1):
                y_bot = sorted_y[iy]
                y_top = sorted_y[iy + 1]
                ly = y_top - y_bot

                b_bot = x_beams.get((iy, ix, ix + 1))
                b_top = x_beams.get((iy + 1, ix, ix + 1))
                b_left = y_beams.get((ix, iy, iy + 1))
                b_right = y_beams.get((ix + 1, iy, iy + 1))

                k = sum(1 for b in (b_bot, b_top, b_left, b_right) if b is not None)
                if k >= 2:
                    outline_area_level += lx * ly

                if b_bot and b_top and b_left and b_right:
                    loaded_area_level += lx * ly
                    loaded_beams_at_level.update([b_bot.id, b_top.id, b_left.id, b_right.id])
                    s = min(lx, ly)
                    l = max(lx, ly)
                    _, w_eq_short, w_eq_long = distribute_two_way_slab(
                        pressure, s, l, design_action=design_action
                    )
                    if lx <= ly:
                        w_x = w_eq_short
                        w_y = w_eq_long
                    else:
                        w_x = w_eq_long
                        w_y = w_eq_short

                    for elem in (b_bot, b_top):
                        beam_loads[elem.id] = beam_loads.get(elem.id, 0.0) + w_x
                    for elem in (b_left, b_right):
                        beam_loads[elem.id] = beam_loads.get(elem.id, 0.0) + w_y

        loaded_areas_by_elev[elev] = loaded_area_level
        if outline_area_level > tolerance:
            if loaded_area_level < outline_area_level - 1e-4:
                if not allow_partial_floor:
                    missing_area = outline_area_level - loaded_area_level
                    raise ValueError(
                        f"Floor level z = {elev:.2f}: loaded panel area ({loaded_area_level:.2f}) "
                        f"is less than floor outline area ({outline_area_level:.2f}) by {missing_area:.2f}. "
                        f"Some floor bays are not closed by bounding beams. "
                        f"Close the panels with beams, specify one_way_span ('x' or 'y'), "
                        f"or set allow_partial_floor=True."
                    )

        for b in elev_beams:
            if b.id not in loaded_beams_at_level:
                unloaded_beams.append(b.id)

    return beam_loads, loaded_areas_by_elev, unloaded_beams


def _one_way_tributary_widths(coords: Sequence[float]) -> List[float]:
    """Tributary width of each beam line at ``coords`` (ascending): half the distance to each neighbour."""
    widths = []
    for i, c in enumerate(coords):
        w_left = (c - coords[i - 1]) / 2.0 if i > 0 else 0.0
        w_right = (coords[i + 1] - c) / 2.0 if i < len(coords) - 1 else 0.0
        widths.append(w_left + w_right)
    return widths


def _distribute_3d_one_way(
    model: StructuralModel,
    pressure: float,
    stories: Sequence[Any],
    one_way_span: str,
    direction: str = "-z",
    tolerance: float = 0.05,
) -> Dict[Any, float]:
    """
    Distribute one-way slab pressure to horizontal beam lines in a 3D frame.

    When one_way_span is 'y', the slab spans along Y between beam lines running in X.
    Only beams running along X receive slab load; beams along Y receive no load.
    Each beam line receives q * tributary_width, where tributary_width is half the
    distance to the adjacent beam lines on each side (edge beam lines receive half-bay width).

    When one_way_span is 'x', beams running along Y receive load based on bay spacing in X.
    """
    span_dir = one_way_span.lower().strip()
    if span_dir not in ("x", "y"):
        raise ValueError(f"one_way_span must be 'x' or 'y', got {one_way_span!r}")

    nodes_map = {n.id: n for n in model.nodes}
    elevs = [float(s.elevation) for s in stories]
    beam_loads: Dict[Any, float] = {}

    for elev in elevs:
        level_beams = []
        for elem in getattr(model, "elements", []):
            if str(getattr(elem, "type", "")).lower() not in ("beam", "frame", ""):
                continue
            ns = nodes_map.get(elem.start_node)
            ne = nodes_map.get(elem.end_node)
            if not ns or not ne:
                continue
            if abs(ns.z - elev) <= tolerance and abs(ne.z - elev) <= tolerance:
                dx = abs(ne.x - ns.x)
                dy = abs(ne.y - ns.y)
                if dx > tolerance or dy > tolerance:
                    level_beams.append((elem, ns, ne, dx, dy))

        if not level_beams:
            continue

        if span_dir == "y":
            # Slab spans along Y, supported by beams running along X (dx > dy)
            supporting = [b for b in level_beams if b[3] > b[4] and b[3] > tolerance]
            coords = cluster_coordinates([(b[1].y + b[2].y) / 2.0 for b in supporting], tolerance)
            if not coords:
                continue
            trib = _one_way_tributary_widths(coords)
            for elem, ns, ne, dx, dy in supporting:
                beam_loads[elem.id] = pressure * trib[coordinate_index((ns.y + ne.y) / 2.0, coords, tolerance)]

        elif span_dir == "x":
            # Slab spans along X, supported by beams running along Y (dy > dx)
            supporting = [b for b in level_beams if b[4] > b[3] and b[4] > tolerance]
            coords = cluster_coordinates([(b[1].x + b[2].x) / 2.0 for b in supporting], tolerance)
            if not coords:
                continue
            trib = _one_way_tributary_widths(coords)
            for elem, ns, ne, dx, dy in supporting:
                beam_loads[elem.id] = pressure * trib[coordinate_index((ns.x + ne.x) / 2.0, coords, tolerance)]

    return beam_loads


@dataclass(frozen=True)
class FloorLoadDistribution:
    """What ``apply_floor_load_to_frame`` builds: the floor load pattern and, for a 3D two-way distribution, the loaded
    floor panel area per story elevation and the floor beams that border no closed panel. The two reported values
    are outputs of the distribution (D27 decision 10), not part of the pattern."""

    pattern: LoadPattern
    loaded_floor_area: Dict[float, float] = field(default_factory=dict)
    unloaded_beams: List[Union[int, str]] = field(default_factory=list)


def apply_floor_load_to_frame(
    model: StructuralModel,
    pressure: float,
    tributary_width: Optional[float] = None,
    target_case_id: str = "FloorLoad",
    case_name: Optional[str] = None,
    stories: Optional[List[Any]] = None,
    direction: Optional[str] = None,
    two_way: bool = False,
    one_way_span: Optional[Literal["x", "y"]] = None,
    tolerance: float = 0.05,
    *,
    load_type: LoadType,
    allow_partial_floor: bool = False,
) -> FloorLoadDistribution:
    """
    Distribute uniform floor pressure across horizontal beam elements at specified floor levels.
    Automatically senses whether model is 2D or 3D:
    - 2D: Story elevations along Y, horizontal beams in X, gravity load along -Y (wy).
    - 3D: Story elevations along Z, horizontal beams in X-Y, gravity load along -Z (wz).
      When two_way=True, detects floor panels and distributes via 45-degree yield line.

    Parameters
    ----------
    model : StructuralModel
        The structural frame model.
    pressure : float
        Surface pressure intensity (kN/m² or psf).
    tributary_width : float
        Tributary framing width (m or ft) for 1D beam tributary strip.
    target_case_id : str
        ID for the resulting LoadPattern.
    case_name : str, optional
        Human-readable name for the LoadPattern.
    stories : List[Story], optional
        Named floor stories (Y coordinates for 2D, Z for 3D).
        If None, automatically detected above base.
    direction : str, optional
        Direction of gravity: '-z' for 3D, '-y' for 2D. Inferred if None.
    two_way : bool
        If True in 3D, distributes floor loads across bounding beams using two-way yield lines.
    tolerance : float
        Elevation and coordinate matching tolerance.
    load_type : str
        Load type of the resulting pattern (one of VALID_LOAD_TYPES), required: it is not read from the pattern ID.

    Returns
    -------
    FloorLoadDistribution
        The struct_core.LoadPattern with its DistributedLoad elements (``pattern``) and, for a 3D two-way
        distribution, the loaded floor area per story elevation and the unloaded floor beams.
    """
    from struct_core import vertical_axis as get_vertical_axis

    v_axis = get_vertical_axis(model)
    nodes_map = {n.id: n for n in model.nodes}
    element_loads: List[DistributedLoad] = []

    is_3d = detect_model_dimensionality(model, tolerance=tolerance) == "3d"
    if direction is None:
        direction = "-z" if (is_3d or v_axis == "z") else "-y"

    story_list = list(stories) if stories else detect_stories(model, tolerance=tolerance)
    elevs = [float(s.elevation) for s in story_list]


    if is_3d:
        if two_way:
            panel_loads, loaded_areas, unloaded = _distribute_3d_floor_panels(
                model=model,
                pressure=pressure,
                stories=story_list,
                direction=direction,
                tolerance=tolerance,
                allow_partial_floor=allow_partial_floor,
            )
            if not panel_loads:
                raise ValueError(
                    f"No closed floor panels found at story levels {elevs}; specify one_way_span ('x' or 'y') in 3D "
                    f"or tributary_width in 2D."
                )
            for eid, w_val in panel_loads.items():
                element_loads.append(
                    DistributedLoad(
                        element_id=eid,
                        wx=0.0,
                        wy=0.0,
                        wz=-float(w_val),
                    )
                )
            lc = LoadPattern(
                id=target_case_id,
                name=case_name or f"Floor Load ({target_case_id})",
                load_type=load_type,
                element_loads=element_loads,
            )
            return FloorLoadDistribution(lc, dict(loaded_areas), list(unloaded))
        else:
            if tributary_width is not None and one_way_span is None:
                raise ValueError(
                    "tributary_width is for 2D frames only; in 3D specify one_way_span ('x' or 'y') or use two_way=True."
                )
            if one_way_span is None:
                raise ValueError("one_way_span ('x' or 'y') is required for 3D one-way floor load distribution.")
            one_way_loads = _distribute_3d_one_way(
                model=model,
                pressure=pressure,
                stories=story_list,
                one_way_span=one_way_span,
                direction=direction,
                tolerance=tolerance,
            )
            for eid, w_val in one_way_loads.items():
                element_loads.append(
                    DistributedLoad(
                        element_id=eid,
                        wx=0.0,
                        wy=0.0,
                        wz=-float(w_val),
                    )
                )
            return FloorLoadDistribution(LoadPattern(
                id=target_case_id,
                name=case_name or f"Floor Load ({target_case_id})",
                load_type=load_type,
                element_loads=element_loads,
            ))

    if tributary_width is None:
        raise ValueError("tributary_width (model length unit) is required for 2D floor load distribution.")

    wx, wy, wz = distribute_tributary_load(pressure, tributary_width, direction=direction)

    for elem in getattr(model, "elements", []):
        elem_type = str(getattr(elem, "type", "")).lower()
        if elem_type not in ("beam", "frame", ""):
            continue

        n_start = nodes_map.get(elem.start_node)
        n_end = nodes_map.get(elem.end_node)
        if not n_start or not n_end:
            continue

        if not is_horizontal_beam(elem, nodes_map, is_3d=is_3d, tolerance=tolerance, vertical_axis=v_axis):
            continue

        beam_elev = get_beam_elevation(elem, nodes_map, is_3d=is_3d, vertical_axis=v_axis)

        if elevs is not None and len(elevs) > 0:
            matches = any(abs(beam_elev - elev) <= tolerance for elev in elevs)
            if not matches:
                continue
        else:
            if beam_elev <= tolerance:
                continue

        element_loads.append(
            DistributedLoad(
                element_id=elem.id,
                wx=wx,
                wy=wy,
                wz=wz,
            )
        )

    return FloorLoadDistribution(LoadPattern(
        id=target_case_id,
        name=case_name or f"Floor Load ({target_case_id})",
        load_type=load_type,
        element_loads=element_loads,
    ))


from .target_patterns import check_area_target_patterns


@dataclass(frozen=True)
class AreaLoadDistribution:
    """Load pattern IDs populated by one ``distribute_area_loads`` run."""

    created: Tuple[str, ...] = ()
    replaced: Tuple[str, ...] = ()
    deleted_loads: dict = field(default_factory=dict)

    @property
    def pattern_ids(self) -> Tuple[str, ...]:
        """All created and replaced pattern IDs in order of processing."""
        return self.created + self.replaced


def _distribute_polygon_area_load(
    al: AreaLoad,
    pressure: float,
    model: StructuralModel,
    nodes_map: Dict[Any, Any],
    *,
    is_3d: bool,
    design_action: str,
) -> List[DistributedLoad]:
    """Convert one explicit polygon ``AreaLoad`` into beam ``DistributedLoad`` instances."""
    node_ids = getattr(al, "node_ids", [])
    poly_nodes = [nodes_map[nid] for nid in node_ids if nid in nodes_map]
    if len(poly_nodes) < 3:
        return []
    x_coords = [n.x for n in poly_nodes]
    y_coords = [n.y for n in poly_nodes]
    lx = max(x_coords) - min(x_coords)
    ly = max(y_coords) - min(y_coords)

    edges: Set[Tuple[Any, Any]] = set()
    n_count = len(node_ids)
    for i in range(n_count):
        n_a, n_b = node_ids[i], node_ids[(i + 1) % n_count]
        edges.add((min(str(n_a), str(n_b)), max(str(n_a), str(n_b))))

    bounding_beams = [
        elem for elem in model.elements
        if (min(str(elem.start_node), str(elem.end_node)), max(str(elem.start_node), str(elem.end_node))) in edges
    ]
    if not bounding_beams:
        return []

    one_way = al.one_way
    span_axis = al.span_direction_axis
    out: List[DistributedLoad] = []
    for elem in bounding_beams:
        _, orientation = get_beam_span_and_orientation(elem, nodes_map, is_3d=is_3d)
        if one_way:
            if span_axis == "x":
                w_line = pressure * (lx / 2.0) if orientation == "y" else 0.0
            else:
                w_line = pressure * (ly / 2.0) if orientation == "x" else 0.0
        else:
            _, w_eq_short, w_eq_long = distribute_two_way_slab(
                pressure, min(lx, ly), max(lx, ly), design_action=design_action
            )
            short_orient = "x" if lx <= ly else "y"
            w_line = w_eq_short if orientation == short_orient else w_eq_long
        if w_line != 0.0:
            if is_3d:
                out.append(DistributedLoad(element_id=elem.id, wx=0.0, wy=0.0, wz=-w_line))
            else:
                out.append(DistributedLoad(element_id=elem.id, wx=0.0, wy=-w_line))
    return out


def _compute_case_area_loads(
    lc: LoadPattern,
    loads_to_process: List[AreaLoad],
    model: StructuralModel,
    nodes_map: Dict[Any, Any],
    *,
    is_3d: bool,
    design_action: str,
    tolerance: float,
) -> List[DistributedLoad]:
    """Compute and mark ('area') all distributed beam loads from ``loads_to_process`` in ``lc``."""
    from struct_core import Story

    new_element_loads: List[DistributedLoad] = []
    for al in loads_to_process:
        pressure = float(al.pressure)
        if abs(pressure) < 1e-9:
            continue
        node_ids = getattr(al, "node_ids", [])
        elev = getattr(al, "story_elevation", None)
        if node_ids and len(node_ids) >= 3:
            new_element_loads.extend(
                _distribute_polygon_area_load(
                    al, pressure, model, nodes_map, is_3d=is_3d, design_action=design_action
                )
            )
        elif elev is not None and getattr(al, "tributary_width", None) is not None:
            case_proxy = apply_floor_load_to_frame(
                model=model,
                pressure=pressure,
                tributary_width=float(al.tributary_width),
                target_case_id=lc.id,
                load_type=lc.load_type,
                stories=[Story(name=f"Elev_{float(elev):g}", elevation=float(elev))],
                tolerance=tolerance,
            ).pattern
            new_element_loads.extend(case_proxy.element_loads)
    return [dl.model_copy(update={"generated_by": "area"}) for dl in new_element_loads]


def distribute_area_loads_with_report(
    model: StructuralModel,
    target_case_id: Optional[str] = None,
    load_type_filter: Optional[LoadType] = None,
    design_action: str = "moment",
    tolerance: float = 0.05,
    clear_area_loads: bool = False,
    existing_loads: Optional[str] = None,
) -> Tuple[int, AreaLoadDistribution]:
    """Distribute ``AreaLoad`` pressures onto bounding beams, replacing only prior ``'area'`` loads.

    One-way panels place uniform tributary strip line loads (``q * L / 2``) on beams perpendicular
    to ``span_direction_axis``. Two-way panels place equivalent uniform line loads computed from
    45-degree yield-line trapezoidal/triangular tributary regions (``distribute_two_way_slab``,
    matching ``design_action`` ``'moment'`` or ``'shear'``). Refuses before writing when any
    target pattern holds manual or other-generator loads. Returns
    ``(count, AreaLoadDistribution(created, replaced))``.
    """
    nodes_map = {n.id: n for n in model.nodes}
    is_3d = detect_model_dimensionality(model, tolerance=tolerance) == "3d"

    matched: List[Tuple[LoadPattern, List[AreaLoad]]] = []
    for lc in model.load_patterns:
        if target_case_id is not None and str(lc.id).lower() != str(target_case_id).lower():
            continue
        raw_area_loads = getattr(lc, "area_loads", [])
        if not raw_area_loads:
            continue
        loads_to_process = [
            al for al in raw_area_loads
            if not (load_type_filter and al.load_type != load_type_filter)
        ]
        if loads_to_process:
            matched.append((lc, loads_to_process))

    plan = check_area_target_patterns(model, [lc for lc, _ in matched], existing_loads=existing_loads)

    computed = [
        (
            lc,
            loads_to_process,
            _compute_case_area_loads(
                lc, loads_to_process, model, nodes_map,
                is_3d=is_3d, design_action=design_action, tolerance=tolerance,
            ),
        )
        for lc, loads_to_process in matched
    ]

    total_loads_added = 0
    created: List[str] = []
    replaced: List[str] = []
    for lc, loads_to_process, marked_loads in computed:
        if marked_loads:
            had_area = any(dl.generated_by == "area" for dl in lc.element_loads)
            plan.distribute(lc, marked_loads)
            total_loads_added += len(marked_loads)
            (replaced if had_area else created).append(str(lc.id))
        if clear_area_loads:
            lc.area_loads = [al for al in lc.area_loads if al not in loads_to_process]

    return total_loads_added, AreaLoadDistribution(created=tuple(created), replaced=tuple(replaced), deleted_loads=plan.deleted)


def distribute_area_loads_to_beams(
    model: StructuralModel,
    target_case_id: Optional[str] = None,
    load_type_filter: Optional[LoadType] = None,
    design_action: str = "moment",
    tolerance: float = 0.05,
    clear_area_loads: bool = False,
    existing_loads: Optional[str] = None,
) -> int:
    """
    Scan model load patterns and convert AreaLoad panels into uniform beam line loads marked
    ``generated_by='area'``, replacing prior area-generated loads. One-way panels apply
    uniform tributary strip loads (``q * L / 2``); two-way panels apply equivalent uniform
    line loads from 45-degree yield-line tributary regions (moment or shear equivalent).

    Refuses before writing if any target pattern holds manual or other-generator loads. Returns the total
    number of distributed beam loads written.
    """
    total, _ = distribute_area_loads_with_report(
        existing_loads=existing_loads,
        model=model,
        target_case_id=target_case_id,
        load_type_filter=load_type_filter,
        design_action=design_action,
        tolerance=tolerance,
        clear_area_loads=clear_area_loads,
    )
    return total
