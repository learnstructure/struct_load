"""
Wind inputs of the MWFRS generator (ROADMAP §2 P1, lateral tool schemas, 12 December 2026): the unit of the basic wind
speed by the model's length unit (ASCE 7-22 Eq. 26.10-1, V in mi/h; Eq. 26.10-1.SI, V in m/s), K_zt (§26.8.2) and K_e
(§26.9) as stated inputs, and the leeward wall C_p of Fig. 27.3-1 from L/B per direction, with L (parallel to the
wind) and B (normal to it) the model's plan extents.

Hand values: q_z = 0.613 K_z K_zt K_e V^2 (N/m^2, V in m/s); p = q K_d G C_p with K_d = G = 0.85, C_p = 0.8 windward
(q_z) and the leeward C_p with q_h (Eq. 27.3-1; the internal pressure cancels on the net load).
"""

import pytest
from struct_core import Metadata, Node, Project, StructuralModel, Units

from helpers import build_3d_frame_model
from struct_load import LoadGenerator, convert_wind_speed, wind_speed_unit
from struct_load.codes.asce7_wind import leeward_wall_cp
from struct_load.engine.geometry import wind_plan_dimensions

_FACTORS = dict(topographic_factor_kzt=1.0, ground_elevation_factor_ke=1.0)


def _project() -> Project:
    """The 6 m x 5 m, 2-story frame of helpers (stories at 3.5 m and 7.0 m above the base at 0)."""
    return Project(model=build_3d_frame_model(), metadata=Metadata(units=Units(length="m", force="kN")))


def test_the_wind_speed_unit_follows_the_model_length_unit():
    assert [wind_speed_unit(u) for u in ("kip, ft", "kip, in", "lbf, ft")] == ["mph"] * 3
    assert [wind_speed_unit(u) for u in ("kN, m", "N, mm", "kN, cm")] == ["m/s"] * 3
    assert convert_wind_speed(115.0, "mph", "m/s") == pytest.approx(51.4096, abs=1e-4)  # 1 mi/h = 0.44704 m/s
    assert convert_wind_speed(51.4, "m/s", "mph") == pytest.approx(114.9785, abs=1e-4)
    with pytest.raises(ValueError, match="Wind speed unit"):
        convert_wind_speed(115.0, "km/h", "m/s")


def test_the_leeward_cp_follows_l_over_b_per_direction_by_hand():
    """X: L = 6, B = 5, L/B = 1.2, C_p = -0.5 + 0.2 (0.2) = -0.46 (Fig. 27.3-1, Note 2 interpolation); Y: L/B = 0.833,
    C_p = -0.5. K_z (Table 26.10-1 Note 1, Exposure B): 0.574 at 3.5 m (z < 4.6 m uses 4.6 m), 0.642 at 7.0 m."""
    project = _project()
    cases, results = LoadGenerator(units="kN, m").apply_lateral_wind(
        project, basic_wind_speed=40.0, tributary_width=5.0, direction="both", **_FACTORS)
    assert [c.id for c in cases] == ["Wind_X", "Wind_Y"] and set(results) == {"X", "Y"}
    x, y = results["X"], results["Y"]
    assert (x.plan_length, x.plan_width, x.l_over_b) == (6.0, 5.0, pytest.approx(1.2))
    assert (y.plan_length, y.plan_width, y.l_over_b) == (5.0, 6.0, pytest.approx(5.0 / 6.0))
    assert x.leeward_cp == pytest.approx(-0.46) and y.leeward_cp == -0.5
    assert x.kz == {1: 0.574, 2: 0.642}

    q = {level: 0.613 * kz * 40.0 ** 2 / 1000.0 for level, kz in {1: 0.574, 2: 0.642}.items()}  # kPa
    assert x.qz == pytest.approx(q) and x.qh == pytest.approx(q[2])
    for res, cp in ((x, 0.46), (y, 0.5)):
        for level in (1, 2):
            p_net = 0.85 * 0.85 * (0.8 * q[level] + cp * q[2])
            assert res.story_forces[level] == pytest.approx(p_net * 5.0 * 3.5, rel=1e-9)  # tributary 5 m x 3.5 m
    assert x.story_forces[1] == pytest.approx(9.3567, abs=1e-3) and x.story_forces[2] == pytest.approx(10.0314, abs=1e-3)


def test_kzt_and_ke_scale_the_velocity_pressure_and_are_checked():
    gen = LoadGenerator(units="kN, m")
    _, base = gen.apply_lateral_wind(_project(), basic_wind_speed=40.0, tributary_width=5.0, direction="X", **_FACTORS)
    _, scaled = gen.apply_lateral_wind(_project(), basic_wind_speed=40.0, tributary_width=5.0, direction="X",
                                       topographic_factor_kzt=1.2, ground_elevation_factor_ke=0.9)
    assert scaled.total_base_shear == pytest.approx(1.08 * base.total_base_shear, rel=1e-12)
    with pytest.raises(ValueError, match=r"K_zt .* at least 1.0 \(ASCE 7-22 Eq. 26.8-1\)"):
        gen.apply_lateral_wind(_project(), basic_wind_speed=40.0, tributary_width=5.0, direction="X",
                               topographic_factor_kzt=0.9, ground_elevation_factor_ke=1.0)
    with pytest.raises(ValueError, match=r"K_e must be positive"):
        gen.apply_lateral_wind(_project(), basic_wind_speed=40.0, tributary_width=5.0, direction="X",
                               topographic_factor_kzt=1.0, ground_elevation_factor_ke=0.0)
    with pytest.raises(TypeError):  # no library default for K_zt and K_e
        gen.apply_lateral_wind(_project(), basic_wind_speed=40.0, tributary_width=5.0, direction="X")


