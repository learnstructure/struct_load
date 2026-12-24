"""
Tests for M3 RSA accidental torsion in struct_load:
- Shared ASCE 7-22 §11.4.5 spectrum helper ``evaluate_asce7_design_spectrum`` and bitwise invariance
  of ``evaluate_design_spectral_acceleration``;
- T7 (``prepare_rsa_accidental_torsion`` T7a-T7e, ``validate_case`` and ``derive_from_report``);
- T10 (16-per-gravity-combo orthogonal RSA + static torsion combinations and P3 superposition).
"""

from __future__ import annotations

import pytest

from struct_core import (
    AnalysisResult,
    BeamElement,
    Diaphragm,
    ElasticMaterial,
    GeneralSection,
    LoadPattern,
    MassSource,
    Metadata,
    ModalAnalysis,
    NodalMass,
    Node,
    PointLoad,
    Project,
    ResponseSpectrumAnalysis,
    Story,
    StructuralModel,
    Support,
    TorsionalIrregularityReport,
    parse_units,
)
from struct_core.analysis_result import superpose_results
from struct_load import (
    RsaAccidentalTorsionPrep,
    SeismicParameters,
    build_eccentric_seismic_cases,
    evaluate_asce7_design_spectrum,
    evaluate_design_spectral_acceleration,
    evaluate_torsional_irregularity,
    generate_asce7_combinations,
    prepare_rsa_accidental_torsion,
)

from struct_core import Asce7TwoPeriodSpectrumFunction, SeismicDesignParameters

# D27 S3a: an ASCE 7-22 two-period design spectrum function and the design block of a design-level case
ASCE7 = Asce7TwoPeriodSpectrumFunction(id="ASCE7", sds=1.0, sd1=0.6, tl=8.0)


def rsa_design(direction="x", **changes):
    values = dict(sds=1.0, sd1=0.6, s1=0.4, tl=8.0, importance_factor=1.0, system_type="rc_smf", r_factor=8.0, cd=5.5)
    values.update(changes)
    return SeismicDesignParameters(**values)



def test_evaluate_asce7_design_spectrum_branches_and_bitwise_preservation():
    # Hand-computed checks across all four §11.4.5 branches
    sds, sd1, tl = 1.2, 0.6, 8.0
    # T0 = 0.2 * 0.6 / 1.2 = 0.10 s, Ts = 0.6 / 1.2 = 0.50 s
    assert evaluate_asce7_design_spectrum(0.0, sds=sds, sd1=sd1, tl=tl) == pytest.approx(0.48, rel=1e-15)
    assert evaluate_asce7_design_spectrum(0.05, sds=sds, sd1=sd1, tl=tl) == pytest.approx(0.84, rel=1e-15)
    assert evaluate_asce7_design_spectrum(0.25, sds=sds, sd1=sd1, tl=tl) == pytest.approx(1.2, rel=1e-15)
    assert evaluate_asce7_design_spectrum(1.0, sds=sds, sd1=sd1, tl=tl) == pytest.approx(0.6, rel=1e-15)
    assert evaluate_asce7_design_spectrum(12.0, sds=sds, sd1=sd1, tl=tl) == pytest.approx(
        (0.6 * 8.0) / 144.0, rel=1e-15
    )

    # The §11.4.5 spectrum is 5%-damped: it takes no damping argument (ASCE 7-22 §11.4.5, §12.9.1.2)
    with pytest.raises(TypeError, match="damping_ratio"):
        evaluate_asce7_design_spectrum(0.25, sds=sds, sd1=sd1, tl=tl, damping_ratio=0.10)

    # tl=None permitted for T <= 4.0 s, refused for T > 4.0 s
    assert evaluate_asce7_design_spectrum(4.0, sds=sds, sd1=sd1, tl=None) == pytest.approx(
        0.15, rel=1e-15
    )
    with pytest.raises(ValueError, match="TL"):
        evaluate_asce7_design_spectrum(4.1, sds=sds, sd1=sd1, tl=None)

    # Bitwise-exact preservation of evaluate_design_spectral_acceleration against pre-refactor output
    ts_full = [0.0, 0.05, 0.1, 0.25, 0.5, 1.0, 4.0, 8.0, 12.0]
    p1 = SeismicParameters(
        sds=1.2, sd1=0.6, s1=0.4, tl=8.0, site_class="D", risk_category="II", system_type="rc_smf", damping_ratio=0.05
    )
    exp_p1 = [0.48, 0.84, 1.2, 1.2, 1.2, 0.6, 0.15, 0.075, 0.03333333333333333]
    for t, exp in zip(ts_full, exp_p1):
        assert float(evaluate_design_spectral_acceleration(p1, t)) == exp

    p2 = SeismicParameters(
        sds=1.2, sd1=0.6, s1=0.4, tl=8.0, site_class="D", risk_category="II", system_type="rc_smf", damping_ratio=0.10
    )
    # Modal damping 0.10 leaves the 5%-damped spectrum unchanged (hand values of exp_p1)
    exp_p2 = [0.48, 0.84, 1.2, 1.2, 1.2, 0.6, 0.15, 0.075, 0.03333333333333333]
    for t, exp in zip(ts_full, exp_p2):
        assert float(evaluate_design_spectral_acceleration(p2, t)) == exp

    p3 = SeismicParameters(
        sds=1.8,
        sd1=0.6, s1=0.4,
        tl=None,
        site_class="D",
        risk_category="II",
        system_type="rc_smf",
        damping_ratio=0.05,
        apply_sds_cap=True,
        num_stories=3,
    )
    exp_p3 = [0.504, 0.9009000000000001, 1.26, 1.26, 1.2, 0.6, 0.15]
    for t, exp in zip(ts_full[:7], exp_p3):
        assert float(evaluate_design_spectral_acceleration(p3, t)) == exp


