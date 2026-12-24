"""
The ASCE 7-22 §11.4.5 design response spectrum is 5%-damped and does not depend on the modal damping ratio.

SDS and SD1 derive from the 5%-damped MCE_R parameters (§11.4.4), and modal response spectrum analysis uses the
§11.4.5 spectrum as defined (§12.9.1.2). The damping coefficient B of Table 18.7-1 applies only to structures
with damping systems (Chapter 18). Modal damping enters the CQC combination only (§12.9.1.3); see
``fem3d/tests/test_rsa_spectrum_damping.py``.
"""

from __future__ import annotations

import pytest

from struct_load import (
    SeismicParameters,
    calculate_design_response_spectrum,
    evaluate_asce7_design_spectrum,
    evaluate_design_spectral_acceleration,
)

# SDS = 1.0 g, SD1 = 0.4 g, TL = 6 s: T0 = 0.2 * 0.4 / 1.0 = 0.08 s, Ts = 0.4 / 1.0 = 0.40 s
_SDS, _SD1, _TL = 1.0, 0.4, 6.0
# (T, Sa) by hand for every branch of §11.4.5.2
_HAND = (
    (0.00, 0.40),  # Eq. 11.4-3 at T = 0: 0.4 SDS
    (0.04, 0.70),  # Eq. 11.4-3: 1.0 * (0.4 + 0.6 * 0.04 / 0.08)
    (0.08, 1.00),  # T = T0: SDS
    (0.20, 1.00),  # T0 <= T <= Ts: SDS
    (0.40, 1.00),  # T = Ts: SDS
    (0.80, 0.50),  # Eq. 11.4-4: 0.4 / 0.8
    (1.60, 0.25),  # Eq. 11.4-4: 0.4 / 1.6
    (6.00, 0.4 / 6.0),  # T = TL: Eq. 11.4-4
    (8.00, 0.0375),  # Eq. 11.4-5: 0.4 * 6 / 8^2
)
_DAMPING = (0.0, 0.02, 0.05, 0.10, 0.20, 0.30)


def _params(damping_ratio: float) -> SeismicParameters:
    return SeismicParameters(
        sds=_SDS, sd1=_SD1, s1=0.4, tl=_TL, site_class="D", risk_category="II", system_type="rc_smf",
        damping_ratio=damping_ratio,
    )


def test_asce7_design_spectrum_is_5pct_damped():
    for t, sa in _HAND:
        assert evaluate_asce7_design_spectrum(t, sds=_SDS, sd1=_SD1, tl=_TL) == pytest.approx(sa, rel=1e-14)


@pytest.mark.parametrize("damping_ratio", _DAMPING)
def test_design_spectral_acceleration_does_not_depend_on_damping(damping_ratio):
    params = _params(damping_ratio)
    for t, sa in _HAND:
        assert float(evaluate_design_spectral_acceleration(params, t)) == pytest.approx(sa, rel=1e-14), t
    periods = [t for t, _ in _HAND]
    arr = evaluate_design_spectral_acceleration(params, periods)
    assert list(arr) == pytest.approx([sa for _, sa in _HAND], rel=1e-14)


@pytest.mark.parametrize("damping_ratio", _DAMPING)
def test_design_response_spectrum_curve_does_not_depend_on_damping(damping_ratio):
    curve = calculate_design_response_spectrum(_params(damping_ratio), periods=[t for t, _ in _HAND])
    assert curve["sa"] == pytest.approx([sa for _, sa in _HAND], rel=1e-14)
    # The reported value is the modal damping of the parameters, not a spectrum adjustment
    assert curve["damping_ratio"] == damping_ratio


def test_design_response_spectrum_requires_damping_ratio_without_fallback():
    from types import SimpleNamespace

    bad_missing = SimpleNamespace(sds=_SDS, sd1=_SD1, tl=_TL, site_class="D", apply_sds_cap=False, sa_spectrum=None)
    with pytest.raises(ValueError, match="damping_ratio"):
        calculate_design_response_spectrum(bad_missing)

    bad_none = SimpleNamespace(
        sds=_SDS, sd1=_SD1, tl=_TL, site_class="D", apply_sds_cap=False, sa_spectrum=None, damping_ratio=None
    )
    with pytest.raises(ValueError, match="damping_ratio"):
        calculate_design_response_spectrum(bad_none)