def test_a_plan_without_extent_normal_to_the_wind_is_refused():
    """A plane frame in X-Z (all nodes at y = 0) without building_width has no B, so L/B is unknown."""
    model = StructuralModel(units="kN, m", vertical_axis="Z")
    model.nodes = [Node(id=i + 1, x=x, y=0.0, z=z) for i, (x, z) in enumerate(
        [(0.0, 0.0), (8.0, 0.0), (0.0, 4.0), (8.0, 4.0)])]
    with pytest.raises(ValueError, match=r"no plan extent along Y, so B of ASCE 7-22 Fig\. 27\.3-1.*building_width"):
        wind_plan_dimensions(model, "X", vertical_axis="z")
    assert wind_plan_dimensions(build_3d_frame_model(), "Y", vertical_axis="z") == (5.0, 6.0)
    assert leeward_wall_cp(0.5) == -0.5 and leeward_wall_cp(2.0) == pytest.approx(-0.3)
    with pytest.raises(ValueError, match="positive plan ratio"):
        leeward_wall_cp(0.0)


def test_planar_frame_with_building_width_gives_hand_l_over_b_cp_and_3d_refuses_it():
    """Part A: planar frames (2D X-Y and planar 3D X-Z) use building_width as B and L from the frame extent; 3D
    models with plan extent in both directions refuse building_width."""
    from struct_core import BeamElement, ConcreteMaterial, RectangularSection, Support

    rc = dict(material_id="C", rebar_material_id="C", transverse_rebar_material_id="C", cover=0.04)
    planar_3d = StructuralModel(
        dimension="3D",
        vertical_axis="Z",
        units="kN, m",
        nodes=[
            Node(id=1, x=0.0, y=0.0, z=0.0), Node(id=2, x=8.0, y=0.0, z=0.0),
            Node(id=3, x=0.0, y=0.0, z=3.5), Node(id=4, x=8.0, y=0.0, z=3.5),
            Node(id=5, x=0.0, y=0.0, z=7.0), Node(id=6, x=8.0, y=0.0, z=7.0),
        ],
        elements=[
            BeamElement(id="C1", start_node=1, end_node=3, section_id="S"),
            BeamElement(id="C2", start_node=2, end_node=4, section_id="S"),
            BeamElement(id="B1", start_node=3, end_node=4, section_id="S"),
            BeamElement(id="C3", start_node=3, end_node=5, section_id="S"),
            BeamElement(id="C4", start_node=4, end_node=6, section_id="S"),
            BeamElement(id="B2", start_node=5, end_node=6, section_id="S"),
        ],
        materials=[ConcreteMaterial(id="C", fc=27580.0, E=2.5e7, nu=0.2, unit_weight=23.56)],
        sections=[RectangularSection(id="S", b=0.4, h=0.4, **rc)],
        supports=[Support.fixed(node_id=1), Support.fixed(node_id=2)],
    )
    # L = 8.0 m, B = building_width = 4.0 m -> L/B = 2.0 -> leeward Cp = -0.3 (Fig. 27.3-1)
    proj_planar = Project(model=planar_3d, metadata=Metadata(units=Units(length="m", force="kN")))
    case, res = LoadGenerator(units="kN, m").apply_lateral_wind(
        proj_planar, basic_wind_speed=40.0, tributary_width=4.0, direction="both", building_width=4.0, **_FACTORS
    )
    assert case.id == "Wind_X"
    assert (res.plan_length, res.plan_width, res.l_over_b) == (8.0, 4.0, pytest.approx(2.0))
    assert res.leeward_cp == pytest.approx(-0.3)
    q = {1: 0.613 * 0.574 * 40.0 ** 2 / 1000.0, 2: 0.613 * 0.642 * 40.0 ** 2 / 1000.0}
    for lvl in (1, 2):
        expected_f = 0.85 * 0.85 * (0.8 * q[lvl] + 0.3 * q[2]) * 4.0 * 3.5
        assert res.story_forces[lvl] == pytest.approx(expected_f, rel=1e-9)

    with pytest.raises(ValueError, match="building_width"):
        LoadGenerator(units="kN, m").apply_lateral_wind(
            proj_planar, basic_wind_speed=40.0, tributary_width=4.0, direction="X", **_FACTORS
        )
    with pytest.raises(ValueError, match="positive finite"):
        LoadGenerator(units="kN, m").apply_lateral_wind(
            proj_planar, basic_wind_speed=40.0, tributary_width=4.0, direction="X", building_width=0.0, **_FACTORS
        )
    with pytest.raises(ValueError, match="building_width applies only to planar models"):
        LoadGenerator(units="kN, m").apply_lateral_wind(
            _project(), basic_wind_speed=40.0, tributary_width=5.0, direction="X", building_width=5.0, **_FACTORS
        )
