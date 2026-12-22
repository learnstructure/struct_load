"""D27 S3b in struct_load: the outputs of a generator are returned, not stored on the pattern it builds (decision 10),
an eccentric seismic pattern holds its own A_x, and generate_combinations calls the model's pattern/case ID rule."""

import pytest
from struct_core import (
    ElfRecord, LoadPattern, ModalAnalysis, NodalMass, Project, ResponseSpectrumAnalysis, UserSpectrumFunction,
)

from struct_load import FloorLoadDistribution, apply_floor_load_to_frame, build_eccentric_seismic_case
from struct_load.generator import LoadGenerator
from test_accidental_torsion import _build_one_story_frame
from test_generated_combinations import _typed_project
from test_tributary_precision import _floor_3d


def test_the_floor_distribution_returns_its_outputs_beside_the_pattern():
    model = _floor_3d([0.0, 6.0, 12.0], [0.0, 5.0], 3.5, "kN, m")
    result = apply_floor_load_to_frame(model, pressure=2.0, two_way=True, load_type="live", target_case_id="LL")
    assert isinstance(result, FloorLoadDistribution)
    assert result.loaded_floor_area == {3.5: pytest.approx(60.0)} and result.unloaded_beams == []
    assert isinstance(result.pattern, LoadPattern) and result.pattern.id == "LL"
    assert "loaded_floor_area" not in result.pattern.model_dump()
    one_way = apply_floor_load_to_frame(model, pressure=2.0, one_way_span="y", load_type="live")
    assert (one_way.loaded_floor_area, one_way.unloaded_beams) == ({}, [])


def test_the_elf_record_of_a_generated_pattern_is_its_definition_and_the_run_values_are_returned():
    from helpers import elf_parameters, make_seismic_criteria

    model = _build_one_story_frame(nodal_masses=tuple(NodalMass(ux=25.0, uy=25.0) for _ in range(4)))
    model.materials[0].unit_weight = 0.0  # the nodal masses carry the weight
    project = Project(units="kN, m", model=model, seismic_criteria=make_seismic_criteria())
    case, elf = LoadGenerator().apply_lateral_seismic(project, parameters=elf_parameters(project), direction="x",
                                                      story_weights=[1000.0])
    assert case.elf_record == ElfRecord(direction="x", source="struct_load")
    assert (elf.base_shear, elf.cs, elf.total_weight) == (125.0, 0.125, 1000.0)  # C_s = S_DS I_e / R, Eq. 12.8-2
    ecc = build_eccentric_seismic_case(project, case, 1, eccentricity_ratio=0.05)
    assert ecc.ax_by_diaphragm == {d.id: 1.0 for d in model.diaphragms} and not ecc.ax_amplified
    assert ecc.elf_record == ElfRecord(direction="x", source="struct_load", base_case_id=case.id)
    amplified = build_eccentric_seismic_case(project, case, -1, eccentricity_ratio=0.05,
                                             ax_by_diaphragm={d.id: 1.3 for d in model.diaphragms})
    assert amplified.ax_amplified and set(amplified.ax_by_diaphragm.values()) == {1.3}


def test_generate_combinations_refuses_a_shared_id_with_the_model_rule():
    project = _typed_project(LoadPattern(id="DEAD", load_type="dead"), LoadPattern(id="LIVE", load_type="live"))
    project.model.response_spectrum_functions = [UserSpectrumFunction(id="F", points=[(0.0, 1.0), (1.0, 0.5)],
                                                                      damping_ratio=0.05)]
    project.model.analysis_cases.append(ModalAnalysis(id="MODAL", num_modes=3, mass_source_id="MS1"))
    # An in-place append bypasses the model's validator; the generator calls the model's rule itself
    project.model.analysis_cases.append(ResponseSpectrumAnalysis(id="LIVE", direction="x", function_id="F",
                                                                 spectrum_scale=1.0, modal_case_id="MODAL"))
    with pytest.raises(ValueError, match="ID 'LIVE' is used by both a load pattern and an analysis case"):
        LoadGenerator(units="kN, m").generate_combinations(project)
