"""
Target load patterns of the LoadGenerator: which pattern IDs a generator call writes into, the checks
made on them before any load is applied, and the marker on the loads a generator creates.

Rules (ROADMAP.md §2):
- Two targets of one call with the same ID (case-insensitive) are refused.
- A target that names an existing pattern of another load type is refused (dead loads may go into a
  'super_dead' pattern, and superimposed dead loads into a 'dead' one), and so is a wind or seismic pattern of the
  other direction.
- A target that names an existing pattern holding loads this generator did not create is refused:
  replacing the pattern would delete them. Every load a generator creates carries its name in
  ``generated_by`` (struct_core ``PointLoad`` and ``DistributedLoad``), so a rerun of the same generator
  may replace its own loads.
"""

from __future__ import annotations

from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from struct_core import LoadCase, LoadGeneratorName, StructuralModel, classify_load_case

from ..codes.asce7_torsion import _canonical_eccentric_id

# Existing pattern types that accept a generator's loads: dead loads may go into a superimposed dead pattern, and
# superimposed dead loads into a dead pattern
_ACCEPTED_TYPES: Dict[str, Tuple[str, ...]] = {"dead": ("dead", "super_dead"), "super_dead": ("super_dead", "dead")}


class Target(NamedTuple):
    """One target pattern of a generator call."""

    argument: str  # the generator argument that names it, for messages
    case_id: str
    load_type: str
    direction: Optional[str]  # 'X' or 'Y' for lateral patterns, None for gravity patterns
    generator: LoadGeneratorName


def mark_generated(case: LoadCase, generator: LoadGeneratorName) -> LoadCase:
    """Mark every point and distributed load of a newly generated pattern with its generator."""
    case.point_loads = [pl.model_copy(update={"generated_by": generator}) for pl in case.point_loads]
    case.element_loads = [dl.model_copy(update={"generated_by": generator}) for dl in case.element_loads]
    return case


def _foreign_loads(case: LoadCase, generator: str) -> Dict[str, int]:
    """Loads of ``case`` that ``generator`` did not create, counted by kind."""
    counts = {
        "point loads": sum(1 for pl in case.point_loads if pl.generated_by != generator),
        "distributed loads": sum(1 for dl in case.element_loads if dl.generated_by != generator),
        "element point loads": len(case.element_point_loads),
        "area loads": 0 if generator == "area" else len(case.area_loads),
        "shell loads": sum(not (generator == "gravity" and sl.is_self_weight and case.self_weight_multiplier > 0)
                           for sl in case.shell_loads),
        "self-weight multiplier (self_weight_multiplier)": int(
            case.self_weight_multiplier > 0 and not (
                generator == "gravity" and any(dl.is_self_weight and dl.generated_by == generator
                                                for dl in case.element_loads)
            )
        ),
    }
    return {kind: n for kind, n in counts.items() if n}


def _free_id(model: StructuralModel, case_id: str, generator: str) -> str:
    """A pattern ID not used in the model, to suggest instead of ``case_id``."""
    used = {str(lc.id).lower() for lc in model.load_cases}
    candidate = f"{case_id}_{generator}"
    n = 2
    while candidate.lower() in used:
        candidate = f"{case_id}_{generator}_{n}"
        n += 1
    return candidate


def _foreign_kinds_text(foreign: Dict[str, int]) -> str:
    return ", ".join(
        f"{n} {kind}" if not kind.startswith("self-weight") else kind for kind, n in foreign.items()
    )


def check_area_target_patterns(model: StructuralModel, cases: Sequence[LoadCase]) -> None:
    """Refuse distributing area loads into any pattern that holds manual or other-generator loads (before writing)."""
    for lc in cases:
        foreign = _foreign_loads(lc, "area")
        if foreign:
            raise ValueError(
                f"Load pattern {lc.id!r} holds loads that the area generator did not create "
                f"({_foreign_kinds_text(foreign)}); replacing the pattern's distributed loads would delete or "
                f"overwrite them. Move the area loads to a separate pattern "
                f"(e.g. {_free_id(model, str(lc.id), 'area')!r}) or clear the non-area loads."
            )


