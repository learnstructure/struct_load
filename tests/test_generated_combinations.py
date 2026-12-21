"""
LoadGenerator.generate_combinations keeps the combinations it did not create (ROADMAP.md §2, step C5 of studio
Phase 2), refuses a new ID equal to a kept one before the model changes, and reads pattern types and directions
without guessing them from IDs or names.

Expected factors are those of ASCE 7-22 §2.3.1 combinations 1 and 2 (1.4D; 1.2D + 1.6L).
"""

import pytest
from struct_core import LoadCase, LoadCaseFactor, LoadCombination, Project

from helpers import make_seismic_criteria
from struct_load.generator import LoadGenerator
from test_generator import _build_test_frame


def _typed_project(*cases: LoadCase) -> Project:
    project = _build_test_frame()
    project.model.load_cases = list(cases)
    return project


def _factors(comb: LoadCombination) -> dict:
    return {f.load_case_id: f.factor for f in comb.factors}


def _manual(cid: str) -> LoadCombination:
    return LoadCombination(id=cid, factors=[LoadCaseFactor(load_case_id="DEAD", factor=1.0),
                                            LoadCaseFactor(load_case_id="LIVE", factor=1.0)], kind="service")


def test_manual_combination_survives_and_rerun_replaces_only_generated():
    project = _typed_project(LoadCase(id="DEAD", load_type="dead"))
    project.model.load_combinations = [_manual("SERV1")]
    gen = LoadGenerator(units="kN, m")

    first = gen.generate_combinations(project)
    ids = [str(c.id) for c in project.model.load_combinations]
    assert ids[0] == "SERV1" and project.model.load_combinations[0].generated_by is None
    assert all(c.generated_by == "combinations" for c in first)
    assert [_factors(c) for c in first if c.combination_type == "linear_add"] == [{"DEAD": 1.4}]  # §2.3.1 combination 1 only
    assert [c.id for c in first if c.combination_type == "envelope"] == ["ENV_STRENGTH"]
    assert gen.combination_merge.kept == ["SERV1"]
    assert gen.combination_merge.replaced == []
    assert any("SERV1" in m and "Kept 1" in m for m in gen.messages)

    # Second run with a live pattern: the earlier generated combination is replaced, the manual one kept as it was
    project.model.load_cases.append(LoadCase(id="LIVE", load_type="live"))
    second = gen.generate_combinations(project)
    assert gen.combination_merge.replaced == [str(c.id) for c in first]
    assert gen.combination_merge.kept == ["SERV1"]
    assert gen.combination_merge.created == [str(c.id) for c in second]
    combos = project.model.load_combinations
    assert combos[0] == _manual("SERV1")
    assert combos[1:] == second
    assert {"DEAD": 1.4} in [_factors(c) for c in combos[1:]]
    assert {"DEAD": 1.2, "LIVE": 1.6} in [_factors(c) for c in combos[1:]]
    assert len(combos) == 1 + len(second)  # no generated combination is left twice
    assert any("Replaced 2" in m and str(first[0].id) in m for m in gen.messages)


@pytest.mark.parametrize("manual_id", ["COMB_1.4D", "comb_1.4d"])
def test_manual_id_equal_to_a_generated_id_is_refused_before_any_change(manual_id):
    project = _typed_project(LoadCase(id="DEAD", load_type="dead"), LoadCase(id="LIVE", load_type="live"))
    project.model.load_combinations = [_manual(manual_id), _manual("SERV2")]
    before = [c.model_copy(deep=True) for c in project.model.load_combinations]
    gen = LoadGenerator(units="kN, m")
    with pytest.raises(ValueError) as exc:
        gen.generate_combinations(project)
    msg = str(exc.value)
    assert manual_id in msg and "SERV2" not in msg
    assert "Loads → Combinations → Define…" in msg and "no tool that removes" in msg
    assert "Model > Load Combinations" not in msg
    assert project.model.load_combinations == before
    assert gen.combination_merge is None


def test_project_saved_before_the_marker_is_refused_with_the_clash_list():
    project = _typed_project(LoadCase(id="DEAD", load_type="dead"), LoadCase(id="LIVE", load_type="live"))
    LoadGenerator(units="kN, m").generate_combinations(project)
    saved = project.model_dump(mode="json")
    for comb in saved["model"]["load_combinations"]:
        comb.pop("generated_by", None)  # a file written before LoadCombination.generated_by existed
    reopened = Project.model_validate(saved)
    old_ids = [str(c.id) for c in reopened.model.load_combinations]
    assert len(old_ids) >= 2 and all(c.generated_by is None for c in reopened.model.load_combinations)

    with pytest.raises(ValueError) as exc:
        LoadGenerator(units="kN, m").generate_combinations(reopened)
    msg = str(exc.value)
    assert all(cid in msg for cid in old_ids)
    assert [str(c.id) for c in reopened.model.load_combinations] == old_ids


def test_untyped_pattern_is_refused_not_guessed_from_its_id():
    project = _typed_project(LoadCase(id="DEAD"), LoadCase(id="LIVE", load_type="live"))
    with pytest.raises(ValueError, match=r"without a load_type: \['DEAD'\]") as exc:
        LoadGenerator(units="kN, m").generate_combinations(project)
    msg = str(exc.value)
    assert "set_load_pattern_types" in msg and "Loads → Load Patterns…" in msg
    assert "Model > Load Patterns" not in msg
    assert project.model.load_combinations == []


@pytest.mark.parametrize("lateral", [
    LoadCase(id="EQ_Y", load_type="seismic"),
    LoadCase(id="Wind_Y", load_type="wind"),
    LoadCase(id="EQ_Y_ECC", load_type="seismic", eccentricity_ratio=0.05, eccentricity_axis="x", eccentricity_sign=1),
])
def test_wind_or_seismic_pattern_without_direction_is_refused(lateral):
    project = _typed_project(LoadCase(id="DEAD", load_type="dead"), lateral)
    project.seismic_criteria = make_seismic_criteria()
    with pytest.raises(ValueError, match=f"without a direction 'x' or 'y': \\['{lateral.id} ") as exc:
        LoadGenerator(units="kN, m").generate_combinations(project, include_eccentric_seismic=True)
    msg = str(exc.value)
    assert "set_load_pattern_types" in msg and "Loads → Load Patterns…" in msg
    assert "Model > Load Patterns" not in msg
    assert project.model.load_combinations == []