def _build_p3_elf_torsion_fixture(
    *,
    sdc: str,
    col_d1: Tuple[float, float, float, float] = (0.50, 0.85, 0.50, 0.50),
    col_d2: Tuple[float, float, float, float] = (0.45, 0.70, 0.45, 0.45),
    col_d3: Tuple[float, float, float, float] = (0.35, 0.40, 0.35, 0.60),
) -> tuple[Project, TorsionalIrregularityReport]:
    """Build P3 with centered/eccentric ELF cases solved in fem3d and evaluated for TIR/Ax."""
    fem3d_mod = pytest.importorskip("fem3d.adapters")
    bx, by = 12.0, 8.0
    corners = ((0.0, 0.0), (bx, 0.0), (0.0, by), (bx, by))
    specs = (("L1", 4.0), ("L2", 7.5), ("L3", 11.0))
    cols = (col_d1, col_d2, col_d3)
    masses = ((40.0, 40.0, 60.0, 60.0), (25.0, 35.0, 25.0, 35.0), (20.0, 20.0, 15.0, 15.0))

    mat = ElasticMaterial(id="MAT", E=3.0e7, nu=0.25, rho=0.0, unit_weight=0.0)
    nodes, supports, sections, elements, diaphragms = [], [], [], [], []
    stories = [Story(name=n, elevation=z) for n, z in specs]

    for c_idx, (cx, cy) in enumerate(corners):
        bid = f"B_c{c_idx}"
        nodes.append(Node(id=bid, x=cx, y=cy, z=0.0))
        supports.append(Support.fixed_3d(bid))

    eq_x_loads = []
    eq_y_loads = []
    story_forces = (440.0, 410.0, 440.0)
    for s_idx, (sname, z_top) in enumerate(specs, start=1):
        d_nids = []
        for c_idx, (cx, cy) in enumerate(corners):
            nid = f"{sname}_c{c_idx}"
            m_kg = 1000.0 * masses[s_idx - 1][c_idx]
            nodes.append(Node(id=nid, x=cx, y=cy, z=z_top, added_mass=NodalMass(ux=m_kg, uy=m_kg)))
            supports.append(Support(node_id=nid, uz=True, rx=True, ry=True))
            d_nids.append(nid)
            d = cols[s_idx - 1][c_idx]
            sec_id = f"SEC_S{s_idx}_c{c_idx}"
            iner = (d ** 4) / 12.0
            sections.append(
                GeneralSection(id=sec_id, material_id="MAT", A=d * d, I2=iner, I3=iner, J=0.1406 * (d ** 4))
            )
            bot_id = f"B_c{c_idx}" if s_idx == 1 else f"L{s_idx - 1}_c{c_idx}"
            elements.append(
                BeamElement(
                    id=f"COL_S{s_idx}_c{c_idx}",
                    start_node=bot_id,
                    end_node=nid,
                    section_id=sec_id,
                    include_shear_deformation=False,
                )
            )
        diaphragms.append(Diaphragm(id=f"D{s_idx}", node_ids=d_nids, axis="z"))
        f_s = story_forces[s_idx - 1]
        eq_x_loads.append(PointLoad(node_id=d_nids[0], fx=f_s))
        eq_y_loads.append(PointLoad(node_id=d_nids[0], fy=f_s))

    eq_x = LoadPattern(id="EQ_X", load_type="seismic", direction="x", point_loads=eq_x_loads)
    eq_y = LoadPattern(id="EQ_Y", load_type="seismic", direction="y", point_loads=eq_y_loads)
    model = StructuralModel(
        dimension="3D",
        vertical_axis="z",
        base_elevation=0.0,
        stories=stories,
        nodes=nodes,
        elements=elements,
        materials=[mat],
        sections=sections,
        supports=supports,
        diaphragms=diaphragms,
        mass_sources=[MassSource(id="MS1", include_element_mass=True, include_added_mass=True)],
        load_patterns=[eq_x, eq_y],
    )
    ecc_cases = build_eccentric_seismic_cases(model, [eq_x, eq_y], eccentricity_ratio=0.05)
    model.load_patterns.extend(ecc_cases)
    proj = Project(units=parse_units("kN, m"), model=model, metadata=Metadata(title="P3_ELF", ))

    results = {}
    for lc in ecc_cases:
        solver = fem3d_mod.model_from_core(proj, pattern_id=lc.id, include_self_weight=False, include_shear_deformation=False)
        solver.solve()
        results[lc.id] = fem3d_mod.result_to_core(solver)

    report = evaluate_torsional_irregularity(proj, results, torsion_mode="auto", seismic_design_category=sdc)
    return proj, report


