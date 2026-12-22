"""
Target pattern IDs of the LoadGenerator (dead_case_id, live_case_id, partition_case_id, snow_case_id,
roof_live_case_id, seismic_case_id, wind_case_id): loads go into custom patterns with the right load
type, the combinations find those patterns by type, and colliding targets are refused.

Expected combinations follow ASCE 7-22 §2.3.1 (1a 1.4D; 2a 1.2D + 1.6L + 0.5Lr or 0.3S;
3a 1.2D + 1.6Lr or 1.0S + L; 5a 0.9D + 1.0W) and §2.3.6 (6. 1.2D + Eh + L + 0.15S; 7. 0.9D + Eh).
"""

import pytest
from struct_core import LoadPattern, Metadata, PointLoad, Project, Units

from helpers import build_3d_frame_model, make_seismic_criteria
from struct_load.generator import LoadGenerator

from test_generator import _build_test_frame
from struct_core import parse_units
from helpers import elf_parameters


def _project_3d() -> Project:
    return Project(units=parse_units("kN, m"),
        model=build_3d_frame_model(),
        metadata=Metadata(),
        seismic_criteria=make_seismic_criteria(sds=0.75, sd1=0.40, s1=0.30, system_type="rc_smf", r_factor=8.0),
    )


# The wind inputs of apply_lateral_wind: V in m/s (kN, m model), K_zt and K_e stated (no library default)
_WIND = dict(basic_wind_speed=40.0, tributary_width=5.0, topographic_factor_kzt=1.0, ground_elevation_factor_ke=1.0)


def _factor_sets(combinations) -> list:
    return [{f.case_id: f.factor for f in c.factors} for c in combinations]


def _types(project) -> dict:
    return {lc.id: lc.load_type for lc in project.model.load_patterns}


# ── Gravity ────────────────────────────────────────────────────────────────────

def test_gravity_loads_go_into_custom_patterns_and_combinations_use_them():
    project = _build_test_frame()
    gen = LoadGenerator(units="kN, m")
    dead, live = gen.apply_gravity_loads(
        project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5,
        dead_case_id="SDL", live_case_id="LL", partition_case_id="PW",
    )
    assert (dead.id, live.id, gen.partition_case.id) == ("SDL", "LL", "PW")
    assert _types(project) == {"SDL": "dead", "LL": "live", "PW": "partition"}
    assert live.element_loads and gen.partition_case.element_loads

    combs = gen.generate_combinations(project)
    factor_sets = _factor_sets([c for c in combs if c.combination_type == "linear_add"])
    assert {"SDL": 1.4} in factor_sets  # 1a
    assert {"SDL": 1.2, "LL": 1.6} in factor_sets  # 2a
    assert all(set(f) <= {"SDL", "LL"} for f in factor_sets)
    assert [c.id for c in combs if c.combination_type == "envelope"] == ["ENV_STRENGTH"]


def test_gravity_default_ids_when_omitted():
    project = _build_test_frame()
    gen = LoadGenerator(units="kN, m")
    dead, live = gen.apply_gravity_loads(project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5)
    assert (dead.id, live.id, gen.partition_case.id) == ("Dead", "Live", "PartitionWeight")
    assert _types(project) == {"Dead": "dead", "Live": "live", "PartitionWeight": "partition"}


def test_dead_loads_replace_an_existing_superimposed_dead_pattern_and_keep_its_type():
    project = _build_test_frame()
    project.model.load_patterns.append(LoadPattern(id="SDL", load_type="super_dead"))
    gen = LoadGenerator(units="kN, m")
    with pytest.raises(ValueError, match="dead pattern only"):
        gen.apply_gravity_loads(project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5,
                                dead_case_id="SDL")
    dead, _ = gen.apply_gravity_loads(
        project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5, dead_case_id="SDL",
        include_self_weight=False,
    )
    assert dead.load_type == "super_dead"
    assert [lc.id for lc in project.model.load_patterns].count("SDL") == 1
    # super_dead takes the dead-load factor (1a)
    assert {"SDL": 1.4} in _factor_sets(gen.generate_combinations(project))


