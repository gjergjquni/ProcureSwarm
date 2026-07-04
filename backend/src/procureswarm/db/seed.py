import hashlib
import json
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from procureswarm.db.models import (
    Document,
    DocumentChunk,
    Invoice,
    PurchaseHistory,
    Supplier,
    Tenant,
    User,
)
from procureswarm.domain.enums import DocumentType, NegotiationStyle, SupplierTier
from procureswarm.integrations.vultr.client import simple_embed

ROOT = Path(__file__).resolve().parents[4]
DOCS_DIR = ROOT / "data" / "documents"

SUPPLIER_WEBHOOK_ATTRS: dict[str, str] = {
    "Dell Technologies": "n8n_webhook_dell",
    "Lenovo Enterprise": "n8n_webhook_lenovo",
    "HP Business Solutions": "n8n_webhook_hp",
    "Apple Inc.": "n8n_webhook_apple",
}


def _integration_from_url(url: str) -> dict:
    return {
        "type": "n8n_webhook",
        "webhook_url": url.strip(),
        "enabled": True,
        "channel_label": "n8n Supplier Agent",
    }


async def sync_webhook_integrations(session: AsyncSession) -> dict[str, str]:
    """Apply .env n8n webhook URLs to supplier records (no DB re-seed required)."""
    from procureswarm.config import get_settings

    settings = get_settings()
    updated: dict[str, str] = {}
    rows = (await session.execute(select(Supplier))).scalars().all()
    for supplier in rows:
        if supplier.name == "TechSupply Global":
            supplier.name = "Apple Inc."
            supplier.negotiation_style = NegotiationStyle.VALUE_ADD.value
            profile = dict(supplier.profile or {})
            profile.update(
                {
                    "summary": "Apple Inc. is a preferred enterprise supplier for Mac and device fleet programs.",
                    "specialties": ["Mac fleet", "AppleCare enterprise", "device lifecycle"],
                }
            )
            supplier.profile = profile
        attr = SUPPLIER_WEBHOOK_ATTRS.get(supplier.name)
        persona = dict(supplier.persona_config or {})
        if attr:
            url = (getattr(settings, attr, "") or "").strip()
            if url:
                persona["integration"] = _integration_from_url(url)
                updated[supplier.name] = url
            else:
                persona.pop("integration", None)
        supplier.persona_config = persona
    return updated


def _hash_password(password: str) -> str:
    return hashlib.sha256(password.encode()).hexdigest()


def _chunk_text(text: str, size: int = 800, overlap: int = 100) -> list[str]:
    chunks = []
    start = 0
    while start < len(text):
        chunks.append(text[start : start + size])
        start += size - overlap
    return chunks


