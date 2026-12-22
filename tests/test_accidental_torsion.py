"""
Milestone 2 tests for ASCE 7-22 §12.8.4 accidental torsion, §12.3.2.1.1 TIR,
§12.8.4.3 Ax amplification, §12.3.4.2.1 redundancy checks, and 32-set
orthogonal combinations.
"""

from __future__ import annotations

import math
from typing import Dict, List, Tuple

import numpy as np
import pytest

from struct_core import (
    AnalysisResult,
    BeamElement,
    DesignResult,
    Diaphragm,
    ElasticMaterial,
    ElementDesignResult,
    GeneralSection,
    LoadCase,
    MassSource,
    NodalMass,
    Node,
    NodeDisplacement,
    NodeResult,
    PointLoad,
    Project,
    RectangularSection,
    SeismicCriteria,
    SeismicSite,
    SeismicSystem,
    SeismicValueSource,
    Story,
    StructuralModel,
    Support,
    Units,
)
from struct_core.analysis_result import superpose_results
from struct_load import (
    LoadGenerator,
    SeismicParameters,
    build_eccentric_seismic_case,
    build_eccentric_seismic_cases,
    diaphragm_perpendicular_dimension,
    evaluate_torsional_irregularity,
    extract_ax_by_shift,
    generate_asce7_combinations,
)


def _solve_fem3d(model: StructuralModel, case_ids: List[str]) -> Dict[str, AnalysisResult]:
    """Solve selected load cases in fem3d without self-weight or shear deformation."""
    fem3d_mod = pytest.importorskip("fem3d.adapters")
    model_copy = model.model_copy(deep=True)
    proj = Project(
        model=model_copy,
        units=Units(force="kN", length="m"),
    )
    results: Dict[str, AnalysisResult] = {}
    for cid in case_ids:
        solver = fem3d_mod.model_from_core(
            proj,
            load_case_id=cid,
            include_self_weight=False,
            include_shear_deformation=False,
        )
        solver.solve()
        results[cid] = fem3d_mod.result_to_core(solver)
    return results


def _build_one_story_frame(
    *,
    bx: float = 12.0,
    by: float = 8.0,
    h: float = 4.0,
    e_material: float = 3.0e7,
    nu: float = 0.25,
    col_dims_by_corner: Tuple[float, float, float, float] = (0.40, 0.70, 0.40, 0.40),
    nodal_masses: Tuple[NodalMass, NodalMass, NodalMass, NodalMass] | None = None,
) -> StructuralModel:
    """
    Create a 1-story 3D frame with 4 fixed-base square cantilever columns coupled by a
    rigid Z-diaphragm (no beams, so closed-form 3x3 diaphragm stiffness is exact to 1e-12).
    Corner order: (0,0), (bx,0), (0,by), (bx,by).
    """
    mat = ElasticMaterial(id="MAT1", name="Concrete", E=e_material, nu=nu, rho=0.0)
    secs = []
    for idx, d in enumerate(col_dims_by_corner, start=1):
        i_val = (d ** 4) / 12.0
        j_val = 0.1406 * (d ** 4)
        secs.append(
            GeneralSection(
                id=f"SEC{idx}",
                name=f"Col{idx}",
                material_id="MAT1",
                A=d * d,
                I3=i_val,
                I2=i_val,
                J=j_val,
            )
        )

    masses = nodal_masses or (
        NodalMass(ux=40.0, uy=25.0),
        NodalMass(ux=40.0, uy=25.0),
        NodalMass(ux=40.0, uy=25.0),
        NodalMass(ux=40.0, uy=25.0),
    )

    coords = [(0.0, 0.0), (bx, 0.0), (0.0, by), (bx, by)]
    nodes: List[Node] = []
    supports: List[Support] = []
    elements: List[BeamElement] = []
    top_ids: List[str] = []

    for i, (cx, cy) in enumerate(coords):
        bn = f"B{i+1}"
        tn = f"T{i+1}"
        nodes.append(Node(id=bn, x=cx, y=cy, z=0.0))
        nodes.append(Node(id=tn, x=cx, y=cy, z=h, added_mass=masses[i]))
        supports.append(Support.fixed_3d(bn))
        elements.append(
            BeamElement(
                id=f"C{i+1}",
                start_node=bn,
                end_node=tn,
                section_id=f"SEC{i+1}",
            )
        )
        top_ids.append(tn)

    return StructuralModel(
        dimension="3D",
        nodes=nodes,
        elements=elements,
        sections=secs,
        materials=[mat],
        supports=supports,
        stories=[Story(name="Roof", elevation=h)],
        diaphragms=[Diaphragm(id="D1", name="RoofDiaph", node_ids=top_ids, axis="Z", rigidity="rigid")],
        mass_sources=[MassSource(id="MS1", include_element_mass=False, include_added_mass=True)],
        base_elevation=0.0,
    )


def _closed_form_1story_3x3(
    bx: float,
    by: float,
    h: float,
    e_material: float,
    nu: float,
    col_dims_by_corner: Tuple[float, float, float, float],
    nodal_masses: Tuple[NodalMass, NodalMass, NodalMass, NodalMass],
    fx: float,
    fy: float,
    mz_extra: float = 0.0,
) -> Tuple[float, float, float]:
    """
    Exact analytical 3x3 rigid-diaphragm solution (u_x0, u_y0, r_z) about (0, 0) for 4
    square cantilever columns with coupled (ux, uy, rz) and free column-top (rx, ry).
    """
    g_mod = e_material / (2.0 * (1.0 + nu))
    coords = [(0.0, 0.0), (bx, 0.0), (0.0, by), (bx, by)]
    K = np.zeros((3, 3), dtype=float)
    for (cx, cy), d in zip(coords, col_dims_by_corner):
        i_val = (d ** 4) / 12.0
        j_val = 0.1406 * (d ** 4)
        k_lat = 3.0 * e_material * i_val / (h ** 3)
        k_tor = g_mod * j_val / h
        # Displacement at (cx, cy): ux = u_x0 - cy * rz, uy = u_y0 + cx * rz
        K[0, 0] += k_lat
        K[1, 1] += k_lat
        K[0, 2] += -k_lat * cy
        K[2, 0] += -k_lat * cy
        K[1, 2] += k_lat * cx
        K[2, 1] += k_lat * cx
        K[2, 2] += k_lat * (cx ** 2 + cy ** 2) + k_tor

    # Directional center-of-mass loading per §12.8.4.1
    mx_tot = sum(m.ux for m in nodal_masses)
    my_tot = sum(m.uy for m in nodal_masses)
    y_cm_x = sum(m.ux * cy for (_, cy), m in zip(coords, nodal_masses)) / mx_tot
    x_cm_y = sum(m.uy * cx for (cx, _), m in zip(coords, nodal_masses)) / my_tot

    # Moment about origin from directional COM forces plus explicit accidental moment
    mz_origin = -y_cm_x * fx + x_cm_y * fy + mz_extra
    disp = np.linalg.solve(K, np.array([fx, fy, mz_origin], dtype=float))
    return float(disp[0]), float(disp[1]), float(disp[2])