def test_gravity_target_of_another_load_type_is_refused():
    project = _build_test_frame()
    project.model.load_patterns.append(LoadPattern(id="D1", load_type="dead", point_loads=[PointLoad(node_id=2, fy=-10.0)]))
    gen = LoadGenerator(units="kN, m")
    with pytest.raises(ValueError, match=r"live_case_id='D1'.*load type 'dead'"):
        gen.apply_gravity_loads(
            project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5, live_case_id="D1",
        )
    # Nothing was applied: the engineer's pattern is untouched
    assert [lc.id for lc in project.model.load_patterns] == ["D1"]
    assert len(project.model.load_patterns[0].point_loads) == 1


def test_gravity_duplicate_targets_are_refused():
    project = _build_test_frame()
    gen = LoadGenerator(units="kN, m")
    with pytest.raises(ValueError, match=r"dead_case_id='G' and live_case_id='g' name the same load pattern"):
        gen.apply_gravity_loads(
            project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5,
            dead_case_id="G", live_case_id="g",
        )
    assert project.model.load_patterns == []


# ── Roof ───────────────────────────────────────────────────────────────────────

def test_roof_loads_go_into_custom_patterns_and_combinations_use_them():
    project = _project_3d()
    gen = LoadGenerator(units="kN, m")
    gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0, dead_case_id="SDL", live_case_id="LL")
    created = gen.apply_roof_loads(
        project, ground_snow_load=1.0, one_way_span="x",
        exposure_factor_ce=1.0, thermal_factor_ct=1.0, snow_case_id="S1", roof_live_case_id="LR1",
    )
    assert {k: c.id for k, c in created.items()} == {"snow": "S1", "roof_live": "LR1"}
    assert _types(project)["S1"] == "snow"
    assert _types(project)["LR1"] == "roof_live"

    factor_sets = _factor_sets(gen.generate_combinations(project))
    assert {"SDL": 1.2, "LL": 1.6, "LR1": 0.5} in factor_sets  # 2a
    assert {"SDL": 1.2, "LL": 1.6, "S1": 0.3} in factor_sets  # 2a
    assert {"SDL": 1.2, "LR1": 1.6, "LL": 1.0} in factor_sets  # 3a
    assert {"SDL": 1.2, "S1": 1.0, "LL": 1.0} in factor_sets  # 3a


def test_roof_default_patterns_are_typed_roof_live_and_snow():
    """Regression: 'RoofLive' was typed 'live' (from its ID) and combined as floor live load; 'Snow' had no type."""
    project = _project_3d()
    gen = LoadGenerator(units="kN, m")
    gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0)
    gen.apply_roof_loads(project, ground_snow_load=1.0, one_way_span="x",
                         exposure_factor_ce=1.0, thermal_factor_ct=1.0)
    assert _types(project)["RoofLive"] == "roof_live"
    assert _types(project)["Snow"] == "snow"
    assert {"Dead": 1.2, "RoofLive": 1.6, "Live": 1.0} in _factor_sets(gen.generate_combinations(project))  # 3a


def test_roof_target_of_another_type_and_duplicate_targets_are_refused():
    project = _project_3d()
    project.model.load_patterns.append(LoadPattern(id="L1", load_type="live"))
    gen = LoadGenerator(units="kN, m")
    with pytest.raises(ValueError, match=r"roof_live_case_id='L1'.*load type 'live'"):
        gen.apply_roof_loads(project, one_way_span="x", roof_live_case_id="L1")
    with pytest.raises(ValueError, match=r"snow_case_id='R' and roof_live_case_id='R' name the same load pattern"):
        gen.apply_roof_loads(project, ground_snow_load=1.0, one_way_span="x",
                             exposure_factor_ce=1.0, thermal_factor_ct=1.0, snow_case_id="R", roof_live_case_id="R")
    assert [lc.id for lc in project.model.load_patterns] == ["L1"]


# ── Seismic and wind ───────────────────────────────────────────────────────────

