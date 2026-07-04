import operator
from datetime import datetime
from typing import Annotated, Any, TypedDict


class ProcurementState(TypedDict, total=False):
    workflow_id: str
    request_id: str
    request: dict[str, Any]
    status: str
    current_node: str
    plan: dict[str, Any]
    strategy: dict[str, Any]
    retrieval_results: Annotated[list[dict[str, Any]], operator.add]
    citations: Annotated[list[dict[str, Any]], operator.add]
    negotiation: dict[str, Any]
    finance_analysis: list[dict[str, Any]]
    risk_analysis: list[dict[str, Any]]
    compliance_result: dict[str, Any]
    recommendation: dict[str, Any]
    approval: dict[str, Any]
    report: dict[str, Any]
    agent_messages: Annotated[list[dict[str, Any]], operator.add]
    events: Annotated[list[dict[str, Any]], operator.add]
    errors: Annotated[list[str], operator.add]
    awaiting_approval: bool
    retrieval_audit: Annotated[list[dict[str, Any]], operator.add]
    vultr_usage: dict[str, Any]
    tool_invocations: Annotated[list[dict[str, Any]], operator.add]
    timestamps: dict[str, str]


def new_state(workflow_id: str, request_id: str, request: dict[str, Any]) -> ProcurementState:
    now = datetime.utcnow().isoformat()
    return ProcurementState(
        workflow_id=workflow_id,
        request_id=request_id,
        request=request,
        status="PLANNING",
        current_node="planning",
        retrieval_results=[],
        citations=[],
        negotiation={
            "suppliers": [],
            "offers": {},
            "round": 0,
            "max_rounds": 4,
            "events": [],
            "converged": False,
        },
        finance_analysis=[],
        risk_analysis=[],
        agent_messages=[],
        events=[],
        errors=[],
        awaiting_approval=False,
        retrieval_audit=[],
        vultr_usage={},
        tool_invocations=[],
        timestamps={"started": now},
    )
