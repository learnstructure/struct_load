"""
Target load patterns of the LoadGenerator: which pattern IDs a generator call writes into, the checks
made on them before any load is applied, and the marker on the loads a generator creates.

Rules (ROADMAP.md §2):
- Two targets of one call with the same ID (case-insensitive) are refused.
- A target that names an existing pattern of another load type is refused (dead loads may go into a
  'super_dead' pattern, and superimposed dead loads into a 'dead' one), and so is a wind or seismic pattern of the
  other direction.
- A target that names an existing pattern holding loads this generator did not create requires explicit replace or add. Every load a generator creates carries its name in
  ``generated_by`` (struct_core ``PointLoad`` and ``DistributedLoad``), so a rerun of the same generator
  may replace its own loads.
"""

from __future__ import annotations

from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from struct_core import LoadCase, LoadGeneratorName, StructuralModel, classify_load_case

from ..codes.asce7_torsion import _canonical_eccentric_id
from .self_weight import carries_self_weight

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


def _owns_weight(case: LoadCase, generator: str) -> bool:
    return generator == "gravity" and any(
        d.is_self_weight and d.generated_by == generator for d in case.element_loads)


def _foreign_loads(case: LoadCase, generator: str) -> LoadCase:
    """Select once for the refusal, deletion counts and retained loads. Panels feed area distribution."""
    own_weight = _owns_weight(case, generator)
    return case.model_copy(update={
        "point_loads": [p for p in case.point_loads if p.generated_by != generator],
        "element_loads": [d for d in case.element_loads if d.generated_by != generator],
        "area_loads": [] if generator == "area" else case.area_loads,
        "shell_loads": [d for d in case.shell_loads if not (
            own_weight and d.is_self_weight and d.self_weight_origin and case.self_weight_multiplier > 0)],
        "self_weight_multiplier": 0.0 if own_weight else case.self_weight_multiplier,
    })


def _counts(case: LoadCase) -> Dict[str, int]:
    counts = {
        "point loads": len(case.point_loads),
        "distributed loads": len(case.element_loads),
        "element point loads": len(case.element_point_loads),
        "area loads": len(case.area_loads),
        "shell loads": len(case.shell_loads),
        "self-weight multiplier (self_weight_multiplier)": int(case.self_weight_multiplier > 0),
    }
    return {kind: n for kind, n in counts.items() if n}


class OtherLoads(ValueError):
    """Structured refusal for the studio and the generator tools."""

    def __init__(self, case, generator, counts):
        self.counts = counts
        self.count = sum(counts.values())
        kinds = ", ".join(f"{n} {kind}" for kind, n in counts.items())
        super().__init__(
            f"The existing load pattern {case.id!r} holds {self.count} loads the {generator} generator did not create. "
            "Pass existing_loads='replace' to delete them, or existing_loads='add' to keep them "
            f"(check they do not describe the same load), or choose another pattern ID. Other loads: {kinds}."
        )


class TargetPlan:
    """Capture foreign loads before writing. Merge only after generating and tagging the new loads."""

    def __init__(self, existing_loads):
        if existing_loads not in (None, "replace", "add"):
            raise ValueError("existing_loads must be 'replace' or 'add' when supplied.")
        self.choice = existing_loads
        self.types = {}
        self.deleted = {}
        self.kept = {}

    def check(self, case, generator, cid, *, self_weight=None):
        foreign = _foreign_loads(case, generator)
        counts = _counts(foreign)
        if not counts:
            return
        if self.choice is None:
            raise OtherLoads(case, generator, counts)
        if self.choice == "replace":
            self.deleted[str(case.id)] = counts
            return
        if self_weight and carries_self_weight(foreign):
            raise ValueError(f"Load pattern {case.id!r} already carries self-weight. Adding another self-weight "
                             "would double count it. Disable generated self-weight or choose replace.")
        self.kept[cid] = foreign

    def merge(self, case):
        old = self.kept.get(str(case.id))
        if old is not None:
            case.point_loads.extend(old.point_loads)
            case.element_loads.extend(old.element_loads)
            case.element_point_loads.extend(old.element_point_loads)
            case.area_loads.extend(old.area_loads)
            case.shell_loads.extend(old.shell_loads)
            if old.self_weight_multiplier:
                case.self_weight_multiplier = old.self_weight_multiplier
        return case

    def distribute(self, case, loads):
        # Panel definitions are inputs, never part of the deleted loads.
        new = LoadCase(id=case.id, element_loads=loads)
        self.merge(new)
        for field in ("point_loads", "element_loads", "element_point_loads", "shell_loads", "self_weight_multiplier"):
            setattr(case, field, getattr(new, field))


def check_area_target_patterns(model: StructuralModel, cases: Sequence[LoadCase], *,
                               existing_loads: Optional[str] = None) -> TargetPlan:
    plan = TargetPlan(existing_loads)
    for case in cases:
        plan.check(case, "area", str(case.id))
    return plan


def check_target_patterns(model: StructuralModel, targets: List[Target], *, ignore_case: bool,
                          existing_loads: Optional[str] = None, self_weight_id: Optional[str] = None) -> TargetPlan:
    """Check the target patterns of one generator request before any load is applied (module rules).

    ``ignore_case`` matches existing patterns as the caller replaces them. Returns a plan with the load type of
    each target pattern: the generator's type for a new pattern, the existing type otherwise.
    """
    plan = TargetPlan(existing_loads)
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
    for t in targets:
        lc = existing.get(match(t.case_id))
        if lc is None:
            plan.types[t.case_id] = t.load_type
            continue
        plan.types[t.case_id] = _check_existing(lc, t)
        plan.check(lc, t.generator, t.case_id, self_weight=t.case_id == self_weight_id)
    return plan


def _check_existing(lc: LoadCase, t: Target) -> str:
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