def test_single_story_hand_calc_directional_com_and_ax_regimes() -> None:
    """
    Hand calculation on a single-story eccentric 3D frame with directional nodal masses
    (ux != uy -> distinct X and Y centers of mass), matched against fem3d to rtol <= 1e-10.
    Also verifies unequal Ax(+) != Ax(-), all three Ax regimes, and single-pass Ax regeneration.
    """
    bx, by, h = 12.0, 8.0, 4.0
    e_mod, nu = 3.0e7, 0.25
    # Corner C2 at (bx, 0) stiffer -> center of rigidity shifted toward (x=bx, y=0)
    col_dims = (0.35, 0.75, 0.35, 0.35)
    # Unequal directional nodal masses -> Y_cm(X) != Y_cm(Y), X_cm(Y) != X_cm(X)
    masses = (
        NodalMass(ux=30.0, uy=60.0),
        NodalMass(ux=30.0, uy=20.0),
        NodalMass(ux=70.0, uy=60.0),
        NodalMass(ux=70.0, uy=20.0),
    )
    model = _build_one_story_frame(
        bx=bx, by=by, h=h, e_material=e_mod, nu=nu, col_dims_by_corner=col_dims, nodal_masses=masses
    )
    # Apply seismic ELF using mass source directly (without area loads)
    from helpers import make_seismic_criteria
    gen = LoadGenerator(units=Units(force="kN", length="m"))
    proj = Project(model=model, units=Units(force="kN", length="m"), seismic_criteria=make_seismic_criteria(sds=1.0, sd1=0.6, s1=0.5))
    cases, _ = gen.apply_lateral_seismic(
        proj,
        mass_source=model.mass_sources[0],  # an explicit source (None: the automatic §12.7.2 source)
        direction="both",
        include_accidental_torsion=True,
    )
    model.load_cases = list(cases)
    eq_x = next(c for c in cases if c.id == "EQ_X")
    eq_y = next(c for c in cases if c.id == "EQ_Y")
    eq_x_pos = next(c for c in cases if c.id == "EQ_X_ECC_POSY")
    eq_x_neg = next(c for c in cases if c.id == "EQ_X_ECC_NEGY")
    eq_y_pos = next(c for c in cases if c.id == "EQ_Y_ECC_POSX")
    eq_y_neg = next(c for c in cases if c.id == "EQ_Y_ECC_NEGX")

    assert eq_x_pos.eccentricity_axis == "y" and eq_x_pos.eccentricity_sign == 1
    assert eq_x_neg.eccentricity_axis == "y" and eq_x_neg.eccentricity_sign == -1
    assert eq_y_pos.eccentricity_axis == "x" and eq_y_pos.eccentricity_sign == 1
    assert eq_y_neg.eccentricity_axis == "x" and eq_y_neg.eccentricity_sign == -1
    assert eq_x_pos.eccentricity_ratio == pytest.approx(0.05)

    # Check directional COM weights: Fx proportional to ux, Fy proportional to uy
    fx_total = sum(pl.fx for pl in eq_x.point_loads)
    fy_total = sum(pl.fy for pl in eq_y.point_loads)
    assert fx_total > 0.0 and fy_total > 0.0

    # Verify M_ta moment signs & magnitudes
    mz_xpos = sum(pl.mz for pl in eq_x_pos.point_loads)
    mz_xneg = sum(pl.mz for pl in eq_x_neg.point_loads)
    assert mz_xpos == pytest.approx(-0.05 * by * fx_total, rel=1e-12)
    assert mz_xneg == pytest.approx(+0.05 * by * fx_total, rel=1e-12)
    mz_ypos = sum(pl.mz for pl in eq_y_pos.point_loads)
    mz_yneg = sum(pl.mz for pl in eq_y_neg.point_loads)
    assert mz_ypos == pytest.approx(+0.05 * bx * fy_total, rel=1e-12)
    assert mz_yneg == pytest.approx(-0.05 * bx * fy_total, rel=1e-12)

    # Solve in fem3d and compare corner displacements against closed-form 3x3 matrix to rtol <= 1e-10
    results = _solve_fem3d(model, [c.id for c in cases])
    for cid, fx_c, fy_c, mz_c in (
        ("EQ_X_ECC_POSY", fx_total, 0.0, mz_xpos),
        ("EQ_X_ECC_NEGY", fx_total, 0.0, mz_xneg),
        ("EQ_Y_ECC_POSX", 0.0, fy_total, mz_ypos),
        ("EQ_Y_ECC_NEGX", 0.0, fy_total, mz_yneg),
    ):
        u_x0, u_y0, rz = _closed_form_1story_3x3(bx, by, h, e_mod, nu, col_dims, masses, fx_c, fy_c, mz_c)
        res = results[cid]
        for nid, (cx, cy) in zip(("T1", "T2", "T3", "T4"), [(0.0, 0.0), (bx, 0.0), (0.0, by), (bx, by)]):
            ux_cf = u_x0 - cy * rz
            uy_cf = u_y0 + cx * rz
            assert res.node_results[nid].displacement.ux == pytest.approx(ux_cf, rel=1e-10, abs=1e-14)
            assert res.node_results[nid].displacement.uy == pytest.approx(uy_cf, rel=1e-10, abs=1e-14)
            assert res.node_results[nid].displacement.rz == pytest.approx(rz, rel=1e-10, abs=1e-14)

    report = evaluate_torsional_irregularity(
        model,
        results,
        torsion_mode="auto",
        seismic_design_category="D",
        one_sided_strength_criterion="within_75pct",
    )
    assert report.status == "evaluated"
    assert len(report.evaluations) == 4
    sum_x = next(s for s in report.story_summaries if s.direction == "x")
    sum_y = next(s for s in report.story_summaries if s.direction == "y")
    # Eccentric CR at (bx, 0) means +Y COM shift increases lever arm vs -Y shift -> unequal Ax(+)/Ax(-)
    assert not math.isclose(sum_x.ax_pos, sum_x.ax_neg, rel_tol=1e-6)
    assert not math.isclose(sum_y.ax_pos, sum_y.ax_neg, rel_tol=1e-6)
    assert report.ax_max == pytest.approx(max(sum_x.ax_max, sum_y.ax_max), rel=1e-12)

    # Regenerate eccentric cases with computed per-sign Ax (single pass, never iterated)
    ax_map = extract_ax_by_shift(report)
    amp_cases = build_eccentric_seismic_cases(model, [eq_x, eq_y], ax_by_case_and_diaphragm=ax_map)
    amp_x_pos = next(c for c in amp_cases if c.id == "EQ_X_ECC_POSY")
    assert amp_x_pos.eccentricity_ratio == pytest.approx(0.05)  # Unamplified ratio preserved on LoadCase
    assert sum(pl.mz for pl in amp_x_pos.point_loads) == pytest.approx(
        sum_x.ax_pos * (-0.05 * by * fx_total), rel=1e-12
    )

    # Verify all three Ax regimes + D13a reversal via synthetic single-story displacements
    def _eval_synthetic_ax(u_min: float, u_max: float) -> Tuple[float, str, bool]:
        fake_cases = [
            LoadCase(
                id="SYN_POS",
                load_type="seismic",
                direction="x",
                eccentricity_axis="y",
                eccentricity_sign=1,
                eccentricity_ratio=0.05,
                point_loads=[PointLoad(node_id="T1", fx=100.0, mz=-40.0)],
            ),
            LoadCase(
                id="SYN_NEG",
                load_type="seismic",
                direction="x",
                eccentricity_axis="y",
                eccentricity_sign=-1,
                eccentricity_ratio=0.05,
                point_loads=[PointLoad(node_id="T1", fx=100.0, mz=+40.0)],
            ),
        ]
        m_syn = model.model_copy(update={"load_cases": fake_cases})
        syn_res = {
            cid: AnalysisResult(
                analysis_case_id=cid,
                node_results={
                    "T1": NodeResult(node_id="T1", displacement=NodeDisplacement(ux=u_min)),
                    "T2": NodeResult(node_id="T2", displacement=NodeDisplacement(ux=u_min)),
                    "T3": NodeResult(node_id="T3", displacement=NodeDisplacement(ux=u_max)),
                    "T4": NodeResult(node_id="T4", displacement=NodeDisplacement(ux=u_max)),
                },
            )
            for cid in ("SYN_POS", "SYN_NEG")
        }
        rep_s = evaluate_torsional_irregularity(m_syn, syn_res, torsion_mode="always", seismic_design_category="D")
        ev_s = rep_s.evaluations[0]
        return ev_s.ax, ev_s.ax_clamped, ev_s.tir_unbounded

    # Regime 1: ax_raw < 1.0 -> min_1.0
    ax1, cl1, unb1 = _eval_synthetic_ax(1.0, 1.1)
    assert ax1 == 1.0 and cl1 == "min_1.0" and not unb1
    # Regime 2: 1.0 < ax_raw < 3.0 -> none
    ax2, cl2, unb2 = _eval_synthetic_ax(0.4, 1.6)  # avg=1.0, max=1.6 -> (1.6/1.2)^2 = 16/9
    assert ax2 == pytest.approx((1.6 / 1.2) ** 2, rel=1e-12) and cl2 == "none" and not unb2
    # Regime 3: ax_raw > 3.0 -> max_3.0
    ax3, cl3, unb3 = _eval_synthetic_ax(-0.2, 2.2)  # avg=1.0, max=2.2 -> (2.2/1.2)^2 = 3.361 > 3.0
    assert ax3 == 3.0 and cl3 == "max_3.0" and not unb3
    # Regime 4: D13a reversal -> delta_avg <= 0 -> ax=3.0 ("max_3.0_reversal"), tir_unbounded=True
    ax4, cl4, unb4 = _eval_synthetic_ax(-2.5, 2.0)
    assert ax4 == 3.0 and cl4 == "max_3.0_reversal" and unb4


def test_negative_load_direction_symmetry_and_mismatch_refusal() -> None:
    """
    User Point 1: A symmetric structure loaded in -X produces the exact same positive
    TIR and Ax as when loaded in +X, and mismatched force vs direction signs are rejected.
    """
    col_dims = (0.45, 0.45, 0.45, 0.45)
    sym_mass = (
        NodalMass(ux=40.0, uy=40.0),
        NodalMass(ux=40.0, uy=40.0),
        NodalMass(ux=40.0, uy=40.0),
        NodalMass(ux=40.0, uy=40.0),
    )
    model_pos = _build_one_story_frame(col_dims_by_corner=col_dims, nodal_masses=sym_mass)
    base_pos = LoadCase(
        id="EQ_PX",
        load_type="seismic",
        direction="x",
        point_loads=[PointLoad(node_id=f"T{i}", fx=25.0) for i in range(1, 5)],
    )
    ecc_pos = build_eccentric_seismic_cases(model_pos, [base_pos])
    model_pos.load_cases = ecc_pos
    res_pos = _solve_fem3d(model_pos, [c.id for c in ecc_pos])
    rep_pos = evaluate_torsional_irregularity(
        model_pos, res_pos, torsion_mode="auto", seismic_design_category="D"
    )

    model_neg = _build_one_story_frame(col_dims_by_corner=col_dims, nodal_masses=sym_mass)
    base_neg = LoadCase(
        id="EQ_NX",
        load_type="seismic",
        direction="-x",
        point_loads=[PointLoad(node_id=f"T{i}", fx=-25.0) for i in range(1, 5)],
    )
    ecc_neg = build_eccentric_seismic_cases(model_neg, [base_neg])
    model_neg.load_cases = ecc_neg
    res_neg = _solve_fem3d(model_neg, [c.id for c in ecc_neg])
    rep_neg = evaluate_torsional_irregularity(
        model_neg, res_neg, torsion_mode="auto", seismic_design_category="D"
    )

    assert not rep_neg.tir_unbounded
    assert rep_neg.tir_x == pytest.approx(rep_pos.tir_x, rel=1e-12)
    assert rep_neg.ax_max == pytest.approx(rep_pos.ax_max, rel=1e-12)
    for ev_p, ev_n in zip(rep_pos.evaluations, rep_neg.evaluations):
        assert ev_n.drift_avg == pytest.approx(ev_p.drift_avg, rel=1e-12)
        assert ev_n.disp_avg == pytest.approx(ev_p.disp_avg, rel=1e-12)
        assert ev_n.tir == pytest.approx(ev_p.tir, rel=1e-12)

    # Mismatch: direction="-x" with positive fx forces -> ValueError
    bad_cases = build_eccentric_seismic_cases(model_neg, [base_pos])
    bad_cases_mismatched = [c.model_copy(update={"direction": "-x"}) for c in bad_cases]
    model_bad = model_pos.model_copy(update={"load_cases": bad_cases_mismatched})
    with pytest.raises(ValueError, match="opposite sense"):
        evaluate_torsional_irregularity(model_bad, res_pos, torsion_mode="auto", seismic_design_category="D")


