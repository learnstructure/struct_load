"""
Target pattern IDs of the LoadGenerator (dead_case_id, live_case_id, partition_case_id, snow_case_id,
roof_live_case_id, seismic_case_id, wind_case_id): loads go into custom patterns with the right load
type, the combinations find those patterns by type, and colliding targets are refused.

Expected combinations follow ASCE 7-22 §2.3.1 (1a 1.4D; 2a 1.2D + 1.6L + 0.5Lr or 0.3S;
3a 1.2D + 1.6Lr or 1.0S + L; 5a 0.9D + 1.0W) and §2.3.6 (6. 1.2D + Eh + L + 0.15S; 7. 0.9D + Eh).
"""

import pytest
from struct_core import LoadCase, Metadata, PointLoad, Project, Units

from helpers import build_3d_frame_model
from struct_load.codes.asce7_seismic import SeismicParameters
from struct_load.generator import LoadGenerator

from test_generator import _build_test_frame


def _project_3d() -> Project:
    return Project(model=build_3d_frame_model(), metadata=Metadata(units=Units(length="m", force="kN")))


def _params() -> SeismicParameters:
    return SeismicParameters(sds=0.75, sd1=0.40, site_class="D", risk_category="II", r_factor=8.0, system_type="rc_smf")


def _factor_sets(combinations) -> list:
    return [{f.load_case_id: f.factor for f in c.factors} for c in combinations]


def _types(project) -> dict:
    return {lc.id: lc.load_type for lc in project.model.load_cases}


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

    factor_sets = _factor_sets(gen.generate_combinations(project))
    assert {"SDL": 1.4} in factor_sets  # 1a
    assert {"SDL": 1.2, "LL": 1.6} in factor_sets  # 2a
    assert all(set(f) <= {"SDL", "LL"} for f in factor_sets)


def test_gravity_default_ids_when_omitted():
    project = _build_test_frame()
    gen = LoadGenerator(units="kN, m")
    dead, live = gen.apply_gravity_loads(project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5)
    assert (dead.id, live.id, gen.partition_case.id) == ("Dead", "Live", "PartitionWeight")
    assert _types(project) == {"Dead": "dead", "Live": "live", "PartitionWeight": "partition"}


def test_dead_loads_replace_an_existing_superimposed_dead_pattern_and_keep_its_type():
    project = _build_test_frame()
    project.model.load_cases.append(LoadCase(id="SDL", load_type="super_dead"))
    gen = LoadGenerator(units="kN, m")
    dead, _ = gen.apply_gravity_loads(
        project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5, dead_case_id="SDL",
    )
    assert dead.load_type == "super_dead"
    assert [lc.id for lc in project.model.load_cases].count("SDL") == 1
    # super_dead takes the dead-load factor (1a)
    assert {"SDL": 1.4} in _factor_sets(gen.generate_combinations(project))


def test_gravity_target_of_another_load_type_is_refused():
    project = _build_test_frame()
    project.model.load_cases.append(LoadCase(id="D1", load_type="dead", point_loads=[PointLoad(node_id=2, fy=-10.0)]))
    gen = LoadGenerator(units="kN, m")
    with pytest.raises(ValueError, match=r"live_case_id='D1'.*load type 'dead'"):
        gen.apply_gravity_loads(
            project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5, live_case_id="D1",
        )
    # Nothing was applied: the engineer's pattern is untouched
    assert [lc.id for lc in project.model.load_cases] == ["D1"]
    assert len(project.model.load_cases[0].point_loads) == 1


def test_gravity_duplicate_targets_are_refused():
    project = _build_test_frame()
    gen = LoadGenerator(units="kN, m")
    with pytest.raises(ValueError, match=r"dead_case_id='G' and live_case_id='g' name the same load pattern"):
        gen.apply_gravity_loads(
            project, occupancy="office", tributary_width=5.0, superimposed_dead=1.5,
            dead_case_id="G", live_case_id="g",
        )
    assert project.model.load_cases == []


# ── Roof ───────────────────────────────────────────────────────────────────────

def test_roof_loads_go_into_custom_patterns_and_combinations_use_them():
    project = _project_3d()
    gen = LoadGenerator(units="kN, m")
    gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0, dead_case_id="SDL", live_case_id="LL")
    created = gen.apply_roof_loads(
        project, ground_snow_load=1.0, one_way_span="x", snow_case_id="S1", roof_live_case_id="LR1",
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
    gen.apply_roof_loads(project, ground_snow_load=1.0, one_way_span="x")
    assert _types(project)["RoofLive"] == "roof_live"
    assert _types(project)["Snow"] == "snow"
    assert {"Dead": 1.2, "RoofLive": 1.6, "Live": 1.0} in _factor_sets(gen.generate_combinations(project))  # 3a


def test_roof_target_of_another_type_and_duplicate_targets_are_refused():
    project = _project_3d()
    project.model.load_cases.append(LoadCase(id="L1", load_type="live"))
    gen = LoadGenerator(units="kN, m")
    with pytest.raises(ValueError, match=r"roof_live_case_id='L1'.*load type 'live'"):
        gen.apply_roof_loads(project, one_way_span="x", roof_live_case_id="L1")
    with pytest.raises(ValueError, match=r"snow_case_id='R' and roof_live_case_id='R' name the same load pattern"):
        gen.apply_roof_loads(project, ground_snow_load=1.0, one_way_span="x", snow_case_id="R", roof_live_case_id="R")
    assert [lc.id for lc in project.model.load_cases] == ["L1"]


# ── Seismic and wind ───────────────────────────────────────────────────────────

def test_lateral_loads_go_into_custom_patterns_and_combinations_use_them():
    project = _project_3d()
    gen = LoadGenerator(units="kN, m")
    gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0, dead_case_id="SDL", live_case_id="LL")
    cases, _ = gen.apply_lateral_seismic(project, _params(), direction="both", seismic_case_id="E")
    assert [c.id for c in cases] == ["E_X", "E_Y"]
    wind, _ = gen.apply_lateral_wind(project, basic_wind_speed=40.0, tributary_width=5.0, direction="both",
                                     wind_case_id="W")
    assert [c.id for c in wind] == ["W_X", "W_Y"]
    assert {cid: _types(project)[cid] for cid in ("E_X", "E_Y", "W_X", "W_Y")} == {
        "E_X": "seismic", "E_Y": "seismic", "W_X": "wind", "W_Y": "wind"}

    factor_sets = _factor_sets(gen.generate_combinations(project))
    for e in ("E_X", "E_Y"):
        assert {"SDL": 1.2, "LL": 1.0, e: 1.0} in factor_sets  # §2.3.6 combination 6
        assert {"SDL": 0.9, e: 1.0} in factor_sets  # §2.3.6 combination 7
    for w in ("W_X", "W_Y"):
        assert {"SDL": 0.9, w: 1.0} in factor_sets  # 5a