async def seed_all(session: AsyncSession) -> dict:
    tenant = Tenant(name="Acme Corporation")
    session.add(tenant)
    await session.flush()

    user = User(
        tenant_id=tenant.id,
        email="buyer@acme.com",
        password_hash=_hash_password("procureswarm"),
        role="PROCUREMENT_MANAGER",
    )
    session.add(user)
    await session.flush()

    suppliers_data = [
        ("Dell Technologies", SupplierTier.TIER_1, NegotiationStyle.PRICE_LEADER, 920, 780, True, "n8n_webhook_dell"),
        ("Lenovo Enterprise", SupplierTier.TIER_1, NegotiationStyle.VALUE_ADD, 900, 770, True, "n8n_webhook_lenovo"),
        ("HP Business Solutions", SupplierTier.TIER_1, NegotiationStyle.AGGRESSIVE, 880, 750, False, "n8n_webhook_hp"),
        ("Apple Inc.", SupplierTier.TIER_1, NegotiationStyle.VALUE_ADD, 950, 820, True, "n8n_webhook_apple"),
    ]

    from procureswarm.config import get_settings

    settings = get_settings()

    suppliers = []
    for name, tier, style, base, min_p, preferred, webhook_attr in suppliers_data:
        webhook_url = (getattr(settings, webhook_attr, "") or "") if webhook_attr else ""
        persona_config: dict = {"business_goals": ["win volume deal", "expand services"]}
        if webhook_url.strip():
            persona_config["integration"] = _integration_from_url(webhook_url)
        s = Supplier(
            tenant_id=tenant.id,
            name=name,
            tier=tier.value,
            country_code="US",
            base_unit_price=base,
            min_unit_price=min_p,
            discount_ceiling_pct=18.0,
            warranty_flexibility="HIGH" if style == NegotiationStyle.VALUE_ADD else "MEDIUM",
            delivery_units_per_week=60 if "Dell" in name else 45,
            negotiation_style=style.value,
            payment_terms="NET30",
            risk_score=0.15 if preferred else 0.25,
            reliability_score=0.92 if preferred else 0.85,
            is_preferred=preferred,
            persona_config=persona_config,
            profile={
                "summary": f"{name} is a {'preferred' if preferred else 'approved'} enterprise supplier.",
                "specialties": ["general procurement", "volume supply", "B2B contracts"],
                "years_active": 15,
            },
        )
        session.add(s)
        suppliers.append(s)
    await session.flush()

    _generate_documents(DOCS_DIR, suppliers)
    await _ingest_documents(session, tenant.id, suppliers)

    for i, s in enumerate(suppliers):
        for j in range(3):
            session.add(
                PurchaseHistory(
                    tenant_id=tenant.id,
                    supplier_id=s.id,
                    po_number=f"PO-2025-{1000 + i * 10 + j}",
                    description="Dell Latitude 7440 Laptop - i7, 32GB, 512GB SSD",
                    quantity=50 + j * 25,
                    unit_price_usd=float(s.base_unit_price) - 20 - j * 5,
                    total_price_usd=(50 + j * 25) * (float(s.base_unit_price) - 20 - j * 5),
                    purchase_date=datetime.utcnow() - timedelta(days=90 + j * 60),
                    category="IT_HARDWARE",
                )
            )
        session.add(
            Invoice(
                tenant_id=tenant.id,
                supplier_id=s.id,
                invoice_number=f"INV-2025-{2000 + i}",
                po_number=f"PO-2025-{1000 + i * 10}",
                line_items=[{"description": "Laptop fleet", "qty": 75, "unit_price": float(s.base_unit_price) - 15}],
                subtotal_usd=75 * (float(s.base_unit_price) - 15),
                tax_usd=75 * (float(s.base_unit_price) - 15) * 0.08,
                shipping_usd=750.0,
                total_usd=75 * (float(s.base_unit_price) - 15) * 1.08 + 750,
                invoice_date=datetime.utcnow() - timedelta(days=30),
            )
        )

    await session.flush()
    from procureswarm.config import get_settings
    from procureswarm.integrations.vultr.vector_sync import sync_documents_to_vultr

    await sync_documents_to_vultr(session, get_settings())
    return {"tenant_id": str(tenant.id), "user_id": str(user.id), "suppliers": len(suppliers)}


async def _sync_vultr_vector_store(session: AsyncSession) -> None:
    from procureswarm.config import get_settings
    from procureswarm.integrations.vultr.vector_sync import sync_documents_to_vultr

    await sync_documents_to_vultr(session, get_settings())


