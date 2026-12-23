"""Equal nodal masses give the mass-source and seismic-weight results recorded before the directional-mass change
(struct_core/DIRECTIONAL_MASS_PLAN.md, M0 baseline, tests/fixtures/equal_mass_baseline.json).

The fixture holds the projects in schema 3.0.0 with explicit directional masses.

1. 3D: the former models, rebuilt with ux = uy = uz = m and rx = ry = rz = i on every node, give the fixture's
   results per horizontal direction (D4 Rule R1: total_seismic_weight, total_mass, story_masses, story_weights,
   calculate_model_seismic_weight, and ELF StoryForceResult are keyed by direction; equal lateral masses give the
   identical scalar values per direction). 2D: a 2D model has UX, UY, and RZ only (D3) and W_X only (D4 R1).
2. Under lateral_only=True (marked ``expected_to_change`` in M0, updated in M3 for D5), vertical DOFs (UZ in 3D,
   UY in 2D) are zeroed across all lumped mass including element half-masses, while horizontal totals, seismic
   weights, story masses, center of mass, and rigid Z-diaphragm summaries are unchanged.
   C36b: the ELF keeps full precision, while the fixture was recorded with story weights rounded to 0.01, C_vx to 1e-5
   and forces to 0.001. ``unrounded`` works the ELF part by hand from the fixture's own (unrounded) story masses.
3. 3D with D6 (unconnected joint CM1 with no out-of-plane mass) differs from (1) only in UZ of CM1 and
   ``total_mass['z']`` by exactly 8.0 t (D4 R1 seismic weights and horizontal COM no longer depend on UZ).
"""

import copy
import json
import math
from pathlib import Path

import pytest
from struct_core import Project
from struct_core import MassSource, Project
from struct_load import LoadGenerator, SeismicParameters
from struct_load.engine.mass_source import calculate_mass_source, nodal_lumped_masses
from helpers import elf_parameters

FIXTURE = Path(__file__).parent / "fixtures" / "equal_mass_baseline.json"
BASELINE = json.loads(FIXTURE.read_text(encoding="utf-8"))
_OUT_OF_PLANE = {"z": ("uz", "rx", "ry"), "x": ("ux", "ry", "rz"), "y": ("uy", "rx", "rz")}
G = 9.80665
U = 2.0 ** -53  # unit round-off of IEEE double precision


def gamma(n: int) -> float:
    """Higham's bound gamma_n = n u / (1 - n u) for n roundings (Accuracy and Stability of Numerical Algorithms, §3.1)."""
    return n * U / (1.0 - n * U)


def rebuild(project_json: dict, *, new_schema_rules: bool) -> Project:
    data = copy.deepcopy(project_json)
    model = data["model"]
    is_2d = model.get("dimension") == "2D" or model.get("vertical_axis") == "y"
    connected = {e["start_node"] for e in model.get("elements", [])} | {e["end_node"] for e in model.get("elements", [])}
    zeroed = {nid: _OUT_OF_PLANE[d.get("axis", "z")] for d in model.get("diaphragms", [])
              for nid in d["node_ids"] if nid not in connected}
    for n in model["nodes"]:
        am = n["added_mass"]
        if new_schema_rules:
            for c in (("uz", "rx", "ry") if is_2d else zeroed.get(n["id"], ())):
                am[c] = 0.0
        n["added_mass"] = am
    return Project.model_validate(data)  # validate_structural_model (D3, D6) is not run: (1) is the former model


