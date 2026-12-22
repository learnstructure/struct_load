"""
Unit tests for LoadGenerator end-to-end load workflow.
"""

import pytest
from struct_core import (
    BeamElement,
    ElasticMaterial,
    Node,
    Project,
    RectangularSection,
    StructuralModel,
    Support,
)
from helpers import make_seismic_criteria
from struct_load.generator import LoadGenerator
from helpers import elf_parameters


@pytest.mark.parametrize("method", ["LRFD", "ASD"])
def test_c26_fluid(method):
    from struct_core import LoadPattern
    p = _build_test_frame()
    p.model.load_patterns = [LoadPattern(id="D", load_type="dead"), LoadPattern(id="Tank", load_type="fluid"),
                          LoadPattern(id="Pipe", load_type="fluid"), LoadPattern(id="L", load_type="live"),
                          LoadPattern(id="W", load_type="wind", direction="x")]
    combos = LoadGenerator(units="kN, m").generate_combinations(p, design_method=method)
    for combo in combos:
        if combo.combination_type != "linear_add":
            continue
        factors = {f.case_id: f.factor for f in combo.factors}
        # ASCE 7-22 pp. 7–9. No F in 5a (strength) or 7a (ASD).
        if factors["D"] < 1:
            assert "Tank" not in factors and "Pipe" not in factors
        else:
            assert factors["Tank"] == factors["Pipe"] == factors["D"]


@pytest.mark.parametrize("method,expected", [
    ("LRFD", {1.4: 1.2, 0.7: 0.9}), ("ASD", {1.14: 1., 1.105: 1., 0.46: 0.6}),
])
def test_c26_seismic_fluid(method, expected):
    from struct_load import generate_asce7_combinations
    combos = generate_asce7_combinations(dead_case_id="D", seismic_case_id="EQ", sds=1., rho=1.,
                                         fluid_pattern_ids=["Tank"], design_method=method)
    # §12.4.2.2, p. 122: E_v = 0.2D here. Only D takes the vertical seismic term.
    rows = [{f.case_id: f.factor for f in c.factors} for c in combos]
    assert {r["D"]: r["Tank"] for r in rows if "EQ" in r} == expected


@pytest.mark.parametrize("method", ["LRFD", "ASD"])
@pytest.mark.parametrize("kind,clause", [("soil", "2.3.1"), ("temperature", "2.3.4"), ("other", "2.3.5")])
def test_c26_refusal(method, kind, clause):
    from struct_core import LoadPattern
    p = _build_test_frame()
    p.model.load_patterns = [LoadPattern(id="D", load_type="dead"), LoadPattern(id="TankWall", load_type=kind)]
    gen = LoadGenerator(units="kN, m")
    with pytest.raises(ValueError) as error:
        gen.generate_combinations(p, design_method=method)
    assert "TankWall" in str(error.value) and clause in str(error.value)
    assert not p.model.load_combinations


def test_c26_partition():
    from struct_core import LoadPattern
    p = _build_test_frame()
    p.model.load_patterns = [LoadPattern(id="D", load_type="dead"), LoadPattern(id="Walls", load_type="partition")]
    gen = LoadGenerator(units="kN, m")
    combos = gen.generate_combinations(p)
    assert all(f.case_id != "Walls" for c in combos for f in c.factors)
    assert "Walls" in gen.messages[0]
    assert "mass only (ASCE 7-22 §12.7.2); the §4.3.2 partition allowance belongs in the live load" in gen.messages[0]


