"""C6: the automatic ASCE 7-22 §12.7.2 mass source selects patterns by LoadPattern.load_type, never by ID or name.

Effective seismic weight W (ASCE 7-22 §12.7.2, p. 123): dead load 1.0; item 1 storage live 0.25; item 2 partitions
1.0; item 4 snow 0.15 where p_f exceeds 45 psf; item 6 fluids 1.0; general floor live load is not part of W.
"""

import pytest
from struct_core import (
    BeamElement,
    ConcreteMaterial,
    DistributedLoad,
    LoadPattern,
    Node,
    PointLoad,
    Project,
    RectangularSection,
    StructuralModel,
    Support,
    conversion_factor,
)
from helpers import make_seismic_criteria
from struct_load import LoadGenerator, apply_self_weight, calculate_mass_source, create_asce7_mass_source
from struct_core import parse_units
from helpers import elf_parameters

TYPED = [
    ("DL", "dead"),
    ("WALL", "dead"),
    ("Dead", "dead"),
    ("SDL_X", "super_dead"),
    ("Apartment", "live"),
    ("STOR", "storage_live"),
    ("P", "partition"),
    ("TANK", "fluid"),
]


def _patterns(types, units="kN, m"):
    return StructuralModel(load_patterns=[LoadPattern(id=cid, load_type=t, direction="x" if t in ("wind", "seismic") else None)
                                          for cid, t in types])


def test_patterns_are_selected_by_load_type_not_by_id():
    """Before C6: [('Dead', 1.0), ('SDL_X', 1.0), ('STOR', 0.25), ('Apartment', 1.0)...] from ID substrings; DL, WALL,
    P, and TANK were left out and the live pattern Apartment became a partition ('part')."""
    messages = []
    ms = create_asce7_mass_source(_patterns(TYPED), units="kN, m", messages=messages)
    factors = {f.pattern_id: f.factor for f in ms.factors}
    assert factors == {"DL": 1.0, "WALL": 1.0, "Dead": 1.0, "SDL_X": 1.0, "STOR": 0.25, "P": 1.0, "TANK": 1.0}
    assert len(messages) == 1
    assert "['Apartment'] (general floor live load is not part of W" in messages[0]


def test_patterns_not_part_of_w_are_reported_with_the_reason():
    types = [("D", "dead"), ("Lr", "roof_live"), ("W_X", "wind"), ("EQ_X", "seismic"), ("T", "temperature"),
             ("H", "soil"), ("MISC", "other")]
    messages = []
    ms = create_asce7_mass_source(_patterns(types), units="kN, m", messages=messages)
    assert [f.pattern_id for f in ms.factors] == ["D"]
    text = messages[0]
    for cid, phrase in (("Lr", "roof live load"), ("W_X", "wind load"), ("EQ_X", "seismic load"),
                        ("T", "temperature load"), ("H", "soil load"), ("MISC", "load type 'other'")):
        assert f"['{cid}'] ({phrase} is not part of W" in text


def test_explicit_ids_are_used_exactly_and_not_selected_again_by_type():
    """A category given as IDs uses exactly those; a pattern named in a list is not counted again by its type."""
    model = _patterns([("D", "dead"), ("PUMP", "dead"), ("STOR", "storage_live"), ("STOR2", "storage_live")])
    messages = []
    ms = create_asce7_mass_source(model, units="kN, m", storage_live_pattern_ids=["STOR"], equipment_pattern_ids=["PUMP"],
                                  messages=messages)
    assert [(f.pattern_id, f.factor) for f in ms.factors] == [("D", 1.0), ("STOR", 0.25), ("PUMP", 1.0)]
    assert "['STOR2'] (load type 'storage_live', but storage_live_pattern_ids was given without it)" in messages[0]


def test_an_explicit_id_that_names_no_pattern_is_refused():
    """Before C6 the ID went into the mass source and calculate_mass_source skipped it without a message."""
    with pytest.raises(ValueError, match=r"storage_live_pattern_ids: 'STORAGE'"):
        create_asce7_mass_source(_patterns(TYPED), units="kN, m", storage_live_pattern_ids=["STORAGE"])


def test_an_id_given_twice_is_refused():
    with pytest.raises(ValueError, match="counted twice"):
        create_asce7_mass_source(_patterns(TYPED), units="kN, m", dead_pattern_ids=["DL"], equipment_pattern_ids=["DL"])


