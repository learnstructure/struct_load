"""
Floor tributary loads keep full precision and group beam lines with the model tolerance
(ROADMAP P1 "Line loads rounded to 4 decimals of the model unit", 11 December 2026).

Before the fix, ``engine/tributary.py`` rounded every line load and loaded area to 4 decimals of
the model unit and rounded plan coordinates to 2 or 4 decimals to group beams on one line. Both
depend on the unit system. These tests use kip-in and SI models with values that the old rounding
changed.
"""

import math

import pytest
from struct_core import Units
from struct_core.structural_model import BeamElement, Node, StructuralModel

from struct_load.engine.tributary import apply_floor_load_to_frame
from struct_core import parse_units

PSF_TO_KSI = 1.0 / 144.0 / 1000.0  # 1 lb/ft^2 = 1/144 lb/in^2 = 1/144000 kip/in^2
M_TO_IN = 1.0 / 0.0254


def _portal_2d_kip_in() -> StructuralModel:
    """One-bay 2D portal frame in kip-in: 20 ft span, 12 ft story (gravity along -Y)."""
    nodes = [
        Node(id=1, x=0.0, y=0.0),
        Node(id=2, x=240.0, y=0.0),
        Node(id=3, x=0.0, y=144.0),
        Node(id=4, x=240.0, y=144.0),
    ]
    elements = [
        BeamElement(id="C1", start_node=1, end_node=3, section_id="SEC"),
        BeamElement(id="C2", start_node=2, end_node=4, section_id="SEC"),
        BeamElement(id="B1", start_node=3, end_node=4, section_id="SEC"),
    ]
    return StructuralModel(dimension="2D", nodes=nodes, elements=elements, )


def _floor_3d(xs, ys, z, units) -> StructuralModel:
    """One floor of a 3D frame on the grid ``xs`` by ``ys`` at elevation ``z``, with columns to z = 0."""
    nodes = []
    ids = {}
    nid = 1
    for zz in (0.0, z):
        for y in ys:
            for x in xs:
                nodes.append(Node(id=nid, x=x, y=y, z=zz))
                ids[(x, y, zz)] = nid
                nid += 1
    elements = []
    for x in xs:
        for y in ys:
            elements.append(BeamElement(id=f"C_{x}_{y}", start_node=ids[(x, y, 0.0)], end_node=ids[(x, y, z)], section_id="SEC"))
    for y in ys:
        for i in range(len(xs) - 1):
            elements.append(BeamElement(id=f"BX_{y}_{i}", start_node=ids[(xs[i], y, z)], end_node=ids[(xs[i + 1], y, z)], section_id="SEC"))
    for x in xs:
        for j in range(len(ys) - 1):
            elements.append(BeamElement(id=f"BY_{x}_{j}", start_node=ids[(x, ys[j], z)], end_node=ids[(x, ys[j + 1], z)], section_id="SEC"))
    return StructuralModel(dimension="3D", nodes=nodes, elements=elements, )


def _total_load(model: StructuralModel, case) -> float:
    nodes = {n.id: n for n in model.nodes}
    elems = {e.id: e for e in model.elements}
    total = 0.0
    for ld in case.element_loads:
        e = elems[ld.element_id]
        a, b = nodes[e.start_node], nodes[e.end_node]
        length = math.dist((a.x, a.y, a.z or 0.0), (b.x, b.y, b.z or 0.0))
        total += -ld.wz * length
    return total


def test_2d_kip_in_1psf_on_5ft_keeps_full_precision():
    """1 psf on a 5 ft (60 in) width: w = 1/144000 * 60 = 4.1667e-4 kip/in. The old rounding gave 0.0004."""
    case = apply_floor_load_to_frame(_portal_2d_kip_in(), pressure=1.0 * PSF_TO_KSI, tributary_width=60.0, load_type="live").pattern
    (load,) = case.element_loads
    assert load.element_id == "B1"
    assert load.wy == pytest.approx(-PSF_TO_KSI * 60.0, rel=1e-12)


def test_2d_kip_in_10psf_on_10ft_keeps_full_precision():
    """10 psf on a 10 ft (120 in) width: w = 0.0083333 kip/in. The old rounding gave 0.0083 (0.4% low)."""
    case = apply_floor_load_to_frame(_portal_2d_kip_in(), pressure=10.0 * PSF_TO_KSI, tributary_width=120.0, load_type="live").pattern
    (load,) = case.element_loads
    assert load.wy == pytest.approx(-10.0 * PSF_TO_KSI * 120.0, rel=1e-12)


@pytest.mark.parametrize("span", ["x", "y"])
def test_3d_one_way_kip_in_total_equals_pressure_times_area(span):
    """2 x 2 bays of 20 ft x 25 ft in kip-in, 50 psf: the sum of w * L equals q * A at rel 1e-12."""
    xs, ys = (0.0, 240.0, 480.0), (0.0, 300.0, 600.0)
    model = _floor_3d(xs, ys, 144.0, parse_units("kip, in"))
    q = 50.0 * PSF_TO_KSI
    case = apply_floor_load_to_frame(model, pressure=q, one_way_span=span, load_type="live").pattern
    assert _total_load(model, case) == pytest.approx(q * 480.0 * 600.0, rel=1e-12)