def load_results(p: Project) -> dict:
    out = {}
    for ms_label, ms in (("default", MassSource(include_element_mass=True, include_added_mass=True)), ("model_mass_source", p.model.mass_sources[0]),
                         ("lateral_only", p.model.mass_sources[0].model_copy(update={"lateral_only": True}))):
        q = copy.deepcopy(p)
        r = calculate_mass_source(q, mass_source=ms)
        out[ms_label] = {
            "nodal_masses": {str(k): list(v) for k, v in r.nodal_masses.items()},
            "total_seismic_weight": r.total_seismic_weight,
            "total_mass": r.total_mass,
            "center_of_mass": list(r.center_of_mass),
            "story_masses": {d: {repr(k): v for k, v in sm.items()} for d, sm in r.story_masses.items()},
            "diaphragm_masses": {k: {"mass": d.mass, "mass_1": d.mass_1, "mass_2": d.mass_2, "weight": d.weight,
                                     "center_of_mass": list(d.center_of_mass),
                                     "rotational_inertia": d.rotational_inertia,
                                     "node_masses": {str(n): list(v) for n, v in d.node_masses.items()}}
                                 for k, d in r.diaphragm_masses.items()},
            "nodal_lumped_masses": {str(k): list(v) for k, v in nodal_lumped_masses(q, r).items()},
            "expected_to_change": ms_label == "lateral_only",
        }
    gen = LoadGenerator(units=p.units)
    elevs = [float(s.elevation) for s in p.model.stories]
    out["calculate_model_seismic_weight"] = gen.calculate_model_seismic_weight(copy.deepcopy(p.model), elevs)
    from helpers import make_seismic_criteria
    q = copy.deepcopy(p)
    dirs = ("x", "y") if p.model.dimension == "3D" else ("x",)
    q.seismic_criteria = make_seismic_criteria(sds=1.0, sd1=0.4, s1=None, tl=8.0, system_type=None, r_factor=8.0, directions=dirs)
    cases, sres = gen.apply_lateral_seismic(
        q, parameters=elf_parameters(q, system_type="all_other"), direction="both" if p.model.dimension == "3D" else "x", mass_source=q.model.mass_sources[0])
    cases = cases if isinstance(cases, list) else [cases]
    if isinstance(sres, dict):
        res_payload = {
            d: {k: v for k, v in vars(sr).items() if isinstance(v, (int, float, str, list, dict, type(None)))}
            for d, sr in sres.items()
        }
    else:
        res_payload = {k: v for k, v in vars(sres).items() if isinstance(v, (int, float, str, list, dict, type(None)))}
    out["elf"] = {
        "result": res_payload,
        "cases": {str(c.id): sorted([[str(pl.node_id), pl.fx, pl.fy, getattr(pl, "fz", 0.0), getattr(pl, "mz", 0.0)]
                                     for pl in c.point_loads]) for c in cases},
    }
    return json.loads(json.dumps(out))  # same key and number types as the fixture


def unrounded(results: dict, model: dict) -> dict:
    """The fixture's results with its ELF part (ASCE 7-22 §12.8) worked by hand in full precision: w = m g, V = C_s W with
    C_s = 1.0/8, F_x = V w h / sum(w h) (T_a < 0.5 s, so k = 1), T_a = 0.02 h_n^0.75 with h_n in ft (the row "all other
    systems"). Each point load keeps its share of its story force. Every value lies within the rounding of the fixture."""
    out = copy.deepcopy(results)
    level = "y" if model.get("dimension") == "2D" else "z"
    heights = [float(s["elevation"]) for s in model["stories"]]
    assert not model.get("base_elevation")

    def weights(source: str) -> list:
        return [results[source]["story_masses"][repr(h)] * G for h in heights]

    # The model's own weight (§12.7.2) adds the dead load w L of the beams of each level to the default masses
    coords = {n["id"]: tuple(n[c] for c in "xyz") for n in model["nodes"]}
    dead = dict.fromkeys(heights, 0.0)
    (pattern,) = [lp for lp in model["load_patterns"] if lp["load_type"] == "dead"]
    for load in pattern["element_loads"]:
        ends = [coords[next(e for e in model["elements"] if e["id"] == load["element_id"])[k]]
                for k in ("start_node", "end_node")]
        dead[ends[0]["xyz".index(level)]] += abs(load[f"w{level}"]) * math.dist(*ends)
    out["calculate_model_seismic_weight"] = [w + dead[h] for w, h in zip(weights("default"), heights)]
    w, old = weights("model_mass_source"), results["elf"]["result"]
    v = sum(w) / 8.0
    cvx = [wi * h / sum(a * b for a, b in zip(w, heights)) for wi, h in zip(w, heights)]
    force = [c * v for c in cvx]
    ta = 0.02 * (heights[-1] / 0.3048) ** 0.75

    def by_story(values: list) -> dict:
        return {str(i): value for i, value in enumerate(values, start=1)}

    out["elf"]["result"] = {
        **old, "base_shear": v, "total_weight": sum(w), "ta": ta, "t_used": ta, "cvx": by_story(cvx),
        "story_forces": by_story(force), "story_weights": by_story(w),
        "story_shears": by_story([sum(force[i:]) for i in range(len(force))]),
    }
    story = {str(n["id"]): heights.index(n[level]) for n in model["nodes"] if n[level] in heights}
    for loads in out["elf"]["cases"].values():
        for load in loads:
            i = story[load[0]]
            load[1:] = [c * force[i] / old["story_forces"][str(i + 1)] for c in load[1:]]
    assert out["calculate_model_seismic_weight"] == pytest.approx(results["calculate_model_seismic_weight"], abs=0.0051)
    assert out["elf"]["result"]["story_forces"] == pytest.approx(old["story_forces"], abs=0.005)
    assert ta == pytest.approx(old["ta"], abs=0.00051)
    return out