def test_an_other_pattern_counts_only_when_named():
    model = StructuralModel( load_patterns=[LoadPattern(id="DEAD", load_type="dead"), LoadPattern(load_type="other", id="X1")])
    assert [(f.pattern_id, f.factor) for f in create_asce7_mass_source(model, units="kN, m").factors] == [("DEAD", 1.0)]
    ms = create_asce7_mass_source(model, units="kN, m", equipment_pattern_ids=["X1"])
    assert [(f.pattern_id, f.factor) for f in ms.factors] == [("DEAD", 1.0), ("X1", 1.0)]


@pytest.mark.parametrize(
    "units, pf, factor",
    [
        ("lb, ft", 45.0, 0.0),
        ("lb, ft", 45.05, 0.15),
        ("kN, m", 45.0 * conversion_factor("lb, ft", "kN, m", "pressure"), 0.0),
        ("kN, m", 45.05 * conversion_factor("lb, ft", "kN, m", "pressure"), 0.15),
    ],
)
def test_snow_pattern_by_type_at_and_above_45_psf(units, pf, factor):
    """Item 4: 0.15 where p_f exceeds 45 psf (2.1546 kN/m^2 converted); at 45 psf the snow is reported left out."""
    messages = []
    ms = create_asce7_mass_source(_patterns([("D", "dead"), ("ROOF_S", "snow")], units), units=units, flat_roof_snow_pressure=pf,
                                  messages=messages)
    assert {f.pattern_id: f.factor for f in ms.factors}.get("ROOF_S", 0.0) == factor
    if factor == 0.0:
        assert "['ROOF_S'] (p_f = " in messages[0] and "does not exceed 45 psf" in messages[0]
    else:
        assert len(messages) == 1
        assert "['ROOF_S']" in messages[0] and "15%" in messages[0] and "(stated) exceeds 45 psf" in messages[0]


def test_create_asce7_mass_source_reads_snow_records_uses_largest_refuses_manual_snow_and_unknown_units():
    """Part B item 5: p_f comes from SnowRecord (largest when several), manual snow without p_f is refused,
    and missing/unknown units are refused (no 'kN, m' fallback)."""
    from struct_core import SnowRecord, Units

    rec_low = SnowRecord(
        flat_roof_snow_load=1.5, ground_snow_load=2.1, exposure_factor_ce=1.0, thermal_factor_ct=1.0, risk_category="II"
    )
    rec_high = SnowRecord(
        flat_roof_snow_load=2.5, ground_snow_load=3.5, exposure_factor_ce=1.0, thermal_factor_ct=1.0, risk_category="II"
    )
    # Single snow pattern > 45 psf (2.5 kPa > 2.1546 kPa): included at 0.15 and reported
    msgs_hi: list[str] = []
    model_hi = StructuralModel( load_patterns=[
        LoadPattern(id="D", load_type="dead"),
        LoadPattern(id="S1", load_type="snow", snow_record=rec_high),
    ])
    ms_hi = create_asce7_mass_source(model_hi, units="kN, m", messages=msgs_hi)
    assert {f.pattern_id: f.factor for f in ms_hi.factors} == {"D": 1.0, "S1": 0.15}
    assert any("from snow pattern 'S1' record" in m and "exceeds 45 psf" in m for m in msgs_hi)

    # Single snow pattern <= 45 psf: excluded and reported
    msgs_lo: list[str] = []
    model_lo = StructuralModel( load_patterns=[
        LoadPattern(id="D", load_type="dead"),
        LoadPattern(id="S1", load_type="snow", snow_record=rec_low),
    ])
    ms_lo = create_asce7_mass_source(model_lo, units="kN, m", messages=msgs_lo)
    assert {f.pattern_id: f.factor for f in ms_lo.factors} == {"D": 1.0}
    assert any("from snow pattern 'S1' record" in m and "does not exceed 45 psf" in m for m in msgs_lo)

    # Several snow patterns: largest p_f governs and is reported
    msgs_multi: list[str] = []
    model_multi = StructuralModel( load_patterns=[
        LoadPattern(id="D", load_type="dead"),
        LoadPattern(id="S_LO", load_type="snow", snow_record=rec_low),
        LoadPattern(id="S_HI", load_type="snow", snow_record=rec_high),
    ])
    ms_multi = create_asce7_mass_source(model_multi, units="kN, m", messages=msgs_multi)
    assert {f.pattern_id: f.factor for f in ms_multi.factors} == {"D": 1.0, "S_LO": 0.15, "S_HI": 0.15}
    assert any("largest of snow records" in m and "governing 'S_HI'" in m for m in msgs_multi)

    # Manual snow pattern without SnowRecord and without flat_roof_snow_pressure -> refused
    model_manual = _patterns([("D", "dead"), ("S_MAN", "snow")], units="kN, m")
    with pytest.raises(ValueError, match=r"snow pattern\(s\) \['S_MAN'\] have no recorded flat roof snow load"):
        create_asce7_mass_source(model_manual, units="kN, m")
    # Stated flat_roof_snow_pressure works on the same model, and excluding S_MAN works cleanly
    ms_stated = create_asce7_mass_source(model_manual, units="kN, m", flat_roof_snow_pressure=2.5)
    assert {f.pattern_id: f.factor for f in ms_stated.factors} == {"D": 1.0, "S_MAN": 0.15}
    assert [f.pattern_id for f in create_asce7_mass_source(model_manual, units="kN, m", snow_pattern_ids=[]).factors] == ["D"]

    # Unknown / missing units refused (no silent "kN, m" fallback)
    no_units = StructuralModel(load_patterns=[LoadPattern(id="D", load_type="dead")])
    with pytest.raises(ValueError, match="Units are required"):
        create_asce7_mass_source(no_units)
    with pytest.raises(ValueError):
        create_asce7_mass_source(no_units, units="bogus, units")
    assert isinstance(parse_units("kN, m"), Units)