def test_t7_prepare_rsa_accidental_torsion_gates_and_findings():
    proj_d, report_d = _build_p3_elf_torsion_fixture(sdc="D")
    assert report_d.accidental_torsion_required is True
    assert report_d.ax_amplification_required is True

    # Verify M2 report actually has Ax(+) != Ax(-) for at least one diaphragm
    x_summaries = {s.diaphragm_id: s for s in report_d.story_summaries if s.direction == "x"}
    assert any(abs(s.ax_pos - s.ax_neg) > 1e-6 for s in x_summaries.values())

    # T7a: accidental_torsion_required=True and eccentricity_ratio=0.0 -> fail finding §12.9.1.5, ax_source=None
    rsa_zero = ResponseSpectrumAnalysis(id="RSA_X0", direction="x", function_id="ASCE7", design=rsa_design("x"), spectrum_scale=1.0, eccentricity_ratio=0.0)
    prep_a = prepare_rsa_accidental_torsion(proj_d, rsa_zero, report_d, ax_policy="derive_from_report")
    assert prep_a.accidental_torsion_active is False
    assert prep_a.ax_source is None
    assert prep_a.ax_by_diaphragm == {}
    assert any(f.status == "fail" and f.clause == "ASCE 7-22 §12.9.1.5" for f in prep_a.findings)

    # RsaAccidentalTorsionPrep pairing invariant
    with pytest.raises(ValueError, match="ax_source"):
        RsaAccidentalTorsionPrep(
            rsa_case=rsa_zero,
            accidental_torsion_active=False,
            ax_required=False,
            ax_by_diaphragm={},
            ax_source="not_required_unity",
            findings=[],
            messages=[],
        )
    with pytest.raises(ValueError, match="ax_by_diaphragm"):
        RsaAccidentalTorsionPrep(
            rsa_case=rsa_zero,
            accidental_torsion_active=False,
            ax_required=False,
            ax_by_diaphragm={"D1": 1.0},
            ax_source=None,
            findings=[],
            messages=[],
        )

    # T7b: validate_case missing diaphragm -> ValueError naming missing IDs
    rsa_missing = ResponseSpectrumAnalysis(id="RSA_X", direction="x", function_id="ASCE7", design=rsa_design("x"), spectrum_scale=1.0, eccentricity_ratio=0.05, diaphragm_ax={"D1": 1.5}
    )
    with pytest.raises(ValueError, match="D2.*D3"):
        prepare_rsa_accidental_torsion(proj_d, rsa_missing, report_d, ax_policy="validate_case")

    # validate_case with Ax below report max(Ax(+), Ax(-)) -> fail finding §12.8.4.3
    rsa_low = ResponseSpectrumAnalysis(id="RSA_X", direction="x", function_id="ASCE7", design=rsa_design("x"), spectrum_scale=1.0, eccentricity_ratio=0.05,
        diaphragm_ax={"D1": 1.0, "D2": 1.0, "D3": 1.0},
    )
    prep_low = prepare_rsa_accidental_torsion(proj_d, rsa_low, report_d, ax_policy="validate_case")
    assert prep_low.ax_source == "explicit_diaphragm_ax"
    assert any(f.status == "fail" and f.clause == "ASCE 7-22 §12.8.4.3" for f in prep_low.findings)

    # validate_case with Ax above report max(Ax(+), Ax(-)) -> allowed and reported in messages
    rsa_high = ResponseSpectrumAnalysis(id="RSA_X", direction="x", function_id="ASCE7", design=rsa_design("x"), spectrum_scale=1.0, eccentricity_ratio=0.05,
        diaphragm_ax={"D1": 3.0, "D2": 3.0, "D3": 3.0},
    )
    prep_high = prepare_rsa_accidental_torsion(proj_d, rsa_high, report_d, ax_policy="validate_case")
    assert prep_high.findings == []
    assert any("conservative" in m for m in prep_high.messages)

    # T7c: derive_from_report sets max(Ax(+), Ax(-)) per diaphragm and direction
    rsa_derive = ResponseSpectrumAnalysis(id="RSA_X", direction="x", function_id="ASCE7", design=rsa_design("x"), spectrum_scale=1.0, eccentricity_ratio=0.05)
    prep_c = prepare_rsa_accidental_torsion(proj_d, rsa_derive, report_d, ax_policy="derive_from_report")
    assert prep_c.accidental_torsion_active is True
    assert prep_c.ax_source == "elf_m2_report_max_sign"
    for did, summ in x_summaries.items():
        expected_ax = max(summ.ax_pos, summ.ax_neg)
        assert prep_c.ax_by_diaphragm[did] == pytest.approx(expected_ax, rel=1e-12)
        assert prep_c.rsa_case.diaphragm_ax[did] == pytest.approx(expected_ax, rel=1e-12)

    # T7d: SDC B with TIR > 1.4 -> Mta applied, Ax = 1.0 explicitly for every diaphragm
    proj_b, report_b = _build_p3_elf_torsion_fixture(sdc="B")
    assert report_b.tir_gt_1_4 is True
    assert report_b.accidental_torsion_required is True
    assert report_b.ax_amplification_required is False
    prep_d = prepare_rsa_accidental_torsion(proj_b, rsa_derive, report_b, ax_policy="derive_from_report")
    assert prep_d.ax_required is False
    assert prep_d.ax_source == "sdc_b_unity"
    assert prep_d.ax_by_diaphragm == {"D1": 1.0, "D2": 1.0, "D3": 1.0}
    assert any("SDC B" in m and "12.8.4.3" in m for m in prep_d.messages)

    # T7e: 2D model, 3D without rigid Z diaphragms, and vertical Z RSA -> ValueError
    rsa_vert = ResponseSpectrumAnalysis(id="RSA_Z", direction="z", function_id="USER", spectrum_scale=1.0, eccentricity_ratio=0.05)
    with pytest.raises(ValueError, match="horizontal"):
        prepare_rsa_accidental_torsion(proj_d, rsa_vert, report_d, ax_policy="derive_from_report")

    model_no_diaph = proj_d.model.model_copy(update={"diaphragms": []})
    with pytest.raises(ValueError, match="rigid axis='z'"):
        prepare_rsa_accidental_torsion(model_no_diaph, rsa_derive, report_d, ax_policy="derive_from_report")

    model_2d = StructuralModel(
        dimension="2D",
        vertical_axis="y",
        nodes=[Node(id=1, x=0.0, y=0.0, z=0.0), Node(id=2, x=0.0, y=3.5, z=0.0)],
        supports=[Support.fixed(1)],
    )
    with pytest.raises(ValueError, match="3D"):
        prepare_rsa_accidental_torsion(model_2d, rsa_derive, report_d, ax_policy="derive_from_report")

    # Undetermined M2 report (None means undetermined, never not required)
    from struct_core import TorsionalIrregularityReport

    rep_undetermined = TorsionalIrregularityReport(
        status="evaluated",
        status_reason="TIR <= 1.2 with one_sided_strength_criterion='not_evaluated'",
        torsion_mode="auto",
        seismic_design_category="D",
        type_1_status="not_determined",
        one_sided_strength_criterion="not_evaluated",
        accidental_torsion_required=None,
        ax_amplification_required=None,
    )
    rep_not_eval = TorsionalIrregularityReport(
        status="not_evaluated",
        status_reason="ELF screening skipped",
        torsion_mode="auto",
        seismic_design_category="D",
        type_1_status="not_evaluated",
        accidental_torsion_required=None,
        ax_amplification_required=None,
    )
    rsa_explicit = ResponseSpectrumAnalysis(id="RSA_X", direction="x", function_id="ASCE7", design=rsa_design("x"), spectrum_scale=1.0, eccentricity_ratio=0.05,
        diaphragm_ax={"D1": 1.0, "D2": 1.0, "D3": 1.0},
    )
    for rep, expected_status in ((rep_undetermined, "evaluated"), (rep_not_eval, "not_evaluated")):
        # 1a: ax_amplification_required is None, eccentricity_ratio > 0
        with pytest.raises(ValueError, match=rf"12\.8\.4\.3.*{expected_status}"):
            prepare_rsa_accidental_torsion(proj_d, rsa_derive, rep, ax_policy="derive_from_report")
        prep_val = prepare_rsa_accidental_torsion(proj_d, rsa_explicit, rep, ax_policy="validate_case")
        assert prep_val.ax_required is None
        assert prep_val.ax_by_diaphragm == {"D1": 1.0, "D2": 1.0, "D3": 1.0}
        assert prep_val.ax_source == "explicit_diaphragm_ax"
        assert any(
            f.status == "not_determined"
            and f.clause == "ASCE 7-22 §12.8.4.3"
            and "could not be checked" in f.message.lower()
            for f in prep_val.findings
        )
        # 1b: accidental_torsion_required is None, eccentricity_ratio == 0.0 (both policies)
        for pol in ("derive_from_report", "validate_case"):
            prep_z = prepare_rsa_accidental_torsion(proj_d, rsa_zero, rep, ax_policy=pol)
            assert prep_z.accidental_torsion_active is False
            assert prep_z.ax_source is None
            assert prep_z.ax_by_diaphragm == {}
            assert prep_z.ax_required is None
            assert any(
                f.status == "not_determined" and f.clause == "ASCE 7-22 §12.9.1.5" for f in prep_z.findings
            )


