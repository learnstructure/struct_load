"""
Unit tests for struct_load engine subpackage (self-weight and tributary distribution).
"""

import pytest
from struct_core import (
    BeamElement,
    ElasticMaterial,
    Node,
    RectangularSection,
    StructuralModel,
)
from struct_load.engine.self_weight import (
    apply_self_weight,
    calculate_self_weight,
    calculate_section_area,
)
from struct_load.engine.tributary import (
    distribute_1d_tributary,
    distribute_two_way_slab,
    apply_floor_load_to_frame,
)
from struct_core import parse_units


def _build_portal_frame():
    nodes = [
        Node(id=1, x=0.0, y=0.0),
        Node(id=2, x=0.0, y=3.5),
        Node(id=3, x=6.0, y=3.5),
        Node(id=4, x=6.0, y=0.0),
    ]
    mat = ElasticMaterial(id="Conc", E=2.5e7, rho=2400.0)  # 2400 kg/m3
    sec_beam = RectangularSection(id="B1", material_id="Conc", b=0.30, h=0.50)  # Area = 0.15 m2
    sec_col = RectangularSection(id="C1", material_id="Conc", b=0.40, h=0.40)   # Area = 0.16 m2

    elements = [
        BeamElement(id=1, start_node=1, end_node=2, section_id="C1"),
        BeamElement(id=2, start_node=2, end_node=3, section_id="B1"),
        BeamElement(id=3, start_node=4, end_node=3, section_id="C1"),
    ]
    return StructuralModel( nodes=nodes, materials=[mat], sections=[sec_beam, sec_col], elements=elements)


def test_section_area():
    rec = RectangularSection(id="R1", material_id="M", b=0.30, h=0.50)
    assert calculate_section_area(rec) == pytest.approx(0.15)


def test_self_weight():
    model = _build_portal_frame()
    sw_case = calculate_self_weight(model, pattern_id="SW", units="kN, m")
    assert sw_case.id == "SW"
    assert len(sw_case.element_loads) == 3

    # For Beam 2 (b=0.30, h=0.50, rho=2400):
    # w = (2400 * 0.15 * 9.80665) / 1000 = ~3.53 kN/m
    beam_load = next(l for l in sw_case.element_loads if l.element_id == 2)
    assert beam_load.wy == pytest.approx(-3.53, rel=1e-2)


def test_tributary_1d_and_two_way():
    wx, wy = distribute_1d_tributary(pressure=2.5, tributary_width=4.0)
    assert wx == 0.0
    assert wy == -10.0  # 2.5 * 4 = 10 kN/m downward

    w_peak, w_short, w_long = distribute_two_way_slab(pressure=3.0, short_span=4.0, long_span=6.0)
    assert w_peak == 6.0  # 3.0 * (4 / 2) = 6.0
    assert w_short == 4.0 # 3.0 * (4 / 3) = 4.0
    assert w_long > w_short


def test_apply_floor_load_to_frame():
    model = _build_portal_frame()
    # Apply 2.0 kPa floor load with 5 m tributary width -> 10 kN/m on beam 2
    lc = apply_floor_load_to_frame(model, pressure=2.0, tributary_width=5.0, target_case_id="LL", load_type="live").pattern
    assert lc.id == "LL"
    assert len(lc.element_loads) == 1  # Only the horizontal beam 2
    assert lc.element_loads[0].element_id == 2
    assert lc.element_loads[0].wy == -10.0


def test_apply_self_weight_declarative():
    from struct_core import LoadPattern
    model = _build_portal_frame()
    model.load_patterns = [LoadPattern(id="DEAD", load_type="dead", self_weight_multiplier=1.0)]

    apply_self_weight(model, units="kN, m")
    dead_case = model.load_patterns[0]
    assert len(dead_case.element_loads) == 3
    assert dead_case.self_weight_multiplier == 1.0


def test_apply_self_weight_3d_with_unit_weight():
    from struct_core import Project, Metadata, Units, LoadPattern
    model = _build_portal_frame()
    # Add Z coordinate to make it 3D
    model.nodes[0].z = 0.0
    model.nodes[1].z = 3.0
    # Set explicit unit weight (e.g. concrete 24 kN/m3)
    model.materials[0].unit_weight = 24.0
    model.load_patterns = [LoadPattern(id="DEAD", load_type="dead", self_weight_multiplier=1.0)]

    proj = Project(units=parse_units("kN, m"), model=model, metadata=Metadata())
    apply_self_weight(proj)

    dead_case = proj.model.load_patterns[0]
    assert len(dead_case.element_loads) == 3
    # Beam 2 area = 0.15 m2 * 24 kN/m3 = 3.6 kN/m acting along -Z
    beam_ld = next(l for l in dead_case.element_loads if l.element_id == 2)
    assert beam_ld.wz == pytest.approx(-3.6)
    assert beam_ld.wy == 0.0
    assert dead_case.self_weight_multiplier == 1.0


def test_self_weight_needs_a_material_density():
    """No density is assumed: a material with neither unit_weight nor rho cannot give a self-weight."""
    model = _build_portal_frame()
    model.materials[0] = model.materials[0].model_copy(update={"unit_weight": None, "rho": 0.0})
    with pytest.raises(ValueError, match="has no density"):
        calculate_self_weight(model, pattern_id="SW", units="kN, m")


def test_c16_materialization():
    from struct_core import LoadPattern

    model = _build_portal_frame()
    model.load_patterns = [LoadPattern(id="D", load_type="dead", self_weight_multiplier=0.5)]
    apply_self_weight(model, units="kN, m")
    apply_self_weight(model, units="kN, m")
    case = model.load_patterns[0]
    assert case.self_weight_multiplier == 0.5
    assert len(case.element_loads) == 3
    assert case.element_loads[1].wy == pytest.approx(-0.5 * 2.4 * 0.15 * 9.80665)
    apply_self_weight(model, units="kN, m", target_case_id="D", self_weight_multiplier=0)
    assert not case.element_loads and not calculate_self_weight(model, "D", units="kN, m").element_loads


def test_c16_gravity_refresh():
    from struct_load import LoadGenerator

    model = _build_portal_frame()
    generator = LoadGenerator(units="kN, m")
    inputs = dict(occupancy="office", tributary_width=5.0, superimposed_dead=1.5, include_self_weight=True)
    dead, _ = generator.apply_gravity_loads(model, **inputs)
    assert dead.self_weight_multiplier == 1.0
    dead.self_weight_multiplier = 1.2
    dead, _ = generator.apply_gravity_loads(model, **inputs)
    beam = [dl for dl in dead.element_loads if dl.element_id == 2]
    assert sum(dl.wy for dl in beam if dl.is_self_weight) == pytest.approx(-1.2 * 2.4 * 0.15 * 9.80665)
    assert sum(dl.wy for dl in beam if not dl.is_self_weight) == pytest.approx(-7.5)
