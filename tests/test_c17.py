import pytest
from helpers import elf_parameters
from struct_core import AreaLoad, LoadPattern
from struct_load import LoadGenerator
from test_target_patterns import _project_3d, _manual_loads, _WIND


@pytest.mark.parametrize("kind,cid,load_type", [
    ("gravity", "Live", "live"), ("roof", "RoofLive", "roof_live"),
    ("wind", "Wind_X", "wind"), ("seismic", "EQ_X", "seismic"), ("area", "Live", "live")])
@pytest.mark.parametrize("action", [None, "add", "replace"])
def test_targets(kind, cid, load_type, action):
    project = _project_3d()
    gen = LoadGenerator(units="kN, m")
    if kind == "seismic":
        gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.)
    manual = _manual_loads(cid, load_type, "x" if kind in ("wind", "seismic") else None)
    if kind == "area":
        manual.area_loads.append(AreaLoad(id="SLAB", pressure=4., load_type="live", node_ids=[5, 6, 7, 8],
                                          one_way=True, span_direction_axis="x"))
    project.model.load_patterns.append(manual)
    before = manual.model_copy(deep=True)
    tool, args = {
        "gravity": (gen.apply_gravity_loads, dict(occupancy="office", superimposed_dead=1.)),
        "roof": (gen.apply_roof_loads, dict(one_way_span="x")),
        "wind": (gen.apply_lateral_wind, dict(direction="x", **_WIND)),
        "seismic": (gen.apply_lateral_seismic, dict(direction="x", parameters=elf_parameters(project))),
        "area": (gen.distribute_area_loads, {}),
    }[kind]
    if action is None:
        with pytest.raises(ValueError, match="holds 2 loads.*existing_loads='replace'.*existing_loads='add'"):
            tool(project, **args)
        assert manual == before
        return
    tool(project, existing_loads=action, **args)
    def current():
        return next(c for c in project.model.load_patterns if c.id == cid)
    first = current().model_copy(deep=True)
    assert first.area_loads == before.area_loads
    assert any(d.generated_by == kind for d in first.point_loads + first.element_loads)
    if action == "replace":
        assert gen.deleted_loads == {cid: {"point loads": 1, "distributed loads": 1}}
        assert all(d.generated_by == kind for d in first.point_loads + first.element_loads)
    else:
        assert not gen.deleted_loads
        assert before.point_loads[0] in first.point_loads and before.element_loads[0] in first.element_loads
        tool(project, existing_loads=action, **args)
        assert current() == first


@pytest.mark.parametrize("materialized", [False, True])
def test_second_weight(materialized):
    project = _project_3d()
    case = LoadPattern(id="Dead", load_type="dead", self_weight_multiplier=1.)
    if materialized:
        case.self_weight_multiplier = 0.
        case.element_loads = _manual_loads("Dead", "dead").element_loads
        case.element_loads[0].is_self_weight = True
    project.model.load_patterns.append(case)
    with pytest.raises(ValueError, match="already carries self-weight"):
        LoadGenerator(units="kN, m").apply_gravity_loads(
            project, occupancy="office", superimposed_dead=1., existing_loads="add")
