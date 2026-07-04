import pytest


@pytest.mark.asyncio
async def test_tco_calculator():
    from procureswarm.tools.calculators import calculate_tco

    result = calculate_tco(850, 100, 500, 3)
    assert result["tco_usd"] > 85000
    assert result["unit_tco_usd"] > 850


@pytest.mark.asyncio
async def test_risk_calculator():
    from procureswarm.tools.calculators import calculate_risk_score

    result = calculate_risk_score(0.2, 0.9, 18, 21)
    assert result["risk_score"] > 50


@pytest.mark.asyncio
async def test_compliance_checker():
    from procureswarm.tools.calculators import check_compliance

    passed = check_compliance("TIER_1", "TIER_1", 80000, 50000, True)
    assert passed["passed"] is True

    failed = check_compliance("TIER_3", "TIER_1", 80000, 50000, False)
    assert failed["passed"] is False