def test_multistory_setback_per_level_bperp_override_and_story_drift_vs_disp() -> None:
    """
    2-story setback 3D frame (D1 10x8 m, D2 10x5 m):
    - Per-level B_perp equals 8.0 m at Story 1 and 5.0 m at Story 2 ("joint_extents").
    - Story 2 TIR (from story drift Delta_2 = delta_2 - delta_1) strictly differs from
      Story 2 total-displacement ratio (delta_max / delta_avg used for Ax).
    - Diaphragm.dimension_y override changes Story 2 B_perp and records "diaphragm_override".
    - Ax amplification is NOT iterated (applying Ax alters displacements but report is computed at Ax=1.0).
    """
    mat = ElasticMaterial(id="MAT1", name="Concrete", E=3.0e7, nu=0.25, rho=0.0)
    # Story 1: stiff wall-like columns along y=0 (high I2 resists X strongly without inflating Y rotational restraint)
    sec_s1_std = GeneralSection(id="SEC_S1_STD", name="ColS1Std", material_id="MAT1", A=0.09, I3=6.75e-4, I2=6.75e-4, J=1.0e-4)
    sec_s1_stiff = GeneralSection(id="SEC_S1_STIFF", name="ColS1WallX", material_id="MAT1", A=0.40, I3=6.75e-4, I2=0.05, J=1.0e-4)
    # Story 2: setback y in [0, 5] with stiff edge flipped to y=5 so Story 2 drift twists opposite to Story 1
    sec_s2_std = GeneralSection(id="SEC_S2_STD", name="ColS2Std", material_id="MAT1", A=0.09, I3=6.75e-4, I2=6.75e-4, J=1.0e-4)
    sec_s2_stiff = GeneralSection(id="SEC_S2_STIFF", name="ColS2WallX", material_id="MAT1", A=0.40, I3=6.75e-4, I2=0.05, J=1.0e-4)

    nodes: List[Node] = []
    supports: List[Support] = []
    elements: List[BeamElement] = []

    # Story 1 (z=4.0): 10m (X) x 8m (Y); stiff along y=0 -> large Story 1 twist (Ax > 1.0)
    plan_s1 = [("A1", 0.0, 0.0), ("B1", 10.0, 0.0), ("A2", 0.0, 5.0), ("B2", 10.0, 5.0), ("A3", 0.0, 8.0), ("B3", 10.0, 8.0)]
    plan_s2 = [("A1", 0.0, 0.0), ("B1", 10.0, 0.0), ("A2", 0.0, 5.0), ("B2", 10.0, 5.0)]

    for tag, x, y in plan_s1:
        nodes.append(Node(id=f"{tag}_0", x=x, y=y, z=0.0))
        nodes.append(Node(id=f"{tag}_1", x=x, y=y, z=4.0, added_mass=NodalMass(ux=30.0, uy=30.0)))
        supports.append(Support.fixed_3d(f"{tag}_0"))
        sec_id = "SEC_S1_STIFF" if tag in ("A1", "B1") else "SEC_S1_STD"
        elements.append(BeamElement(id=f"C1_{tag}", start_node=f"{tag}_0", end_node=f"{tag}_1", section_id=sec_id))

    for tag, x, y in plan_s2:
        nodes.append(Node(id=f"{tag}_2", x=x, y=y, z=7.5, added_mass=NodalMass(ux=20.0, uy=20.0)))
        # Story 2 stiff along opposite edge y=5 -> Story 2 drift twists opposite to Story 1 cumulative displacement
        sec_id = "SEC_S2_STIFF" if tag in ("A2", "B2") else "SEC_S2_STD"
        elements.append(BeamElement(id=f"C2_{tag}", start_node=f"{tag}_1", end_node=f"{tag}_2", section_id=sec_id))

    d1_nids = [f"{tag}_1" for tag, _, _ in plan_s1]
    d2_nids = [f"{tag}_2" for tag, _, _ in plan_s2]

    model = StructuralModel(
        dimension="3D",
        nodes=nodes,
        elements=elements,
        sections=[sec_s1_std, sec_s1_stiff, sec_s2_std, sec_s2_stiff],
        materials=[mat],
        supports=supports,
        stories=[Story(name="Level1", elevation=4.0), Story(name="Level2", elevation=7.5)],
        diaphragms=[
            Diaphragm(id="D1", name="Level1", node_ids=d1_nids, axis="Z", rigidity="rigid"),
            Diaphragm(id="D2", name="Level2", node_ids=d2_nids, axis="Z", rigidity="rigid"),
        ],
        mass_sources=[MassSource(id="MS1", include_element_mass=False, include_added_mass=True)],
        base_elevation=0.0,
    )

    from helpers import make_seismic_criteria
    gen = LoadGenerator(units=Units(force="kN", length="m"))
    proj = Project(model=model, units=Units(force="kN", length="m"), seismic_criteria=make_seismic_criteria(sds=1.0, sd1=0.6, s1=0.5))
    cases, _ = gen.apply_lateral_seismic(
        proj,
        mass_source=model.mass_sources[0],  # an explicit source (None: the automatic §12.7.2 source)
        direction="X",
        include_accidental_torsion=True,
    )
    model.load_cases = list(cases)
    ecc_ids = [c.id for c in cases if c.eccentricity_ratio]
    res = _solve_fem3d(model, ecc_ids)

    rep = evaluate_torsional_irregularity(
        model, res, torsion_mode="auto", seismic_design_category="D"
    )
    by_diaph = {s.diaphragm_id: s for s in rep.story_summaries}
    assert by_diaph["D1"].perpendicular_dimension == pytest.approx(8.0)
    assert by_diaph["D1"].perpendicular_dimension_source == "joint_extents"
    assert by_diaph["D2"].perpendicular_dimension == pytest.approx(5.0)
    assert by_diaph["D2"].perpendicular_dimension_source == "joint_extents"

    ev_d2_pos = next(ev for ev in rep.evaluations if ev.diaphragm_id == "D2" and ev.shift_sign == 1)
    disp_ratio_d2 = ev_d2_pos.disp_max / ev_d2_pos.disp_avg
    assert abs(ev_d2_pos.tir - disp_ratio_d2) > 0.05  # Story drift TIR differs from total-disp ratio

    # Test Diaphragm.dimension_y override on D2
    model_ovr = model.model_copy(deep=True)
    model_ovr.diaphragms[1].dimension_y = 6.2
    nodes_map = {n.id: n for n in model_ovr.nodes}
    assert diaphragm_perpendicular_dimension(model_ovr.diaphragms[1], nodes_map, "x") == (6.2, "diaphragm_override")

    base_x = next(c for c in cases if c.id == "EQ_X")
    ovr_cases = build_eccentric_seismic_cases(model_ovr, [base_x])
    model_ovr.load_cases = [base_x, *ovr_cases]
    res_ovr = _solve_fem3d(model_ovr, [c.id for c in ovr_cases])
    rep_ovr = evaluate_torsional_irregularity(
        model_ovr, res_ovr, torsion_mode="auto", seismic_design_category="D"
    )
    by_diaph_ovr = {s.diaphragm_id: s for s in rep_ovr.story_summaries}
    assert by_diaph_ovr["D1"].perpendicular_dimension == pytest.approx(8.0)
    assert by_diaph_ovr["D1"].perpendicular_dimension_source == "joint_extents"
    assert by_diaph_ovr["D2"].perpendicular_dimension == pytest.approx(6.2)
    assert by_diaph_ovr["D2"].perpendicular_dimension_source == "diaphragm_override"

    # Regenerating with Ax > 1.0 refuses second-pass Ax evaluation (Ax is never iterated)
    ax_map = extract_ax_by_shift(rep)
    amp_cases = build_eccentric_seismic_cases(model, [base_x], ax_by_case_and_diaphragm=ax_map)
    assert any(bool(c.elf_record is not None and c.elf_record.ax_amplified) for c in amp_cases)
    model_amp = model.model_copy(update={"load_cases": amp_cases})
    res_amp = _solve_fem3d(model_amp, [c.id for c in amp_cases])
    with pytest.raises(ValueError, match="never iterated|Ax = 1.0|Ax=1.0"):
        evaluate_torsional_irregularity(model_amp, res_amp, torsion_mode="auto", seismic_design_category="D")


def test_32_orthogonal_combinations_structured_fields_and_aspect_ratio_30pct_governs() -> None:
    """
    D6 verification:
    1) Arbitrary load case IDs (not EQ_X_ECC_POSY) are routed solely from LoadCase structured fields,
       producing exactly 32 orthogonal seismic combinations (16 shift-on-100% + 16 shift-on-30%).
    2) On a 3D building with plan aspect ratio Bx/By = 20/5 = 4.0 > 3.3 solved in fem3d,
       the governing torsional column demand comes from a 30%-direction eccentric placement.
    """
    # Part 1: Arbitrary non-canonical IDs classified by structured fields only
    lc_dead = LoadCase(id="DEAD_CUSTOM", load_type="dead")
    lc_x = LoadCase(id="ALPHA", load_type="seismic", direction="x")
    lc_y = LoadCase(id="BETA", load_type="seismic", direction="y")
    lc_x_p = LoadCase(id="GAMMA", load_type="seismic", direction="x", eccentricity_axis="y", eccentricity_sign=1, eccentricity_ratio=0.05)
    lc_x_n = LoadCase(id="DELTA", load_type="seismic", direction="x", eccentricity_axis="y", eccentricity_sign=-1, eccentricity_ratio=0.05)
    lc_y_p = LoadCase(id="EPSILON", load_type="seismic", direction="y", eccentricity_axis="x", eccentricity_sign=1, eccentricity_ratio=0.05)
    lc_y_n = LoadCase(id="ZETA", load_type="seismic", direction="y", eccentricity_axis="x", eccentricity_sign=-1, eccentricity_ratio=0.05)

    from helpers import make_seismic_criteria
    criteria_arb = make_seismic_criteria(sds=1.0, sd1=0.6, s1=0.5, system_type="rc_smf", redundancy_factor=1.0)
    m_arb = StructuralModel(dimension="3D", load_cases=[lc_dead, lc_x, lc_y, lc_x_p, lc_x_n, lc_y_p, lc_y_n])
    p_arb = Project(model=m_arb, units=Units(force="kN", length="m"), seismic_criteria=criteria_arb)
    gen = LoadGenerator(units=Units(force="kN", length="m"))
    # Review Item 4: None raises explicit ValueError listing eccentric IDs when present on model
    with pytest.raises(ValueError, match="GAMMA") as exc_comb:
        gen.generate_combinations(p_arb, design_method="LRFD", orthogonal_seismic=True)
    for eid in ("GAMMA", "DELTA", "EPSILON", "ZETA"):
        assert eid in str(exc_comb.value)

    # Review Item 4: False -> centered cases only with messages noting each omitted eccentric case
    centered_only = gen.generate_combinations(
        p_arb, design_method="LRFD", orthogonal_seismic=True, include_eccentric_seismic=False
    )
    centered_ids = {f.load_case_id for c in centered_only for f in c.factors}
    assert "ALPHA" in centered_ids and "BETA" in centered_ids
    assert not (centered_ids & {"GAMMA", "DELTA", "EPSILON", "ZETA"})
    for eid in ("GAMMA", "DELTA", "EPSILON", "ZETA"):
        assert any(eid in m and "include_eccentric_seismic=False" in m for m in gen.messages)

    # Centered-only model ignores include_eccentric_seismic (None/True/False all work identically)
    p_cent = Project(
        model=StructuralModel(dimension="3D", load_cases=[lc_dead, lc_x, lc_y]),
        units=Units(force="kN", length="m"),
        seismic_criteria=criteria_arb,
    )
    # 25 LRFD linear_add combinations + 1 ENV_STRENGTH envelope (C32)
    c_none = gen.generate_combinations(p_cent, design_method="LRFD")
    c_true = gen.generate_combinations(p_cent, design_method="LRFD", include_eccentric_seismic=True)
    c_false = gen.generate_combinations(p_cent, design_method="LRFD", include_eccentric_seismic=False)
    for cs in (c_none, c_true, c_false):
        assert len([c for c in cs if c.combination_type == "linear_add"]) == 25
        assert [c.id for c in cs if c.combination_type == "envelope"] == ["ENV_STRENGTH"]

    combs = gen.generate_combinations(
        p_arb, design_method="LRFD", orthogonal_seismic=True, include_eccentric_seismic=True
    )
    # 1.4D + 2 seismic rules * 32 sets = 65 LRFD linear_add combinations + 1 ENV_STRENGTH envelope
    assert len([c for c in combs if c.combination_type == "linear_add"]) == 65
    assert [c.id for c in combs if c.combination_type == "envelope"] == ["ENV_STRENGTH"]
    seis_c = [c for c in combs if c.combination_type == "linear_add" and len(c.factors) == 3]  # D + major + minor
    assert len(seis_c) == 64  # 32 for 1.2D+..., 32 for 0.9D+...

    ecc_set = {"GAMMA", "DELTA", "EPSILON", "ZETA"}
    shift_on_100 = 0
    shift_on_30 = 0
    for c in seis_c:
        fmap = {f.load_case_id: f.factor for f in c.factors}
        ecc_present = [cid for cid in fmap if cid in ecc_set]
        assert len(ecc_present) == 1  # Never two eccentric cases simultaneously
        if abs(abs(fmap[ecc_present[0]]) - 1.0) < 1e-6:
            shift_on_100 += 1
        elif abs(abs(fmap[ecc_present[0]]) - 0.3) < 1e-6:
            shift_on_30 += 1
    assert shift_on_100 == 32  # 16 sets x 2 gravity combos
    assert shift_on_30 == 32   # 16 sets x 2 gravity combos

    # Verify ASD generates 3 x 32 = 96 orthogonal seismic combinations
    asd_combs = gen.generate_combinations(
        p_arb, design_method="ASD", orthogonal_seismic=True, include_eccentric_seismic=True
    )
    asd_seis = [c for c in asd_combs if c.id.startswith("ASD_") and len(c.factors) == 3]
    assert len(asd_seis) == 96

    # Non-orthogonal with BOTH X and Y eccentric cases retains all 4 eccentric cases (does not drop Y)
    non_orth = gen.generate_combinations(
        p_arb, design_method="LRFD", orthogonal_seismic=False, include_eccentric_seismic=True
    )
    non_orth_cases = {f.load_case_id for c in non_orth for f in c.factors}
    assert ecc_set.issubset(non_orth_cases)

    # Part 2: Plan aspect ratio Bx/By = 20.0 / 5.0 = 4.0 > 3.3 in fem3d
    # Symmetric 4-column building with uniform masses -> equal Fx == Fy == 100 kN.
    # Here 0.3 * Bx * Fy = 0.3 * 20 * 100 = 600 kN-m > By * Fx = 5 * 100 = 500 kN-m,
    # and the Y-moment (from 0.3 * Fy) acts alongside X-moment or pure edge column shear along Y.
    bx, by = 20.0, 5.0
    model = _build_one_story_frame(
        bx=bx,
        by=by,
        h=4.0,
        col_dims_by_corner=(0.45, 0.45, 0.45, 0.45),
        nodal_masses=(
            NodalMass(ux=25.0, uy=25.0),
            NodalMass(ux=25.0, uy=25.0),
            NodalMass(ux=25.0, uy=25.0),
            NodalMass(ux=25.0, uy=25.0),
        ),
    )
    dead = LoadCase(id="Dead", load_type="dead")
    eq_x = LoadCase(
        id="EQ_X", load_type="seismic", direction="x",
        point_loads=[PointLoad(node_id=f"T{i}", fx=25.0) for i in range(1, 5)],
    )
    eq_y = LoadCase(
        id="EQ_Y", load_type="seismic", direction="y",
        point_loads=[PointLoad(node_id=f"T{i}", fy=25.0) for i in range(1, 5)],
    )
    ecc_cases = build_eccentric_seismic_cases(model, [eq_x, eq_y])
    model.load_cases = [dead, eq_x, eq_y, *ecc_cases]

    all_ids = [c.id for c in model.load_cases]
    solved = _solve_fem3d(model, all_ids)
    proj_2 = Project(model=model, units=Units(force="kN", length="m"), seismic_criteria=criteria_arb)
    lrfd_combs = gen.generate_combinations(
        proj_2, design_method="LRFD", orthogonal_seismic=True, include_eccentric_seismic=True
    )
    # 0.9 - 0.2 * sds = 0.7 -> filter the 32 orthogonal uplift seismic combinations
    orth_uplift = [c for c in lrfd_combs if c.id.startswith("COMB_0.7D")]
    assert len(orth_uplift) == 32

    max_100_rz = 0.0
    max_30_rz = 0.0
    max_100_uy = 0.0
    max_30_uy = 0.0
    for c in orth_uplift:
        fmap = {f.load_case_id: f.factor for f in c.factors}
        sup = superpose_results(solved, fmap, output_case_id=c.id)
        is_major_x = any(abs(abs(fmap.get(xid, 0.0)) - 1.0) < 1e-6 for xid in ("EQ_X", "EQ_X_ECC_POSY", "EQ_X_ECC_NEGY"))
        if not is_major_x:
            continue
        rz_abs = abs(sup.node_results["T1"].displacement.rz)
        uy_abs = abs(sup.node_results["T2"].displacement.uy)
        is_30_ecc = any(abs(abs(fmap.get(yid, 0.0)) - 0.3) < 1e-6 for yid in ("EQ_Y_ECC_POSX", "EQ_Y_ECC_NEGX"))
        if is_30_ecc:
            max_30_rz = max(max_30_rz, rz_abs)
            max_30_uy = max(max_30_uy, uy_abs)
        else:
            max_100_rz = max(max_100_rz, rz_abs)
            max_100_uy = max(max_100_uy, uy_abs)

    # 0.3 * Bx * Fy (30 kN-m) > By * Fx (25 kN-m) -> 30% placement strictly governs torsional twist and edge response!
    assert max_30_rz > max_100_rz
    assert max_30_rz / max_100_rz == pytest.approx(0.3 * bx / by, rel=1e-10)
    assert max_30_uy > max_100_uy