def test_lateral_loads_go_into_custom_patterns_and_combinations_use_them():
    project = _project_3d()
    gen = LoadGenerator(units="kN, m")
    gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0, dead_case_id="SDL", live_case_id="LL")
    cases, _ = gen.apply_lateral_seismic(project, parameters=elf_parameters(project), direction="both", seismic_case_id="E")
    assert [c.id for c in cases] == ["E_X", "E_Y"]
    wind, _ = gen.apply_lateral_wind(project, **_WIND, direction="both",
                                     wind_case_id="W")
    assert [c.id for c in wind] == ["W_X", "W_Y"]
    assert {cid: _types(project)[cid] for cid in ("E_X", "E_Y", "W_X", "W_Y")} == {
        "E_X": "seismic", "E_Y": "seismic", "W_X": "wind", "W_Y": "wind"}

    factor_sets = _factor_sets(gen.generate_combinations(project))
    for e in ("E_X", "E_Y"):
        # Criteria sds=0.75 -> Ev = 0.2*0.75*D = 0.15D (§2.3.6 combination 6: 1.35D, 7: 0.75D)
        assert {"SDL": 1.35, "LL": 1.0, e: 1.0} in factor_sets
        assert {"SDL": 0.75, e: 1.0} in factor_sets
    for w in ("W_X", "W_Y"):
        assert {"SDL": 0.9, w: 1.0} in factor_sets  # 5a


def test_lateral_default_ids_when_omitted():
    project = _project_3d()
    gen = LoadGenerator(units="kN, m")
    gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0)
    cases, _ = gen.apply_lateral_seismic(project, parameters=elf_parameters(project), direction="both")
    assert [c.id for c in cases] == ["EQ_X", "EQ_Y"]
    wind, _ = gen.apply_lateral_wind(project, **_WIND, direction="both")
    assert [c.id for c in wind] == ["Wind_X", "Wind_Y"]


def test_wind_in_y_alone_defaults_to_wind_y():
    """Regression: a Y-only wind pattern was named 'Wind_X'."""
    project = _project_3d()
    gen = LoadGenerator(units="kN, m")
    case, _ = gen.apply_lateral_wind(project, **_WIND, direction="y")
    assert (case.id, case.direction) == ("Wind_Y", "y")


def test_seismic_id_for_both_directions_keeps_its_trailing_letters():
    """Regression: the base ID lost every trailing '_', 'X', and 'Y' (str.rstrip): 'HEAVY' became 'HEAV'."""
    project = _project_3d()
    gen = LoadGenerator(units="kN, m")
    gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0)
    cases, _ = gen.apply_lateral_seismic(project, parameters=elf_parameters(project), direction="both", seismic_case_id="HEAVY")
    assert [c.id for c in cases] == ["HEAVY_X", "HEAVY_Y"]
    cases, _ = gen.apply_lateral_seismic(project, parameters=elf_parameters(project), direction="both", seismic_case_id="EQ_X")
    assert [c.id for c in cases] == ["EQ_X", "EQ_Y"]


def test_wind_direction_comes_from_the_pattern_not_its_id():
    """Regression: an X wind pattern whose ID ends in 'y' ('W_Primary') was taken as the Y wind case."""
    project = _project_3d()
    gen = LoadGenerator(units="kN, m")
    gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0)
    gen.apply_lateral_wind(project, **_WIND, direction="x", wind_case_id="W_Primary")
    gen.apply_lateral_wind(project, **_WIND, direction="y", wind_case_id="W_Second")
    factor_sets = _factor_sets(gen.generate_combinations(project))
    assert {"Dead": 0.9, "W_Primary": 1.0} in factor_sets
    assert {"Dead": 0.9, "W_Second": 1.0} in factor_sets
    assert not gen.messages or all("W_" not in m for m in gen.messages)


def test_lateral_target_of_another_type_or_direction_is_refused():
    project = _project_3d()
    gen = LoadGenerator(units="kN, m")
    gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0)
    with pytest.raises(ValueError, match=r"seismic_case_id='Dead'.*load type 'dead'"):
        gen.apply_lateral_seismic(project, parameters=elf_parameters(project), direction="x", seismic_case_id="Dead")
    gen.apply_lateral_seismic(project, parameters=elf_parameters(project), direction="x", seismic_case_id="E")
    with pytest.raises(ValueError, match=r"seismic_case_id='E'.*holds the x-direction seismic loads"):
        gen.apply_lateral_seismic(project, parameters=elf_parameters(project), direction="y", seismic_case_id="E")
    with pytest.raises(ValueError, match=r"wind_case_id='E'.*load type 'seismic'"):
        gen.apply_lateral_wind(project, **_WIND, direction="x", wind_case_id="E")
    assert _types(project)["E"] == "seismic"


