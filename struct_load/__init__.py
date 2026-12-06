"""
struct_load: Automated structural load determination, building code lookups,
and combination generation for the Structural Engineering Ecosystem.
"""

from .codes.asce7_combinations import EV_OMITTED_MESSAGE, EV_SDC_B_MESSAGE, generate_asce7_combinations
from .codes.asce7_diaphragm import RigidDiaphragmEligibility, check_rigid_diaphragm_eligibility
from .codes.asce7_torsion import (
    RsaAccidentalTorsionPrep,
    build_eccentric_seismic_case,
    build_eccentric_seismic_cases,
    diaphragm_perpendicular_dimension,
    evaluate_torsional_irregularity,
    extract_ax_by_shift,
    prepare_rsa_accidental_torsion,
)
from .codes.asce7_seismic import (
    EdgeTirResult,
    SeismicParameters,
    StoryForceResult,
    TorsionalAmplificationResult,
    approximate_fundamental_period,
    calculate_accidental_torsion,
    calculate_cw,
    calculate_design_response_spectrum,
    calculate_design_story_drift,
    calculate_seismic_elf,
    calculate_seismic_response_coefficient,
    calculate_torsional_amplification,
    check_sds_cap_eligibility,
    asce7_design_spectrum_points,
    evaluate_asce7_design_spectrum,
    evaluate_design_spectral_acceleration,
    evaluate_tir_from_edges,
    evaluate_torsional_amplification_from_edges,
    get_cu_coefficient,
    SEISMIC_SYSTEM_COEFFICIENTS,
    SEISMIC_SYSTEM_TYPES,
    ALLOWABLE_DRIFT_RATIOS,
    DRIFT_LIMIT_STRUCTURE_TYPES,
    allowable_story_drift,
    allowable_story_drift_ratio,
    max_stability_coefficient,
    normalize_system_type,
    seismic_importance_factor,
    seismic_system_coefficients,
    stability_coefficient,
)
from .codes.asce7_seismic_criteria import (
    SEISMIC_RUN_OPTIONS,
    SYSTEM_HEIGHT_LIMITS,
    TABLE_12_2_1_FOOTNOTE_CLAUSES,
    SystemLimitation,
    check_rsa_design_scale_factor,
    criteria_system,
    seismic_design_category,
    seismic_parameters,
    system_limitations,
)
from .codes.asce7_snow import (
    SnowParameters,
    calculate_flat_roof_snow_load,
    calculate_roof_live_load,
)
from .codes.asce7_tables import (
    OccupancyLiveLoad,
    calculate_live_load_reduction,
    get_occupancy_live_load,
    lookup_occupancy,
)
from .codes.asce7_wind import (
    StoryWindResult,
    WindParameters,
    calculate_kz,
    calculate_wind_forces,
)
from .engine.geometry import (
    detect_model_dimensionality,
    detect_stories,
    get_beam_elevation,
    get_beam_length,
    is_horizontal_beam,
    resolve_base_elevation,
)
from .engine.mass_source import (
    DiaphragmMassSummary,
    MassSourceResult,
    calculate_mass_source,
    create_asce7_mass_source,
    nodal_lumped_masses,
)
from .engine.self_weight import (
    apply_self_weight,
    calculate_section_area,
    element_mass_per_length,
    element_weight_per_length,
    calculate_self_weight,
)
from .engine.tributary import (
    apply_floor_load_to_frame,
    distribute_1d_tributary,
    distribute_area_loads_to_beams,
    distribute_tributary_load,
    distribute_two_way_slab,
)
from .generator import LoadGenerator, apply_elf_seismic_loads

__version__ = "0.2.0"

__all__ = [
    # Top-level Orchestrator
    "LoadGenerator",
    "apply_elf_seismic_loads",
    # ASCE 7 Tables & Occupancy
    "OccupancyLiveLoad",
    "lookup_occupancy",
    "get_occupancy_live_load",
    "calculate_live_load_reduction",
    # Combinations
    "EV_OMITTED_MESSAGE",
    "EV_SDC_B_MESSAGE",
    "generate_asce7_combinations",
    # Diaphragm eligibility
    "RigidDiaphragmEligibility",
    "check_rigid_diaphragm_eligibility",
    # Accidental torsion & torsional irregularity
    "diaphragm_perpendicular_dimension",
    "build_eccentric_seismic_case",
    "build_eccentric_seismic_cases",
    "extract_ax_by_shift",
    "evaluate_torsional_irregularity",
    "RsaAccidentalTorsionPrep",
    "prepare_rsa_accidental_torsion",
    # Seismic ELF & Spectrum
    "SeismicParameters",
    "StoryForceResult",
    "TorsionalAmplificationResult",
    "EdgeTirResult",
    "approximate_fundamental_period",
    "calculate_seismic_response_coefficient",
    "calculate_seismic_elf",
    "calculate_design_response_spectrum",
    "asce7_design_spectrum_points",
    "evaluate_asce7_design_spectrum",
    "evaluate_design_spectral_acceleration",
    "check_sds_cap_eligibility",
    "get_cu_coefficient",
    "calculate_cw",
    "calculate_accidental_torsion",
    "calculate_torsional_amplification",
    "evaluate_tir_from_edges",
    "evaluate_torsional_amplification_from_edges",
    "calculate_design_story_drift",
    "SEISMIC_SYSTEM_COEFFICIENTS",
    "SEISMIC_SYSTEM_TYPES",
    "normalize_system_type",
    "seismic_importance_factor",
    "seismic_system_coefficients",
    "ALLOWABLE_DRIFT_RATIOS",
    "DRIFT_LIMIT_STRUCTURE_TYPES",
    "allowable_story_drift",
    "allowable_story_drift_ratio",
    "stability_coefficient",
    "max_stability_coefficient",
    # Seismic criteria (struct_core.SeismicCriteria): SDC, system limitations, per-direction parameters
    "SEISMIC_RUN_OPTIONS",
    "SYSTEM_HEIGHT_LIMITS",
    "TABLE_12_2_1_FOOTNOTE_CLAUSES",
    "SystemLimitation",
    "check_rsa_design_scale_factor",
    "criteria_system",
    "seismic_design_category",
    "seismic_parameters",
    "system_limitations",
    # Wind MWFRS
    "WindParameters",
    "StoryWindResult",
    "calculate_kz",
    "calculate_wind_forces",
    # Snow & Roof
    "SnowParameters",
    "calculate_flat_roof_snow_load",
    "calculate_roof_live_load",
    # Geometry & Engine
    "detect_model_dimensionality",
    "detect_stories",
    "resolve_base_elevation",
    "is_horizontal_beam",
    "get_beam_elevation",
    "get_beam_length",
    "apply_self_weight",
    "calculate_section_area",
    "element_mass_per_length",
    "element_weight_per_length",
    "calculate_self_weight",
    "distribute_1d_tributary",
    "distribute_tributary_load",
    "distribute_two_way_slab",
    "distribute_area_loads_to_beams",
    "apply_floor_load_to_frame",
    "calculate_mass_source",
    "create_asce7_mass_source",
    "nodal_lumped_masses",
    "DiaphragmMassSummary",
    "MassSourceResult",
]