def check_target_patterns(model: StructuralModel, targets: List[Target], *, ignore_case: bool) -> Dict[str, str]:
    """Check the target patterns of one generator request before any load is applied (module rules).

    ``ignore_case`` matches existing patterns as the caller replaces them. Returns the load type of
    each target pattern: the generator's type for a new pattern, the existing type otherwise.
    """
    seen: Dict[str, Target] = {}
    for t in targets:
        key = str(t.case_id).lower()
        if key in seen:
            raise ValueError(
                f"{seen[key].argument}={seen[key].case_id!r} and {t.argument}={t.case_id!r} name the same load "
                "pattern; each generated load needs its own pattern."
            )
        seen[key] = t

    def match(lc_id: Any) -> str:
        return str(lc_id).lower() if ignore_case else str(lc_id)

    existing = {match(lc.id): lc for lc in model.load_cases}
    types: Dict[str, str] = {}
    for t in targets:
        lc = existing.get(match(t.case_id))
        if lc is None:
            types[t.case_id] = t.load_type
            continue
        types[t.case_id] = _check_existing(model, lc, t)
    return types


def _check_existing(model: StructuralModel, lc: LoadCase, t: Target) -> str:
    """Refuse replacing the existing pattern ``lc`` with the loads of target ``t``; return its load type."""
    found = classify_load_case(lc, allow_unknown=True)
    accepted = _ACCEPTED_TYPES.get(t.load_type, (t.load_type,))
    if found not in accepted:
        shown = "no load type" if found == "unknown" else f"load type {found!r}"
        raise ValueError(
            f"{t.argument}={t.case_id!r} names the existing load pattern {lc.id!r} with {shown}; it takes only "
            f"{' or '.join(repr(a) for a in accepted)} loads. Give a pattern of that type or a new ID."
        )
    held = str(lc.direction or "").strip().lstrip("+-").upper()
    if t.direction is not None and held in ("X", "Y") and held != t.direction:
        raise ValueError(
            f"{t.argument}={t.case_id!r} names the existing load pattern {lc.id!r}, which holds the "
            f"{held}-direction {found} loads; give the {t.direction}-direction loads another ID."
        )
    foreign = _foreign_loads(lc, t.generator)
    if foreign:
        raise ValueError(
            f"{t.argument}={t.case_id!r} names the existing load pattern {lc.id!r}, which holds loads that the "
            f"{t.generator} generator did not create ({_foreign_kinds_text(foreign)}); replacing the pattern would "
            f"delete them. Give a new pattern ID, for example {_free_id(model, t.case_id, t.generator)!r}."
        )
    return found


def directional_case_ids(case_id: Optional[str], default_base: str, directions: List[str]) -> Dict[str, str]:
    """Pattern ID per lateral direction. One direction: ``case_id``, else ``<default_base>_<dir>``.
    Two directions: ``case_id`` (without a trailing ``_X`` or ``_Y``) or ``default_base``, suffixed
    with ``_X`` and ``_Y``."""
    if len(directions) == 1:
        return {directions[0]: case_id or f"{default_base}_{directions[0]}"}
    base = case_id or default_base
    if base[-2:].upper() in ("_X", "_Y"):
        base = base[:-2]
    return {d: f"{base}_{d}" for d in directions}


def seismic_targets(case_ids: Dict[str, str], include_accidental_torsion: bool) -> List[Target]:
    """Target patterns of an ELF call: the centered cases and, with torsion, their eccentric cases."""
    targets = [Target("seismic_case_id", cid, "seismic", d, "seismic") for d, cid in case_ids.items()]
    if include_accidental_torsion:
        for d, cid in case_ids.items():
            shift_axis = "y" if d == "X" else "x"
            targets += [
                Target("seismic_case_id", _canonical_eccentric_id(cid, shift_axis, sign), "seismic", d, "seismic")  # type: ignore[arg-type]
                for sign in (1, -1)
            ]
    return targets


def wind_targets(case_ids: Dict[str, str]) -> List[Target]:
    """Target patterns of a wind call."""
    return [Target("wind_case_id", cid, "wind", d, "wind") for d, cid in case_ids.items()]
