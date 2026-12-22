"""
Partition weight in the effective seismic weight: ASCE 7-22 §12.7.2 item 2 includes, where provision for partitions
is made or is required by §4.3.2, the actual partition weight or 10 lb/ft² (0.48 kN/m²) of floor area, whichever is
greater. A given partition weight is a provision made. §4.3.2 requires one for an occupancy with the table's partition
allowance (offices) unless the live load is 80 lb/ft² (3.83 kN/m²) or greater (§4.3.2 Exception).

Model: one 2D bay, beam span 20 ft (6.096 m), tributary width 10 ft (3.048 m). The partition line load on the beam is
the pressure times the tributary width (hand values below).
"""

import pytest
from struct_core import (
    BeamElement,
    ElasticMaterial,
    Metadata,
    Node,
    Project,
    RectangularSection,
    StructuralModel,
    Support,
    parse_units,
)
from struct_load import LoadGenerator

FT = 0.3048  # m per ft (exact)
LBF = 4.4482216152605  # N per lbf (exact)
PSF_TO_KPA = LBF / FT**2 / 1000.0  # 1 psf = 0.04788 kPa
SPAN_FT, TRIB_FT = 20.0, 10.0
# Length scale and the tributary width of each unit system
LENGTH = {"lbf, ft": 1.0, "kip, ft": 1.0, "kN, m": FT}
# 1 psf in each model pressure unit
PSF = {"lbf, ft": 1.0, "kip, ft": 1.0e-3, "kN, m": PSF_TO_KPA}
# 1 model force per model length, in kN/m
LINE_TO_KN_PER_M = {"lbf, ft": LBF / 1000.0 / FT, "kip, ft": LBF / FT, "kN, m": 1.0}


def _bay(units: str) -> Project:
    s = LENGTH[units]
    nodes = [Node(id=1, x=0.0, y=0.0), Node(id=2, x=0.0, y=12.0 * s),
             Node(id=3, x=SPAN_FT * s, y=12.0 * s), Node(id=4, x=SPAN_FT * s, y=0.0)]
    mat = ElasticMaterial(id="C", E=1.0, rho=0.0)
    sections = [RectangularSection(id="S", material_id="C", b=1.0 * s, h=2.0 * s)]
    elements = [BeamElement(id=1, start_node=1, end_node=2, section_id="S"),
                BeamElement(id=2, start_node=2, end_node=3, section_id="S"),
                BeamElement(id=3, start_node=4, end_node=3, section_id="S")]
    model = StructuralModel(nodes=nodes, materials=[mat], sections=sections, elements=elements,
                            supports=[Support.fixed(node_id=1), Support.fixed(node_id=4)])
    return Project(units=parse_units(units), model=model, metadata=Metadata(title="bay", ))


def _partition_line_load(units: str, occupancy: str, partition_weight, **kwargs):
    """Apply gravity loads; return the beam's partition line load (model force per length, positive down) and the
    generator messages. None when no partition case is made."""
    project = _bay(units)
    gen = LoadGenerator()
    gen.apply_gravity_loads(project, occupancy=occupancy, superimposed_dead=0.0, include_self_weight=False,
                            tributary_width=TRIB_FT * LENGTH[units], partition_weight=partition_weight, **kwargs)
    if gen.partition_case is None:
        return None, gen.messages
    beam = [dl for dl in gen.partition_case.element_loads if dl.element_id == 2]
    return -sum(dl.wy for dl in beam), gen.messages


def test_office_partition_weight_below_minimum_is_raised_and_reported():
    # 5 psf < 10 psf: the minimum governs. 10 psf * 10 ft = 100 lbf/ft
    w, messages = _partition_line_load("lbf, ft", "office", 5.0)
    assert w == pytest.approx(100.0, rel=1e-12)
    assert len(messages) == 1
    assert "§12.7.2 item 2" in messages[0] and "5 psf" in messages[0] and "10 psf" in messages[0]


def test_office_partition_weight_above_minimum_is_kept():
    # 20 psf > 10 psf: the given weight governs. 20 psf * 10 ft = 200 lbf/ft
    w, messages = _partition_line_load("lbf, ft", "office", 20.0)
    assert w == pytest.approx(200.0, rel=1e-12)
    assert messages == []


def test_office_partition_weight_at_minimum_is_not_reported():
    # 0.01 ksf is the minimum itself, up to round-off: no message
    w, messages = _partition_line_load("kip, ft", "office", 0.010)
    assert w == pytest.approx(0.1, rel=1e-12)
    assert messages == []


def test_office_partition_weight_not_given_uses_the_minimum_and_reports_it():
    w, messages = _partition_line_load("lbf, ft", "office", None)
    assert w == pytest.approx(100.0, rel=1e-12)
    assert len(messages) == 1 and "not given" in messages[0] and "10 psf" in messages[0]


