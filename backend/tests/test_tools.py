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


def test_compare_offers():
    from procureswarm.tools.analysis import compare_offers

    offers = {
        "a": {"supplier_name": "A", "unit_price_usd": 900, "total_price_usd": 90000, "warranty_years": 3, "delivery_days": 14},
        "b": {"supplier_name": "B", "unit_price_usd": 850, "total_price_usd": 85000, "warranty_years": 3, "delivery_days": 21},
    }
    result = compare_offers(offers)
    assert result["leader"]["supplier_name"] == "B"
    assert result["spread_pct"] > 0


def test_calculate_savings():
    from procureswarm.tools.analysis import calculate_savings_vs_baseline

    offers = {
        "a": {"supplier_name": "A", "unit_price_usd": 900},
        "b": {"supplier_name": "B", "unit_price_usd": 850},
    }
    result = calculate_savings_vs_baseline(offers, "b", 100)
    assert result["savings_usd"] == 5000


def test_approval_matrix():
    from procureswarm.tools.analysis import lookup_approval_matrix

    result = lookup_approval_matrix(120000, "IT_HARDWARE", "FINANCE")
    assert result["approval_level"] == "DIRECTOR"


def test_score_supplier_fit():
    from procureswarm.tools.analysis import score_supplier_fit

    supplier = {
        "id": "1",
        "name": "Dell",
        "tier": "TIER_1",
        "base_unit_price": 850,
        "reliability_score": 0.9,
        "risk_score": 0.2,
        "is_preferred": True,
    }
    request = {
        "line_items": [{"quantity": 100}],
        "constraints": {"budget_usd": 90000, "preferred_supplier_tier": "TIER_1"},
    }
    result = score_supplier_fit(supplier, request)
    assert result["fit_score"] >= 70


def test_tool_registry():
    from procureswarm.tools.registry import list_tools, invoke_tool

    tools = list_tools()
    assert len(tools) >= 8
    assert any(t["id"] == "compare_offers" for t in tools)
    budget = invoke_tool("budget_checker", total_cost=80000, budget=90000)
    assert budget["within_budget"] is True


def test_dedupe_citations():
    from procureswarm.agents.retrieval_orchestrator import dedupe_citations

    cites = [
        {"citation_id": "a", "document_title": "Doc A"},
        {"citation_id": "a", "document_title": "Doc A dup"},
        {"citation_id": "b", "document_title": "Doc B"},
    ]
    assert len(dedupe_citations(cites)) == 2