def _generate_documents(docs_dir: Path, suppliers: list) -> None:
    docs_dir.mkdir(parents=True, exist_ok=True)
    policies = docs_dir / "policies"
    contracts = docs_dir / "contracts"
    compliance = docs_dir / "compliance"
    for d in [policies, contracts, compliance, docs_dir / "negotiation_logs"]:
        d.mkdir(exist_ok=True)

    policy_text = """
ACME CORPORATION PROCUREMENT POLICY v3.2
Effective Date: January 1, 2026

Section 1: Purpose
This policy governs all procurement activities for Acme Corporation.

Section 2: IT Hardware Procurement
2.1 All IT hardware purchases exceeding $25,000 require Procurement Manager approval.
2.2 Purchases exceeding $50,000 require Director-level approval.
2.3 IT hardware must meet minimum 3-year warranty requirements.
2.4 Preferred suppliers (Tier 1) must be used for all laptop and desktop purchases unless
    documented exception approved by Procurement Director.

Section 3: Competitive Bidding
3.1 Purchases over $10,000 require minimum 3 competitive quotes.
3.2 Negotiation must be conducted with at least 3 Tier 1 suppliers for IT hardware.

Section 4: Budget Compliance
4.1 No purchase may exceed allocated department budget without CFO approval.
4.2 Engineering department FY2026 IT budget: $450,000.

Section 5: Delivery Requirements
5.1 Standard delivery SLA: 21 business days for IT hardware.
5.2 Expedited delivery requires documented business justification.
"""
    (policies / "procurement_policy_v3.2.md").write_text(policy_text.strip())

    approval_matrix = """
ACME CORPORATION APPROVAL MATRIX
Category: IT Hardware

| Amount Range      | Approver              | Requirements                    |
|-------------------|-----------------------|---------------------------------|
| $0 - $10,000      | Buyer                 | 1 quote                         |
| $10,001 - $25,000 | Procurement Manager   | 3 quotes, Tier 1 preferred      |
| $25,001 - $50,000 | Procurement Director  | 3 quotes, competitive bidding   |
| $50,001+          | CFO + Director        | Full RFP, compliance review     |

Tier 1 Preferred Vendors: Dell Technologies, Lenovo Enterprise, Apple Inc.
"""
    (policies / "approval_matrix.md").write_text(approval_matrix.strip())

    preferred = """
ACME CORPORATION PREFERRED SUPPLIER LIST - IT HARDWARE
Tier 1 (Preferred):
- Dell Technologies (MSA-2024-DELL)
- Lenovo Enterprise (MSA-2024-LENOVO)
- Apple Inc. (MSA-2024-APPLE)

Tier 2 (Approved):
- HP Business Solutions (MSA-2024-HP)

All Tier 1 suppliers have pre-negotiated volume discount schedules.
"""
    (policies / "preferred_vendors.md").write_text(preferred.strip())

    compliance_text = """
ACME CORPORATION COMPLIANCE MANUAL
Section 7: ESG Requirements
7.1 All suppliers must comply with Acme ESG Supplier Code of Conduct.
7.2 Conflict minerals disclosure required for electronics purchases.
7.3 Sanctioned countries: purchases from OFAC-sanctioned entities prohibited.

Section 8: Data Security
8.1 IT hardware must support TPM 2.0 and secure boot.
8.2 Supplier must provide data destruction certification for returned devices.
"""
    (compliance / "compliance_manual.md").write_text(compliance_text.strip())

    for s in suppliers:
        contract = f"""
MASTER SUPPLY AGREEMENT
Supplier: {s.name}
Agreement Number: MSA-2024-{s.name[:3].upper()}
Effective: January 1, 2024

Article 4: Pricing
4.1 Volume pricing schedule for Dell Latitude class laptops:
    50-99 units: ${float(s.base_unit_price):.2f}/unit
    100-249 units: ${float(s.base_unit_price) - 30:.2f}/unit
    250+ units: ${float(s.base_unit_price) - 50:.2f}/unit

Article 5: Warranty
5.1 Standard warranty: 36 months parts and labor.
5.2 Extended warranty available at $25/unit/year beyond 36 months.
5.3 On-site support included for orders over 50 units.

Article 6: Delivery
6.1 Standard lead time: 14-21 business days for orders up to 100 units.
6.2 Delivery penalties: 1% per week for delays beyond agreed date.

Article 7: Payment Terms
7.1 Standard: Net 30. Net 45 available for orders exceeding $75,000.
"""
        safe_name = s.name.lower().replace(" ", "_")
        (contracts / f"msa_{safe_name}.md").write_text(contract.strip())

    neg_log = """
NEGOTIATION TRANSCRIPT - Q4 2025 Laptop Refresh
Date: October 15, 2025
Participants: Acme Procurement, Dell Technologies, Lenovo Enterprise

Round 1: Dell opened at $895/unit for 80 units.
Round 2: Lenovo countered at $870/unit with 4-year warranty.
Round 3: Dell matched price, added free shipping.
Final: Lenovo won at $865/unit, Net 45 terms, 4-year warranty.

Key learning: Warranty extension was decisive factor. Volume discount threshold at 100 units.
"""
    (docs_dir / "negotiation_logs" / "q4_2025_laptop_negotiation.md").write_text(neg_log.strip())


async def _ingest_documents(session: AsyncSession, tenant_id: uuid.UUID, suppliers: list) -> None:
    type_map = {
        "policies": DocumentType.POLICY,
        "contracts": DocumentType.CONTRACT,
        "compliance": DocumentType.COMPLIANCE,
        "negotiation_logs": DocumentType.NEGOTIATION_LOG,
    }
    supplier_by_name = {s.name.lower().replace(" ", "_"): s for s in suppliers}

    for folder, doc_type in type_map.items():
        folder_path = DOCS_DIR / folder
        if not folder_path.exists():
            continue
        for file_path in folder_path.glob("*.md"):
            content = file_path.read_text(encoding="utf-8")
            supplier_id = None
            for key, sup in supplier_by_name.items():
                if key in file_path.stem:
                    supplier_id = sup.id
                    break
            doc = Document(
                tenant_id=tenant_id,
                title=file_path.stem.replace("_", " ").title(),
                document_type=doc_type.value,
                supplier_id=supplier_id,
                file_path=str(file_path.relative_to(ROOT)),
                content=content,
                metadata_={"filename": file_path.name},
            )
            session.add(doc)
            await session.flush()

            for i, chunk in enumerate(_chunk_text(content)):
                session.add(
                    DocumentChunk(
                        document_id=doc.id,
                        chunk_index=i,
                        content=chunk,
                        embedding=simple_embed(chunk),
                        metadata_={"chunk_index": i},
                    )
                )