def test_seismic_and_wind_targets_of_one_request_are_checked_together():
    project = _project_3d()
    gen = LoadGenerator(units="kN, m")
    with pytest.raises(ValueError, match=r"seismic_case_id='L_X' and wind_case_id='L_X' name the same load pattern"):
        gen.check_lateral_targets(project, direction="both", seismic_case_id="L", wind_case_id="L",
                                  include_accidental_torsion=False)
    # Eccentric seismic patterns are targets too
    with pytest.raises(ValueError, match=r"name the same load pattern"):
        gen.check_lateral_targets(project, direction="x", seismic_case_id="E", wind_case_id="E_ECC_POSY",
                                  include_accidental_torsion=True)
    gen.check_lateral_targets(project, direction="both", seismic_case_id=None, wind_case_id=None,
                              include_accidental_torsion=True)


# ── Existing patterns: only a rerun of the same generator may replace them ─────

def _manual_loads(case_id: str, load_type: str, direction=None) -> LoadPattern:
    """A pattern with loads the engineer assigned: one point load and one distributed load."""
    from struct_core import DistributedLoad

    return LoadPattern(id=case_id, load_type=load_type, direction=direction,
                    point_loads=[PointLoad(node_id=5, fx=1.0)], element_loads=[DistributedLoad(element_id="B1", wz=-1.0)])


def _with_diaphragms(project: Project) -> Project:
    from struct_core import Diaphragm

    project.model.diaphragms = [
        Diaphragm(id="D1", node_ids=[5, 6, 7, 8], axis="z", rigidity="rigid"),
        Diaphragm(id="D2", node_ids=[9, 10, 11, 12], axis="z", rigidity="rigid"),
    ]
    return project


def test_every_generated_load_is_marked_with_its_generator():
    project = _with_diaphragms(_project_3d())
    gen = LoadGenerator(units="kN, m")
    gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0)
    gen.apply_roof_loads(project, ground_snow_load=1.0, one_way_span="x",
                         exposure_factor_ce=1.0, thermal_factor_ct=1.0)
    gen.apply_lateral_seismic(project, parameters=elf_parameters(project), direction="both", include_accidental_torsion=True)
    gen.apply_lateral_wind(project, **_WIND, direction="both")
    expected = {"Dead": "gravity", "Live": "gravity", "PartitionWeight": "gravity", "Snow": "roof",
                "RoofLive": "roof", "EQ_X": "seismic", "EQ_Y": "seismic", "EQ_X_ECC_POSY": "seismic",
                "EQ_X_ECC_NEGY": "seismic", "EQ_Y_ECC_POSX": "seismic", "EQ_Y_ECC_NEGX": "seismic",
                "Wind_X": "wind", "Wind_Y": "wind"}
    for lc in project.model.load_patterns:
        loads = lc.point_loads + lc.element_loads
        assert loads, lc.id
        assert {ld.generated_by for ld in loads} == {expected[lc.id]}, lc.id


@pytest.mark.parametrize("generator", ["gravity", "roof", "seismic", "wind"])
def test_a_pattern_with_manual_loads_is_refused_for_every_generator(generator):
    project = _project_3d()
    gen = LoadGenerator(units="kN, m")
    target = {"gravity": ("Live", "live", None), "roof": ("RoofLive", "roof_live", None),
              "seismic": ("EQ_X", "seismic", "x"), "wind": ("Wind_X", "wind", "x")}[generator]
    project.model.load_patterns.append(_manual_loads(*target))
    before = project.model.model_copy(deep=True)
    call = {
        "gravity": lambda: gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0),
        "roof": lambda: gen.apply_roof_loads(project, one_way_span="x"),
        "seismic": lambda: gen.apply_lateral_seismic(project, parameters=elf_parameters(project), direction="x"),
        "wind": lambda: gen.apply_lateral_wind(project, **_WIND, direction="x"),
    }[generator]
    with pytest.raises(ValueError) as err:
        call()
    message = str(err.value)
    assert f"existing load pattern {target[0]!r}" in message
    assert f"the {generator} generator did not create." in message
    assert "1 point loads, 1 distributed loads" in message and "existing_loads='replace'" in message
    assert project.model == before  # nothing applied


