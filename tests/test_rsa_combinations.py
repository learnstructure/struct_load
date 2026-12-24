"""Regression tests for C29 (struct_load): explicit visible RSA combinations in
model.load_combinations and RSA handling in patterns_outside_combinations."""

import pytest

from struct_core import (
    BeamElement,
    ConcreteMaterial,
    LoadPattern,
    CombinationFactor,
    LoadCombination,
    Node,
    PointLoad,
    Project,
    RectangularSection,
    ResponseSpectrumAnalysis,
    SeismicCriteria,
    SeismicSite,
    SeismicSystem,
    SeismicValueSource,
    StructuralModel,
    Support,
)
from struct_load import LoadGenerator, patterns_outside_combinations

from struct_core import Asce7TwoPeriodSpectrumFunction, SeismicDesignParameters

# D27 S3a: an ASCE 7-22 two-period design spectrum function and the design block of a design-level case
ASCE7 = Asce7TwoPeriodSpectrumFunction(id="ASCE7", sds=1.0, sd1=0.6, tl=8.0)


def rsa_design(direction="x", **changes):
    values = dict(sds=1.0, sd1=0.6, s1=0.4, tl=8.0, importance_factor=1.0, system_type="rc_smf", r_factor=8.0, cd=5.5)
    values.update(changes)
    return SeismicDesignParameters(**values)



def _make_project(
    *,
    with_elf_x: bool = False,
    with_elf_y: bool = False,
    with_rsa_x: bool = True,
    with_rsa_y: bool = True,
    rsa_x_id: str = "RSX",
    rsa_y_id: str = "RSY",
    sds: float = 0.6,
    rho: float = 1.0,
) -> Project:
    load_patterns = [
        LoadPattern(id="DEAD", load_type="dead", self_weight_multiplier=1.0),
        LoadPattern(id="LIVE", load_type="live", point_loads=[PointLoad(node_id=2, fz=-10.0)]),
    ]
    if with_elf_x:
        load_patterns.append(LoadPattern(id="EQX", load_type="seismic", direction="x", point_loads=[PointLoad(node_id=2, fx=5.0)]))
    if with_elf_y:
        load_patterns.append(LoadPattern(id="EQY", load_type="seismic", direction="y", point_loads=[PointLoad(node_id=2, fy=5.0)]))

    analysis_cases = []
    if with_rsa_x:
        analysis_cases.append(ResponseSpectrumAnalysis(id=rsa_x_id, direction="x", function_id="ASCE7", design=rsa_design("x"), spectrum_scale=1.0))
    if with_rsa_y:
        analysis_cases.append(ResponseSpectrumAnalysis(id=rsa_y_id, direction="y", function_id="ASCE7", design=rsa_design("y"), spectrum_scale=1.0))

    model = StructuralModel(response_spectrum_functions=[ASCE7], 

        nodes=[Node(id=1, x=0.0, y=0.0, z=0.0), Node(id=2, x=0.0, y=0.0, z=3.0)],
        supports=[Support(node_id=1, ux=True, uy=True, uz=True, rx=True, ry=True, rz=True)],
        materials=[ConcreteMaterial(id="C30", fc=30000.0, E=25_742_960.0)],
        sections=[RectangularSection(id="COL", material_id="C30", b=0.4, h=0.4)],
        elements=[BeamElement(id=1, start_node=1, end_node=2, section_id="COL")],
        load_patterns=load_patterns,
        analysis_cases=analysis_cases,
    )
    user = SeismicValueSource(kind="user", reference="test")
    criteria = SeismicCriteria(
        site=SeismicSite(sds=sds, sd1=0.4, s1=0.4),
        risk_category="II",
        importance_factor=1.0,
        systems={
            "x": SeismicSystem(system_type="rc_smf", r_factor=8.0, cd=5.5, omega_0=3.0, redundancy_factor=rho),
            "y": SeismicSystem(system_type="rc_smf", r_factor=8.0, cd=5.5, omega_0=3.0, redundancy_factor=rho),
        },
        sources={
            "site.sds": user,
            "site.sd1": user,
            "site.s1": user,
            "risk_category": user,
            "importance_factor": user,
            "systems.x.system_type": user,
            "systems.x.r_factor": user,
            "systems.x.cd": user,
            "systems.x.omega_0": user,
            "systems.x.redundancy_factor": user,
            "systems.y.system_type": user,
            "systems.y.r_factor": user,
            "systems.y.cd": user,
            "systems.y.omega_0": user,
            "systems.y.redundancy_factor": user,
        },
    )
    return Project(model=model, units="kN, m", seismic_criteria=criteria)