def test_applicability_gates_redundancy_and_unit_slip_guards() -> None:
    """Tests D1, D4, D8, D9, D11, D12, §12.8.4.2.1 SDC B thresholds, and unit-slip guard."""
    # Unit-slip guard and already-eccentric refusal on build_eccentric_seismic_case
    model = _build_one_story_frame()
    base_x = LoadCase(id="EQ_X", load_type="seismic", direction="x", point_loads=[PointLoad(node_id="T1", fx=10.0)])
    with pytest.raises(ValueError, match="<= 0.15"):
        build_eccentric_seismic_case(model, base_x, 1, eccentricity_ratio=5.0)
    already_ecc = build_eccentric_seismic_case(model, base_x, 1)
    with pytest.raises(ValueError, match="already defines accidental eccentricity"):
        build_eccentric_seismic_case(model, already_ecc, -1)

    # Build a synthetic TIR=1.35 and TIR=1.50 response on model
    ecc_cases = build_eccentric_seismic_cases(model, [base_x])
    base_y = LoadCase(id="EQ_Y", load_type="seismic", direction="y", point_loads=[PointLoad(node_id="T1", fy=10.0)])
    ecc_y = build_eccentric_seismic_cases(model, [base_y])
    model_xy = model.model_copy(update={"load_cases": [*ecc_cases, *ecc_y]})

    def _make_xy_results(ux_min: float, ux_max: float, uy_min: float, uy_max: float) -> Dict[str, AnalysisResult]:
        res: Dict[str, AnalysisResult] = {}
        for c in ecc_cases:
            res[c.id] = AnalysisResult(
                analysis_case_id=c.id,
                node_results={
                    "T1": NodeResult(node_id="T1", displacement=NodeDisplacement(ux=ux_min)),
                    "T2": NodeResult(node_id="T2", displacement=NodeDisplacement(ux=ux_min)),
                    "T3": NodeResult(node_id="T3", displacement=NodeDisplacement(ux=ux_max)),
                    "T4": NodeResult(node_id="T4", displacement=NodeDisplacement(ux=ux_max)),
                },
            )
        for c in ecc_y:
            res[c.id] = AnalysisResult(
                analysis_case_id=c.id,
                node_results={
                    "T1": NodeResult(node_id="T1", displacement=NodeDisplacement(uy=uy_min)),
                    "T3": NodeResult(node_id="T3", displacement=NodeDisplacement(uy=uy_min)),
                    "T2": NodeResult(node_id="T2", displacement=NodeDisplacement(uy=uy_max)),
                    "T4": NodeResult(node_id="T4", displacement=NodeDisplacement(uy=uy_max)),
                },
            )
        return res

    res_regular_tir = _make_xy_results(0.95, 1.05, 0.95, 1.05)  # TIR = 1.05 <= 1.2
    res_135 = _make_xy_results(0.65, 1.35, 0.95, 1.05)          # TIR_x = 1.35 in (1.2, 1.4]
    res_150_one = _make_xy_results(0.50, 1.50, 0.95, 1.05)      # TIR_x = 1.50 > 1.4 (one dir only)
    res_150_both = _make_xy_results(0.50, 1.50, 0.50, 1.50)     # TIR_x = TIR_y = 1.50 > 1.4 both dirs

    # D11: missing SDC in "auto" mode raises explicit ValueError
    with pytest.raises(ValueError, match="seismic_design_category is required"):
        evaluate_torsional_irregularity(model_xy, res_135, torsion_mode="auto")

    # SDC A -> not_applicable
    rep_a = evaluate_torsional_irregularity(model_xy, {}, torsion_mode="auto", seismic_design_category="A")
    assert rep_a.status == "not_applicable"
    assert rep_a.accidental_torsion_required is False

    # D8: flexible diaphragm condition citing §12.3.1.1 -> not_applicable; without citing §12.3.1.1 -> ValueError
    with pytest.raises(ValueError, match="12.3.1.1"):
        evaluate_torsional_irregularity(model_xy, {}, flexible_diaphragm_condition="wood panel deck")
    rep_flex = evaluate_torsional_irregularity(
        model_xy,
        {},
        seismic_design_category="D",
        flexible_diaphragm_condition="ASCE 7-22 §12.3.1.1(a) untopped steel deck",
    )
    assert rep_flex.status == "not_applicable"
    assert rep_flex.type_1_status == "not_applicable"

    # D9: 3D without diaphragms -> not_evaluated (never not_applicable)
    m_nodiaph = model_xy.model_copy(update={"diaphragms": []})
    rep_nd = evaluate_torsional_irregularity(m_nodiaph, {}, torsion_mode="auto", seismic_design_category="D")
    assert rep_nd.status == "not_evaluated"
    assert "12.3.1.1" in rep_nd.status_reason

    # D9: 2D model -> not_evaluated
    m_2d = StructuralModel(dimension="2D", nodes=[Node(id="N1", x=0.0, y=0.0), Node(id="N2", x=0.0, y=3.0)])
    rep_2d = evaluate_torsional_irregularity(m_2d, {}, torsion_mode="auto", seismic_design_category="D")
    assert rep_2d.status == "not_evaluated"
    assert "12.8.4.2.1" in rep_2d.status_reason

    # SDC B with TIR = 1.35 (between 1.2 and 1.4): irregular, §12.8.4.2.1 & §12.9.1.5 NOT required, Ax NOT required
    rep_b_135 = evaluate_torsional_irregularity(model_xy, res_135, torsion_mode="auto", seismic_design_category="B")
    assert rep_b_135.type_1_status == "irregular"
    assert rep_b_135.accidental_torsion_required is False
    assert rep_b_135.ax_amplification_required is False
    assert rep_b_135.accidental_torsion_included is False
    assert not any("12.9.1.5" in p for p in rep_b_135.triggered_provisions)

    # SDC B with TIR = 1.50 > 1.4: accidental torsion & §12.9.1.5 required, Ax STILL False (SDC C-F only)
    rep_b_150 = evaluate_torsional_irregularity(model_xy, res_150_both, torsion_mode="auto", seismic_design_category="B")
    assert rep_b_150.accidental_torsion_required is True
    assert rep_b_150.ax_amplification_required is False
    assert rep_b_150.accidental_torsion_included is True
    assert any("12.9.1.5" in p for p in rep_b_150.triggered_provisions)

    # SDC C with TIR = 1.35 <= 1.6: accidental torsion & §12.9.1.5 BOTH listed (not gated by TIR > 1.6)
    rep_c_135 = evaluate_torsional_irregularity(model_xy, res_135, torsion_mode="auto", seismic_design_category="C")
    assert rep_c_135.accidental_torsion_required is True
    assert any("12.9.1.5" in p for p in rep_c_135.triggered_provisions)

    # D4: SDC D with TIR <= 1.2 and 75% strength criterion not evaluated -> "not_determined", never "regular"
    rep_ndet = evaluate_torsional_irregularity(model_xy, res_regular_tir, torsion_mode="auto", seismic_design_category="D")
    assert rep_ndet.type_1_status == "not_determined"
    assert rep_ndet.accidental_torsion_required is None
    assert len(rep_ndet.conditional_provisions_if_strength_irregular) > 0

    rep_reg = evaluate_torsional_irregularity(
        model_xy, res_regular_tir, torsion_mode="auto", seismic_design_category="D", one_sided_strength_criterion="within_75pct"
    )
    assert rep_reg.type_1_status == "regular"
    assert rep_reg.accidental_torsion_required is False

    rep_str = evaluate_torsional_irregularity(
        model_xy, res_regular_tir, torsion_mode="auto", seismic_design_category="D", one_sided_strength_criterion="exceeds_75pct"
    )
    assert rep_str.type_1_status == "irregular"
    assert rep_str.accidental_torsion_required is True
    assert rep_str.ax_amplification_required is True
    assert any("12.9.1.5" in p for p in rep_str.triggered_provisions)

    # Review Item 1 & Item 2 findings (a, b, c, d):
    # 2a) torsion_mode="off" OR accidental_torsion_included_in_design=False under "auto" -> fail §12.8.4.2.1
    rep_off = evaluate_torsional_irregularity(
        model_xy, res_135, torsion_mode="off", seismic_design_category="D"
    )
    assert rep_off.accidental_torsion_required is True
    assert rep_off.accidental_torsion_included is False
    assert any(f.status == "fail" and "12.8.4.2.1" in f.clause for f in rep_off.findings)
    assert any(f.status == "fail" and "12.8.4.3" in f.clause for f in rep_off.findings)
    dr_off = DesignResult(
        element_results={"C1": ElementDesignResult(element_id="C1", governing_dcr=0.72, passed=True)},
        torsion_report=rep_off,
    )
    assert dr_off.governing_dcr == pytest.approx(0.72)
    assert dr_off.passed is False

    rep_auto_omit_acc = evaluate_torsional_irregularity(
        model_xy, res_135, torsion_mode="auto", seismic_design_category="D", accidental_torsion_included_in_design=False
    )
    assert any(f.status == "fail" and "12.8.4.2.1" in f.clause for f in rep_auto_omit_acc.findings)

    # 2b) ax_required is True and ax_applied_in_design=False -> fail §12.8.4.3 (while accidental_torsion included)
    rep_auto_omit_ax = evaluate_torsional_irregularity(
        model_xy, res_135, torsion_mode="auto", seismic_design_category="D", ax_applied_in_design=False, redundancy_factor=1.3
    )
    assert rep_auto_omit_ax.accidental_torsion_included is True
    assert len(rep_auto_omit_ax.findings) == 1
    assert rep_auto_omit_ax.findings[0].clause == "ASCE 7-22 §12.8.4.3"
    assert rep_auto_omit_ax.findings[0].status == "fail"
    dr_omit_ax = DesignResult(
        element_results={"C1": ElementDesignResult(element_id="C1", governing_dcr=0.68, passed=True)},
        torsion_report=rep_auto_omit_ax,
    )
    assert dr_omit_ax.governing_dcr == pytest.approx(0.68)
    assert dr_omit_ax.passed is False

    # 2c) SDC C-F, TIR <= 1.2, one_sided_strength_criterion not evaluated, accidental torsion not included -> not_determined
    assert any(
        f.status == "not_determined" and "12.8.4.2.1" in f.clause and "one_sided_strength_criterion" in f.message
        for f in rep_ndet.findings
    )

    # 2d) rho is None in SDC D-F -> never assumes rho; emits not_determined for §12.3.4.2.1 / §12.3.4.2
    rep_rho_none_both = evaluate_torsional_irregularity(
        model_xy, res_150_both, torsion_mode="auto", seismic_design_category="D", redundancy_factor=None
    )
    assert any(
        f.clause == "ASCE 7-22 §12.3.4.2.1"
        and f.status == "not_determined"
        and "1.3" in f.message
        and "not provided" in f.message
        for f in rep_rho_none_both.findings
    )
    rep_rho_none_one = evaluate_torsional_irregularity(
        model_xy, res_135, torsion_mode="auto", seismic_design_category="D", redundancy_factor=None
    )
    assert any(
        f.clause == "ASCE 7-22 §12.3.4.2"
        and f.status == "not_determined"
        and "not provided" in f.message
        for f in rep_rho_none_one.findings
    )

    # Review Item 3: strict missing diaphragm ID / missing (direction, shift_sign) key validation
    with pytest.raises(ValueError, match="D1"):
        build_eccentric_seismic_case(model, base_x, 1, ax_by_diaphragm={})
    with pytest.raises(ValueError, match="missing"):
        build_eccentric_seismic_cases(model, [base_x], ax_by_case_and_diaphragm={("x", 1): {"D1": 1.2}})
    from helpers import make_seismic_criteria
    gen_strict = LoadGenerator(units=Units(force="kN", length="m"))
    proj_strict = Project(model=model, units=Units(force="kN", length="m"), seismic_criteria=make_seismic_criteria(sds=1.0, sd1=0.6, s1=0.5))
    with pytest.raises(ValueError, match="missing"):
        gen_strict.apply_lateral_seismic(
            proj_strict,
            mass_source=model.mass_sources[0],
            direction="X",
            include_accidental_torsion=True,
            ax_by_shift={("x", 1): {"D1": 1.2}},
        )

    # Review Item 5: evaluate_torsional_irregularity takes single eccentricity_ratio from LoadCase, rejects keyword arg
    with pytest.raises(TypeError):
        evaluate_torsional_irregularity(  # type: ignore[call-arg]
            model_xy, res_135, torsion_mode="auto", seismic_design_category="D", eccentricity_ratio=0.06
        )
    custom_ecc_cases = build_eccentric_seismic_cases(model, [base_x], eccentricity_ratio=0.06)
    custom_m = model.model_copy(update={"load_cases": custom_ecc_cases})
    custom_res = {c.id: res_135[ecc_cases[i].id].model_copy(update={"analysis_case_id": c.id}) for i, c in enumerate(custom_ecc_cases)}
    rep_custom = evaluate_torsional_irregularity(custom_m, custom_res, torsion_mode="auto", seismic_design_category="D")
    assert all(ev.eccentricity_ratio == pytest.approx(0.06) for ev in rep_custom.evaluations)

    # Review Item 2: Redundancy §12.3.4.2 vs §12.3.4.2.1
    # 1) Type 1 with TIR <= 1.4 and rho=1.0 -> status='not_determined' (Item 1 open), DesignResult still passes
    rep_rho_135 = evaluate_torsional_irregularity(
        model_xy, res_135, torsion_mode="auto", seismic_design_category="D", redundancy_factor=1.0
    )
    assert len(rep_rho_135.findings) == 1
    assert rep_rho_135.findings[0].clause == "ASCE 7-22 §12.3.4.2"
    assert rep_rho_135.findings[0].status == "not_determined"
    dr_rho_135 = DesignResult(
        element_results={"C1": ElementDesignResult(element_id="C1", governing_dcr=0.72, passed=True)},
        torsion_report=rep_rho_135,
    )
    assert dr_rho_135.governing_dcr == pytest.approx(0.72)
    assert dr_rho_135.passed is True

    # 2) Type 1 with TIR > 1.4 in ONLY ONE direction and rho=1.0 -> still 'not_determined' (not 'fail')
    rep_rho_one = evaluate_torsional_irregularity(
        model_xy, res_150_one, torsion_mode="auto", seismic_design_category="D", redundancy_factor=1.0
    )
    assert rep_rho_one.findings[0].clause == "ASCE 7-22 §12.3.4.2"
    assert rep_rho_one.findings[0].status == "not_determined"

    # 3) SDC D, TIR > 1.4 in BOTH directions, rho=1.0 -> §12.3.4.2.1 status='fail', DesignResult fails without changing DCR
    rep_rho = evaluate_torsional_irregularity(
        model_xy, res_150_both, torsion_mode="auto", seismic_design_category="D", redundancy_factor=1.0
    )
    assert rep_rho.tir_gt_1_4_both_directions_at_any_level is True
    assert any(f.status == "fail" and "12.3.4.2.1" in f.clause for f in rep_rho.findings)
    dr_rho_fail = DesignResult(
        element_results={"C1": ElementDesignResult(element_id="C1", governing_dcr=0.72, passed=True)},
        torsion_report=rep_rho,
    )
    assert dr_rho_fail.governing_dcr == pytest.approx(0.72)
    assert dr_rho_fail.passed is False

    # 4) Same with rho = 1.3 -> §12.3.4.2.1 status='pass'
    rep_rho_ok = evaluate_torsional_irregularity(
        model_xy, res_150_both, torsion_mode="auto", seismic_design_category="D", redundancy_factor=1.3
    )
    assert any(f.status == "pass" and "12.3.4.2.1" in f.clause for f in rep_rho_ok.findings)

    # Project + SeismicCriteria supplies SDC and rho automatically to generate_combinations and evaluate_torsional_irregularity
    from helpers import make_seismic_criteria
    criteria = make_seismic_criteria(sds=1.0, sd1=0.6, s1=0.5, system_type="rc_smf", redundancy_factor=1.0)
    dead_xy = LoadCase(id="Dead", load_type="dead")
    m_proj = model_xy.model_copy(update={"load_cases": [dead_xy, base_x, base_y, *ecc_cases, *ecc_y]})
    proj = Project(model=m_proj, units=Units(force="kN", length="m"), seismic_criteria=criteria)
    rep_proj = evaluate_torsional_irregularity(proj, res_150_both, torsion_mode="auto")
    assert rep_proj.seismic_design_category == "D"
    assert any(f.status == "fail" and "12.3.4.2.1" in f.clause for f in rep_proj.findings)
    combs_proj = LoadGenerator(units=Units(force="kN", length="m")).generate_combinations(
        proj, include_eccentric_seismic=True
    )
    from struct_load import STRENGTH_ENVELOPE_ID
    assert any("1.4D" in c.id for c in combs_proj) and len(combs_proj) == 66
    assert [c.id for c in combs_proj if c.combination_type == "envelope"] == [STRENGTH_ENVELOPE_ID]

    # Mixed rho (rho_x=1.3, rho_y=1.0) with TIR > 1.4 in both directions fails §12.3.4.2.1
    crit_mixed = criteria.model_copy(update={
        "systems": {
            "x": criteria.systems["x"].model_copy(update={"redundancy_factor": 1.3}),
            "y": criteria.systems["y"],
        }
    })
    proj_mixed = proj.model_copy(update={"seismic_criteria": crit_mixed})
    rep_mixed = evaluate_torsional_irregularity(proj_mixed, res_150_both, torsion_mode="auto")
    f_mixed = next(f for f in rep_mixed.findings if "12.3.4.2.1" in f.clause)
    assert f_mixed.status == "fail"
    assert "rho_x = 1.3" in f_mixed.message and "rho_y = 1" in f_mixed.message


