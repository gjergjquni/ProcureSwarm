from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, Field


class LineItem(BaseModel):
    description: str
    quantity: int
    unit_of_measure: str = "EA"


class RequestConstraints(BaseModel):
    budget_usd: float
    delivery_days_max: int = 21
    warranty_years_min: int = 3
    preferred_supplier_tier: str = "TIER_1"
    industry: str = "GENERAL"


class ProcurementRequestCreate(BaseModel):
    title: str
    description: str | None = None
    category: str = "GENERAL"
    industry: str = "GENERAL"
    line_items: list[LineItem]
    constraints: RequestConstraints


class ProcurementRequestResponse(BaseModel):
    id: UUID
    title: str
    description: str | None
    category: str
    line_items: list[dict[str, Any]]
    constraints: dict[str, Any]
    status: str
    created_at: datetime

    model_config = {"from_attributes": True}


class WorkflowResponse(BaseModel):
    id: UUID
    request_id: UUID
    status: str
    current_node: str | None
    plan: dict[str, Any] | None
    strategy: dict[str, Any] | None
    state_snapshot: dict[str, Any] | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


class WorkflowEventResponse(BaseModel):
    id: UUID
    event_type: str
    node_name: str | None
    payload: dict[str, Any]
    created_at: datetime

    model_config = {"from_attributes": True}


class Citation(BaseModel):
    citation_id: str
    document_id: str
    document_title: str
    document_type: str
    excerpt: str
    relevance_score: float = 0.0
    page_number: int | None = None
    retrieval_stage: str | None = None


class SupplierResponse(BaseModel):
    id: UUID
    name: str
    tier: str
    country_code: str
    negotiation_style: str
    is_preferred: bool
    risk_score: float
    reliability_score: float
    profile: dict[str, Any]

    model_config = {"from_attributes": True}


class NegotiationOfferResponse(BaseModel):
    id: UUID
    supplier_id: UUID
    supplier_name: str | None = None
    round: int
    unit_price_usd: float
    total_price_usd: float
    warranty_years: int
    delivery_days: int
    payment_terms: str
    shipping_cost: float
    extras: dict[str, Any]
    is_final: bool
    created_at: datetime


class NegotiationEventResponse(BaseModel):
    id: UUID
    supplier_id: UUID | None
    supplier_name: str | None = None
    event_type: str
    message: str
    payload: dict[str, Any] | None
    created_at: datetime


class RecommendationResponse(BaseModel):
    id: UUID
    workflow_id: UUID
    supplier_id: UUID
    supplier_name: str | None = None
    confidence: float
    overall_score: float
    explanation: str
    pros: list[str]
    cons: list[str]
    savings_usd: float | None
    score_breakdown: dict[str, float]
    citations: list[Citation]
    created_at: datetime


class ApprovalRequest(BaseModel):
    workflow_id: UUID
    decision: str
    comments: str | None = None


class ApprovalResponse(BaseModel):
    workflow_id: UUID
    decision: str
    status: str
    message: str


class DocumentResponse(BaseModel):
    id: UUID
    title: str
    document_type: str
    supplier_id: UUID | None
    file_path: str | None
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")

    model_config = {"from_attributes": True, "populate_by_name": True}


class AgentRunResponse(BaseModel):
    id: UUID
    agent_name: str
    node_name: str | None
    tools_called: list[str]
    latency_ms: int | None
    status: str
    output_summary: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class WorkflowStartResponse(BaseModel):
    request_id: UUID
    workflow_id: UUID
    status: str
    message: str