def test_generate_combinations_creates_visible_orthogonal_rsa_combos():
    # Hand calculation per ASCE 7-22 §§2.3.6 (p. 8), 12.4.2.2 (p. 122), 12.5.1.2(a) (p. 122):
    # S_DS = 0.6 -> E_v = 0.2 * 0.6 = 0.12 -> D factors 1.2 + 0.12 = 1.32 and 0.9 - 0.12 = 0.78
    # Orthogonal 100-30 gives 12 horizontal vectors x 2 vertical branches = 24 RSA LRFD combos
    proj = _make_project(with_elf_x=False, with_elf_y=False, with_rsa_x=True, with_rsa_y=True, sds=0.6, rho=1.0)
    combs = LoadGenerator(units="kN, m").generate_combinations(proj, design_method="LRFD", orthogonal_seismic=True)

    assert proj.model.load_combinations == combs
    assert all(c.generated_by == "combinations" for c in combs)
    by_id = {c.id: {f.case_id: f.factor for f in c.factors} for c in combs}

    # Gravity combos
    assert "COMB_1.4D" in by_id
    assert "COMB_1.2D+1.6L" in by_id
    # RSA orthogonal 100-30 combos
    rsa_combos = [c for c in combs if any(f.case_id in ("RSX", "RSY") for f in c.factors)]
    assert len(rsa_combos) == 24
    assert by_id["COMB_1.32D+1.0L+1.0RSX+0.3RSY"] == pytest.approx({"DEAD": 1.32, "LIVE": 1.0, "RSX": 1.0, "RSY": 0.3})
    assert by_id["COMB_0.78D+0.3RSX-1.0RSY"] == pytest.approx({"DEAD": 0.78, "RSX": 0.3, "RSY": -1.0})


def test_generate_combinations_keeps_elf_and_rsa_without_collisions_single_dir():
    proj = _make_project(with_elf_x=True, with_elf_y=False, with_rsa_x=True, with_rsa_y=False, sds=0.5, rho=1.3)
    combs = LoadGenerator(units="kN, m").generate_combinations(proj, design_method="LRFD", orthogonal_seismic=True)
    ids = [c.id for c in combs]
    assert len(ids) == len(set(ids)), "Combination IDs must be unique with no ELF/RSA collision"

    # ELF single-direction keeps generic +1.3E label; RSA uses explicit RSX ID
    assert any(c.id == "COMB_1.3D+1.0L+1.3E" for c in combs)
    assert any(c.id == "COMB_1.3D+1.0L+1.3RSX" for c in combs)


def test_generate_combinations_asd_includes_rsa():
    # ASCE 7-22 §2.4.5 (p. 9): 0.7*E_v = 0.084, 0.525*E_v = 0.063
    proj = _make_project(with_elf_x=False, with_elf_y=False, with_rsa_x=True, with_rsa_y=True, sds=0.6, rho=1.0)
    combs = LoadGenerator(units="kN, m").generate_combinations(proj, design_method="ASD", orthogonal_seismic=True)
    assert all(c.method == "ASD" and c.kind == "service" and c.generated_by == "combinations" for c in combs)
    rsa_combos = [c for c in combs if any(f.case_id in ("RSX", "RSY") for f in c.factors)]
    assert len(rsa_combos) == 36  # 12 orthogonal vectors x 3 ASD equations (8, 9, 10)
    by_id = {c.id: {f.case_id: f.factor for f in c.factors} for c in combs}
    assert by_id["ASD_1.084D+0.7RSX+0.21RSY"] == pytest.approx({"DEAD": 1.084, "RSX": 0.7, "RSY": 0.21})


def test_an_rsa_id_equal_to_a_pattern_id_is_refused_by_the_model():
    """D27 S2: a load pattern is its own linear static case, so the model refuses an analysis case with its ID."""
    with pytest.raises(ValueError, match="ID 'EQX' is used by both a load pattern and an analysis case"):
        _make_project(with_elf_x=True, with_rsa_x=True, with_rsa_y=False, rsa_x_id="EQX")


def test_patterns_outside_combinations_handles_rsa_references():
    proj = _make_project(with_elf_x=False, with_elf_y=False, with_rsa_x=True, with_rsa_y=True)
    proj.model.load_patterns.append(
        LoadPattern(id="EXTRA", load_type="snow", point_loads=[PointLoad(node_id=2, fz=-2.0)])
    )
    proj.model.load_combinations = [
        LoadCombination(
            id="RSA_ONLY",
            factors=[
                CombinationFactor(case_id="DEAD", factor=1.32),
                CombinationFactor(case_id="LIVE", factor=1.0),
                CombinationFactor(case_id="RSX", factor=1.0),
                CombinationFactor(case_id="RSY", factor=0.3),
            ],
            kind="strength",
            method="LRFD",
        )
    ]
    cov = patterns_outside_combinations(proj.model)
    assert cov.missing == ["EXTRA"]
    assert "RSX" not in cov.missing
    assert "RSY" not in cov.missing
    assert "DEAD" not in cov.missing
    assert "LIVE" not in cov.missing