def test_two_towers_on_common_podium_vertical_drift_reference() -> None:
    """
    Review Item 3a (ASCE 7-22 §12.8.6.5 vertically aligned points):
    Two separate towers on a common podium: Tower A at z=8.0 (x in [0, 10]) and Tower B at
    z=7.0 (x in [15, 25]) above podium D_POD at z=4.0 (x in [0, 25]). Tower A's story drift
    must subtract D_POD directly below it, never Tower B at z=7.0.
    """
    mat = ElasticMaterial(id="MAT1", name="Concrete", E=3.0e7, nu=0.25, rho=0.0)
    sec_std = RectangularSection(id="SEC_STD", name="Std", material_id="MAT1", b=0.40, h=0.40)
    sec_stiff = RectangularSection(id="SEC_STIFF", name="Stiff", material_id="MAT1", b=0.90, h=0.90)

    nodes: List[Node] = []
    supports: List[Support] = []
    elements: List[BeamElement] = []

    pod_plan = [
        ("P1", 0.0, 0.0), ("P2", 10.0, 0.0), ("P3", 15.0, 0.0), ("P4", 25.0, 0.0),
        ("P5", 0.0, 8.0), ("P6", 10.0, 8.0), ("P7", 15.0, 8.0), ("P8", 25.0, 8.0),
    ]
    for tag, x, y in pod_plan:
        nodes.append(Node(id=f"{tag}_0", x=x, y=y, z=0.0))
        nodes.append(Node(id=f"{tag}_1", x=x, y=y, z=4.0, added_mass=NodalMass(ux=20.0, uy=20.0)))
        supports.append(Support.fixed_3d(f"{tag}_0"))
        elements.append(BeamElement(id=f"C_POD_{tag}", start_node=f"{tag}_0", end_node=f"{tag}_1", section_id="SEC_STD"))

    # Tower A (z=8.0) over x in [0, 10]
    for tag in ("P1", "P2", "P5", "P6"):
        x, y = next((px, py) for pt, px, py in pod_plan if pt == tag)
        nodes.append(Node(id=f"{tag}_A", x=x, y=y, z=8.0, added_mass=NodalMass(ux=25.0, uy=25.0)))
        elements.append(BeamElement(id=f"C_TA_{tag}", start_node=f"{tag}_1", end_node=f"{tag}_A", section_id="SEC_STD"))

    # Tower B (z=7.0) over x in [15, 25] with strong asymmetric twist so u(D_B1) != u(D_POD)
    for tag in ("P3", "P4", "P7", "P8"):
        x, y = next((px, py) for pt, px, py in pod_plan if pt == tag)
        nodes.append(Node(id=f"{tag}_B", x=x, y=y, z=7.0, added_mass=NodalMass(ux=25.0, uy=25.0)))
        sec_id = "SEC_STIFF" if tag in ("P3", "P4") else "SEC_STD"
        elements.append(BeamElement(id=f"C_TB_{tag}", start_node=f"{tag}_1", end_node=f"{tag}_B", section_id=sec_id))

    model = StructuralModel(
        dimension="3D",
        nodes=nodes,
        elements=elements,
        sections=[sec_std, sec_stiff],
        materials=[mat],
        supports=supports,
        diaphragms=[
            Diaphragm(id="D_POD", node_ids=[f"{t}_1" for t, _, _ in pod_plan], axis="Z", rigidity="rigid"),
            Diaphragm(id="D_B1", node_ids=["P3_B", "P4_B", "P7_B", "P8_B"], axis="Z", rigidity="rigid"),
            Diaphragm(id="D_A1", node_ids=["P1_A", "P2_A", "P5_A", "P6_A"], axis="Z", rigidity="rigid"),
        ],
        base_elevation=0.0,
    )
    base_x = LoadCase(
        id="EQ_X",
        load_type="seismic",
        direction="x",
        point_loads=[
            PointLoad(node_id="P1_1", fx=12.5), PointLoad(node_id="P2_1", fx=12.5),
            PointLoad(node_id="P3_1", fx=12.5), PointLoad(node_id="P4_1", fx=12.5),
            PointLoad(node_id="P1_A", fx=15.0), PointLoad(node_id="P2_A", fx=15.0),
            PointLoad(node_id="P5_A", fx=15.0), PointLoad(node_id="P6_A", fx=15.0),
            PointLoad(node_id="P3_B", fx=15.0), PointLoad(node_id="P4_B", fx=15.0),
            PointLoad(node_id="P7_B", fx=15.0), PointLoad(node_id="P8_B", fx=15.0),
        ],
    )
    ecc_cases = build_eccentric_seismic_cases(model, [base_x])
    model.load_cases = [base_x, *ecc_cases]
    solved = _solve_fem3d(model, [c.id for c in ecc_cases])

    rep = evaluate_torsional_irregularity(model, solved, torsion_mode="auto", seismic_design_category="D")
    ev_a = next(ev for ev in rep.evaluations if ev.diaphragm_id == "D_A1" and ev.shift_sign == 1)
    r_pos = solved[ev_a.load_case_id]
    # Direct vertically aligned differences D_A1 - D_POD
    expected_min = r_pos.node_results["P1_A"].displacement.ux - r_pos.node_results["P1_1"].displacement.ux
    expected_max = r_pos.node_results["P5_A"].displacement.ux - r_pos.node_results["P5_1"].displacement.ux
    wrong_min = r_pos.node_results["P1_A"].displacement.ux - r_pos.node_results["P3_B"].displacement.ux
    assert ev_a.drift_edge_min == pytest.approx(expected_min, rel=1e-12)
    assert ev_a.drift_edge_max == pytest.approx(expected_max, rel=1e-12)
    assert abs(ev_a.drift_edge_min - wrong_min) > 1e-7