def test_c26_coverage():
    from struct_core import (AreaLoad, DistributedLoad, ElementPointLoad, LoadPattern, CombinationFactor,
                             LoadCombination, PointLoad, ShellLoad)
    from struct_load import patterns_outside_combinations
    m = _build_test_frame().model
    loads = [PointLoad(node_id=2, fy=-1., generated_by="gravity")]
    m.load_patterns = [LoadPattern(id="A", load_type="live", point_loads=loads),
                    LoadPattern(id="Empty", load_type="live"),
                    LoadPattern(id="Walls", load_type="partition", point_loads=loads),
                    LoadPattern(id="Weight", load_type="dead", self_weight_multiplier=1.),
                    LoadPattern(id="New", load_type="live", point_loads=loads),
                    LoadPattern(id="Beam", load_type="other", element_loads=[DistributedLoad(element_id=2, wy=-2.)]),
                    LoadPattern(id="Point", load_type="other", element_point_loads=[ElementPointLoad(element_id=2, fy=-1.)]),
                    LoadPattern(id="Panel", load_type="live", area_loads=[AreaLoad(pressure=1., load_type="live", node_ids=[1, 2, 3, 4])]),
                    LoadPattern(id="Shell", load_type="other", shell_loads=[ShellLoad(element_ids=["S1"], pressure=-1., direction="z")]),
                    LoadPattern(id="Auto", load_type="wind", direction="x", auto_load="ASCE 7-22")]
    assert not patterns_outside_combinations(m).missing
    m.load_combinations = [LoadCombination(id="Outer", factors=[CombinationFactor(case_id="Inner")]),
                           LoadCombination(id="Inner", factors=[CombinationFactor(case_id="A"),
                                                                CombinationFactor(case_id="New", factor=0.)])]
    report = patterns_outside_combinations(m)
    assert report.missing == ["Weight", "New", "Beam", "Point", "Panel", "Shell", "Auto"]
    assert report.mass_only == ["Walls"]


def test_c22_combination_terms():
    from struct_core import LoadPattern
    from struct_core.structural_model.loads import VALID_LOAD_TYPES
    from struct_load import combination_term

    expected = {"dead": "D", "super_dead": "D", "live": "L", "storage_live": "L",
                "roof_live": "Lr", "snow": "S", "wind": "W", "seismic": "E",
                "partition": None, "soil": None, "fluid": "F", "temperature": None, "other": None}
    assert set(expected) == set(VALID_LOAD_TYPES)
    for kind, term in expected.items():
        direction = "x" if kind in ("wind", "seismic") else None
        assert combination_term(LoadPattern(id="Dead", load_type=kind, direction=direction)) == term
    with pytest.raises(ValueError, match="load_type"):
        LoadPattern(id="Live")


def _build_test_frame():
    nodes = [
        Node(id=1, x=0.0, y=0.0),
        Node(id=2, x=0.0, y=3.5),
        Node(id=3, x=6.0, y=3.5),
        Node(id=4, x=6.0, y=0.0),
    ]
    mat = ElasticMaterial(id="Concrete_4ksi", E=2.5e7, rho=2400.0)
    sec_beam = RectangularSection(id="Beam", material_id="Concrete_4ksi", b=0.30, h=0.50)
    sec_col = RectangularSection(id="Col", material_id="Concrete_4ksi", b=0.40, h=0.40)
    elements = [
        BeamElement(id=1, start_node=1, end_node=2, section_id="Col"),
        BeamElement(id=2, start_node=2, end_node=3, section_id="Beam"),
        BeamElement(id=3, start_node=4, end_node=3, section_id="Col"),
    ]
    supports = [Support.fixed(node_id=1), Support.fixed(node_id=4)]
    model = StructuralModel(nodes=nodes, materials=[mat], sections=[sec_beam, sec_col], elements=elements, supports=supports)
    return Project(units="kN, m", model=model)


