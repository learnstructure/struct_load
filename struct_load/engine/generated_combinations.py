"""
Load combinations of ``LoadGenerator.generate_combinations``: the pattern data they read and how a rerun puts
them into the model.

Rules (ROADMAP.md §2, step C5 of studio Phase 2):
- Every load pattern needs its ``load_type``, and every wind or seismic pattern its ``direction`` ('x' or 'y').
  The generator reads them and never guesses them from the pattern ID or name: an untyped pattern, or a wind or
  seismic pattern without a horizontal direction, is refused.
- Every combination the generator creates carries ``generated_by='combinations'`` (struct_core
  ``LoadCombination``). A rerun replaces only those and keeps every other combination: the engineer's, an
  importer's, or one saved before the marker existed.
- A new combination whose ID equals a kept combination's ID is refused before the model changes. IDs are compared
  without letter case, as the generators match pattern IDs. A combination without the marker is never taken for a
  generated one from its ID or factors.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from struct_core import LoadCase, LoadCombination, StructuralModel
from .target_patterns import _counts

STRENGTH_ENVELOPE_ID = "ENV_STRENGTH"

_SET_PATTERN = (
    "Set them with set_load_pattern_types (in the studio: Loads → Load Patterns…; Set Load Types for patterns read "
    "from a file)."
)

_REMOVE_COMBINATION = (
    "Delete them in the studio (Loads → Combinations → Define…, Delete), or give them other names in SAP2000 or "
    "ETABS and import the model again, then rerun. The agent has no tool that removes or renames a combination."
)


@dataclass(frozen=True)
class CombinationMerge:
    """The combination IDs of one generator run: those it created, those of an earlier run it replaced, and the
    combinations it kept because the generator did not create them."""

    created: List[str]
    replaced: List[str]
    kept: List[str]


@dataclass(frozen=True)
class CombinationCoverage:
    """Loaded pattern IDs outside every combination, in model order."""

    missing: List[str]
    mass_only: List[str]


def pattern_carries_loads(case: LoadCase) -> bool:
    """All assigned load collections, positive self-weight and recorded automatic loads."""
    return bool(_counts(case) or case.elf_record is not None or case.snow_record is not None or case.auto_load)


def patterns_outside_combinations(model: StructuralModel) -> CombinationCoverage:
    """Scan every stored combination, including children and combinations referencing
    ``ResponseSpectrumAnalysis`` cases. Static load patterns referenced alongside RSA IDs count
    as covered; RSA IDs are not load patterns and are never reported as missing."""
    report = CombinationCoverage([], [])
    if not model.load_combinations:
        return report
    load_case_ids = {str(case.id) for case in model.load_cases}
    rsa_case_ids = {
        str(ac.id)
        for ac in (getattr(model, "analysis_cases", None) or [])
        if getattr(ac, "type", None) == "response_spectrum"
    }
    covered = {
        str(f.load_case_id)
        for combo in model.load_combinations
        for f in combo.factors
        if f.factor != 0 and (str(f.load_case_id) in load_case_ids or str(f.load_case_id) not in rsa_case_ids)
    }
    for case in model.load_cases:
        if str(case.id) in covered:
            continue
        if pattern_carries_loads(case):
            target = report.mass_only if case.load_type == "partition" else report.missing
            target.append(str(case.id))
    return report


def check_generated_combination_types(model: StructuralModel) -> None:
    """Refuse every pattern needing an engineering decision before generating any factors."""
    reasons = {
        "soil": "ASCE 7-22 §§2.3.1, 2.3.6, 2.4.1 and 2.4.5 (pp. 7–9). Determine whether H adds to or "
                "resists each load effect and whether it is permanent. Define the combinations manually.",
        "temperature": "ASCE 7-22 §§2.3.4 and 2.4.4 (pp. 7–9). Assess adverse effects and concurrence "
                       "of T and define the combinations and factors manually.",
        "other": "ASCE 7-22 §2.3.5 (p. 8) gives no automatic factor. Assign the correct load type or "
                 "define combinations manually with the required approval for nonspecified loads.",
    }
    problems = [f"Pattern {c.id!r} ({c.load_type}): {reasons[c.load_type]}"
                for c in model.load_cases if c.load_type in reasons]
    if problems:
        raise ValueError(" ".join(problems))


def combination_term(lc: LoadCase) -> Optional[str]:
    """ASCE 7-22 §2.3/§2.4 term, or None for types omitted by the generator.

    The §4.3.2 allowance is in L. The separate §12.7.2 partition weight is for mass only.
    """
    if lc.load_type is None:
        raise ValueError(f"ASCE 7-22 §2.3 / §2.4: load pattern {lc.id!r} needs a load_type. {_SET_PATTERN}")
    if lc.load_type in ("dead", "super_dead"):
        return "D"
    if lc.load_type in ("live", "storage_live"):
        return "L"
    return {"roof_live": "Lr", "snow": "S", "wind": "W", "seismic": "E", "fluid": "F"}.get(lc.load_type)


def lateral_axis(lc: LoadCase) -> Optional[str]:
    """'X' or 'Y' from the pattern's ``direction`` (sign ignored); None when it states no horizontal direction."""
    if lc.direction is None:
        return None
    axis = lc.direction.strip().lstrip("+-").upper()
    return axis if axis in ("X", "Y") else None