def test_undiaphragmed_lower_level_drift_uses_joint_displacements_and_overhang_refuses() -> None:
    """
    Review Item 3b (ASCE 7-22 §12.8.6.5 undiaphragmed lower level):
    1) When Story 1 (z=4.0) has no Diaphragm and Story 2 (z=7.5) has rigid diaphragm D2,
       D2's story drift subtracts the actual vertically aligned Story 1 joint displacements
       (never taking them as zero).
    2) When a D2 edge node sits above an undiaphragmed level without a vertically aligned joint,
       evaluate_torsional_irregularity raises ValueError instead of assuming zero.
    """
    mat = ElasticMaterial(id="MAT1", name="Concrete", E=3.0e7, nu=0.25, rho=0.0)
    sec = RectangularSection(id="SEC", name="Col", material_id="MAT1", b=0.40, h=0.40)

    coords = [("A", 0.0, 0.0), ("B", 8.0, 0.0), ("C", 0.0, 6.0), ("D", 8.0, 6.0)]
    nodes: List[Node] = []
    supports: List[Support] = []
    elements: List[BeamElement] = []
    for tag, x, y in coords:
        nodes.extend([
            Node(id=f"{tag}_0", x=x, y=y, z=0.0),
            Node(id=f"{tag}_1", x=x, y=y, z=4.0),
            Node(id=f"{tag}_2", x=x, y=y, z=7.5, added_mass=NodalMass(ux=20.0, uy=20.0)),
        ])
        supports.append(Support.fixed_3d(f"{tag}_0"))
        elements.extend([
            BeamElement(id=f"C1_{tag}", start_node=f"{tag}_0", end_node=f"{tag}_1", section_id="SEC"),
            BeamElement(id=f"C2_{tag}", start_node=f"{tag}_1", end_node=f"{tag}_2", section_id="SEC"),
        ])

    # Only D2 at z=7.5 has a rigid diaphragm; Story 1 at z=4.0 has NO Diaphragm
    model = StructuralModel(
        dimension="3D",
        nodes=nodes,
        elements=elements,
        sections=[sec],
        materials=[mat],
        supports=supports,
        diaphragms=[Diaphragm(id="D2", node_ids=[f"{t}_2" for t, _, _ in coords], axis="Z", rigidity="rigid")],
        base_elevation=0.0,
    )
    base_x = LoadCase(
        id="EQ_X",
        load_type="seismic",
        direction="x",
        point_loads=[
            PointLoad(node_id="A_1", fx=10.0), PointLoad(node_id="B_1", fx=10.0),
            PointLoad(node_id="A_2", fx=15.0), PointLoad(node_id="B_2", fx=15.0),
            PointLoad(node_id="C_2", fx=15.0), PointLoad(node_id="D_2", fx=15.0),
        ],
    )
    ecc_cases = build_eccentric_seismic_cases(model, [base_x])
    model.load_cases = [base_x, *ecc_cases]
    solved = _solve_fem3d(model, [c.id for c in ecc_cases])

    # Without model.stories or horizontal beams, aligned joint z=4.0 with no covering diaphragm
    # or known lower story is ambiguous -> must raise ValueError asking to define model.stories
    with pytest.raises(ValueError, match=r"define model\.stories"):
        evaluate_torsional_irregularity(model, solved, torsion_mode="auto", seismic_design_category="D")

    # With model.stories explicitly defined, Story 1 (z=4.0) is a known undiaphragmed story
    model_with_stories = model.model_copy(
        update={
            "stories": [
                Story(name="Story1", elevation=4.0),
                Story(name="Story2", elevation=7.5),
            ]
        }
    )
    rep = evaluate_torsional_irregularity(
        model_with_stories, solved, torsion_mode="auto", seismic_design_category="D"
    )
    ev_pos = next(ev for ev in rep.evaluations if ev.shift_sign == 1)
    r_pos = solved[ev_pos.load_case_id]
    # Note Story 1 joints A_1, B_1 displace along X even without a diaphragm; D2 drift must subtract u(z=4.0), NOT 0.0
    assert r_pos.node_results["A_1"].displacement.ux > 1e-6
    expected_min = max(
        r_pos.node_results["A_2"].displacement.ux - r_pos.node_results["A_1"].displacement.ux,
        r_pos.node_results["B_2"].displacement.ux - r_pos.node_results["B_1"].displacement.ux,
    )
    expected_max = max(
        r_pos.node_results["C_2"].displacement.ux - r_pos.node_results["C_1"].displacement.ux,
        r_pos.node_results["D_2"].displacement.ux - r_pos.node_results["D_1"].displacement.ux,
    )
    assert ev_pos.drift_edge_min == pytest.approx(expected_min, rel=1e-12)
    assert ev_pos.drift_edge_max == pytest.approx(expected_max, rel=1e-12)
    assert ev_pos.drift_edge_min < ev_pos.disp_edge_min

    # Overhang joint on D2 over Story 1 with NO vertically aligned joint at z=4.0 -> ValueError
    m_over = model_with_stories.model_copy(deep=True)
    m_over.nodes.append(Node(id="OV_2", x=4.0, y=-1.5, z=7.5))
    m_over.diaphragms[0].node_ids.append("OV_2")
    res_over = {
        cid: res.model_copy(
            update={
                "node_results": {
                    **res.node_results,
                    "OV_2": NodeResult(node_id="OV_2", displacement=NodeDisplacement(ux=ev_pos.disp_edge_min)),
                }
            }
        )
        for cid, res in solved.items()
    }
    with pytest.raises(ValueError, match="aligned lower|cannot assume"):
        evaluate_torsional_irregularity(m_over, res_over, torsion_mode="auto", seismic_design_category="D")


