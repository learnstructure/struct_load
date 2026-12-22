"""
Shared test helper builders for struct_load tests.
"""

from struct_core import (
    BeamElement,
    ElasticMaterial,
    Node,
    RectangularSection,
    SeismicCriteria,
    SeismicSite,
    SeismicSystem,
    SeismicValueSource,
    StructuralModel,
    Support,
)


def make_seismic_criteria(
    *,
    sds: float = 1.0,
    sd1: float = 0.6,
    s1: float | None = 0.5,
    tl: float | None = None,
    site_class: str | None = "D",
    risk_category: str = "II",
    importance_factor: float = 1.0,
    system_type: str = "rc_smf",
    r_factor: float = 8.0,
    omega_0: float = 3.0,
    cd: float = 5.5,
    redundancy_factor: float = 1.0,
    directions: tuple[str, ...] = ("x", "y"),
    systems: dict[str, SeismicSystem] | None = None,
) -> SeismicCriteria:
    """Build a valid SeismicCriteria for tests."""
    site = SeismicSite(sds=sds, sd1=sd1, s1=s1, tl=tl, site_class=site_class)
    if systems is None:
        sys_obj = SeismicSystem(
            system_type=system_type,
            r_factor=r_factor,
            omega_0=omega_0,
            cd=cd,
            redundancy_factor=redundancy_factor,
        )
        systems = {d: sys_obj.model_copy(deep=True) for d in directions}
    tmp = SeismicCriteria.model_construct(
        site=site, risk_category=risk_category, importance_factor=importance_factor, systems=systems, sources={}
    )
    return SeismicCriteria(
        site=site,
        risk_category=risk_category,
        importance_factor=importance_factor,
        systems=systems,
        sources={p: SeismicValueSource(kind="user", reference="user") for p in tmp.value_paths()},
    )


def build_3d_frame_model() -> StructuralModel:
    """Build a 2-story 3D frame with Z as elevation."""
    # Bay X = 6.0m, Bay Y = 5.0m, Story heights Z = 3.5m, 7.0m
    nodes = [
        # Ground: Z = 0
        Node(id=1, x=0.0, y=0.0, z=0.0),
        Node(id=2, x=6.0, y=0.0, z=0.0),
        Node(id=3, x=6.0, y=5.0, z=0.0),
        Node(id=4, x=0.0, y=5.0, z=0.0),
        # Story 1: Z = 3.5
        Node(id=5, x=0.0, y=0.0, z=3.5),
        Node(id=6, x=6.0, y=0.0, z=3.5),
        Node(id=7, x=6.0, y=5.0, z=3.5),
        Node(id=8, x=0.0, y=5.0, z=3.5),
        # Story 2 (Roof): Z = 7.0
        Node(id=9, x=0.0, y=0.0, z=7.0),
        Node(id=10, x=6.0, y=0.0, z=7.0),
        Node(id=11, x=6.0, y=5.0, z=7.0),
        Node(id=12, x=0.0, y=5.0, z=7.0),
    ]

    mat = ElasticMaterial(id="CONC", E=2.5e7, nu=0.2, rho=2400.0)
    col_sec = RectangularSection(id="COL", material_id="CONC", name="C400", b=0.4, h=0.4)
    bm_sec = RectangularSection(id="BEAM", material_id="CONC", name="B300", b=0.3, h=0.5)

    elements = [
        # Story 1 columns
        BeamElement(id="C1", start_node=1, end_node=5, section_id="COL"),
        BeamElement(id="C2", start_node=2, end_node=6, section_id="COL"),
        BeamElement(id="C3", start_node=3, end_node=7, section_id="COL"),
        BeamElement(id="C4", start_node=4, end_node=8, section_id="COL"),
        # Story 1 beams
        BeamElement(id="B1", start_node=5, end_node=6, section_id="BEAM"),
        BeamElement(id="B2", start_node=6, end_node=7, section_id="BEAM"),
        BeamElement(id="B3", start_node=7, end_node=8, section_id="BEAM"),
        BeamElement(id="B4", start_node=8, end_node=5, section_id="BEAM"),
        # Story 2 columns
        BeamElement(id="C5", start_node=5, end_node=9, section_id="COL"),
        BeamElement(id="C6", start_node=6, end_node=10, section_id="COL"),
        BeamElement(id="C7", start_node=7, end_node=11, section_id="COL"),
        BeamElement(id="C8", start_node=8, end_node=12, section_id="COL"),
        # Story 2 beams
        BeamElement(id="B5", start_node=9, end_node=10, section_id="BEAM"),
        BeamElement(id="B6", start_node=10, end_node=11, section_id="BEAM"),
        BeamElement(id="B7", start_node=11, end_node=12, section_id="BEAM"),
        BeamElement(id="B8", start_node=12, end_node=9, section_id="BEAM"),
    ]

    return StructuralModel(
        nodes=nodes,
        elements=elements,
        materials=[mat],
        sections=[col_sec, bm_sec],
        supports=[Support.fixed_3d(nid) for nid in (1, 2, 3, 4)],
    )


def elf_parameters(project, **explicit):
    """D27 S3a: the seismic parameters of the ELF patterns of each direction, filled from the project criteria by
    the one struct_core mapping (struct_core.seismic_parameters_from_criteria); ``explicit`` values are kept (e.g.
    the Table 12.8-2 row ``system_type="all_other"`` where the criteria name no system)."""
    from struct_core import SEISMIC_PARAMETER_PATHS, SeismicDesignParameters, seismic_parameters_from_criteria

    crit = project.seismic_criteria
    missing = [n for n in SEISMIC_PARAMETER_PATHS if n not in explicit]
    return {d: SeismicDesignParameters(**{**seismic_parameters_from_criteria(crit, d, missing), **explicit})
            for d, system in crit.systems.items() if system.has_system}