def test_3d_two_way_kip_in_total_equals_pressure_times_area():
    """Two-way panels of 20 ft x 25 ft in kip-in, 50 psf: the sum of w * L equals q * A at rel 1e-12."""
    xs, ys = (0.0, 240.0, 480.0), (0.0, 300.0, 600.0)
    model = _floor_3d(xs, ys, 144.0, parse_units("kip, in"))
    q = 50.0 * PSF_TO_KSI
    case_dist = apply_floor_load_to_frame(model, pressure=q, two_way=True, load_type="live")
    case = case_dist.pattern
    area = 480.0 * 600.0
    assert case_dist.loaded_floor_area == {144.0: area}
    assert _total_load(model, case) == pytest.approx(q * area, rel=1e-12)


def test_3d_two_way_si_grid_from_feet_keeps_spans_and_area():
    """A 20 ft x 24 ft panel in metres (6.096 m x 7.3152 m). The old 2-decimal coordinate rounding
    used 6.10 m x 7.32 m spans, and the area was rounded to 4 decimals (44.5935 for 44.5934592 m^2)."""
    lx, ly = 0.3048 * 20.0, 0.3048 * 24.0
    model = _floor_3d((0.0, lx), (0.0, ly), 3.6576, parse_units("kN, m"))
    q = 4.79
    case_dist = apply_floor_load_to_frame(model, pressure=q, two_way=True, load_type="live")
    case = case_dist.pattern
    (area,) = case_dist.loaded_floor_area.values()
    assert area == pytest.approx(lx * ly, rel=1e-12)
    assert _total_load(model, case) == pytest.approx(q * lx * ly, rel=1e-12)


def _one_way_drifted(scale: float) -> StructuralModel:
    """Two bays in X (6 m each), one bay in Y (5 m). The two segments of the beam line at y = 5 m have
    mid-points 5.000049 m and 5.000051 m, on either side of the old 4-decimal rounding boundary.
    ``scale`` converts metres to the model length unit."""
    pts = {
        1: (0.0, 0.0), 2: (6.0, 0.0), 3: (12.0, 0.0),
        4: (0.0, 5.000048), 5: (6.0, 5.000050), 6: (12.0, 5.000052),
    }
    nodes = []
    for nid, (x, y) in pts.items():
        nodes.append(Node(id=nid, x=x * scale, y=y * scale, z=0.0))
        nodes.append(Node(id=nid + 10, x=x * scale, y=y * scale, z=3.5 * scale))
    elements = [BeamElement(id=f"C{nid}", start_node=nid, end_node=nid + 10, section_id="SEC") for nid in pts]
    for eid, (a, b) in {"BX1": (11, 12), "BX2": (12, 13), "BX3": (14, 15), "BX4": (15, 16)}.items():
        elements.append(BeamElement(id=eid, start_node=a, end_node=b, section_id="SEC"))
    for eid, (a, b) in {"BY1": (11, 14), "BY2": (12, 15), "BY3": (13, 16)}.items():
        elements.append(BeamElement(id=eid, start_node=a, end_node=b, section_id="SEC"))
    return StructuralModel(dimension="3D", nodes=nodes, elements=elements)


def test_one_way_groups_segments_across_rounding_boundary_in_metres_and_inches():
    """Both segments of the y = 5 m line carry the full half-bay width, in metres and in inches."""
    q_si = 3.0  # kPa
    tol_m = 0.05
    case_m = apply_floor_load_to_frame(_one_way_drifted(1.0), pressure=q_si, one_way_span="y", tolerance=tol_m, load_type="live").pattern
    w_m = {ld.element_id: ld.wz for ld in case_m.element_loads}
    assert w_m["BX3"] == pytest.approx(-q_si * 2.5, rel=1e-5)
    assert w_m["BX4"] == w_m["BX3"]

    # Same geometry and tolerance in inches (kN, in): line loads scale by 0.0254 m/in.
    q_in = q_si * 0.0254 ** 2  # kN/in^2
    case_in = apply_floor_load_to_frame(
        _one_way_drifted(M_TO_IN), pressure=q_in, one_way_span="y", tolerance=tol_m * M_TO_IN
    , load_type="live").pattern
    w_in = {ld.element_id: ld.wz for ld in case_in.element_loads}
    assert set(w_in) == set(w_m)
    for eid, w in w_m.items():
        assert w_in[eid] == pytest.approx(w * 0.0254, rel=1e-9)