def _build_two_story_frame_for_split_test(*, split_midheight: bool, with_beams: bool) -> StructuralModel:
    """Build 2-story 8x6 m frame with rigid diaphragms D1 (z=4.0) and D2 (z=7.5)."""
    mat = ElasticMaterial(id="MAT1", name="Concrete", E=3.0e7, nu=0.25, rho=0.0)
    sec_col = RectangularSection(id="SEC_COL", name="Col", material_id="MAT1", b=0.40, h=0.40)
    sec_stiff = RectangularSection(id="SEC_STIFF", name="ColStiff", material_id="MAT1", b=0.65, h=0.65)
    sec_beam = RectangularSection(id="SEC_BEAM", name="Beam", material_id="MAT1", b=0.30, h=0.50)

    plan = [("A", 0.0, 0.0), ("B", 8.0, 0.0), ("C", 0.0, 6.0), ("D", 8.0, 6.0)]
    nodes: List[Node] = []
    supports: List[Support] = []
    elements: List[BeamElement] = []

    for tag, x, y in plan:
        nodes.extend([
            Node(id=f"{tag}0", x=x, y=y, z=0.0),
            Node(id=f"{tag}1", x=x, y=y, z=4.0, added_mass=NodalMass(ux=20.0, uy=20.0)),
            Node(id=f"{tag}2", x=x, y=y, z=7.5, added_mass=NodalMass(ux=15.0, uy=15.0)),
        ])
        supports.append(Support.fixed_3d(f"{tag}0"))
        col_sec = "SEC_STIFF" if tag in ("A", "B") else "SEC_COL"
        elements.append(BeamElement(id=f"C1_{tag}", start_node=f"{tag}0", end_node=f"{tag}1", section_id=col_sec))
        if split_midheight:
            nodes.append(Node(id=f"{tag}M", x=x, y=y, z=5.75))
            elements.append(BeamElement(id=f"C2L_{tag}", start_node=f"{tag}1", end_node=f"{tag}M", section_id=col_sec))
            elements.append(BeamElement(id=f"C2U_{tag}", start_node=f"{tag}M", end_node=f"{tag}2", section_id=col_sec))
        else:
            elements.append(BeamElement(id=f"C2_{tag}", start_node=f"{tag}1", end_node=f"{tag}2", section_id=col_sec))

    if with_beams:
        for lvl in ("1", "2"):
            for idx, (n1, n2) in enumerate((("A", "B"), ("B", "D"), ("D", "C"), ("C", "A")), start=1):
                elements.append(
                    BeamElement(id=f"B{lvl}_{idx}", start_node=f"{n1}{lvl}", end_node=f"{n2}{lvl}", section_id="SEC_BEAM")
                )

    m = StructuralModel(
        dimension="3D",
        nodes=nodes,
        elements=elements,
        sections=[sec_col, sec_stiff, sec_beam] if with_beams else [sec_col, sec_stiff],
        materials=[mat],
        supports=supports,
        diaphragms=[
            Diaphragm(id="D1", node_ids=[f"{t}1" for t, _, _ in plan], axis="Z", rigidity="rigid"),
            Diaphragm(id="D2", node_ids=[f"{t}2" for t, _, _ in plan], axis="Z", rigidity="rigid"),
        ],
        base_elevation=0.0,
    )
    base_x = LoadCase(
        id="EQ_X",
        load_type="seismic",
        direction="x",
        point_loads=[
            *[PointLoad(node_id=f"{t}1", fx=15.0) for t, _, _ in plan],
            *[PointLoad(node_id=f"{t}2", fx=25.0) for t, _, _ in plan],
        ],
    )
    m.load_cases = build_eccentric_seismic_cases(m, [base_x])
    return m


def _assert_d2_split_matches_unsplit(
    rep_unsplit,
    rep_split,
    res_split: Dict[str, AnalysisResult],
) -> None:
    for s_sign in (1, -1):
        ev_u = next(ev for ev in rep_unsplit.evaluations if ev.diaphragm_id == "D2" and ev.shift_sign == s_sign)
        ev_s = next(ev for ev in rep_split.evaluations if ev.diaphragm_id == "D2" and ev.shift_sign == s_sign)
        r_s = res_split[ev_s.load_case_id]
        expected_dmin = r_s.node_results["A2"].displacement.ux - r_s.node_results["A1"].displacement.ux
        expected_dmax = r_s.node_results["C2"].displacement.ux - r_s.node_results["C1"].displacement.ux
        assert ev_s.drift_edge_min == pytest.approx(expected_dmin, rel=1e-12)
        assert ev_s.drift_edge_max == pytest.approx(expected_dmax, rel=1e-12)
        assert ev_s.drift_edge_min == pytest.approx(ev_u.drift_edge_min, rel=1e-12)
        assert ev_s.drift_edge_max == pytest.approx(ev_u.drift_edge_max, rel=1e-12)
        assert ev_s.tir == pytest.approx(ev_u.tir, rel=1e-12)
        assert ev_s.ax == pytest.approx(ev_u.ax, rel=1e-12)
    assert rep_split.tir_x == pytest.approx(rep_unsplit.tir_x, rel=1e-12)
    assert rep_split.ax_max == pytest.approx(rep_unsplit.ax_max, rel=1e-12)


def test_midheight_column_split_ignored_for_story_drift() -> None:
    """
    Review 2 Item 1 (ASCE 7-22 §11.2 / §12.8.6.5):
    2-story 8x6 m frame with horizontal floor beams and rigid diaphragms D1 (z=4.0) and D2 (z=7.5).
    Splitting every story-2 column at mid-height z=5.75 must NOT change Story 2 drift (measured
    strictly between D1 and D2), TIR, or Ax.
    """
    m_unsplit = _build_two_story_frame_for_split_test(split_midheight=False, with_beams=True)
    m_split = _build_two_story_frame_for_split_test(split_midheight=True, with_beams=True)

    res_unsplit = _solve_fem3d(m_unsplit, [c.id for c in m_unsplit.load_cases])
    res_split = _solve_fem3d(m_split, [c.id for c in m_split.load_cases])

    rep_unsplit = evaluate_torsional_irregularity(m_unsplit, res_unsplit, torsion_mode="auto", seismic_design_category="D")
    rep_split = evaluate_torsional_irregularity(m_split, res_split, torsion_mode="auto", seismic_design_category="D")
    _assert_d2_split_matches_unsplit(rep_unsplit, rep_split, res_split)


def test_midheight_column_split_beamless_without_and_with_stories() -> None:
    """
    ASCE 7-22 §12.8.6.5 / §11.2 story-level rule on a beamless 2-story frame:
    (a) Without floor beams and without model.stories, story levels come from rigid Z-diaphragms
        D1 (z=4.0) and D2 (z=7.5) only; mid-height column splits at z=5.75 are ignored.
    (b) With model.stories defined, the result is identical.
    """
    m_unsplit = _build_two_story_frame_for_split_test(split_midheight=False, with_beams=False)
    m_split = _build_two_story_frame_for_split_test(split_midheight=True, with_beams=False)

    res_unsplit = _solve_fem3d(m_unsplit, [c.id for c in m_unsplit.load_cases])
    res_split = _solve_fem3d(m_split, [c.id for c in m_split.load_cases])

    # (a) Without floor beams or model.stories
    rep_unsplit = evaluate_torsional_irregularity(m_unsplit, res_unsplit, torsion_mode="auto", seismic_design_category="D")
    rep_split = evaluate_torsional_irregularity(m_split, res_split, torsion_mode="auto", seismic_design_category="D")
    _assert_d2_split_matches_unsplit(rep_unsplit, rep_split, res_split)

    # (b) With model.stories explicitly defined
    stories = [Story(name="Story1", elevation=4.0), Story(name="Story2", elevation=7.5)]
    m_unsplit_st = m_unsplit.model_copy(update={"stories": stories})
    m_split_st = m_split.model_copy(update={"stories": stories})
    rep_unsplit_st = evaluate_torsional_irregularity(
        m_unsplit_st, res_unsplit, torsion_mode="auto", seismic_design_category="D"
    )
    rep_split_st = evaluate_torsional_irregularity(
        m_split_st, res_split, torsion_mode="auto", seismic_design_category="D"
    )
    _assert_d2_split_matches_unsplit(rep_unsplit_st, rep_split_st, res_split)
    assert any(ev.diaphragm_id == "D2" and ev.story_name == "Story2" for ev in rep_split_st.evaluations)


def test_unidentified_intermediate_floor_with_mass_or_load_requires_stories() -> None:
    """
    ASCE 7-22 §12.8.6.5 / §11.2:
    3-story columns-only 8x6 m frame with levels at z=4.0, 7.5, 11.0, added mass and ELF point loads
    at all three levels, and rigid diaphragms at z=4.0 (D1) and z=11.0 (D3) only (no beams, no
    model.stories). An aligned intermediate joint carrying added_mass or a lateral point load
    between D1 and D3 is an unidentified floor, not a mesh split:
    1) Without model.stories -> ValueError asking to define model.stories (tested with both mass+load,
       added_mass only, and lateral point load only).
    2) With model.stories -> D3 drift equals the true one-story drift (z=11.0 minus z=7.5) to 1e-12.
    """
    mat = ElasticMaterial(id="MAT1", name="Concrete", E=3.0e7, nu=0.25, rho=0.0)
    sec_col = RectangularSection(id="SEC_COL", name="Col", material_id="MAT1", b=0.40, h=0.40)
    sec_stiff = RectangularSection(id="SEC_STIFF", name="ColStiff", material_id="MAT1", b=0.65, h=0.65)

    plan = [("A", 0.0, 0.0), ("B", 8.0, 0.0), ("C", 0.0, 6.0), ("D", 8.0, 6.0)]
    nodes: List[Node] = []
    supports: List[Support] = []
    elements: List[BeamElement] = []
    for tag, x, y in plan:
        nodes.extend([
            Node(id=f"{tag}0", x=x, y=y, z=0.0),
            Node(id=f"{tag}1", x=x, y=y, z=4.0, added_mass=NodalMass(ux=20.0, uy=20.0)),
            Node(id=f"{tag}2", x=x, y=y, z=7.5, added_mass=NodalMass(ux=18.0, uy=18.0)),
            Node(id=f"{tag}3", x=x, y=y, z=11.0, added_mass=NodalMass(ux=15.0, uy=15.0)),
        ])
        supports.append(Support.fixed_3d(f"{tag}0"))
        col_sec = "SEC_STIFF" if tag in ("A", "B") else "SEC_COL"
        elements.extend([
            BeamElement(id=f"C1_{tag}", start_node=f"{tag}0", end_node=f"{tag}1", section_id=col_sec),
            BeamElement(id=f"C2_{tag}", start_node=f"{tag}1", end_node=f"{tag}2", section_id=col_sec),
            BeamElement(id=f"C3_{tag}", start_node=f"{tag}2", end_node=f"{tag}3", section_id=col_sec),
        ])

    model = StructuralModel(
        dimension="3D",
        nodes=nodes,
        elements=elements,
        sections=[sec_col, sec_stiff],
        materials=[mat],
        supports=supports,
        diaphragms=[
            Diaphragm(id="D1", node_ids=[f"{t}1" for t, _, _ in plan], axis="Z", rigidity="rigid"),
            Diaphragm(id="D3", node_ids=[f"{t}3" for t, _, _ in plan], axis="Z", rigidity="rigid"),
        ],
        base_elevation=0.0,
    )
    base_x = LoadCase(
        id="EQ_X",
        load_type="seismic",
        direction="x",
        point_loads=[
            *[PointLoad(node_id=f"{t}1", fx=10.0) for t, _, _ in plan],
            *[PointLoad(node_id=f"{t}2", fx=18.0) for t, _, _ in plan],
            *[PointLoad(node_id=f"{t}3", fx=25.0) for t, _, _ in plan],
        ],
    )
    model.load_cases = build_eccentric_seismic_cases(model, [base_x])
    solved = _solve_fem3d(model, [c.id for c in model.load_cases])

    # 1a. Added mass + lateral point load at z=7.5 without beams or stories -> ValueError
    with pytest.raises(ValueError, match=r"define model\.stories"):
        evaluate_torsional_irregularity(model, solved, torsion_mode="auto", seismic_design_category="D")

    # 1b. Added mass only at z=7.5 (point loads on z=7.5 removed) -> still ValueError
    lvl2_ids = {f"{t}2" for t, _, _ in plan}
    m_mass_only = model.model_copy(
        update={
            "load_cases": [
                lc.model_copy(
                    update={"point_loads": [pl for pl in lc.point_loads if pl.node_id not in lvl2_ids]}
                )
                for lc in model.load_cases
            ]
        }
    )
    with pytest.raises(ValueError, match=r"define model\.stories"):
        evaluate_torsional_irregularity(m_mass_only, solved, torsion_mode="auto", seismic_design_category="D")

    # 1c. Lateral point load only at z=7.5 (added_mass cleared at z=7.5) -> still ValueError
    m_load_only = model.model_copy(
        update={
            "nodes": [
                nd.model_copy(update={"added_mass": NodalMass()}) if nd.id in lvl2_ids else nd
                for nd in model.nodes
            ]
        }
    )
    with pytest.raises(ValueError, match=r"define model\.stories"):
        evaluate_torsional_irregularity(m_load_only, solved, torsion_mode="auto", seismic_design_category="D")

    # 2. With model.stories defined, D3 drift equals true one-story drift (u(z=11.0) - u(z=7.5)) to 1e-12
    m_with_stories = model.model_copy(
        update={
            "stories": [
                Story(name="Story1", elevation=4.0),
                Story(name="Story2", elevation=7.5),
                Story(name="Story3", elevation=11.0),
            ]
        }
    )
    rep = evaluate_torsional_irregularity(
        m_with_stories, solved, torsion_mode="auto", seismic_design_category="D"
    )
    for s_sign in (1, -1):
        ev_d3 = next(ev for ev in rep.evaluations if ev.diaphragm_id == "D3" and ev.shift_sign == s_sign)
        res = solved[ev_d3.load_case_id]
        expected_min = max(
            res.node_results["A3"].displacement.ux - res.node_results["A2"].displacement.ux,
            res.node_results["B3"].displacement.ux - res.node_results["B2"].displacement.ux,
        )
        expected_max = max(
            res.node_results["C3"].displacement.ux - res.node_results["C2"].displacement.ux,
            res.node_results["D3"].displacement.ux - res.node_results["D2"].displacement.ux,
        )
        wrong_two_story_min = max(
            res.node_results["A3"].displacement.ux - res.node_results["A1"].displacement.ux,
            res.node_results["B3"].displacement.ux - res.node_results["B1"].displacement.ux,
        )
        assert ev_d3.story_name == "Story3"
        assert ev_d3.drift_edge_min == pytest.approx(expected_min, rel=1e-12)
        assert ev_d3.drift_edge_max == pytest.approx(expected_max, rel=1e-12)
        assert ev_d3.drift_edge_min < wrong_two_story_min