@pytest.mark.parametrize("generator", ["gravity", "roof", "seismic", "wind"])
def test_a_rerun_replaces_the_generators_own_patterns(generator):
    project = _with_diaphragms(_project_3d())
    gen = LoadGenerator(units="kN, m")
    if generator != "gravity":
        gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0)
    call = {
        "gravity": lambda: gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0),
        "roof": lambda: gen.apply_roof_loads(project, ground_snow_load=1.0, one_way_span="x",
                                             exposure_factor_ce=1.0, thermal_factor_ct=1.0),
        "seismic": lambda: gen.apply_lateral_seismic(project, parameters=elf_parameters(project), direction="both",
                                                     include_accidental_torsion=True),
        "wind": lambda: gen.apply_lateral_wind(project, **_WIND, direction="both"),
    }[generator]
    call()
    first = project.model.model_copy(deep=True)
    call()
    assert project.model == first  # replaced with the same loads, not added to them


def test_a_manual_load_added_to_a_generated_pattern_blocks_the_rerun():
    project = _project_3d()
    gen = LoadGenerator(units="kN, m")
    gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0)
    live = next(lc for lc in project.model.load_patterns if lc.id == "Live")
    live.point_loads.append(PointLoad(node_id=9, fz=-5.0))
    with pytest.raises(ValueError, match=r"'Live' holds 1 loads the gravity generator did not create.*"
                                         r"1 point loads"):
        gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0)


def test_a_pattern_with_the_self_weight_flag_is_refused():
    """An imported SAP2000 DEAD pattern (self-weight multiplier 1) is not the generator's to replace."""
    project = _project_3d()
    project.model.load_patterns.append(LoadPattern(id="DEAD", load_type="dead", self_weight_multiplier=1.0))
    gen = LoadGenerator(units="kN, m")
    with pytest.raises(ValueError, match=r"'DEAD'.*existing_loads='add'.*self-weight multiplier \(self_weight_multiplier\)"):
        gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0)


def test_an_empty_existing_pattern_is_filled():
    project = _project_3d()
    project.model.load_patterns.append(LoadPattern(id="Wind_X", load_type="wind", direction="x"))
    gen = LoadGenerator(units="kN, m")
    case, _ = gen.apply_lateral_wind(project, **_WIND, direction="x")
    assert case.point_loads and [lc.id for lc in project.model.load_patterns] == ["Wind_X"]


# ── Self-weight in one pattern only ────────────────────────────────────────────

def test_gravity_self_weight_is_refused_when_another_pattern_carries_it():
    from struct_load import apply_self_weight

    project = _project_3d()
    apply_self_weight(project, target_case_id="SW")
    assert any(dl.is_self_weight for dl in project.model.load_patterns[0].element_loads)
    gen = LoadGenerator(units="kN, m")
    with pytest.raises(ValueError, match=r"self-weight for load pattern 'Dead' is refused: load pattern\(s\) \['SW'\]"):
        gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0)
    assert [lc.id for lc in project.model.load_patterns] == ["SW"]
    # Without self-weight the call is allowed: SW keeps it
    dead, _ = gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0, include_self_weight=False)
    assert not any(dl.is_self_weight for dl in dead.element_loads)


def test_gravity_self_weight_is_refused_when_another_pattern_has_the_flag():
    project = _project_3d()
    project.model.load_patterns.append(LoadPattern(id="G", load_type="dead", self_weight_multiplier=1.0))
    gen = LoadGenerator(units="kN, m")
    with pytest.raises(ValueError, match=r"load pattern\(s\) \['G'\] already carry it"):
        gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0)


def test_apply_self_weight_is_refused_when_another_pattern_carries_it_and_allowed_otherwise():
    from struct_load import apply_self_weight

    project = _project_3d()
    LoadGenerator(units="kN, m").apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0)
    with pytest.raises(ValueError, match=r"self-weight for load pattern 'SW' is refused: load pattern\(s\) \['Dead'\]"):
        apply_self_weight(project, target_case_id="SW")
    assert "SW" not in _types(project)

    fresh = _project_3d()
    apply_self_weight(fresh, units="kN, m", target_case_id="SW")
    assert [lc.id for lc in fresh.model.load_patterns] == ["SW"]


def test_apply_self_weight_is_refused_for_two_flagged_patterns():
    from struct_load import apply_self_weight

    project = _project_3d()
    project.model.load_patterns += [LoadPattern(id="D1", load_type="dead", self_weight_multiplier=1.0),
                                 LoadPattern(id="D2", load_type="dead", self_weight_multiplier=1.0)]
    with pytest.raises(ValueError, match=r"'D1' is refused: load pattern\(s\) \['D2'\]"):
        apply_self_weight(project)
    assert all(not lc.element_loads for lc in project.model.load_patterns)