def test_load_generator_gravity_and_combinations():
    project = _build_test_frame()
    gen = LoadGenerator(units="kN, m")

    # 1. Apply gravity loads (Office occupancy + 5m tributary + self weight)
    dead_case, live_case = gen.apply_gravity_loads(
        project,
        occupancy="office",
        tributary_width=5.0,
        superimposed_dead=1.5,
        include_self_weight=True,
    )
    assert dead_case.id == "Dead"
    assert live_case.id == "Live"
    # Office floors carry a partition allowance: the partition weight case feeds the seismic weight
    assert [lc.id for lc in project.model.load_patterns] == ["Dead", "Live", "PartitionWeight"]

    # Beam 2 carries SDL and self-weight as separate entries; only the self-weight entry is flagged
    b2_dead = [l for l in dead_case.element_loads if l.element_id == 2]
    # SDL = 1.5 kPa * 5m = 7.5 kN/m; SW = 2400 * 0.15 * 9.81 / 1000 = ~3.53 kN/m -> total ~ 11.03 kN/m
    assert sum(l.wy for l in b2_dead) == pytest.approx(-11.03, rel=0.05)
    assert [l.is_self_weight for l in b2_dead].count(True) == 1
    assert sum(l.wy for l in b2_dead if l.is_self_weight) == pytest.approx(-3.53, rel=0.05)

    # Verify beam 2 has office live load (2.40 + 0.72 = 3.12 kPa * 5m = 15.6 kN/m)
    b2_live = next(l for l in live_case.element_loads if l.element_id == 2)
    assert b2_live.wy == pytest.approx(-15.6, rel=0.05)

    # 2. Apply lateral seismic load
    project.seismic_criteria = make_seismic_criteria(sds=0.75, sd1=0.40, s1=0.30, system_type=None, r_factor=8.0, directions=("x",))
    eq_case, elf_res = gen.apply_lateral_seismic(project, parameters=elf_parameters(project, system_type="all_other"))
    assert eq_case.id == "EQ_X"
    assert len(eq_case.point_loads) == 1
    assert eq_case.point_loads[0].fx > 0.0

    # 3. Generate LRFD load combinations
    combs = gen.generate_combinations(project, design_method="LRFD")
    assert len(combs) >= 3
    comb_ids = [c.id for c in combs]
    assert "COMB_1.4D" in comb_ids
    assert "COMB_1.2D+1.6L" in comb_ids
    # Criteria sds=0.75 adds Ev = 0.2*0.75*D = 0.15D -> 1.2 + 0.15 = 1.35D (ASCE 7-22 §2.3.6)
    assert "COMB_1.35D+1.0L+1.0E" in comb_ids
    assert len(project.model.load_combinations) == len(combs)


def test_generate_combinations_factors_every_dead_case():
    """Models with separate self-weight and superimposed dead cases get the dead factor on both."""
    from struct_core import LoadPattern

    project = _build_test_frame()
    project.model.load_patterns = [
        LoadPattern(id="DEAD", load_type="dead", self_weight_multiplier=1.0),
        LoadPattern(id="SuperDead", load_type="super_dead"),
        LoadPattern(id="LIVE", load_type="live"),
    ]
    combs = LoadGenerator(units="kN, m").generate_combinations(project)
    by_id = {c.id: {f.case_id: f.factor for f in c.factors} for c in combs}
    assert by_id["COMB_1.4D"] == {"DEAD": 1.4, "SuperDead": 1.4}
    assert by_id["COMB_1.2D+1.6L"] == {"DEAD": 1.2, "SuperDead": 1.2, "LIVE": 1.6}


def test_generate_combinations_reports_omitted_load_patterns():
    """Load cases left out of generated combinations (partition or duplicates) are
    reported in LoadGenerator.messages with their ID, type, and reason."""
    from struct_core import LoadPattern

    project = _build_test_frame()
    project.model.load_patterns = [
        LoadPattern(id="DEAD", load_type="dead", self_weight_multiplier=1.0),
        LoadPattern(id="LIVE", load_type="live"),
        LoadPattern(id="FLUID", load_type="fluid"),
        LoadPattern(id="PartitionWeight", load_type="partition"),
        LoadPattern(id="WX1", load_type="wind", direction="x"),
        LoadPattern(id="WX2", load_type="wind", direction="x"),
    ]
    gen = LoadGenerator(units="kN, m")
    combs = gen.generate_combinations(project)
    assert len(combs) > 0
    assert len(gen.messages) == 2
    text = "\n".join(gen.messages)
    for case_id, kind in (
        ("PartitionWeight", "partition"),
        ("WX2", "wind"),
    ):
        assert any(case_id in m and kind in m for m in gen.messages), f"Missing message for {case_id} ({kind}): {text}"