def test_unique_combination_ids_eccentric_and_non_orthogonal_cases():
    # 1. Single-direction eccentric X (reproduces 1x1x1 concrete_slab apply_seismic_loads(direction='x')):
    #    10 distinct combinations, generic 'E' omitted from IDs and names, each eccentric case in 4 combos.
    combs_ecc_x = generate_asce7_combinations(
        dead_case_id="Dead",
        live_case_id="Live",
        seismic_case_id="EQ_X",
        seismic_x_eccentric_ids=["EQ_X_ECC_POSY", "EQ_X_ECC_NEGY"],
        orthogonal_combinations=True,
        design_method="LRFD",
        sds=0.8,
        rho=1.0,
    )
    ids_ecc_x = [c.id for c in combs_ecc_x]
    assert len(combs_ecc_x) == 10
    assert len(set(ids_ecc_x)) == 10
    assert ids_ecc_x == [
        "COMB_1.4D",
        "COMB_1.2D+1.6L",
        "COMB_1.36D+1.0L+1.0EQ_X_ECC_POSY",
        "COMB_0.74D+1.0EQ_X_ECC_POSY",
        "COMB_1.36D+1.0L-1.0EQ_X_ECC_POSY",
        "COMB_0.74D-1.0EQ_X_ECC_POSY",
        "COMB_1.36D+1.0L+1.0EQ_X_ECC_NEGY",
        "COMB_0.74D+1.0EQ_X_ECC_NEGY",
        "COMB_1.36D+1.0L-1.0EQ_X_ECC_NEGY",
        "COMB_0.74D-1.0EQ_X_ECC_NEGY",
    ]
    for ecc_id in ("EQ_X_ECC_POSY", "EQ_X_ECC_NEGY"):
        matching = [c for c in combs_ecc_x if any(f.load_case_id == ecc_id for f in c.factors)]
        assert len(matching) == 4
        assert all(ecc_id in c.id and ecc_id in c.name for c in matching)

    # Same eccentric X set under ASD and LRFD overstrength produces unique IDs and names
    combs_ecc_asd = generate_asce7_combinations(
        dead_case_id="Dead",
        live_case_id="Live",
        seismic_case_id="EQ_X",
        seismic_x_eccentric_ids=["EQ_X_ECC_POSY", "EQ_X_ECC_NEGY"],
        orthogonal_combinations=True,
        design_method="ASD",
        sds=0.8,
        rho=1.0,
    )
    assert len(combs_ecc_asd) == 14
    assert len({c.id for c in combs_ecc_asd}) == 14
    for ecc_id in ("EQ_X_ECC_POSY", "EQ_X_ECC_NEGY"):
        matching = [c for c in combs_ecc_asd if any(f.load_case_id == ecc_id for f in c.factors)]
        assert len(matching) == 6
        assert all(ecc_id in c.id and ecc_id in c.name for c in matching)

    combs_ecc_em = generate_asce7_combinations(
        dead_case_id="Dead",
        live_case_id="Live",
        seismic_case_id="EQ_X",
        seismic_x_eccentric_ids=["EQ_X_ECC_POSY", "EQ_X_ECC_NEGY"],
        orthogonal_combinations=True,
        design_method="LRFD",
        sds=0.8,
        include_overstrength=True,
        omega_0=3.0,
    )
    assert len(combs_ecc_em) == 10
    assert len({c.id for c in combs_ecc_em}) == 10
    assert all("EQ_X_ECC_" in c.id and "EQ_X_ECC_" in c.name for c in combs_ecc_em[2:])

    # 2. Single centered seismic case and single wind case retain generic 'E', 'Em', 'W'
    combs_single = generate_asce7_combinations(
        dead_case_id="Dead",
        live_case_id="Live",
        wind_case_id="WIND_X",
        seismic_case_id="EQ_X",
        design_method="LRFD",
        sds=0.8,
        rho=1.0,
    )
    single_ids = {c.id for c in combs_single}
    assert "COMB_1.2D+1.0L+1.0W" in single_ids
    assert "COMB_1.36D+1.0L+1.0E" in single_ids
    assert any("1.0E" in c.name for c in combs_single)
    assert any("1.0W" in c.name for c in combs_single)

    combs_single_em = generate_asce7_combinations(
        dead_case_id="Dead",
        live_case_id="Live",
        seismic_case_id="EQ_X",
        design_method="LRFD",
        sds=0.8,
        include_overstrength=True,
        omega_0=3.0,
    )
    assert any("3.0Em" in c.id and "3.0Em" in c.name for c in combs_single_em)

    # Multi-direction wind uses case IDs in both LRFD and ASD
    for method in ("LRFD", "ASD"):
        combs_w2 = generate_asce7_combinations(
            dead_case_id="Dead",
            live_case_id="Live",
            wind_case_id="W_X",
            wind_y_case_id="W_Y",
            design_method=method,
        )
        w2_ids = [c.id for c in combs_w2]
        assert len(w2_ids) == len(set(w2_ids))
        for wid in ("W_X", "W_Y"):
            assert any(wid in c.id and wid in c.name for c in combs_w2)

    # 3. X and Y seismic cases WITHOUT orthogonal combinations: centered, mixed, and full eccentric
    for method in ("LRFD", "ASD"):
        combs_xy_non_orth = generate_asce7_combinations(
            dead_case_id="Dead",
            live_case_id="Live",
            seismic_case_id="EQ_X",
            seismic_y_case_id="EQ_Y",
            orthogonal_combinations=False,
            design_method=method,
            sds=0.8,
            rho=1.0,
        )
        xy_ids = [c.id for c in combs_xy_non_orth]
        assert len(xy_ids) == len(set(xy_ids))
        for cid in ("EQ_X", "EQ_Y"):
            matching = [c for c in combs_xy_non_orth if any(f.load_case_id == cid for f in c.factors)]
            assert matching and all(cid in c.id and cid in c.name for c in matching)

    combs_mixed_non_orth = generate_asce7_combinations(
        dead_case_id="Dead",
        live_case_id="Live",
        seismic_x_eccentric_ids=["EQ_X_ECC_POSY"],
        seismic_y_case_id="EQ_Y",
        orthogonal_combinations=False,
        design_method="LRFD",
        sds=0.8,
        rho=1.0,
    )
    assert len(combs_mixed_non_orth) == 10
    assert len({c.id for c in combs_mixed_non_orth}) == 10
    for cid in ("EQ_X_ECC_POSY", "EQ_Y"):
        assert len([c for c in combs_mixed_non_orth if cid in c.id and cid in c.name]) == 4

    combs_full_ecc_non_orth = generate_asce7_combinations(
        dead_case_id="Dead",
        live_case_id="Live",
        seismic_case_id="EQ_X",
        seismic_y_case_id="EQ_Y",
        seismic_x_eccentric_ids=["EQ_X_ECC_POSY", "EQ_X_ECC_NEGY"],
        seismic_y_eccentric_ids=["EQ_Y_ECC_POSX", "EQ_Y_ECC_NEGX"],
        orthogonal_combinations=False,
        design_method="LRFD",
        sds=0.8,
        rho=1.0,
    )
    assert len(combs_full_ecc_non_orth) == 18
    assert len({c.id for c in combs_full_ecc_non_orth}) == 18
    for cid in ("EQ_X_ECC_POSY", "EQ_X_ECC_NEGY", "EQ_Y_ECC_POSX", "EQ_Y_ECC_NEGX"):
        assert len([c for c in combs_full_ecc_non_orth if cid in c.id and cid in c.name]) == 4

    # 4. Duplicate combination ID guard raises ValueError
    with pytest.raises(ValueError, match="Duplicate Load Combination ID generated"):
        generate_asce7_combinations(
            dead_case_id="Dead",
            live_case_id="Live",
            seismic_x_eccentric_ids=["EQ_X_ECC_POSY", "EQ_X_ECC_POSY"],
            sds=0.8,
            rho=1.0,
        )
    with pytest.raises(ValueError, match="Duplicate Load Combination ID generated"):
        generate_asce7_combinations(
            dead_case_id="Dead",
            live_case_id="Live",
            seismic_case_id="EQ_X",
            seismic_y_case_id="EQ_X",
            orthogonal_combinations=False,
            sds=0.8,
            rho=1.0,
        )