def test_self_weight_pattern_created_by_apply_self_weight_is_dead():
    """apply_self_weight without a target creates the self-weight pattern, typed dead. It carries only member
    self-weight, so the source with element mass does not list it (its mass is the element mass, decision D17); listed
    by ID, or in a source without element mass, it is included."""
    model = _portal()
    model.load_patterns = []
    apply_self_weight(model, units="kN, m")
    assert [(lc.id, lc.load_type) for lc in model.load_patterns] == [("DEAD", "dead")]
    messages: list = []
    assert [f.pattern_id for f in create_asce7_mass_source(model, units="kN, m", messages=messages).factors] == []
    assert "['DEAD'] (member self-weight only" in messages[0]
    assert [f.pattern_id for f in create_asce7_mass_source(model, units="kN, m", dead_pattern_ids=["DEAD"]).factors] == ["DEAD"]
    assert [f.pattern_id for f in create_asce7_mass_source(model, units="kN, m", include_element_mass=False).factors] == ["DEAD"]


def _portal() -> StructuralModel:
    """2D portal, 6 m bay, 3.5 m story; three 0.3 m x 0.3 m members of 23.56 kN/m^3 concrete."""
    rc = dict(material_id="CONC", rebar_material_id="CONC", transverse_rebar_material_id="CONC", cover=0.04)
    return StructuralModel(

        nodes=[Node(id=1, x=0.0, y=0.0), Node(id=2, x=0.0, y=3.5), Node(id=3, x=6.0, y=3.5), Node(id=4, x=6.0, y=0.0)],
        elements=[
            BeamElement(id=1, start_node=1, end_node=2, section_id="S"),
            BeamElement(id=2, start_node=2, end_node=3, section_id="S"),
            BeamElement(id=3, start_node=4, end_node=3, section_id="S"),
        ],
        materials=[ConcreteMaterial(id="CONC", fc=27580.0, E=2.5e7, nu=0.2, unit_weight=23.56)],
        sections=[RectangularSection(id="S", b=0.3, h=0.3, **rc)],
        supports=[Support.fixed(node_id=1), Support.fixed(node_id=4)],
        load_patterns=[
            LoadPattern(id="DL", load_type="dead", element_loads=[DistributedLoad(element_id=2, wy=-20.0)],
                     point_loads=[PointLoad(node_id=2, fy=-10.0)]),
            LoadPattern(id="WALL", load_type="dead", point_loads=[PointLoad(node_id=3, fy=-15.0)]),
            LoadPattern(id="Apartment", load_type="live", element_loads=[DistributedLoad(element_id=2, wy=-10.0)]),
        ],
    )


