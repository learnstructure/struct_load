"""
``calculate_elf_story_forces``: the ELF base shear and story forces (ASCE 7-22 §12.8) without load patterns, which
``apply_elf_seismic_loads`` uses and the response spectrum scaling of §12.9.1.4 reuses (studio Phase 3 step C9).
``minimum_cs_eq_12_8_7``: the C_s of Eq. 12.8-7 (S_1 >= 0.6), which §12.9.1.4.2 uses to scale displacements.
"""

import pytest
from helpers import build_3d_frame_model, make_seismic_criteria
from struct_core import Project, Units

from struct_load import (
    LoadGenerator,
    SeismicParameters,
    calculate_elf_story_forces,
    calculate_seismic_response_coefficient,
    minimum_cs_eq_12_8_7,
    seismic_parameters,
)
from struct_core import parse_units
from helpers import elf_parameters

KN_M = parse_units("kN, m")


def _project() -> Project:
    return Project(model=build_3d_frame_model(), units=KN_M, seismic_criteria=make_seismic_criteria())


def test_story_forces_equal_the_generated_elf_and_write_no_pattern():
    proj = _project()
    n_cases = len(proj.model.load_patterns)
    params = {"x": seismic_parameters(elf_parameters(proj)["x"])}
    elf = calculate_elf_story_forces(proj.model, params, units=KN_M, custom_period=0.9)
    assert len(proj.model.load_patterns) == n_cases
    assert elf.base_elevation == pytest.approx(0.0)
    assert [s.elevation for s in elf.stories] == pytest.approx([3.5, 7.0])

    _, generated = LoadGenerator(units=KN_M).apply_lateral_seismic(proj, parameters=elf_parameters(proj), direction="x", custom_period=0.9)
    computed = elf.by_direction["x"]
    assert computed.base_shear == generated.base_shear
    assert computed.total_weight == generated.total_weight
    assert computed.t_used == generated.t_used
    assert computed.story_forces == generated.story_forces


def test_h_n_is_measured_from_the_base():
    """With the base at the first floor, h_n is the 3.5 m above it, so T_a (and C_u T_a) are those of 3.5 m."""
    proj = _project()
    proj.model.base_elevation = 3.5
    params = {"x": seismic_parameters(elf_parameters(proj)["x"])}
    elf = calculate_elf_story_forces(proj.model, params, units=KN_M)
    assert [s.elevation for s in elf.stories] == pytest.approx([7.0])
    from struct_load import approximate_fundamental_period

    assert elf.by_direction["x"].ta == pytest.approx(
        approximate_fundamental_period(3.5, system_type="rc_smf", units=KN_M, num_stories=1))


@pytest.mark.parametrize("s1, expected", [(0.6, 0.5 * 0.6 / (8.0 / 1.25)), (0.75, 0.5 * 0.75 / (8.0 / 1.25)),
                                          (0.59, None), (None, None)])
def test_minimum_cs_of_eq_12_8_7(s1, expected):
    params = SeismicParameters(sds=0.5, sd1=0.6, s1=s1, site_class="D", risk_category="III", r_factor=8.0,
                               system_type="rc_smf")
    assert params.importance_factor == pytest.approx(1.25)
    if expected is None:
        assert minimum_cs_eq_12_8_7(params) is None
    else:
        assert minimum_cs_eq_12_8_7(params) == pytest.approx(expected, rel=1e-12)
        # At T = 3.5 s, Eq. 12.8-4 (0.027) and Eq. 12.8-6 (0.0275) are below this C_s, which governs
        assert calculate_seismic_response_coefficient(params, 3.5) == pytest.approx(round(expected, 4), abs=1e-12)