def untyped_patterns(model: StructuralModel) -> List[str]:
    """IDs of the load patterns of ``model`` without a ``load_type``."""
    return [str(lc.id) for lc in model.load_cases if lc.load_type is None]


def undirected_lateral_patterns(model: StructuralModel) -> List[str]:
    """IDs of the wind and seismic patterns of ``model`` without a direction 'x' or 'y'."""
    return [str(lc.id) for lc in model.load_cases if lc.load_type in ("wind", "seismic") and lateral_axis(lc) is None]


def _pattern_problems(model: StructuralModel, *, need_directions: bool) -> List[str]:
    """The pattern data the combinations need and ``model`` does not state, one line per kind: patterns without a
    type and (with ``need_directions``) wind or seismic patterns without a direction 'x' or 'y'. Empty when none."""
    untyped = untyped_patterns(model)
    by_id = {str(lc.id): lc for lc in model.load_cases}
    undirected = [
        f"{cid} ({by_id[cid].load_type}, direction {by_id[cid].direction!r})"
        for cid in (undirected_lateral_patterns(model) if need_directions else [])
    ]
    problems = []
    if untyped:
        problems.append(f"load patterns without a load_type: {untyped}")
    if undirected:
        problems.append(f"wind or seismic load patterns without a direction 'x' or 'y': {undirected}")
    return problems


def check_combination_patterns(model: StructuralModel, *, need_directions: bool) -> None:
    """Refuse load patterns whose type (and, with ``need_directions``, whose wind or seismic direction) is not
    stated, before anything changes. All such patterns are listed in one message."""
    problems = _pattern_problems(model, need_directions=need_directions)
    if problems:
        raise ValueError(
            "ASCE 7-22 §2.3 / §2.4 load combinations read each pattern's load type and the direction of each wind "
            f"or seismic pattern, and do not guess them from the pattern ID or name; {'; '.join(problems)}. "
            f"{_SET_PATTERN}"
        )


def merge_generated_combinations(model: StructuralModel, combinations: Sequence[LoadCombination]) -> CombinationMerge:
    """Put ``combinations`` (new, marked) into ``model``: replace the combinations of an earlier generator run and
    keep every unmarked one. Refused, with the model unchanged, when a new ID equals a kept one."""
    kept = [c for c in model.load_combinations if c.generated_by is None]
    replaced = [c for c in model.load_combinations if c.generated_by is not None]
    held = {str(c.id).lower(): str(c.id) for c in kept}
    clashes: List[Tuple[str, str]] = [
        (str(c.id), held[str(c.id).lower()]) for c in combinations if str(c.id).lower() in held
    ]
    if clashes:
        shown = ", ".join(new if new == old else f"{new} (held as {old})" for new, old in clashes)
        raise ValueError(
            f"The generated load combinations would take the IDs of combinations that the generator did not create "
            f"(defined by the engineer, imported, or saved before generated combinations were marked): {shown}. "
            f"IDs are compared without letter case. Nothing was changed. {_REMOVE_COMBINATION}"
        )
    model.load_combinations = kept + list(combinations)
    return CombinationMerge(
        created=[str(c.id) for c in combinations],
        replaced=[str(c.id) for c in replaced],
        kept=[str(c.id) for c in kept],
    )


def merge_messages(merge: CombinationMerge) -> List[str]:
    """The report lines of a merge: the kept and the replaced combinations."""
    lines = []
    if merge.kept:
        lines.append(
            f"Kept {len(merge.kept)} load combination(s) that the generator did not create (defined by the engineer, "
            f"imported, or saved before generated combinations were marked): {merge.kept}."
        )
    if merge.replaced:
        lines.append(
            f"Replaced {len(merge.replaced)} load combination(s) of an earlier generator run: {merge.replaced}."
        )
    return lines