def test_calculate_model_seismic_weight_includes_beam_self_weight_with_superdead():
    """Superimposed dead loads (is_self_weight=False) on beams must not suppress beam self-weight."""
    from struct_core import DistributedLoad, LoadPattern, Story
    from struct_load import apply_self_weight, calculate_mass_source, create_asce7_mass_source

    model = StructuralModel(
        dimension="3D",
        vertical_axis="z",

        nodes=[
            Node(id="1", x=0.0, y=0.0, z=0.0),
            Node(id="2", x=6.0, y=0.0, z=0.0),
            Node(id="3", x=0.0, y=0.0, z=3.5),
            Node(id="4", x=6.0, y=0.0, z=3.5),
        ],
        supports=[Support.fixed_3d("1"), Support.fixed_3d("2")],
        materials=[ElasticMaterial(id="C28", E=25e6, nu=0.2, unit_weight=24.0)],
        sections=[
            RectangularSection(id="COL", material_id="C28", b=0.4, h=0.4),
            RectangularSection(id="BM", material_id="C28", b=0.3, h=0.5),
        ],
        elements=[
            BeamElement(id="C1", start_node="1", end_node="3", section_id="COL"),
            BeamElement(id="C2", start_node="2", end_node="4", section_id="COL"),
            BeamElement(id="B1", start_node="3", end_node="4", section_id="BM"),
        ],
        base_elevation=0.0,
        stories=[Story(name="Roof", elevation=3.5)],
        load_patterns=[
            LoadPattern(id="DEAD", load_type="dead", self_weight_multiplier=1.0),
            LoadPattern(
                id="SuperDead",
                load_type="super_dead",
                self_weight_multiplier=0.0,
                element_loads=[DistributedLoad(element_id="B1", wz=-10.0, is_self_weight=False)],
            ),
        ],
    )
    gen = LoadGenerator(units="kN, m")
    w_stories = gen.calculate_model_seismic_weight(model, [3.5], base_elevation=0.0)
    # 2 columns above mid-height: 2 * 24.0 * 0.16 * (3.5 / 2) = 13.44 kN
    # 1 beam self-weight: 24.0 * 0.15 * 6.0 = 21.60 kN
    # SuperDead on beam: 10.0 * 6.0 = 60.00 kN -> total = 95.04 kN
    expected = 13.44 + 21.60 + 60.00
    assert w_stories == {"x": [pytest.approx(expected, rel=1e-6)], "y": [pytest.approx(expected, rel=1e-6)]}

    ms = create_asce7_mass_source(model, units="kN, m", include_element_mass=True)
    ms_res = calculate_mass_source(model, mass_source=ms, units="kN, m", base_elevation=0.0)
    assert ms_res.story_weights["x"][3.5] == pytest.approx(expected, rel=1e-6)
    assert ms_res.total_seismic_weight["x"] == pytest.approx(expected, rel=1e-6)
    assert ms_res.total_mass["x"] * ms_res.gravity_accel == pytest.approx(expected + 13.44, rel=1e-6)

    # Also verify materialized self-weight (is_self_weight=True) is not double-counted
    model_mat = model.model_copy(deep=True)
    apply_self_weight(model_mat, target_case_id="DEAD", units="kN, m")
    w_mat = gen.calculate_model_seismic_weight(model_mat, [3.5], base_elevation=0.0)
    assert w_mat == {"x": [pytest.approx(expected, rel=1e-6)], "y": [pytest.approx(expected, rel=1e-6)]}
