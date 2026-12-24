"""
C36b: the ELF procedure (ASCE 7-22 §12.8) keeps full precision from the period to the point loads, so the same building
gives the same T, C_vx and V/W in every unit system and the story forces add up to V.
"""

import pytest
from helpers import build_3d_frame_model, elf_parameters, make_seismic_criteria
from struct_core import DistributedLoad, LoadPattern, Project, Story, convert_project_units

from struct_load import LoadGenerator, SeismicParameters
from struct_load.codes.asce7_seismic import approximate_fundamental_period, calculate_seismic_elf, get_cu_coefficient

FT = 0.3048  # m


def test_elf_of_a_five_story_frame_by_hand():
    """A special reinforced concrete moment frame of 5 x 4 m: S_DS = 0.55, S_D1 = 0.25, R = 8, I_e = 1.25, stated T = 1.3 s.

    T_a = 0.016 (20/0.3048)^0.9 = 0.690929 s (Eq. 12.8-8); C_u = 1.45, between 1.4 at S_D1 = 0.3 and 1.5 at 0.2 (Table
    12.8-1); T = C_u T_a = 1.001847 s < 1.3 s (§12.8.2). C_s = S_D1 / (T R/I_e) = 0.03899047 (Eq. 12.8-4), below
    S_DS / (R/I_e) = 0.0859 (Eq. 12.8-3) and above 0.044 S_DS I_e = 0.0303 (Eq. 12.8-6). W = 19300 kN and
    V = C_s W = 752.51616 kN (Eq. 12.8-1). k = 1 + (T - 0.5)/2 = 1.2509236 (§12.8.3) and
    F_x = V w_x h_x^k / sum(w_i h_i^k) = 41.91875, 95.01334, 157.78341, 226.12581, 231.67484 kN (Eqs. 12.8-12, 12.8-13).
    """
    heights, weights = [4.0, 8.0, 12.0, 16.0, 20.0], [4200.0, 4000.0, 4000.0, 4000.0, 3100.0]
    params = SeismicParameters(sds=0.55, sd1=0.25, s1=0.4, site_class="D", risk_category="III", r_factor=8.0,
                               system_type="rc_smf")
    elf = calculate_seismic_elf([Story(name=f"S{i}", elevation=h) for i, h in enumerate(heights, start=1)], weights,
                                params, base_elevation=0.0, units="kN, m", custom_period=1.3)
    t = 1.45 * 0.016 * (20.0 / FT) ** 0.9
    cs = 0.25 / (t * 8.0 / 1.25)
    k = 1.0 + (t - 0.5) / 2.0
    moments = [w * h ** k for w, h in zip(weights, heights)]
    forces = [cs * 19300.0 * m / sum(moments) for m in moments]
    assert (t, cs, k) == pytest.approx((1.001847, 0.03899047, 1.2509236), rel=5e-7)
    assert forces == pytest.approx([41.91875, 95.01334, 157.78341, 226.12581, 231.67484], abs=6e-6)

    assert elf.ta == pytest.approx(0.690929, rel=1e-6) and elf.cu == pytest.approx(1.45, rel=1e-12)
    assert (elf.t_used, elf.cs, elf.k) == pytest.approx((t, cs, k), rel=1e-12)
    assert elf.base_shear == pytest.approx(cs * 19300.0, rel=1e-12)
    assert list(elf.story_forces.values()) == pytest.approx(forces, rel=1e-12)
    assert list(elf.cvx.values()) == pytest.approx([m / sum(moments) for m in moments], rel=1e-12)
    assert sum(elf.story_forces.values()) == pytest.approx(elf.base_shear, rel=1e-14)
    assert elf.story_shears[1] == pytest.approx(elf.base_shear, rel=1e-14)
    assert elf.story_shears[4] == pytest.approx(forces[3] + forces[4], rel=1e-12)


@pytest.mark.parametrize("sd1, cu", [(0.05, 1.7), (0.1, 1.7), (0.1234, 1.7 - 0.0234 * 2.0), (0.15, 1.6),
                                     (0.1777, 1.6 - 0.0277 * 2.0), (0.2, 1.5), (0.2345, 1.5 - 0.0345), (0.3, 1.4)])
def test_c_u_is_the_straight_line_between_the_rows_of_table_12_8_1(sd1, cu):
    assert get_cu_coefficient(sd1) == pytest.approx(cu, rel=1e-12)


