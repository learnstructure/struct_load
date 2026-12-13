"""
The mass source of the ELF seismic weight (ROADMAP §2, C2): ``mass_source=None`` builds the automatic ASCE 7-22
§12.7.2 source and does not read the model's active mass source; a given mass source that yields zero W is refused
(no switch to the automatic source); the eccentric patterns do not copy the generation inputs of their centered
pattern (``ElfRecord.inputs``), which are stored once, on the centered pattern.
"""

import pytest
from helpers import build_3d_frame_model, make_seismic_criteria
from struct_core import (
    Diaphragm,
    ElfInputs,
    LoadCase,
    MassSource,
    MassSourceFactor,
    PointLoad,
    Project,
    Units,
)

from struct_load import LoadGenerator, build_eccentric_seismic_case, create_asce7_mass_source

KN_M = Units(force="kN", length="m")


def _project() -> Project:
    model = build_3d_frame_model()
    # A superimposed dead pattern of 100 kN at each roof node (4 x 100 kN = 400 kN above the base)
    model.load_cases.append(LoadCase(id="SDL", load_type="super_dead",
                                     point_loads=[PointLoad(node_id=n, fz=-100.0) for n in (9, 10, 11, 12)]))
    return Project(model=model, units=KN_M, seismic_criteria=make_seismic_criteria())


def test_no_mass_source_uses_the_automatic_source_not_the_active_one():
    proj = _project()
    _, automatic = LoadGenerator(units=KN_M).apply_lateral_seismic(
        proj, direction="X", mass_source=create_asce7_mass_source(proj.model, units=KN_M))
    # An active mass source that counts the superimposed dead load twice (factor 2.0): W is 400 kN larger with it
    proj.model.mass_source = MassSource(id="ACTIVE", factors=[MassSourceFactor(load_case_id="SDL", factor=2.0)])
    _, implicit = LoadGenerator(units=KN_M).apply_lateral_seismic(proj, direction="X")
    _, named = LoadGenerator(units=KN_M).apply_lateral_seismic(proj, direction="X", mass_source="ACTIVE")
    assert implicit.total_weight == pytest.approx(automatic.total_weight)
    assert named.total_weight == pytest.approx(automatic.total_weight + 400.0, abs=0.05)


def test_a_given_mass_source_with_zero_weight_is_refused():
    proj = _project()
    empty = MassSource(id="EMPTY", include_element_mass=False, include_added_mass=False, factors=[])
    with pytest.raises(ValueError, match="Mass source 'EMPTY' gives zero effective seismic weight W"):
        LoadGenerator(units=KN_M).apply_lateral_seismic(proj, direction="X", mass_source=empty)
    assert not any(lc.id == "EQ_X" for lc in proj.model.load_cases)


def test_eccentric_pattern_does_not_copy_the_generation_inputs():
    proj = _project()
    proj.model.diaphragms = [Diaphragm(id="D2", node_ids=[9, 10, 11, 12], axis="Z")]
    case, _ = LoadGenerator(units=KN_M).apply_lateral_seismic(proj, direction="X")
    centered = next(lc for lc in proj.model.load_cases if lc.id == case.id)
    centered.elf_record = centered.elf_record.model_copy(update={"inputs": ElfInputs(distribution="face")})
    ecc = build_eccentric_seismic_case(proj, centered, 1, eccentricity_ratio=0.05, case_id="EQ_X_E1", name="E1")
    assert ecc.elf_record.inputs is None
    assert ecc.elf_record.base_case_id == centered.id
    assert centered.elf_record.inputs == ElfInputs(distribution="face")