@pytest.mark.parametrize("occupancy, kwargs", [
    ("residential", {}),  # Table 4.3-1 live load without the §4.3.2 partition allowance
    ("office", {"custom_live_load": 60.0}),
    ("office", {"custom_live_load": 100.0}),  # §4.3.2 Exception: no provision required, but one is made
])
def test_a_given_partition_weight_is_a_provision_and_is_raised_to_the_minimum(occupancy, kwargs):
    # 5 psf given: a provision is made, so the 10 psf minimum governs. 10 psf * 10 ft = 100 lbf/ft
    w, messages = _partition_line_load("lbf, ft", occupancy, 5.0, **kwargs)
    assert w == pytest.approx(100.0, rel=1e-12)
    assert len(messages) == 1
    assert "provision for partitions is made" in messages[0] and "5 psf" in messages[0] and "10 psf" in messages[0]


@pytest.mark.parametrize("units", ["kip, ft", "lbf, ft", "kN, m"])
def test_office_custom_live_load_below_80_psf_requires_the_minimum(units):
    # §4.3.2: custom live load 60 psf < 80 psf, value omitted -> the minimum (100 lbf/ft, 0.1 kip/ft, 1.463 kN/m)
    w, messages = _partition_line_load(units, "office", None, custom_live_load=60.0 * PSF[units])
    expected = {"lbf, ft": 100.0, "kip, ft": 0.1, "kN, m": 0.48 * TRIB_FT * FT}[units]
    assert w == pytest.approx(expected, abs=5e-5)
    assert len(messages) == 1 and "not given" in messages[0] and "§4.3.2 requires" in messages[0]
    # The specified live load is the user's custom_live_load, not the table value
    assert "(custom_live_load)" in messages[0] and "Table 4.3-1" not in messages[0]


@pytest.mark.parametrize("units", ["kip, ft", "lbf, ft", "kN, m"])
@pytest.mark.parametrize("live_psf", [100.0, 80.0])
def test_office_custom_live_load_of_80_psf_or_more_needs_no_partition_case(units, live_psf):
    # §4.3.2 Exception: 80 psf (3.83 kPa; 80 psf = 3.8304 kPa) or greater, value omitted -> no partition case
    w, messages = _partition_line_load(units, "office", None, custom_live_load=live_psf * PSF[units])
    assert w is None and messages == []


def test_the_exception_compares_the_specified_live_load_without_the_partition_allowance(monkeypatch):
    # §4.3.2 Exception: "minimum specified live load" is the Table 4.3-1 value. A table occupancy of 70 psf plus the
    # 15 psf allowance applies 85 psf, but its specified 70 psf < 80 psf: the provision is required -> 100 lbf/ft
    import struct_load.codes.asce7_tables as tables
    import struct_load.generator as generator
    from struct_load import OccupancyLiveLoad

    occupancy = OccupancyLiveLoad(key="test_70", name="Test 70 psf", uniform_psf=70.0, uniform_kpa=3.35,
                                  partition_psf=15.0, partition_kpa=0.72)
    original = tables.lookup_occupancy
    lookup = lambda query: occupancy if query == "test_70" else original(query)
    monkeypatch.setattr(tables, "lookup_occupancy", lookup)
    monkeypatch.setattr(generator, "lookup_occupancy", lookup)
    w, messages = _partition_line_load("lbf, ft", "test_70", None)
    assert w == pytest.approx(100.0, rel=1e-12)
    assert len(messages) == 1 and "specified live load" in messages[0] and "70 psf below 80 psf" in messages[0]


def test_residential_without_a_partition_weight_has_no_partition_case():
    for partition_weight in (None, 0.0):
        w, messages = _partition_line_load("lbf, ft", "residential", partition_weight)
        assert w is None and messages == []


def test_zero_partition_weight_on_an_office_is_raised_to_the_minimum():
    # §4.3.2 requires the provision; 0 is below the minimum -> 100 lbf/ft, with the message
    w, messages = _partition_line_load("lbf, ft", "office", 0.0)
    assert w == pytest.approx(100.0, rel=1e-12)
    assert len(messages) == 1 and "0 psf is below" in messages[0]


@pytest.mark.parametrize("units", ["kip, ft", "lbf, ft", "kN, m"])
def test_partition_minimum_gives_the_same_weight_in_every_unit_system(units):
    # 5 psf in the model unit is raised to the minimum: 10 psf * 10 ft = 1.45939 kN/m in US customary units;
    # SI models use the code's 0.48 kN/m² * 3.048 m = 1.46304 kN/m (0.25% above, the rounding of the SI value).
    # The tributary distribution rounds line loads to 4 decimals of the model unit (1.46304 -> 1.463 kN/m).
    w, messages = _partition_line_load(units, "office", 5.0 * PSF[units])
    expected = {"lbf, ft": 100.0, "kip, ft": 0.1, "kN, m": 0.48 * TRIB_FT * FT}[units]
    assert w == pytest.approx(expected, abs=5e-5)
    assert w * LINE_TO_KN_PER_M[units] == pytest.approx(10.0 * TRIB_FT * LBF / 1000.0 / FT, rel=3e-3)
    assert len(messages) == 1


def test_negative_partition_weight_is_refused():
    with pytest.raises(ValueError, match="partition_weight"):
        _partition_line_load("lbf, ft", "office", -5.0)