def test_t10_rsa_orthogonal_combinations_and_superposition_on_p3():
    fem3d_mod = pytest.importorskip("fem3d")
    proj, _rep = _build_p3_elf_torsion_fixture(sdc="D")

    dead_lc = LoadPattern(id="DEAD", load_type="dead", point_loads=[PointLoad(node_id="L1_c0", fz=-100.0)])
    live_lc = LoadPattern(id="LIVE", load_type="live", point_loads=[PointLoad(node_id="L1_c0", fz=-40.0)])
    proj.model.load_patterns = [dead_lc, live_lc]

    from helpers import make_seismic_criteria

    proj.seismic_criteria = make_seismic_criteria(
        sds=1.0, sd1=0.6, s1=0.5, tl=8.0, system_type="rc_smf", r_factor=8.0, directions=("x", "y")
    )
    rsa_x = ResponseSpectrumAnalysis(modal_case_id="MODAL",
        id="RSA_X",
        direction="x",
        modal_combination="CQC",
        damping_ratio=0.05,
        function_id="ASCE7", design=rsa_design("x"),
        spectrum_scale=1.0,
        eccentricity_ratio=0.05,
        diaphragm_ax={"D1": 1.0, "D2": 1.0, "D3": 1.0},
    )
    rsa_y = rsa_x.model_copy(update={"id": "RSA_Y", "direction": "y"})
    proj.model.response_spectrum_functions = [ASCE7]
    proj.model.analysis_cases = [ModalAnalysis(mass_source_id="MS1", id="MODAL", num_modes=9), rsa_x, rsa_y]

    run_x = fem3d_mod.solve_response_spectrum_from_core(proj, rsa_x)
    run_y = fem3d_mod.solve_response_spectrum_from_core(proj, rsa_y)

    # Solve gravity DEAD and LIVE in fem3d
    gravity_res: dict[str, AnalysisResult] = {}
    for cid in ("DEAD", "LIVE"):
        s_g = fem3d_mod.model_from_core(proj, pattern_id=cid, include_self_weight=False, include_shear_deformation=False)
        s_g.solve()
        r_g = fem3d_mod.result_to_core(s_g)
        r_g.analysis_case_id = cid
        gravity_res[cid] = r_g

    combos_lrfd = generate_asce7_combinations(
        dead_case_id="DEAD",
        live_case_id="LIVE",
        seismic_case_id="RSA_X_CENTERED",
        seismic_y_case_id="RSA_Y_CENTERED",
        seismic_x_torsion_id="RSA_X_TORS",
        seismic_y_torsion_id="RSA_Y_TORS",
        orthogonal_combinations=True,
        design_method="LRFD",
        sds=1.0,
        rho=1.3,
    )
    # 5 non-seismic LRFD combos + 2 seismic groups * 16 orthogonal RSA torsion combos = 37
    seismic_lrfd = [c for c in combos_lrfd if any("RSA_" in f.case_id for f in c.factors)]
    assert len(seismic_lrfd) == 32

    # Single-direction RSA + torsion gives 4 combos per gravity combo (8 across LRFD 6 & 7)
    combos_single = generate_asce7_combinations(
        dead_case_id="DEAD",
        live_case_id="LIVE",
        seismic_case_id="RSA_X_CENTERED",
        seismic_x_torsion_id="RSA_X_TORS",
        orthogonal_combinations=False,
        design_method="LRFD",
        sds=1.0,
        rho=1.0,
    )
    seismic_single = [c for c in combos_single if any("RSA_" in f.case_id for f in c.factors)]
    assert len(seismic_single) == 8

    # Mutual exclusivity check
    with pytest.raises(ValueError, match="mutually exclusive"):
        generate_asce7_combinations(
            seismic_case_id="RSA_X_CENTERED",
            seismic_x_eccentric_ids=["EQ_X_ECC_POSY"],
            seismic_x_torsion_id="RSA_X_TORS",
            sds=1.0,
            rho=1.0,
        )

    # Both seismic_case_id and seismic_y_case_id with either torsion ID requires both torsion IDs
    for orth_flag in (False, True):
        with pytest.raises(ValueError, match="both seismic_x_torsion_id and seismic_y_torsion_id"):
            generate_asce7_combinations(
                seismic_case_id="RSA_X_CENTERED",
                seismic_y_case_id="RSA_Y_CENTERED",
                seismic_x_torsion_id="RSA_X_TORS",
                orthogonal_combinations=orth_flag,
                sds=1.0,
                rho=1.0,
            )
        with pytest.raises(ValueError, match="both seismic_x_torsion_id and seismic_y_torsion_id"):
            generate_asce7_combinations(
                seismic_case_id="RSA_X_CENTERED",
                seismic_y_case_id="RSA_Y_CENTERED",
                seismic_y_torsion_id="RSA_Y_TORS",
                orthogonal_combinations=orth_flag,
                sds=1.0,
                rho=1.0,
            )

    case_results = {
        **gravity_res,
        "RSA_X": run_x.combined_result,
        "RSA_X_CENTERED": run_x.centered_result,
        "RSA_X_TORS": run_x.static_torsion,
        "RSA_Y": run_y.combined_result,
        "RSA_Y_CENTERED": run_y.centered_result,
        "RSA_Y_TORS": run_y.static_torsion,
    }

    # Verify arithmetic of superpose_results on every seismic combination
    for comb in seismic_lrfd:
        factors = {f.case_id: float(f.factor) for f in comb.factors}
        sup = superpose_results(
            case_results,
            factors,
            output_case_id=comb.id,
            vertical_axis="z",
            spectral_case_ids=("RSA_X_CENTERED", "RSA_Y_CENTERED"),
        )
        # Check displacement ux at L3_c2: signed sum (gravity + static torsion) + constructive centered RSA
        signed_ux = sum(
            fac * case_results[cid].node_results["L3_c2"].displacement.ux
            for cid, fac in factors.items()
            if cid not in ("RSA_X_CENTERED", "RSA_Y_CENTERED")
        )
        spec_ux = sum(
            abs(fac) * abs(case_results[cid].node_results["L3_c2"].displacement.ux)
            for cid, fac in factors.items()
            if cid in ("RSA_X_CENTERED", "RSA_Y_CENTERED")
        )
        sgn_ux = 1.0 if signed_ux >= 0.0 else -1.0
        exp_ux = signed_ux + sgn_ux * spec_ux
        assert sup.node_results["L3_c2"].displacement.ux == pytest.approx(exp_ux, rel=1e-12, abs=1e-15)

        # Check column axial (axial component index 0) and shear V3 (flexural/shear constructive)
        signed_p = sum(
            fac * case_results[cid].element_results["COL_S1_c1"].forces[0].P
            for cid, fac in factors.items()
            if cid not in ("RSA_X_CENTERED", "RSA_Y_CENTERED")
        )
        # spectral factors have identical sign in (+1.0, +0.3) and (-1.0, -0.3)
        spec_fac_sign = 1.0 if factors["RSA_X_CENTERED"] >= 0.0 else -1.0
        spec_p = sum(
            abs(fac) * abs(case_results[cid].element_results["COL_S1_c1"].forces[0].P)
            for cid, fac in factors.items()
            if cid in ("RSA_X_CENTERED", "RSA_Y_CENTERED")
        )
        sgn_p = 1.0 if signed_p >= 0.0 else -1.0
        exp_p = signed_p + spec_fac_sign * sgn_p * spec_p
        assert sup.element_results["COL_S1_c1"].forces[0].P == pytest.approx(exp_p, rel=1e-12, abs=1e-12)

        signed_v3 = sum(
            fac * case_results[cid].element_results["COL_S1_c1"].forces[0].V3
            for cid, fac in factors.items()
            if cid not in ("RSA_X_CENTERED", "RSA_Y_CENTERED")
        )
        spec_v3 = sum(
            abs(fac) * abs(case_results[cid].element_results["COL_S1_c1"].forces[0].V3)
            for cid, fac in factors.items()
            if cid in ("RSA_X_CENTERED", "RSA_Y_CENTERED")
        )
        sgn_v3 = 1.0 if signed_v3 >= 0.0 else -1.0
        fac_sgn_v3 = 1.0 if signed_v3 != 0.0 else spec_fac_sign
        exp_v3 = signed_v3 + fac_sgn_v3 * sgn_v3 * spec_v3
        assert sup.element_results["COL_S1_c1"].forces[0].V3 == pytest.approx(exp_v3, rel=1e-12, abs=1e-12)

    # Double-counting guard if caller passes RSA_X instead of RSA_X_CENTERED
    with pytest.raises(ValueError, match="RSA_X.*RSA_X_TORS"):
        superpose_results(
            case_results,
            {"DEAD": 1.2, "RSA_X": 1.0, "RSA_X_TORS": 1.0},
            output_case_id="BAD_DOUBLE_COUNT",
            vertical_axis="z",
            spectral_case_ids=("RSA_X",),
        )