@pytest.mark.parametrize("system", ["rc_smf", "steel_smf", "steel_ebf", "steel_brbf", "rc_shear_wall"])
def test_t_a_does_not_depend_on_the_length_unit(system):
    """Eq. 12.8-8 with the C_t of Table 12.8-2 for h_n in ft: its SI equivalents are rounded to three digits."""
    feet = approximate_fundamental_period(20.0 / FT, system_type=system, units="kip, ft")
    assert approximate_fundamental_period(20.0, system_type=system, units="kN, m") == pytest.approx(feet, rel=1e-12)


@pytest.mark.parametrize("cw", [0.04, 0.3])
def test_t_a_of_a_shear_wall_building_does_not_depend_on_the_length_unit(cw):
    """Eq. 12.8-10 with C_q = 0.0019 for h_n in ft. By hand, h_n = 100 ft and C_w = 0.04: 0.0019 x 100 / 0.2 = 0.95 s."""
    feet = approximate_fundamental_period(100.0, system_type="rc_shear_wall", units="kip, ft", cw=cw)
    metres = approximate_fundamental_period(100.0 * FT, system_type="rc_shear_wall", units="kN, m", cw=cw)
    assert metres == pytest.approx(feet, rel=1e-12)
    assert metres == pytest.approx({0.04: 0.95, 0.3: 0.19 / 0.3 ** 0.5}[cw], rel=1e-12)


def _building() -> Project:
    model = build_3d_frame_model()
    model.stories = [Story(name="S1", elevation=3.5), Story(name="S2", elevation=7.0)]
    model.load_patterns = [LoadPattern(id="DEAD", load_type="dead", element_loads=[
        DistributedLoad(element_id=f"B{i}", wz=-w) for i, w in enumerate((13.1, 11.7, 13.1, 11.7, 9.3, 8.7, 9.3, 8.7), 1)])]
    return Project(model=model, units="kN, m", seismic_criteria=make_seismic_criteria(sds=0.55, sd1=0.17, s1=0.1))


def _elf(project: Project, period: float):
    patterns, results = LoadGenerator(units=project.units).apply_lateral_seismic(
        project, parameters=elf_parameters(project), direction="both", custom_period=period)
    return {p.direction.lower(): p for p in patterns}, results


@pytest.mark.parametrize("period", [0.3, 2.0])
def test_the_same_building_in_kn_m_and_in_kip_ft_gives_the_same_elf(period):
    si = _building()
    us = convert_project_units(si, "kip, ft", in_place=False)
    (loads_si, elf_si), (loads_us, elf_us) = _elf(si, period), _elf(us, period)
    kip = 4.4482216152605  # kN
    for d in ("x", "y"):
        a, b = elf_si[d], elf_us[d]
        assert b.base_shear / b.total_weight == pytest.approx(a.base_shear / a.total_weight, rel=1e-9)
        assert (b.ta, b.t_used, b.k, b.cs) == pytest.approx((a.ta, a.t_used, a.k, a.cs), rel=1e-9)
        assert b.cvx == pytest.approx(a.cvx, rel=1e-9)
        assert b.base_shear * kip == pytest.approx(a.base_shear, rel=1e-9)
        for elf, loads in ((a, loads_si[d]), (b, loads_us[d])):
            assert sum(elf.story_forces.values()) == pytest.approx(elf.base_shear, rel=1e-12)
            assert sum(getattr(pl, f"f{d}") for pl in loads.point_loads) == pytest.approx(elf.base_shear, rel=1e-12)
            assert elf.base_shear == pytest.approx(elf.cs * elf.total_weight, rel=1e-14)


def test_wind_point_loads_carry_the_story_forces_in_full_precision():
    project = _building()
    pattern, result = LoadGenerator(units="kN, m").apply_lateral_wind(
        project, basic_wind_speed=47.3, tributary_width=2.7, topographic_factor_kzt=1.0,
        ground_elevation_factor_ke=1.0, direction="x")
    elevation = {n.id: n.z for n in project.model.nodes}
    assert {elevation[pl.node_id]: pl.fx for pl in pattern.point_loads} == {
        3.5: result.story_forces[1], 7.0: result.story_forces[2]}
    # q_z is proportional to V^2 (Eq. 26.10-1), so doubling V gives exactly four times each point load
    double, _ = LoadGenerator(units="kN, m").apply_lateral_wind(
        _building(), basic_wind_speed=94.6, tributary_width=2.7, topographic_factor_kzt=1.0,
        ground_elevation_factor_ke=1.0, direction="x")
    assert [pl.fx for pl in double.point_loads] == pytest.approx([4.0 * pl.fx for pl in pattern.point_loads], rel=1e-12)
