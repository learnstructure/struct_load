"""C32 tests for struct_load: ENV_STRENGTH envelope combination generation."""

from __future__ import annotations

from struct_core import LoadPattern, CombinationFactor, LoadCombination, Project, StructuralModel, Units
from struct_load import LoadGenerator
from struct_core import parse_units


def _gravity_project() -> Project:
    return Project(
        model=StructuralModel(
            dimension="3D",
            load_patterns=[
                LoadPattern(id="DEAD", load_type="dead"),
                LoadPattern(id="LIVE", load_type="live"),
            ],
        ),
        units=parse_units("kN, m"),
    )


def test_lrfd_generates_env_strength_and_asd_omits_it():
    project = _gravity_project()
    gen = LoadGenerator(units="kN, m")
    combs = gen.generate_combinations(project, design_method="LRFD")

    envs = [c for c in combs if c.combination_type == "envelope"]
    assert len(envs) == 1
    env = envs[0]
    assert env.id == "ENV_STRENGTH"
    assert env.kind == "strength"
    assert env.method == "LRFD"
    assert env.generated_by == "combinations"

    linear = [c for c in combs if c.combination_type == "linear_add" and c.kind == "strength" and c.method == "LRFD"]
    assert [(f.case_id, f.factor) for f in env.factors] == [(c.id, 1.0) for c in linear]

    asd_proj = _gravity_project()
    asd_combs = gen.generate_combinations(asd_proj, design_method="ASD")
    assert all(c.combination_type != "envelope" for c in asd_combs)
    assert all(c.id != "ENV_STRENGTH" for c in asd_combs)


def test_regeneration_replaces_env_strength_and_keeps_manual_combo():
    project = _gravity_project()
    manual = LoadCombination(
        id="MY_SERVICE",
        combination_type="linear_add",
        factors=[CombinationFactor(case_id="DEAD", factor=1.0), CombinationFactor(case_id="LIVE", factor=1.0)],
        kind="service",
        method="ASD",
    )
    project.model.load_combinations = [manual]

    gen = LoadGenerator(units="kN, m")
    gen.generate_combinations(project, design_method="LRFD")
    project.model.load_patterns.append(LoadPattern(id="SNOW", load_type="snow"))
    gen.generate_combinations(project, design_method="LRFD")

    ids = [c.id for c in project.model.load_combinations]
    assert ids.count("ENV_STRENGTH") == 1
    assert "MY_SERVICE" in ids
    env = next(c for c in project.model.load_combinations if c.id == "ENV_STRENGTH")
    linear_ids = [c.id for c in project.model.load_combinations if c.combination_type == "linear_add" and c.kind == "strength" and c.method == "LRFD"]
    assert [f.case_id for f in env.factors] == linear_ids