# Hand value of W above the base: beam self-weight 23.56 x 0.09 x 6 = 12.7224 kN plus the upper halves of the two
# columns 2 x 23.56 x 0.09 x 1.75 = 7.4214 kN; DL 20 x 6 + 10 = 130 kN; WALL 15 kN; Apartment (live) not included.
W_HAND = 23.56 * 0.09 * 6.0 + 2 * 23.56 * 0.09 * 1.75 + 20.0 * 6.0 + 10.0 + 15.0


def test_elf_seismic_weight_of_a_frame_with_a_dead_pattern_named_dl():
    """Before C6 the ELF W held self-weight only: DL and WALL have no 'dead' in their IDs. The self-weight
    materialized into DL is counted once (element mass from density; is_self_weight loads skipped)."""
    model = _portal()
    apply_self_weight(model, target_case_id="DL", units="kN, m")
    assert any(dl.is_self_weight for dl in model.load_patterns[0].element_loads)
    project = Project(units="kN, m", model=model, seismic_criteria=make_seismic_criteria(directions=("x",)))
    gen = LoadGenerator()
    case, elf = gen.apply_lateral_seismic(project, parameters=elf_parameters(project), direction="x")
    assert elf.total_weight == pytest.approx(W_HAND, abs=0.005)  # story weights kept to 0.01 kN
    assert any("['Apartment'] (general floor live load" in m for m in gen.messages)
    res = calculate_mass_source(model, units="kN, m", mass_source=create_asce7_mass_source(model, units="kN, m"), base_elevation=0.0)
    assert res.total_seismic_weight["x"] == pytest.approx(W_HAND, rel=1e-9)


def test_a_dead_pattern_with_self_weight_and_other_loads_is_listed_and_named():
    """Decision D17: a dead-type pattern that carries the self-weight and other loads stays in W (its other loads are
    part of it) and is named by mixed_self_weight_patterns; its self-weight still counts once (element mass)."""
    from struct_load import mixed_self_weight_patterns, self_weight_only_pattern

    model = _portal()
    model.load_patterns = []
    apply_self_weight(model, units="kN, m")
    dead = model.load_patterns[0]
    assert self_weight_only_pattern(dead) and mixed_self_weight_patterns(model) == []
    dead.point_loads.append(PointLoad(node_id=2, fy=-10.0))
    assert not self_weight_only_pattern(dead) and mixed_self_weight_patterns(model) == ["DEAD"]
    ms = create_asce7_mass_source(model, units="kN, m")
    assert [(f.pattern_id, f.factor) for f in ms.factors] == [("DEAD", 1.0)]
    with_load = calculate_mass_source(model, units="kN, m", mass_source=ms).total_mass["x"]
    element_only = calculate_mass_source(model, units="kN, m", mass_source=create_asce7_mass_source(
        model, units="kN, m", dead_pattern_ids=[])).total_mass["x"]
    assert with_load - element_only == pytest.approx(10.0 / 9.80665, rel=1e-12)


def test_the_gravity_generator_puts_the_superimposed_dead_load_in_its_own_pattern():
    """super_dead_case_id (D17): the superimposed dead load in a 'super_dead' pattern, the self-weight alone in the
    dead pattern; the two together equal the dead pattern of a call without it."""
    from struct_core import Project

    def run(**kwargs):
        model = _portal()
        model.load_patterns = []
        gen = LoadGenerator(units="kN, m")
        gen.apply_gravity_loads(Project(units="kN, m", model=model), occupancy="office", superimposed_dead=1.5, tributary_width=5.0,
                                **kwargs)
        return model, gen

    split, gen = run(super_dead_case_id="SDL")
    cases = {lc.id: lc for lc in split.load_patterns}
    assert (cases["Dead"].load_type, cases["SDL"].load_type) == ("dead", "super_dead")
    assert gen.super_dead_case is cases["SDL"]
    assert all(dl.is_self_weight for dl in cases["Dead"].element_loads)
    assert not any(dl.is_self_weight for dl in cases["SDL"].element_loads)
    together, gen_one = run()
    assert gen_one.super_dead_case is None
    one = {lc.id: lc for lc in together.load_patterns}["Dead"]
    total = lambda lc: sum(dl.wy for dl in lc.element_loads)  # noqa: E731 - uniform loads on members of equal spans
    assert total(cases["Dead"]) + total(cases["SDL"]) == pytest.approx(total(one), rel=1e-12)