def assert_elf_close(actual: dict, expected: dict) -> None:
    """Equal ELF results to round-off."""
    assert actual["result"].keys() == expected["result"].keys()
    for key, value in expected["result"].items():
        assert actual["result"][key] == pytest.approx(value, rel=1e-12), key
    assert actual["cases"].keys() == expected["cases"].keys()
    for case, loads in expected["cases"].items():
        assert [load[0] for load in actual["cases"][case]] == [load[0] for load in loads]
        for mine, theirs in zip(actual["cases"][case], loads):
            assert mine[1:] == pytest.approx(theirs[1:], rel=1e-12)


@pytest.mark.parametrize("name", sorted(BASELINE["projects"]))
def test_former_models_reproduce_the_m0_baseline_exactly(name):
    expected = unrounded(BASELINE["results"][name], BASELINE["projects"][name]["model"])
    is_2d = BASELINE["projects"][name]["model"].get("dimension") == "2D"
    actual = load_results(rebuild(BASELINE["projects"][name], new_schema_rules=is_2d))
    vert_idx = 1 if is_2d else 2
    vert_axis = "y" if is_2d else "z"
    exp_dims = ("x",) if is_2d else ("x", "y")

    for ms in ("default", "model_mass_source", "lateral_only"):
        exp, act = expected[ms], actual[ms]
        assert all(v == 0.0 for v in exp.pop("element_masses").values())

        if ms == "lateral_only":
            # D5: vertical DOF is zeroed across nodal_masses and nodal_lumped_masses (including element half-masses)
            for key in ("nodal_masses", "nodal_lumped_masses"):
                for nid in exp[key]:
                    assert act[key][nid][vert_idx] == 0.0
                    act[key][nid][vert_idx] = exp[key][nid][vert_idx]
                    if is_2d:
                        assert act[key][nid][2] == 0.0
                        act[key][nid][2] = exp[key][nid][2]
            assert act["total_mass"][vert_axis] == 0.0
        elif is_2d:
            for key in ("nodal_masses", "nodal_lumped_masses"):
                for nid in exp[key]:
                    assert act[key][nid][2] == 0.0
                    act[key][nid][2] = exp[key][nid][2]

        # D4 Rule R1 + ASCE 7-22 §12.7.2: directional totals, seismic weights (above base), and story masses
        model_dict = BASELINE["projects"][name]["model"]
        base_elev = float(model_dict.get("base_elevation") or 0.0)
        n_terms = len(model_dict["nodes"]) + len(model_dict.get("elements", []))
        assert set(act["story_masses"]) == set(exp_dims)
        for d in exp_dims:
            for elev_k, exp_m in exp["story_masses"].items():
                assert abs(act["story_masses"][d][elev_k] - exp_m) <= gamma(n_terms + 2) * (act["story_masses"][d][elev_k] + exp_m)

        assert set(act["total_seismic_weight"]) == set(exp_dims)
        a = act["total_mass"]["x"]
        for d in exp_dims:
            assert act["total_mass"][d] == a
            m_base = act["story_masses"][d][repr(base_elev)]
            assert abs(act["total_seismic_weight"][d] - (a - m_base) * G) <= gamma(n_terms + 4) * a * G
            if ms != "lateral_only":
                assert abs(exp["total_seismic_weight"] - (act["total_seismic_weight"][d] + m_base * G)) <= gamma(n_terms + 5) * exp["total_seismic_weight"]
        if not is_2d and ms != "lateral_only":
            assert act["total_mass"]["z"] == a
        assert exp["total_mass"] == (a + a + a) / 3.0 if ms != "lateral_only" else True
        # Compare horizontal center_of_mass (and vertical z in 3D) against numerator N = fl(cm * total_M0) within gamma(2)
        n_check = 2 if is_2d else 3
        for idx_c in range(n_check):
            p_e = exp["center_of_mass"][idx_c] * exp["total_mass"]
            p_a = act["center_of_mass"][idx_c] * a
            assert abs(p_e - p_a) <= gamma(2) * (abs(p_e) + abs(p_a))
        if is_2d:
            assert act["center_of_mass"][2] == 0.0

        act["total_mass"] = exp["total_mass"]
        act["total_seismic_weight"] = exp["total_seismic_weight"]
        act["center_of_mass"] = exp["center_of_mass"]
        act["story_masses"] = exp["story_masses"]

    # calculate_model_seismic_weight and ELF StoryForceResult are keyed by direction in M3
    exp_cw = expected["calculate_model_seismic_weight"]
    act_cw = actual["calculate_model_seismic_weight"]
    assert set(act_cw) == set(exp_dims)
    for d in exp_dims:
        assert act_cw[d] == pytest.approx(exp_cw, rel=gamma(n_terms + 4))
    actual["calculate_model_seismic_weight"] = exp_cw

    if not is_2d:
        exp_elf_res = expected["elf"]["result"]
        act_elf_res = actual["elf"]["result"]
        assert set(act_elf_res) == {"x", "y"}
        assert act_elf_res["x"] == act_elf_res["y"]
        actual["elf"]["result"] = act_elf_res["x"]

    assert_elf_close(actual.pop("elf"), expected.pop("elf"))
    assert actual == expected