def test_lateral_default_ids_when_omitted():
    project = _project_3d()
    gen = LoadGenerator(units="kN, m")
    gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0)
    cases, _ = gen.apply_lateral_seismic(project, _params(), direction="both")
    assert [c.id for c in cases] == ["EQ_X", "EQ_Y"]
    wind, _ = gen.apply_lateral_wind(project, basic_wind_speed=40.0, tributary_width=5.0, direction="both")
    assert [c.id for c in wind] == ["Wind_X", "Wind_Y"]


def test_wind_in_y_alone_defaults_to_wind_y():
    """Regression: a Y-only wind pattern was named 'Wind_X'."""
    project = _project_3d()
    gen = LoadGenerator(units="kN, m")
    case, _ = gen.apply_lateral_wind(project, basic_wind_speed=40.0, tributary_width=5.0, direction="Y")
    assert (case.id, case.direction) == ("Wind_Y", "Y")


def test_seismic_id_for_both_directions_keeps_its_trailing_letters():
    """Regression: the base ID lost every trailing '_', 'X', and 'Y' (str.rstrip): 'HEAVY' became 'HEAV'."""
    project = _project_3d()
    gen = LoadGenerator(units="kN, m")
    gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0)
    cases, _ = gen.apply_lateral_seismic(project, _params(), direction="both", seismic_case_id="HEAVY")
    assert [c.id for c in cases] == ["HEAVY_X", "HEAVY_Y"]
    cases, _ = gen.apply_lateral_seismic(project, _params(), direction="both", seismic_case_id="EQ_X")
    assert [c.id for c in cases] == ["EQ_X", "EQ_Y"]


def test_wind_direction_comes_from_the_pattern_not_its_id():
    """Regression: an X wind pattern whose ID ends in 'y' ('W_Primary') was taken as the Y wind case."""
    project = _project_3d()
    gen = LoadGenerator(units="kN, m")
    gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0)
    gen.apply_lateral_wind(project, basic_wind_speed=40.0, tributary_width=5.0, direction="X", wind_case_id="W_Primary")
    gen.apply_lateral_wind(project, basic_wind_speed=40.0, tributary_width=5.0, direction="Y", wind_case_id="W_Second")
    factor_sets = _factor_sets(gen.generate_combinations(project))
    assert {"Dead": 0.9, "W_Primary": 1.0} in factor_sets
    assert {"Dead": 0.9, "W_Second": 1.0} in factor_sets
    assert not gen.messages or all("W_" not in m for m in gen.messages)


def test_lateral_target_of_another_type_or_direction_is_refused():
    project = _project_3d()
    gen = LoadGenerator(units="kN, m")
    gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.0)
    with pytest.raises(ValueError, match=r"seismic_case_id='Dead'.*load type 'dead'"):
        gen.apply_lateral_seismic(project, _params(), direction="X", seismic_case_id="Dead")
    gen.apply_lateral_seismic(project, _params(), direction="X", seismic_case_id="E")
    with pytest.raises(ValueError, match=r"seismic_case_id='E'.*holds the X-direction seismic loads"):
        gen.apply_lateral_seismic(project, _params(), direction="Y", seismic_case_id="E")
    with pytest.raises(ValueError, match=r"wind_case_id='E'.*load type 'seismic'"):
        gen.apply_lateral_wind(project, basic_wind_speed=40.0, tributary_width=5.0, direction="X", wind_case_id="E")
    assert _types(project)["E"] == "seismic"


def test_seismic_and_wind_targets_of_one_request_are_checked_together():
    project = _project_3d()
    gen = LoadGenerator(units="kN, m")
    with pytest.raises(ValueError, match=r"seismic_case_id='L_X' and wind_case_id='L_X' name the same load pattern"):
        gen.check_lateral_targets(project, direction="both", seismic_case_id="L", wind_case_id="L",
                                  include_accidental_torsion=False)
    # Eccentric seismic patterns are targets too
    with pytest.raises(ValueError, match=r"name the same load pattern"):
        gen.check_lateral_targets(project, direction="X", seismic_case_id="E", wind_case_id="E_ECC_POSY",
                                  include_accidental_torsion=True)
    gen.check_lateral_targets(project, direction="both", seismic_case_id=None, wind_case_id=None,
                              include_accidental_torsion=True)