def _panel_drifted(scale: float) -> StructuralModel:
    """One 6 m x 5 m panel whose top corners are at y = 5.00499 m and 5.00501 m, on either side of
    the old 2-decimal rounding boundary (5.00 and 5.01). ``scale`` converts metres to the model unit."""
    pts = {1: (0.0, 0.0), 2: (6.0, 0.0), 3: (6.0, 5.00501), 4: (0.0, 5.00499)}
    nodes = []
    for nid, (x, y) in pts.items():
        nodes.append(Node(id=nid, x=x * scale, y=y * scale, z=0.0))
        nodes.append(Node(id=nid + 10, x=x * scale, y=y * scale, z=3.5 * scale))
    elements = [BeamElement(id=f"C{nid}", start_node=nid, end_node=nid + 10, section_id="SEC") for nid in pts]
    for eid, (a, b) in {"B1": (11, 12), "B2": (12, 13), "B3": (13, 14), "B4": (14, 11)}.items():
        elements.append(BeamElement(id=eid, start_node=a, end_node=b, section_id="SEC"))
    return StructuralModel(dimension="3D", nodes=nodes, elements=elements)


def test_two_way_panel_closes_across_rounding_boundary_in_metres_and_inches():
    """The panel is closed in metres and in inches, and the loads scale with the unit."""
    q_si = 3.0
    tol_m = 0.05
    case_m_dist = apply_floor_load_to_frame(_panel_drifted(1.0), pressure=q_si, two_way=True, tolerance=tol_m, load_type="live")
    case_m = case_m_dist.pattern
    w_m = {ld.element_id: ld.wz for ld in case_m.element_loads}
    assert set(w_m) == {"B1", "B2", "B3", "B4"}
    (area_m,) = case_m_dist.loaded_floor_area.values()
    assert area_m == pytest.approx(6.0 * 5.00499, rel=1e-12)  # grid line at the group's first value

    q_in = q_si * 0.0254 ** 2
    case_in_dist = apply_floor_load_to_frame(
        _panel_drifted(M_TO_IN), pressure=q_in, two_way=True, tolerance=tol_m * M_TO_IN
    , load_type="live")
    case_in = case_in_dist.pattern
    w_in = {ld.element_id: ld.wz for ld in case_in.element_loads}
    assert set(w_in) == set(w_m)
    for eid, w in w_m.items():
        assert w_in[eid] == pytest.approx(w * 0.0254, rel=1e-9)
    (area_in,) = case_in_dist.loaded_floor_area.values()
    assert area_in == pytest.approx(area_m * M_TO_IN ** 2, rel=1e-9)


def test_cluster_coordinates_and_index():
    """Values within the tolerance of a group's first value join that group; the index finds it."""
    from struct_load.engine.geometry import cluster_coordinates, coordinate_index

    grid = cluster_coordinates([5.00501, 0.0, 5.00499, 6.0], tolerance=0.05)
    assert grid == [0.0, 5.00499, 6.0]
    assert coordinate_index(5.00501, grid, tolerance=0.05) == 1
    with pytest.raises(ValueError, match="did not match"):
        coordinate_index(3.0, grid, tolerance=0.05)


def test_area_load_two_way_kip_in_keeps_line_loads_below_1e_6():
    """0.001 psf on a 20 ft x 25 ft AreaLoad panel in kip-in gives line loads of about 6e-7 kip/in. A former
    absolute threshold (|w| > 1e-6) dropped them without a message."""
    from struct_core import AreaLoad, LoadPattern
    from struct_load.engine.tributary import distribute_area_loads_to_beams

    z = 144.0
    model = _floor_3d((0.0, 240.0), (0.0, 300.0), z, parse_units("kip, in"))
    ids = {(n.x, n.y): n.id for n in model.nodes if n.z == z}
    q = 0.001 * PSF_TO_KSI
    al = AreaLoad(
        id="SLAB",
        pressure=q,
        load_type="dead",
        node_ids=[ids[(0.0, 0.0)], ids[(240.0, 0.0)], ids[(240.0, 300.0)], ids[(0.0, 300.0)]],
        one_way=False,
    )
    lc = LoadPattern(id="Dead", load_type="dead", area_loads=[al])
    model.load_patterns.append(lc)

    assert distribute_area_loads_to_beams(model, target_case_id="Dead", design_action="moment") == 4
    w = {ld.element_id: ld.wz for ld in lc.element_loads}
    s, m = 240.0, 300.0 / 240.0
    w_short = q * s / 3.0                                   # beams along X (short side, 240 in)
    w_long = q * s / 2.0 * (1.0 - 1.0 / (3.0 * m ** 2))     # beams along Y (long side, 300 in)
    assert w_short < 1e-6 and w_long < 1e-6
    assert w["BX_0.0_0"] == pytest.approx(-w_short, rel=1e-12)
    assert w["BX_300.0_0"] == pytest.approx(-w_short, rel=1e-12)
    assert w["BY_0.0_0"] == pytest.approx(-w_long, rel=1e-12)
    assert w["BY_240.0_0"] == pytest.approx(-w_long, rel=1e-12)