@pytest.mark.parametrize("name", sorted(BASELINE["projects"]))
def test_total_seismic_weight_equals_sum_of_elf_story_weights(name):
    """ASCE 7-22 §12.7.2: MassSourceResult.total_seismic_weight[d] uses the same base rule as ELF
    story weights (mass above the base times g) and excludes mass lumped at the restrained base.
    """
    model_dict = BASELINE["projects"][name]["model"]
    is_2d = model_dict.get("dimension") == "2D"
    base_elev = float(model_dict.get("base_elevation") or 0.0)
    exp_dims = ("x",) if is_2d else ("x", "y")
    n_terms = len(model_dict["nodes"]) + len(model_dict.get("elements", []))

    from helpers import make_seismic_criteria
    p = rebuild(BASELINE["projects"][name], new_schema_rules=True)
    r = calculate_mass_source(p, mass_source=p.model.mass_sources[0])
    gen = LoadGenerator(units=p.units)
    q = copy.deepcopy(p)
    dirs = ("x", "y") if not is_2d else ("x",)
    q.seismic_criteria = make_seismic_criteria(sds=1.0, sd1=0.4, s1=None, tl=8.0, system_type=None, r_factor=8.0, directions=dirs)
    _, sres = gen.apply_lateral_seismic(q, parameters=elf_parameters(q, system_type="all_other"), direction="both" if not is_2d else "x", mass_source=q.model.mass_sources[0])
    n_stories = len(p.model.stories)

    for d in exp_dims:
        elf_d = sres if is_2d else sres[d]
        above_exact = sum(w for e, w in r.story_weights[d].items() if e > base_elev + 1e-9)
        assert r.total_seismic_weight[d] == pytest.approx(above_exact, rel=gamma(n_stories + 2), abs=0.0)
        assert elf_d.total_weight == pytest.approx(r.total_seismic_weight[d], rel=gamma(n_stories + 2), abs=0.0)
        assert r.story_weights[d][base_elev] > 0.0
        assert abs((r.total_mass[d] * G - r.story_weights[d][base_elev]) - r.total_seismic_weight[d]) <= (
            gamma(n_terms + 4) * r.total_mass[d] * G
        )


@pytest.mark.parametrize("name", ["diaphragm_3d", "frame_3d"])
def test_new_schema_rules_change_only_the_removed_components(name):
    former = load_results(rebuild(BASELINE["projects"][name], new_schema_rules=False))
    new = load_results(rebuild(BASELINE["projects"][name], new_schema_rules=True))
    for ms in ("default", "model_mass_source", "lateral_only"):
        f, n = former[ms], new[ms]
        # D6 removes UZ (8000 kg = 8.0 t) from the unconnected joint CM1. Under D4 Rule R1, UZ does not enter
        # W_X, W_Y, story_masses, center_of_mass, or diaphragm summaries, so only CM1[2] and total_mass['z'] change.
        removed = {"CM1": 8.0} if name == "diaphragm_3d" and ms != "lateral_only" else {}
        for nid, dm in removed.items():
            for key in ("nodal_masses", "nodal_lumped_masses"):
                assert (f[key][nid][2], n[key][nid][2]) == (dm, 0.0)
                n[key][nid][2] = f[key][nid][2]
        if removed:
            dm = sum(removed.values())
            tz_f, tz_n = f["total_mass"]["z"], n["total_mass"]["z"]
            n_terms = len(BASELINE["projects"][name]["model"]["nodes"]) + len(BASELINE["projects"][name]["model"].get("elements", []))
            assert abs((tz_f - tz_n) - dm) <= gamma(n_terms + 1) * (tz_f + tz_n)
            n["total_mass"]["z"] = tz_f
    assert new == former
