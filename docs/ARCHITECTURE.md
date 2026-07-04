# ProcureSwarm — Enterprise Technical Architecture

**Version:** 1.0  
**Status:** Architecture Review (Pre-Implementation)  
**Target:** Vultr AI Hackathon — Enterprise Multi-Agent Procurement Platform  
**Authors:** Lead AI Architecture Team  

---

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [System Architecture](#2-system-architecture)
3. [Component Responsibilities](#3-component-responsibilities)
4. [LangGraph Workflow](#4-langgraph-workflow)
5. [Agent Definitions](#5-agent-definitions)
6. [State Management](#6-state-management)
7. [Retrieval Architecture](#7-retrieval-architecture)
8. [Database Schema](#8-database-schema)
9. [API Specification](#9-api-specification)
10. [Folder Structure](#10-folder-structure)
11. [Technology Stack](#11-technology-stack)
12. [Deployment on Vultr](#12-deployment-on-vultr)
13. [Security Model](#13-security-model)
14. [Observability](#14-observability)
15. [Testing Strategy](#15-testing-strategy)
16. [Implementation Roadmap](#16-implementation-roadmap)
17. [Open Questions and Assumptions](#17-open-questions-and-assumptions)
18. [Required Assets and External Services](#18-required-assets-and-external-services)
19. [Critical Architecture Review](#19-critical-architecture-review)

---

## 1. Executive Summary

### 1.1 Problem Statement

Enterprise procurement is a multi-stakeholder, document-heavy, compliance-bound process that typically spans weeks. It requires policy interpretation, supplier discovery, parallel negotiations, financial modeling, risk assessment, compliance verification, and executive approval — each step grounded in contracts, policies, and historical data.

### 1.2 Solution

**ProcureSwarm** is an autonomous procurement department implemented as a **multi-agent orchestration platform**. It is explicitly **not** a chatbot or single-shot RAG application. It is a **directed workflow graph** (LangGraph) where specialized agents plan, retrieve enterprise documents in multiple stages, negotiate in parallel via a shared intelligence layer, evaluate through finance/risk/compliance lenses, synthesize a decision with citations, and route to human approval.

### 1.3 Hackathon Alignment (Vultr Track)

| Judge Requirement | ProcureSwarm Implementation |
|---|---|
| Multi-step planning | Planning Agent decomposes request into retrieval + evaluation tasks |
| Multiple retrieval stages | Stage-gated retrieval triggered by planning, negotiation, finance, compliance |
| Enterprise document grounding | Hybrid retrieval over policies, contracts, invoices, SLAs, risk reports |
| Tool calling | Agents invoke vector search, TCO calculator, policy checker, supplier lookup |
| Agentic reasoning | DeepSeek-R1 / reasoning models for strategy and decision synthesis |
| Decision making | Decision Agent with weighted scoring and explainable recommendation |
| Explainability | Citations, agent message bus, audit trail, confidence decomposition |
| Enterprise workflow | LangGraph state machine with HITL approval gate |

### 1.4 Key Architectural Bets

1. **LangGraph** as the workflow engine — natural fit for conditional retrieval, parallel negotiation, and HITL interrupts.
2. **Hybrid retrieval** — Vultr Vector Store for coarse recall + **VultronRetriever** (`/v1/rerank`) for visual page-level precision on PDFs (contracts, invoices, compliance tables).
3. **Vultr Serverless Inference** as the sole LLM provider — no OpenAI dependency.
4. **Shared Intelligence Bus** — Redis Pub/Sub + PostgreSQL event log for negotiation agent coordination.
5. **Clean Architecture** — domain core isolated from Vultr SDK, LangGraph, and FastAPI adapters.

### 1.5 Non-Goals (v1)

- ERP integration (SAP/Ariba) — stub adapters only
- Real supplier API connectivity — simulated supplier personas with LLM-driven behavior
- Multi-tenant SaaS billing — single-tenant demo with RBAC scaffolding
- Legal contract execution — recommendation + report only

---

## 2. System Architecture

### 2.1 Logical Architecture

```mermaid
flowchart TB
    subgraph Client["Client Layer"]
        UI[Enterprise Dashboard<br/>React + WebSocket]
    end

    subgraph Gateway["API Gateway"]
        API[FastAPI REST + WS]
        AUTH[JWT + RBAC Middleware]
    end

    subgraph Orchestration["Orchestration Layer"]
        LG[LangGraph Workflow Engine]
        DIR[Procurement Director Node]
        QUEUE[Celery / ARQ Worker Pool]
    end

    subgraph Agents["Specialized Agents"]
        PLAN[Planning Agent]
        RET[Retrieval Agent]
        NEG[Negotiation Swarm<br/>N parallel agents]
        FIN[Finance Agent]
        RISK[Risk Agent]
        COMP[Compliance Agent]
        DEC[Decision Agent]
    end

    subgraph Intelligence["Shared Intelligence Layer"]
        BUS[Redis Pub/Sub + Event Store]
        NEG_STATE[Negotiation State Cache]
    end

    subgraph Tools["Tool Layer"]
        VS[Vector Search]
        VULTR_RERANK[VultronRetriever Rerank]
        TCO[TCO Calculator]
        POL[Policy Checker]
        SHIP[Shipping Estimator]
        SUP[Supplier Lookup]
    end

    subgraph Data["Data Layer"]
        PG[(PostgreSQL + pgvector)]
        REDIS[(Redis)]
        S3[Vultr Object Storage<br/>Document Blobs]
        QDRANT[(Qdrant — optional<br/>VultronRetriever index)]
    end

    subgraph Vultr["Vultr Serverless Inference"]
        CHAT[Chat Completions]
        RAG_EP[RAG Chat Completion]
        RERANK[/v1/rerank VultronRetriever]
        VSTORE[Vector Store API]
    end

    UI <-->|REST + WS| API
    API --> AUTH
    API --> LG
    API --> QUEUE
    LG --> DIR
    DIR --> PLAN & RET & NEG & FIN & RISK & COMP & DEC
    NEG <--> BUS
    BUS --> NEG_STATE
    RET --> VS & VULTR_RERANK
    VS --> VSTORE & PG
    VULTR_RERANK --> RERANK
    PLAN & RET & NEG & FIN & RISK & COMP & DEC --> CHAT
    RET --> RAG_EP
    Tools --> Data
    LG --> PG
    S3 --> VULTR_RERANK
```

### 2.2 Request Lifecycle (ASCII)

```
┌─────────────┐
│   Request   │  POST /procurement/request
└──────┬──────┘
       ▼
┌─────────────┐     ┌──────────────────┐
│  Planning   │────▶│ Retrieve: policy │  (Retrieval Stage 1)
└──────┬──────┘     └────────┬─────────┘
       ▼                     ▼
┌─────────────┐     ┌──────────────────┐
│  Strategy   │────▶│ Retrieve: history│  (Retrieval Stage 2)
└──────┬──────┘     │ contracts, SLAs  │
       ▼            └────────┬─────────┘
┌─────────────────────────────────────┐
│     Negotiation Swarm (parallel)    │
│  ┌────┐ ┌────┐ ┌────┐ ┌────┐       │
│  │ S_A│ │ S_B│ │ S_C│ │ S_D│       │◀──▶ Shared Intelligence Bus
│  └────┘ └────┘ └────┘ └────┘       │
└──────┬──────────────────────────────┘
       ▼
┌─────────────┐     ┌──────────────────┐
│   Finance   │────▶│ Retrieve: invoices│  (Retrieval Stage 3)
└──────┬──────┘     └──────────────────┘
       ▼
┌─────────────┐     ┌──────────────────┐
│    Risk     │────▶│ Retrieve: risk   │  (Retrieval Stage 4)
└──────┬──────┘     │ reports          │
       ▼            └──────────────────┘
┌─────────────┐     ┌──────────────────┐
│ Compliance  │────▶│ Retrieve: regs   │  (Retrieval Stage 5)
└──────┬──────┘     └──────────────────┘
       ▼
┌─────────────┐
│  Decision   │  Synthesize + cite
└──────┬──────┘
       ▼
┌─────────────┐
│ HITL Gate   │  interrupt() — await approval
└──────┬──────┘
       ▼
┌─────────────┐
│   Report    │  PDF + JSON export
└─────────────┘
```

### 2.3 Design Rationale

**Why micro-agents over monolith?**  
Each agent has a narrow system prompt, constrained tool set, and evaluable output schema. This reduces prompt injection surface, enables per-agent model selection (fast model for retrieval queries, reasoning model for decision), and allows independent scaling of negotiation workers.

**Alternatives considered:**
- **Single ReAct agent** — rejected: poor explainability, no parallel negotiation, judges would see "chatbot"
- **CrewAI** — viable but LangGraph offers superior state persistence, interrupts (HITL), and conditional edges
- **Temporal.io** — excellent for durability but adds operational complexity; LangGraph + PostgreSQL checkpointing sufficient for hackathon

**Tradeoff:** More integration glue vs. cleaner separation of concerns. We accept glue cost.

---

## 3. Component Responsibilities

| Component | Responsibility | Does NOT |
|---|---|---|
| **API Gateway (FastAPI)** | REST/WS, auth, request validation, workflow trigger | Run agents directly in request thread |
| **Workflow Service** | LangGraph compilation, checkpointing, resume | Store raw documents |
| **Procurement Director** | Orchestration node: route, fan-out, collect, retry | Negotiate, retrieve, score |
| **Planning Agent** | Decompose request → task graph + retrieval plan | Execute retrieval |
| **Retrieval Agent** | Multi-stage RAG, citation packaging | Make procurement decisions |
| **Negotiation Swarm** | Per-supplier parallel negotiation loops | Bypass shared intelligence |
| **Shared Intelligence Bus** | Broadcast offer deltas, competitive signals | Persist authoritative state (PG does) |
| **Finance Agent** | TCO, ROI, budget variance | Policy interpretation |
| **Risk Agent** | Supplier/delivery/country risk scoring | Compliance rule enforcement |
| **Compliance Agent** | Policy/sanctions/ESG/approval matrix | Financial modeling |
| **Decision Agent** | Weighted synthesis, explanation, citations | Auto-approve |
| **HITL Gate** | LangGraph `interrupt`, approval/reject/renegotiate | Block on timeout (configurable) |
| **Document Ingestion Pipeline** | Chunk, render PDF pages, index, metadata | Serve user requests |
| **Tool Registry** | OpenAI-function-schema tools, idempotent executors | Contain business logic |
| **Dashboard (React)** | Live workflow viz, agent feeds, citations | Invoke LLM |
| **Worker Pool (ARQ/Celery)** | Long-running graph execution, negotiation rounds | Handle HTTP |

---

## 4. LangGraph Workflow

### 4.1 Graph Topology

```mermaid
stateDiagram-v2
    [*] --> intake
    intake --> planning
    planning --> retrieve_planning_context
    retrieve_planning_context --> strategy_generation
    strategy_generation --> supplier_selection
    supplier_selection --> negotiation_swarm
    negotiation_swarm --> retrieve_negotiation_context: mid-negotiation retrieval
    retrieve_negotiation_context --> negotiation_swarm
    negotiation_swarm --> finance_analysis: rounds complete OR optimal
    finance_analysis --> retrieve_finance_context
    retrieve_finance_context --> risk_analysis
    risk_analysis --> retrieve_risk_context
    retrieve_risk_context --> compliance_check
    compliance_check --> retrieve_compliance_context
    retrieve_compliance_context --> decision_synthesis
    decision_synthesis --> human_approval
    human_approval --> generate_report: approved
    human_approval --> negotiation_swarm: renegotiate
    human_approval --> [*]: rejected
    generate_report --> [*]
```

### 4.2 Node Specifications

| Node | Type | Input State Keys | Output State Keys | Conditional Edges |
|---|---|---|---|---|
| `intake` | Function | `request` | `workflow_id`, `status` | always → `planning` |
| `planning` | Agent | `request` | `plan`, `retrieval_tasks[]` | → `retrieve_planning_context` |
| `retrieve_planning_context` | Agent+Tool | `retrieval_tasks` | `retrieved_docs[]`, `citations[]` | → `strategy_generation` |
| `strategy_generation` | Agent | `plan`, `retrieved_docs` | `strategy`, `selected_suppliers[]` | → `supplier_selection` |
| `supplier_selection` | Function | `strategy` | `negotiation_agents[]` | → `negotiation_swarm` |
| `negotiation_swarm` | Parallel subgraph | `suppliers`, `strategy` | `offers[]`, `negotiation_log[]` | rounds < max → self; else → `finance_analysis` |
| `finance_analysis` | Agent+Tool | `offers[]` | `finance_scores[]` | → `retrieve_finance_context` |
| `risk_analysis` | Agent+Tool | `offers[]`, `suppliers` | `risk_scores[]` | → `retrieve_risk_context` |
| `compliance_check` | Agent+Tool | `offers[]`, `request` | `compliance_result` | → `retrieve_compliance_context` |
| `decision_synthesis` | Agent | all analyses | `recommendation` | → `human_approval` |
| `human_approval` | Interrupt | `recommendation` | `approval_status` | approved/rejected/renegotiate |
| `generate_report` | Function | full state | `report_url` | → END |

### 4.3 Parallel Negotiation Subgraph

```mermaid
flowchart LR
    subgraph NegotiationSwarm["negotiation_swarm (Send API)"]
        INIT[Initialize Agents]
        ROUND[Negotiation Round]
        SHARE[Publish to Intelligence Bus]
        LISTEN[Subscribe + React]
        CHECK{Converged?}
    end
    INIT --> ROUND
    ROUND --> SHARE --> LISTEN --> CHECK
    CHECK -->|No| ROUND
    CHECK -->|Yes| OUT[Merge Offers]
```

**LangGraph `Send` API** fans out one node per supplier. Each child graph shares `negotiation_thread_id` and reads/writes `ProcurementState.negotiation.offers[supplier_id]`.

### 4.4 Checkpointing & Resume

- **Checkpointer:** `langgraph.checkpoint.postgres.PostgresSaver`
- **Thread ID:** `workflow_id` (UUID)
- **Interrupt points:** `human_approval`, optional `renegotiate` loop entry
- **Resume:** `POST /approval` → `graph.invoke(Command(resume=...))`

**Scalability:** Checkpoints enable crash recovery and allow API servers to remain stateless. Workers claim workflow execution via queue.

---

## 5. Agent Definitions

### 5.1 Agent Interface Contract

```python
# Conceptual — not implementation code
class AgentInterface(Protocol):
    agent_id: str
    model_id: str          # Vultr model per agent
    tools: list[Tool]
    output_schema: type[BaseModel]

    async def run(self, state: ProcurementState, context: AgentContext) -> AgentResult:
        ...
```

### 5.2 Agent Catalog

#### 5.2.1 Procurement Director (Orchestrator Node)

| Attribute | Value |
|---|---|
| **Model** | `qwen2.5-32b-instruct` (fast routing) |
| **Role** | Workflow coordinator |
| **Tools** | `get_workflow_status`, `assign_task`, `collect_agent_outputs` |
| **Output** | `DirectorDecision`: next_node, assignments, reasoning_summary |

**System prompt intent:** You are the Procurement Director. You NEVER negotiate or retrieve documents. You read agent outputs and decide the next workflow step. If an agent reports missing context, route back to retrieval.

---

#### 5.2.2 Planning Agent

| Attribute | Value |
|---|---|
| **Model** | `deepseek-r1-distill-qwen-32b` (planning/reasoning) |
| **Tools** | `policy_search` (light), `supplier_lookup` |
| **Output** | `ProcurementPlan` |

**Output schema (`ProcurementPlan`):**
```yaml
request_summary: string
category: string                    # e.g., IT_HARDWARE
line_items: LineItem[]
constraints:
  budget_usd: float
  delivery_days_max: int
  warranty_years_min: int
  preferred_tier: string
retrieval_plan:
  - stage: PLANNING
    queries: string[]
    document_types: [POLICY, PREFERRED_SUPPLIER, BUDGET_RULE]
  - stage: NEGOTIATION
    queries: string[]
    document_types: [CONTRACT, SLA, NEGOTIATION_HISTORY]
  - stage: FINANCE
    queries: string[]
    document_types: [INVOICE, PURCHASE_HISTORY]
  - stage: RISK
    queries: string[]
    document_types: [RISK_REPORT, SUPPLIER_PROFILE]
  - stage: COMPLIANCE
    queries: string[]
    document_types: [COMPLIANCE_MANUAL, APPROVAL_MATRIX, SANCTIONS]
evaluation_requirements:
  finance: [TCO, budget_variance, payment_terms]
  risk: [delivery_risk, supplier_stability, country_risk]
  compliance: [policy_adherence, approval_chain, ESG]
negotiation_strategy:
  target_suppliers: int               # e.g., 4
  max_rounds: int
  priority_dimensions: [price, warranty, delivery, payment_terms]
success_criteria: string[]
```

---

#### 5.2.3 Retrieval Agent

| Attribute | Value |
|---|---|
| **Model** | `qwen2.5-32b-instruct` |
| **Tools** | `vector_search`, `vultron_rerank`, `document_fetch`, `metadata_filter` |
| **Output** | `RetrievalResult` |

**Behavior:** Executes only the retrieval tasks for the current stage. Reformulates queries based on prior context. Returns ranked chunks with `citation_id`, `document_id`, `page_number`, `relevance_score`, `snippet`.

**Multi-retrieval trigger:** Called from distinct graph nodes — NOT once at startup.

---

#### 5.2.4 Negotiation Agent (one per supplier)

| Attribute | Value |
|---|---|
| **Model** | `qwen2.5-32b-instruct` (supplier persona temperature 0.7–0.9) |
| **Tools** | `publish_offer`, `read_competitive_intelligence`, `calculate_total_price`, `check_delivery_feasibility` |
| **Output** | `NegotiationOffer` |

**Supplier persona parameters (from DB):**
```yaml
supplier_id: uuid
name: string
negotiation_style: AGGRESSIVE | RELATIONSHIP | VALUE_ADD | PRICE_LEADER
discount_ceiling_pct: float
warranty_flexibility: LOW | MEDIUM | HIGH
payment_terms_options: [NET30, NET45, NET60]
delivery_capability_units_per_week: int
risk_tolerance: float
business_goals: string[]             # e.g., "win flagship account", "move inventory"
```

**Shared intelligence protocol:**
1. Agent submits offer → `publish_offer` → Redis channel `negotiation:{workflow_id}`
2. Bus redacts exact proprietary terms per config, broadcasts **competitive signals** (e.g., "competitor beat your price by 2%")
3. Agents subscribe, update strategy, counter-offer
4. All messages persisted to `negotiation_events` table

---

#### 5.2.5 Finance Agent

| Attribute | Value |
|---|---|
| **Model** | `deepseek-r1-distill-qwen-32b` |
| **Tools** | `tco_calculator`, `currency_converter`, `budget_checker`, `invoice_search` |
| **Output** | `FinanceAnalysis` |

**Scoring dimensions:** unit price, shipping, tax, maintenance, warranty cost, replacement cost, payment term NPV adjustment.

---

#### 5.2.6 Risk Agent

| Attribute | Value |
|---|---|
| **Model** | `deepseek-r1-distill-qwen-32b` |
| **Tools** | `risk_scorer`, `supplier_history_lookup`, `country_risk_lookup` |
| **Output** | `RiskAnalysis` |

---

#### 5.2.7 Compliance Agent

| Attribute | Value |
|---|---|
| **Model** | `llama-3.3-70b-instruct-fp8` (policy precision) |
| **Tools** | `policy_rule_engine`, `sanctions_check`, `approval_matrix_lookup` |
| **Output** | `ComplianceResult` |

**Hybrid approach:** Deterministic rule engine for hard violations + LLM for ambiguous policy interpretation. LLM never overrides hard rule failures.

---

#### 5.2.8 Decision Agent

| Attribute | Value |
|---|---|
| **Model** | `deepseek-r1-distill-qwen-32b` |
| **Tools** | `cite_evidence`, `score_aggregator` |
| **Output** | `ProcurementRecommendation` |

**Output schema:**
```yaml
recommended_supplier_id: uuid
confidence: float                    # 0-1
overall_score: float
explanation: string
pros: string[]
cons: string[]
estimated_savings_usd: float
savings_vs_baseline_pct: float
score_breakdown:
  price: float
  finance: float
  risk: float
  compliance: float
  delivery: float
  warranty: float
citations: Citation[]
runner_up: SupplierComparison[]
requires_human_approval: true
approval_level_required: string      # from approval matrix
```

---

### 5.3 Model Selection Matrix

| Agent | Primary Model | Fallback | Rationale |
|---|---|---|---|
| Planning | `deepseek-r1-distill-qwen-32b` | `qwen2.5-32b-instruct` | Multi-step decomposition |
| Retrieval query reformulation | `qwen2.5-32b-instruct` | — | Fast, structured output |
| Negotiation personas | `qwen2.5-32b-instruct` | — | Creative but controlled |
| Finance/Risk | `deepseek-r1-distill-qwen-32b` | — | Numerical reasoning |
| Compliance | `llama-3.3-70b-instruct-fp8` | `qwen2.5-32b-instruct` | Policy nuance |
| Decision | `deepseek-r1-distill-qwen-32b` | — | Synthesis + explanation |
| VultronRetriever | `VultronRetrieverFlash-0.8B` | `Core-4.5B` for dense PDFs | Latency vs. accuracy |

---

## 6. State Management

### 6.1 `ProcurementState` (LangGraph TypedDict)

```python
class ProcurementState(TypedDict):
  # Identity
  workflow_id: str
  tenant_id: str
  created_by: str
  status: WorkflowStatus          # PENDING | PLANNING | RETRIEVING | NEGOTIATING | ...

  # Request
  request: ProcurementRequest

  # Planning
  plan: ProcurementPlan | None
  strategy: NegotiationStrategy | None

  # Retrieval (append-only per stage)
  retrieval_results: Annotated[list[RetrievalResult], operator.add]
  citations: Annotated[list[Citation], operator.add]

  # Negotiation
  negotiation: NegotiationState
  # NegotiationState:
  #   suppliers: list[SupplierRef]
  #   offers: dict[supplier_id, OfferHistory]
  #   round: int
  #   max_rounds: int
  #   events: list[NegotiationEvent]
  #   converged: bool

  # Evaluations
  finance_analysis: list[FinanceAnalysis] | None
  risk_analysis: list[RiskAnalysis] | None
  compliance_result: ComplianceResult | None

  # Decision & Approval
  recommendation: ProcurementRecommendation | None
  approval: ApprovalRecord | None

  # Observability
  agent_messages: Annotated[list[AgentMessage], operator.add]
  errors: Annotated[list[WorkflowError], operator.add]
  current_node: str
  timestamps: dict[str, datetime]
```

### 6.2 State Persistence Strategy

| Layer | Technology | Purpose |
|---|---|---|
| **Authoritative workflow state** | PostgreSQL via LangGraph checkpointer | Durability, resume, audit |
| **Hot negotiation cache** | Redis Hash `neg:{workflow_id}` | Sub-second agent coordination |
| **Event stream** | PostgreSQL `workflow_events` + Redis Pub/Sub | Dashboard live updates |
| **Document blobs** | Vultr Object Storage | PDFs, rendered page images |
| **Vector index** | Vultr Vector Store + optional Qdrant | Semantic recall |

### 6.3 Concurrency Model

- **API handlers:** async, non-blocking — enqueue workflow start
- **Graph executor:** ARQ worker with `asyncio.gather` for negotiation fan-out
- **Negotiation agents:** max `N_SUPPLIERS` parallel (default 4), semaphore-guarded LLM calls
- **Retrieval:** batched VultronRetriever calls (900KB body limit per batch)

**Security implication:** State contains retrieved document excerpts — RBAC enforced at API layer; tenant_id scoped queries.

---

## 7. Retrieval Architecture

### 7.1 Design Principle

> Retrieval is **workflow-driven**, not query-driven. Each graph node declares what evidence it needs; the Retrieval Agent executes stage-specific plans.

### 7.2 Hybrid Retrieval Pipeline

```
                    ┌─────────────────────────────────────┐
                    │         Retrieval Request           │
                    │  query + filters + stage + top_k    │
                    └─────────────────┬───────────────────┘
                                      ▼
              ┌───────────────────────────────────────────────┐
              │  Stage 1: Metadata + Structured Filter (PG)   │
              │  document_type, supplier_id, date_range, tier │
              └───────────────────────┬───────────────────────┘
                                      ▼
              ┌───────────────────────────────────────────────┐
              │  Stage 2: Coarse Recall                       │
              │  Vultr Vector Store search OR pgvector        │
              │  top_k = 50 candidates                        │
              └───────────────────────┬───────────────────────┘
                                      ▼
              ┌───────────────────────────────────────────────┐
              │  Stage 3: Visual Rerank (VultronRetriever)  │
              │  Render candidate PDF pages → JPEG            │
              │  POST /v1/rerank → top_n = 10                 │
              └───────────────────────┬───────────────────────┘
                                      ▼
              ┌───────────────────────────────────────────────┐
              │  Stage 4: Context Packaging                   │
              │  Chunk assembly + citation metadata           │
              └───────────────────────────────────────────────┘
```

### 7.3 Why Hybrid?

**VultronRetriever** reads pages visually — ideal for contracts with tables, approval matrices, invoice line items. It uses `/v1/rerank`, not embeddings on Serverless Inference.

**Alternatives:**
| Approach | Pros | Cons |
|---|---|---|
| Vultr Vector Store only | Simple, managed | Misses visual table structure |
| VultronRetriever only | Best PDF accuracy | O(n) per query; 1MB batch limits |
| **Hybrid (chosen)** | Recall at scale + visual precision | More pipeline complexity |
| Self-hosted vLLM + Qdrant | Best at 1000+ pages | Ops burden; use if demo corpus grows |

### 7.4 Document Ingestion

```
Source PDF/MD/JSON
    → Validate + virus scan (clamav optional)
    → Extract metadata (title, type, supplier, effective_date)
    → Text chunking (512 tokens, 64 overlap) → Vultr Vector Store item
    → PDF page render (110 DPI, JPEG Q80, max 1.3MP) → Object Storage
    → Store page manifest in document_pages table
    → Optional: pre-embed with VultronRetriever on GPU → Qdrant
```

### 7.5 Collection Strategy (Vultr Vector Store)

| Collection | Contents |
|---|---|
| `procurement_policies` | Procurement policy, budget rules |
| `supplier_contracts` | MSA, SOW, pricing schedules |
| `purchase_history` | Historical POs, summaries |
| `invoices` | Invoice text extracts |
| `negotiation_history` | Past negotiation summaries |
| `compliance` | Compliance manual, ESG, sanctions guidance |
| `risk_reports` | Supplier risk assessments |
| `supplier_profiles` | Supplier capability descriptions |

### 7.6 Citation Model

```yaml
citation_id: "cite_8f3a2b"
document_id: "doc_contract_dell_2024"
document_title: "Dell Enterprise MSA 2024"
document_type: CONTRACT
page_number: 12
section: "Section 4.2 — Warranty Terms"
relevance_score: 4.72
excerpt: "Standard warranty period of thirty-six (36) months..."
source_uri: "s3://procureswarm/contracts/dell_msa_2024.pdf"
retrieval_stage: COMPLIANCE
retrieved_at: "2026-07-04T10:15:00Z"
```

Every agent output that references enterprise facts MUST include `citation_ids[]`.

### 7.7 Retrieval Stages Mapped to Workflow

| Workflow Node | Retrieval Focus | Example Query |
|---|---|---|
| `retrieve_planning_context` | Policies, budget, preferred suppliers | "IT hardware procurement approval threshold" |
| `retrieve_negotiation_context` | Contracts, SLAs, past negotiations | "Dell Latitude volume discount history" |
| `retrieve_finance_context` | Invoices, TCO benchmarks | "Laptop fleet maintenance cost 2025" |
| `retrieve_risk_context` | Risk reports, delivery history | "Supplier B delivery delays Q4 2025" |
| `retrieve_compliance_context` | Regulations, approval matrix, ESG | "Tier 1 supplier requirement IT hardware" |

---

## 8. Database Schema

### 8.1 Entity-Relationship Overview

```mermaid
erDiagram
    TENANTS ||--o{ USERS : has
    TENANTS ||--o{ PROCUREMENT_REQUESTS : owns
    PROCUREMENT_REQUESTS ||--|| WORKFLOWS : triggers
    WORKFLOWS ||--o{ WORKFLOW_EVENTS : logs
    WORKFLOWS ||--o{ RETRIEVAL_RESULTS : produces
    WORKFLOWS ||--o{ NEGOTIATION_SESSIONS : contains
    NEGOTIATION_SESSIONS ||--o{ NEGOTIATION_OFFERS : has
    NEGOTIATION_SESSIONS ||--o{ NEGOTIATION_EVENTS : streams
    SUPPLIERS ||--o{ NEGOTIATION_OFFERS : submits
    DOCUMENTS ||--o{ DOCUMENT_PAGES : contains
    DOCUMENTS ||--o{ CITATIONS : referenced_by
    WORKFLOWS ||--o| RECOMMENDATIONS : yields
    RECOMMENDATIONS ||--o| APPROVALS : requires
    USERS ||--o{ AUDIT_LOGS : generates
```

### 8.2 Core Tables (PostgreSQL)

```sql
-- Extensions
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "vector";

-- Tenants & Users
CREATE TABLE tenants (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    name        TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE users (
    id            UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id     UUID NOT NULL REFERENCES tenants(id),
    email         TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('ADMIN','PROCUREMENT_MANAGER','BUYER','FINANCE','APPROVER','VIEWER')),
    is_active     BOOLEAN NOT NULL DEFAULT true,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Procurement Requests
CREATE TABLE procurement_requests (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    created_by      UUID NOT NULL REFERENCES users(id),
    title           TEXT NOT NULL,
    description     TEXT,
    category        TEXT NOT NULL,
    line_items      JSONB NOT NULL,          -- [{sku, qty, specs}]
    constraints     JSONB NOT NULL,          -- {budget, delivery, warranty, tier}
    status          TEXT NOT NULL DEFAULT 'DRAFT',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Workflows
CREATE TABLE workflows (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    request_id      UUID NOT NULL REFERENCES procurement_requests(id),
    status          TEXT NOT NULL,
    current_node    TEXT,
    plan            JSONB,
    strategy        JSONB,
    langgraph_thread_id TEXT NOT NULL UNIQUE,
    started_at      TIMESTAMPTZ,
    completed_at    TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE workflow_events (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    workflow_id     UUID NOT NULL REFERENCES workflows(id),
    event_type      TEXT NOT NULL,
    node_name       TEXT,
    payload         JSONB NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_workflow_events_wf ON workflow_events(workflow_id, created_at);

-- Documents
CREATE TABLE documents (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    title           TEXT NOT NULL,
    document_type   TEXT NOT NULL,
    supplier_id     UUID REFERENCES suppliers(id),
    storage_uri     TEXT NOT NULL,
    vultr_collection_id TEXT,
    vultr_item_id   TEXT,
    metadata        JSONB NOT NULL DEFAULT '{}',
    effective_date  DATE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE document_pages (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    document_id     UUID NOT NULL REFERENCES documents(id),
    page_number     INT NOT NULL,
    image_uri       TEXT NOT NULL,
    text_excerpt    TEXT,
    UNIQUE(document_id, page_number)
);

CREATE TABLE document_chunks (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    document_id     UUID NOT NULL REFERENCES documents(id),
    chunk_index     INT NOT NULL,
    content         TEXT NOT NULL,
    embedding       vector(1536),            -- if using pgvector fallback
    metadata        JSONB NOT NULL DEFAULT '{}'
);
CREATE INDEX idx_chunks_embedding ON document_chunks
    USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100);

-- Suppliers
CREATE TABLE suppliers (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    name            TEXT NOT NULL,
    tier            TEXT NOT NULL CHECK (tier IN ('TIER_1','TIER_2','TIER_3')),
    country_code    CHAR(2) NOT NULL,
    persona_config  JSONB NOT NULL,          -- negotiation agent parameters
    risk_baseline   JSONB NOT NULL DEFAULT '{}',
    is_preferred    BOOLEAN NOT NULL DEFAULT false,
    is_active       BOOLEAN NOT NULL DEFAULT true
);

-- Retrieval Results
CREATE TABLE retrieval_results (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    workflow_id     UUID NOT NULL REFERENCES workflows(id),
    stage           TEXT NOT NULL,
    query           TEXT NOT NULL,
    results         JSONB NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Negotiation
CREATE TABLE negotiation_sessions (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    workflow_id     UUID NOT NULL REFERENCES workflows(id),
    status          TEXT NOT NULL,
    max_rounds      INT NOT NULL DEFAULT 5,
    current_round   INT NOT NULL DEFAULT 0,
    started_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at        TIMESTAMPTZ
);

CREATE TABLE negotiation_offers (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    session_id      UUID NOT NULL REFERENCES negotiation_sessions(id),
    supplier_id     UUID NOT NULL REFERENCES suppliers(id),
    round           INT NOT NULL,
    unit_price_usd  NUMERIC(12,2) NOT NULL,
    total_price_usd NUMERIC(14,2) NOT NULL,
    warranty_years  INT,
    delivery_days   INT,
    payment_terms   TEXT,
    shipping_cost   NUMERIC(12,2),
    extras          JSONB NOT NULL DEFAULT '{}',
    is_final        BOOLEAN NOT NULL DEFAULT false,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE negotiation_events (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    session_id      UUID NOT NULL REFERENCES negotiation_sessions(id),
    supplier_id     UUID,
    event_type      TEXT NOT NULL,
    message         TEXT NOT NULL,
    payload         JSONB,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Recommendations & Approvals
CREATE TABLE recommendations (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    workflow_id     UUID NOT NULL REFERENCES workflows(id) UNIQUE,
    supplier_id     UUID NOT NULL REFERENCES suppliers(id),
    confidence      NUMERIC(4,3) NOT NULL,
    overall_score   NUMERIC(6,2) NOT NULL,
    explanation     TEXT NOT NULL,
    pros            JSONB NOT NULL,
    cons            JSONB NOT NULL,
    savings_usd     NUMERIC(14,2),
    score_breakdown JSONB NOT NULL,
    citations       JSONB NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE approvals (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    recommendation_id UUID NOT NULL REFERENCES recommendations(id),
    approver_id     UUID NOT NULL REFERENCES users(id),
    decision        TEXT NOT NULL CHECK (decision IN ('APPROVED','REJECTED','RENEGOTIATE')),
    comments        TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Audit
CREATE TABLE audit_logs (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       UUID NOT NULL,
    user_id         UUID,
    action          TEXT NOT NULL,
    resource_type     TEXT NOT NULL,
    resource_id     UUID,
    metadata        JSONB,
    ip_address      INET,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_audit_tenant_time ON audit_logs(tenant_id, created_at DESC);
```

### 8.3 LangGraph Checkpoint Tables

Use `langgraph-checkpoint-postgres` migrations — separate `checkpoints`, `checkpoint_blobs`, `checkpoint_writes` tables managed by library.

---

## 9. API Specification

**Base URL:** `https://api.procureswarm.example/v1`  
**Auth:** `Authorization: Bearer <JWT>`  
**Content-Type:** `application/json`  
**OpenAPI:** Auto-generated at `/docs` and `/openapi.json`

### 9.1 Endpoints

#### Procurement

| Method | Path | Description |
|---|---|---|
| `POST` | `/procurement/request` | Submit new procurement request, start workflow |
| `GET` | `/procurement/request/{id}` | Get request details |
| `GET` | `/procurement/requests` | List requests (paginated, filterable) |

#### Workflow

| Method | Path | Description |
|---|---|---|
| `GET` | `/workflow/{id}` | Full workflow state snapshot |
| `GET` | `/workflow/{id}/events` | SSE or paginated event stream |
| `GET` | `/workflow/{id}/graph` | Nodes + edges + current position |
| `WS` | `/workflow/{id}/stream` | Live workflow updates |

#### Agents & Analysis

| Method | Path | Description |
|---|---|---|
| `GET` | `/workflow/{id}/planning` | Planning agent output |
| `GET` | `/workflow/{id}/retrieval` | All retrieval stages + citations |
| `GET` | `/workflow/{id}/negotiation` | Offers, rounds, transcript |
| `GET` | `/workflow/{id}/finance` | Finance analysis |
| `GET` | `/workflow/{id}/risk` | Risk analysis |
| `GET` | `/workflow/{id}/compliance` | Compliance result |

#### Decision & Approval

| Method | Path | Description |
|---|---|---|
| `GET` | `/recommendation/{workflow_id}` | Final recommendation |
| `POST` | `/approval` | Submit approval decision |
| `POST` | `/renegotiate` | Trigger renegotiation loop |

#### Reference Data

| Method | Path | Description |
|---|---|---|
| `GET` | `/documents` | List documents (filter by type, supplier) |
| `GET` | `/documents/{id}` | Document metadata + download URL |
| `GET` | `/suppliers` | List suppliers |
| `GET` | `/suppliers/{id}` | Supplier profile |
| `GET` | `/history` | Historical procurement outcomes |

#### Admin

| Method | Path | Description |
|---|---|---|
| `POST` | `/admin/documents/ingest` | Trigger document ingestion |
| `GET` | `/health` | Health check |
| `GET` | `/metrics` | Prometheus metrics (internal) |

### 9.2 Key Request/Response Schemas

#### `POST /procurement/request`

```json
{
  "title": "100x Dell Latitude 7450 Laptops",
  "description": "Engineering team refresh Q3 2026",
  "category": "IT_HARDWARE",
  "line_items": [
    {
      "description": "Dell Latitude 7450, i7, 32GB RAM, 512GB SSD",
      "quantity": 100,
      "unit_of_measure": "EA"
    }
  ],
  "constraints": {
    "budget_usd": 90000,
    "delivery_days_max": 21,
    "warranty_years_min": 3,
    "preferred_supplier_tier": "TIER_1"
  }
}
```

**Response `202 Accepted`:**
```json
{
  "request_id": "uuid",
  "workflow_id": "uuid",
  "status": "PLANNING",
  "stream_url": "/v1/workflow/{id}/stream"
}
```

#### `POST /approval`

```json
{
  "workflow_id": "uuid",
  "decision": "APPROVED",
  "comments": "Proceed with Supplier B. Finance verified."
}
```

#### `GET /recommendation/{workflow_id}`

```json
{
  "workflow_id": "uuid",
  "recommended_supplier": {
    "id": "uuid",
    "name": "TechSupply Global"
  },
  "confidence": 0.87,
  "overall_score": 91.2,
  "explanation": "...",
  "pros": ["..."],
  "cons": ["..."],
  "estimated_savings_usd": 4200,
  "score_breakdown": {
    "price": 28,
    "finance": 18,
    "risk": 15,
    "compliance": 20,
    "delivery": 10,
    "warranty": 9
  },
  "citations": [
    {
      "citation_id": "cite_8f3a2b",
      "document_title": "Procurement Policy v3.2",
      "page_number": 14,
      "excerpt": "..."
    }
  ],
  "requires_approval_level": "DIRECTOR"
}
```

### 9.3 Error Model

```json
{
  "error": {
    "code": "COMPLIANCE_VIOLATION",
    "message": "Recommended supplier not on Tier 1 preferred list",
    "details": {},
    "request_id": "trace-uuid"
  }
}
```

---

## 10. Folder Structure

```
ProcureSwarm/
├── docs/
│   ├── ARCHITECTURE.md              # This document
│   ├── API.md
│   ├── AGENT_PROMPTS.md
│   └── DEMO_SCRIPT.md
├── backend/
│   ├── pyproject.toml
│   ├── alembic/                     # DB migrations
│   ├── src/
│   │   └── procureswarm/
│   │       ├── main.py              # FastAPI app entry
│   │       ├── config.py            # Pydantic Settings
│   │       ├── api/
│   │       │   ├── routes/
│   │       │   │   ├── procurement.py
│   │       │   │   ├── workflow.py
│   │       │   │   ├── approval.py
│   │       │   │   ├── documents.py
│   │       │   │   └── suppliers.py
│   │       │   ├── deps.py          # DI, auth
│   │       │   └── websocket.py
│   │       ├── domain/
│   │       │   ├── models/          # Pydantic domain models
│   │       │   ├── enums.py
│   │       │   └── exceptions.py
│   │       ├── agents/
│   │       │   ├── base.py
│   │       │   ├── director.py
│   │       │   ├── planning.py
│   │       │   ├── retrieval.py
│   │       │   ├── negotiation/
│   │       │   │   ├── agent.py
│   │       │   │   ├── persona.py
│   │       │   │   └── intelligence_bus.py
│   │       │   ├── finance.py
│   │       │   ├── risk.py
│   │       │   ├── compliance.py
│   │       │   └── decision.py
│   │       ├── prompts/             # Jinja2 prompt templates
│   │       ├── graph/
│   │       │   ├── state.py
│   │       │   ├── nodes.py
│   │       │   ├── edges.py
│   │       │   ├── negotiation_subgraph.py
│   │       │   └── workflow.py      # LangGraph compile
│   │       ├── tools/
│   │       │   ├── registry.py
│   │       │   ├── vector_search.py
│   │       │   ├── vultron_rerank.py
│   │       │   ├── tco_calculator.py
│   │       │   ├── policy_checker.py
│   │       │   └── ...
│   │       ├── retrieval/
│   │       │   ├── pipeline.py
│   │       │   ├── ingestion.py
│   │       │   └── citation.py
│   │       ├── integrations/
│   │       │   └── vultr/
│   │       │       ├── inference_client.py
│   │       │       ├── vector_store_client.py
│   │       │       └── vultron_retriever.py
│   │       ├── db/
│   │       │   ├── session.py
│   │       │   ├── models.py        # SQLAlchemy ORM
│   │       │   └── repositories/
│   │       ├── workers/
│   │       │   ├── arq_worker.py
│   │       │   └── tasks.py
│   │       ├── security/
│   │       │   ├── auth.py
│   │       │   ├── rbac.py
│   │       │   └── audit.py
│   │       └── observability/
│   │           ├── logging.py
│   │           ├── tracing.py
│   │           └── metrics.py
│   └── tests/
│       ├── unit/
│       ├── integration/
│       ├── agents/
│       └── e2e/
├── frontend/
│   ├── package.json
│   ├── src/
│   │   ├── app/
│   │   ├── components/
│   │   │   ├── dashboard/
│   │   │   ├── workflow-graph/
│   │   │   ├── negotiation/
│   │   │   ├── citations/
│   │   │   └── approval/
│   │   ├── hooks/
│   │   ├── services/api.ts
│   │   └── stores/
│   └── public/
├── data/
│   ├── documents/                   # Source enterprise docs
│   │   ├── policies/
│   │   ├── contracts/
│   │   ├── invoices/
│   │   ├── compliance/
│   │   ├── risk/
│   │   └── suppliers/
│   ├── seed/
│   │   ├── suppliers.json
│   │   └── demo_scenarios.json
│   └── scripts/
│       └── ingest_all.py
├── infra/
│   ├── docker/
│   │   ├── Dockerfile.api
│   │   ├── Dockerfile.worker
│   │   └── docker-compose.yml
│   ├── terraform/                   # Vultr deployment
│   └── k8s/                         # Optional K8s manifests
├── .env.example
├── Makefile
└── README.md
```

---

## 11. Technology Stack

| Layer | Technology | Justification | Alternatives Considered |
|---|---|---|---|
| **API** | FastAPI + Uvicorn | Async-native, OpenAPI, Python agent ecosystem | Django (heavier), Node (weaker ML tooling) |
| **Orchestration** | LangGraph | Graph state, interrupts, parallel Send, checkpointing | CrewAI, Temporal, raw asyncio |
| **LLM** | Vultr Serverless Inference | Hackathon requirement; OpenAI-compatible | — |
| **Retrieval** | Vultr Vector Store + VultronRetriever | Managed + visual PDF ranking | Pinecone, self-hosted only |
| **Database** | PostgreSQL 16 + pgvector | ACID, relational procurement data, vectors | Mongo (weak transactions) |
| **Cache/Bus** | Redis 7 | Pub/Sub for negotiation, session cache | NATS, RabbitMQ |
| **Object Storage** | Vultr Object Storage | Co-located with compute; S3-compatible | MinIO local dev |
| **Vector DB (optional)** | Qdrant | VultronRetriever MaxSim native support at scale | pgvector only for v1 |
| **Workers** | ARQ | Lightweight async Redis queue | Celery (heavier), Dramatiq |
| **Frontend** | React 19 + TypeScript + Vite | Component ecosystem, WS support | Next.js (SSR not needed) |
| **UI** | Tailwind + shadcn/ui | Enterprise dashboard aesthetic | MUI |
| **Graph Viz** | React Flow | Live workflow graph | D3 raw |
| **Auth** | JWT + bcrypt | Standard enterprise pattern | OAuth2/OIDC v2 |
| **Migrations** | Alembic | SQLAlchemy standard | — |
| **Observability** | OpenTelemetry + Prometheus + structlog | Industry standard | Datadog (cost) |
| **Testing** | pytest + httpx + pytest-asyncio | Async test support | — |
| **IaC** | Terraform (Vultr provider) | Reproducible infra | Pulumi |

---

## 12. Deployment on Vultr

### 12.1 Target Topology

```mermaid
flowchart TB
    subgraph Internet
        USER[Users / Judges]
    end

    subgraph Vultr["Vultr Cloud Region (e.g., NJ/EWR)"]
        LB[Vultr Load Balancer]
        
        subgraph Compute["Vultr Compute Instances"]
            API1[API Server 1<br/>c2-guest]
            API2[API Server 2<br/>c2-guest]
            WK1[Worker 1<br/>c4-guest]
            WK2[Worker 2<br/>c4-guest]
        end

        subgraph Managed["Managed Services"]
            PG[(Vultr Managed PostgreSQL)]
            REDIS[(Vultr Managed Redis)]
            OBJ[Vultr Object Storage]
        end

        subgraph Inference["Vultr Serverless Inference"]
            LLM[Chat + RAG + Rerank]
            VSTORE[Vector Store]
        end

        subgraph Optional["Optional — Large Corpus"]
            GPU[Vultr GPU Instance<br/>vLLM + VultronRetriever]
            QD[(Qdrant on K8s)]
        end
    end

    USER --> LB
    LB --> API1 & API2
    API1 & API2 --> PG & REDIS & OBJ
    WK1 & WK2 --> PG & REDIS & OBJ
    API1 & API2 & WK1 & WK2 --> LLM & VSTORE
    WK1 & WK2 -.-> GPU & QD
```

### 12.2 Environment Sizing (Demo / Hackathon)

| Component | Size | Notes |
|---|---|---|
| API × 2 | 2 vCPU / 4GB | Stateless, behind LB |
| Worker × 2 | 4 vCPU / 8GB | Negotiation parallelism |
| PostgreSQL | 2 vCPU / 4GB / 50GB | + pgvector |
| Redis | 1GB | Pub/Sub + ARQ |
| Object Storage | 10GB | PDFs + page images |
| Serverless Inference | Pay-per-token | Primary LLM + rerank |

### 12.3 Scaling Path (Post-Hackathon)

| Concern | Strategy |
|---|---|
| **Horizontal API scaling** | Add instances behind LB; stateless |
| **Agent concurrency** | Scale worker pool; partition by `workflow_id` |
| **LLM rate limits** | Request queue + exponential backoff; model routing |
| **Vector search** | Shard collections by `document_type`; cache hot queries |
| **VultronRetriever latency** | Pre-render pages; batch rerank; GPU index for >500 pages |
| **Database** | Read replicas for dashboard; write master for workflow |
| **Multi-region** | Object Storage replication; inference region affinity |

### 12.4 CI/CD

```
GitHub Push → GitHub Actions
    → lint (ruff, mypy)
    → unit tests
    → build Docker images
    → push to Vultr Container Registry
    → deploy via Terraform / docker-compose pull on instances
```

---

## 13. Security Model

### 13.1 Authentication & Authorization

| Mechanism | Implementation |
|---|---|
| **Authentication** | JWT (access 15m, refresh 7d), bcrypt password hashing |
| **RBAC** | Roles: ADMIN, PROCUREMENT_MANAGER, BUYER, FINANCE, APPROVER, VIEWER |
| **Tenant isolation** | `tenant_id` on all queries; row-level security (PostgreSQL RLS) |
| **API scopes** | `/approval` requires APPROVER+; `/admin/*` requires ADMIN |

### 13.2 Data Protection

| Asset | Protection |
|---|---|
| **Secrets** | Vultr environment variables / HashiCorp Vault pattern; never in repo |
| **Documents at rest** | AES-256 (Object Storage server-side encryption) |
| **Documents in transit** | TLS 1.3 |
| **PII in logs** | Redaction middleware |
| **Prompts** | Never exposed via API; stored server-side only |

### 13.3 Agent Security

- **Tool allowlists** per agent — negotiation agents cannot call `policy_rule_engine`
- **Input validation** — Pydantic on all API and tool inputs
- **Output validation** — JSON schema enforcement on agent responses
- **Retrieval scope** — tenant_id + document ACL filters on every search
- **Prompt injection mitigation** — retrieved content wrapped in `<untrusted_context>` tags; system prompts instruct distrust

### 13.4 Audit

All actions logged to `audit_logs`: request creation, approval, document access, admin operations. Agent decisions logged with `workflow_events` (no raw prompts in client-visible events).

---

## 14. Observability

### 14.1 Three Pillars

| Pillar | Implementation |
|---|---|
| **Logs** | `structlog` JSON → stdout → Loki/CloudWatch |
| **Metrics** | Prometheus: `agent_latency_seconds`, `retrieval_stage_duration`, `negotiation_rounds`, `llm_tokens_total`, `workflow_completion_total` |
| **Traces** | OpenTelemetry → Tempo/Jaeger; span per agent node |

### 14.2 Agent Execution Logs

```json
{
  "workflow_id": "uuid",
  "agent": "negotiation",
  "supplier_id": "uuid",
  "round": 3,
  "model": "qwen2.5-32b-instruct",
  "latency_ms": 2340,
  "tokens_in": 1820,
  "tokens_out": 456,
  "tools_called": ["publish_offer"],
  "status": "success"
}
```

### 14.3 Dashboards (Grafana)

- Workflow funnel: started → planning → negotiating → approved
- P95 latency per agent
- Retrieval hit rate / citation count
- LLM cost estimate per workflow

---

## 15. Testing Strategy

### 15.1 Test Pyramid

| Level | Scope | Tools |
|---|---|---|
| **Unit** | Tools, scoring functions, parsers, state reducers | pytest |
| **Agent** | Single agent with mocked LLM (fixed responses) | pytest + VCR |
| **Integration** | Retrieval pipeline, DB repos, Vultr client (sandbox) | pytest + httpx |
| **Graph** | LangGraph node transitions with checkpoint | pytest |
| **E2E** | Full laptop demo scenario | pytest + Playwright |
| **Load** | 10 concurrent workflows | locust |
| **Retrieval eval** | Precision@5 on labeled query set | custom script |

### 15.2 Critical Test Cases

1. Planning produces ≥5 retrieval stages for laptop request
2. Retrieval returns citations with valid `document_id`
3. Negotiation: 4 agents complete 3 rounds; offers improve monotonically (price)
4. Shared intelligence: Supplier B reacts to Supplier A price signal
5. Compliance hard-fails non-Tier-1 when policy requires Tier-1
6. Decision includes ≥3 citations
7. HITL interrupt resumes correctly on approval
8. Renegotiate loops back to negotiation with decremented budget of rounds

### 15.3 Prompt Testing

- Golden-file comparison for planning output schema
- LLM-as-judge for negotiation realism (offline eval)
- Regression suite on compliance rule engine (deterministic)

---

## 16. Implementation Roadmap

### Milestone 0: Foundation (Days 1–2)
**Why:** Establish contracts before agent complexity.  
**Dependencies:** None.  
**Output:** Repo scaffold, config, DB migrations, Vultr client, health endpoint.  
**Tests:** Unit tests for config, DB connection, Vultr auth.

### Milestone 1: Document Corpus + Ingestion (Days 2–4)
**Why:** No retrieval without grounded documents — hackathon judges will verify.  
**Dependencies:** M0.  
**Output:** 30+ realistic enterprise documents, ingestion pipeline, Vultr Vector Store populated, page images in Object Storage.  
**Tests:** Ingestion integration; sample rerank query returns relevant contract page.

### Milestone 2: Retrieval Agent + Pipeline (Days 4–5)
**Why:** Multi-stage retrieval is a core judge requirement.  
**Dependencies:** M1.  
**Output:** Hybrid pipeline, citation model, `GET /workflow/{id}/retrieval`.  
**Tests:** Retrieval eval Precision@5; citation integrity.

### Milestone 3: LangGraph Skeleton + Planning (Days 5–7)
**Why:** Workflow spine before parallel negotiation.  
**Dependencies:** M2.  
**Output:** `ProcurementState`, graph through planning → retrieval → strategy, checkpointing.  
**Tests:** Graph transition tests; planning schema validation.

### Milestone 4: Negotiation Swarm + Intelligence Bus (Days 7–10)
**Why:** Heart of demo — parallel agents with shared learning.  
**Dependencies:** M3.  
**Output:** 4 supplier personas, parallel subgraph, Redis bus, negotiation transcript API.  
**Tests:** Parallel agent tests; competitive reaction test.

### Milestone 5: Finance + Risk + Compliance Agents (Days 10–12)
**Why:** Enterprise evaluation lens.  
**Dependencies:** M4.  
**Output:** Scoring agents with tools, stage-specific retrieval hooks.  
**Tests:** Deterministic compliance rules; TCO calculator golden values.

### Milestone 6: Decision Agent + HITL (Days 12–13)
**Why:** Explainable recommendation + human gate.  
**Dependencies:** M5.  
**Output:** Recommendation API, approval interrupt, renegotiate loop.  
**Tests:** E2E through approval; citation requirement enforced.

### Milestone 7: Dashboard (Days 13–16)
**Why:** Judges experience UI, not curl.  
**Dependencies:** M6, WebSocket events from M3+.  
**Output:** Live workflow graph, negotiation feed, citation panel, approval UI.  
**Tests:** Playwright E2E demo script.

### Milestone 8: Security + Observability + Polish (Days 16–18)
**Why:** Enterprise credibility.  
**Dependencies:** M7.  
**Output:** JWT auth, RBAC, audit logs, metrics, demo script, final report generation.  
**Tests:** Auth integration; load smoke test.

### Milestone 9: Demo Hardening (Days 18–20)
**Why:** Hackathon reliability.  
**Dependencies:** All.  
**Output:** Cached fallback for LLM failures, rehearsed demo, README.  
**Tests:** Full demo run 3× without failure.

---

## 17. Open Questions and Assumptions

### 17.1 Open Questions

| # | Question | Impact | Proposed Default |
|---|---|---|---|
| Q1 | Vultr Serverless Inference rate limits for demo? | Negotiation parallelism | Cap 4 suppliers × 5 rounds; semaphore=8 |
| Q2 | Is `kimi-k2-instruct` available for RAG tool calling? | Retrieval agent design | Use standard chat completions + local tool loop |
| Q3 | GPU budget for self-hosted VultronRetriever index? | Corpus size ceiling | Start serverless rerank; add GPU if >200 pages |
| Q4 | Single demo tenant or multi-tenant demo? | RBAC complexity | Single tenant, RBAC scaffolded |
| Q5 | Real-time dashboard latency target? | WS event granularity | 500ms batch flush |
| Q6 | Report output format? | M8 scope | PDF via WeasyPrint + JSON |

### 17.2 Assumptions

1. Vultr API key with access to chat, vector store, and `/v1/rerank` endpoints.
2. Demo corpus ≤ 150 PDF pages (within serverless rerank batch strategy).
3. Suppliers are simulated personas, not external APIs.
4. Currency is USD-only for v1.
5. Single Vultr region deployment acceptable for hackathon.
6. Judges evaluate via live demo + architecture explanation.
7. `deepseek-r1-distill-qwen-32b` supports tool calling via standard chat completions endpoint.
8. Team has 2–3 engineers for 20-day roadmap.

---

## 18. Required Assets and External Services

### 18.1 External Services

| Service | Purpose | Required Before |
|---|---|---|
| Vultr Serverless Inference API key | LLM + RAG + VultronRetriever | M0 |
| Vultr Vector Store collections | Coarse retrieval | M1 |
| Vultr Object Storage bucket | PDF + page images | M1 |
| Vultr Compute instances | API + workers | M7 |
| Vultr Managed PostgreSQL | Primary DB | M0 |
| Vultr Managed Redis | Bus + queue | M4 |
| GitHub repository | Source control | M0 |
| Domain + TLS cert (optional) | Demo URL | M8 |

### 18.2 Enterprise Document Corpus (Minimum)

| Document | Format | Count | Content |
|---|---|---|---|
| Corporate Procurement Policy | PDF | 1 | Approval thresholds, tier rules, competitive bidding |
| IT Hardware Procurement Addendum | PDF | 1 | Laptop standards, warranty minimums |
| Budget Allocation FY2026 | PDF/JSON | 1 | Department budgets |
| Approval Matrix | PDF | 1 | Visual table — ideal for VultronRetriever |
| Preferred Supplier List | JSON + PDF | 1 | Tier 1/2/3 classifications |
| Supplier MSA — Dell | PDF | 1 | Pricing schedule, warranty terms |
| Supplier MSA — Lenovo | PDF | 1 | |
| Supplier MSA — HP | PDF | 1 | |
| Supplier MSA — TechSupply Global | PDF | 1 | |
| SLA — Delivery Standards | PDF | 1 | Lead times, penalties |
| Purchase History 2024–2025 | JSON + PDF | 1 | Past laptop purchases |
| Invoices (sample) | PDF | 3 | Visual line items |
| Negotiation Transcripts | MD | 4 | Past negotiation patterns |
| Supplier Risk Reports | PDF | 4 | One per supplier |
| Compliance Manual | PDF | 1 | ESG, sanctions, gifting |
| Sanctions Screening Guide | PDF | 1 | |
| Warranty Policy | PDF | 1 | |
| ESG Supplier Requirements | PDF | 1 | |
| Finance TCO Guidelines | PDF | 1 | |

### 18.3 Seed Data

| Asset | Description |
|---|---|
| `suppliers.json` | 4+ suppliers with persona_config |
| `demo_scenarios.json` | Laptop, server, office supplies scenarios |
| `policy_rules.json` | Deterministic compliance rules |
| `exchange_rates.json` | Static rates for currency tool |
| `shipping_zones.json` | Shipping estimator data |

### 18.4 Prompt Assets

| File | Agent |
|---|---|
| `director_system.j2` | Procurement Director |
| `planning_system.j2` | Planning Agent |
| `retrieval_system.j2` | Retrieval Agent |
| `negotiation_supplier.j2` | Negotiation Agent (parameterized) |
| `finance_system.j2` | Finance Agent |
| `risk_system.j2` | Risk Agent |
| `compliance_system.j2` | Compliance Agent |
| `decision_system.j2` | Decision Agent |

### 18.5 Design Assets

- ProcureSwarm logo
- Dashboard color system (enterprise navy/slate palette)
- Workflow node icons per agent type

---

## 19. Critical Architecture Review

### 19.1 Strengths

1. **Clear judge alignment** — Multi-stage retrieval and parallel negotiation are first-class, not bolted on.
2. **VultronRetriever used correctly** — Visual reranking on PDF pages exploits Vultr's differentiated capability vs. generic embedding RAG.
3. **Explainability by design** — Citation model, agent message bus, and structured recommendation schema.
4. **HITL via LangGraph interrupts** — Demonstrates enterprise control, not full autonomy.
5. **Modular agents** — Independent testing, model routing, and scaling.

### 19.2 Weaknesses & Risks

| Risk | Severity | Mitigation |
|---|---|---|
| **VultronRetriever latency at scale** | HIGH | Cap corpus size; batch pages; pre-render; optional GPU index |
| **LLM non-determinism in negotiation** | HIGH | Schema validation, max rounds, fallback scripted offers on failure |
| **Shared intelligence gaming** | MEDIUM | Redact exact competitor terms; broadcast signals not raw offers |
| **Cost explosion (4 suppliers × 5 rounds × 8 agents)** | HIGH | Model tiering; cache retrieval results per stage; semaphore |
| **Compliance LLM hallucination** | CRITICAL | Hybrid deterministic rule engine; LLM cannot override hard fails |
| **LangGraph complexity** | MEDIUM | Start linear graph; add parallel negotiation in M4 |
| **Demo failure on network** | HIGH | Partial cache of last successful run; offline fallback mode |
| **20-day roadmap aggression** | HIGH | Cut optional Qdrant/GPU; focus single golden demo path |
| **Vultr RAG tool calling limited to kimi-k2** | MEDIUM | Implement manual tool loop with standard chat completions |
| **Checkpoint DB growth** | LOW | TTL on old workflows; archive to cold storage |

### 19.3 Suggested Improvements (Pre-Implementation)

1. **Add a `SimulationMode` flag** — Deterministic supplier responses for rehearsed demos, LLM mode for judges who want live AI.
2. **Introduce `EvidenceBundle` type** — Immutable retrieval snapshot per stage; agents reference bundle ID rather than re-fetching inconsistently.
3. **Weighted scoring config** — `scoring_weights.yaml` per category (IT hardware weights delivery differently than services).
4. **Negotiation convergence detector** — Stop early when price spread < 2% and all compliance checks pass — saves tokens.
5. **Pre-compute VultronRetriever page manifests at ingestion** — Avoid runtime PDF rendering latency during demo.
6. **Separate read API from write/workflow API** — Allows scaling dashboard polling independently.
7. **Add `workflow_version`** — Graph definition versioning for safe upgrades mid-hackathon.

### 19.4 Architecture Decision Records (Summary)

| ADR | Decision | Status |
|---|---|---|
| ADR-001 | LangGraph over CrewAI | Accepted |
| ADR-002 | Hybrid retrieval (Vector Store + VultronRetriever) | Accepted |
| ADR-003 | Redis Pub/Sub for negotiation intelligence | Accepted |
| ADR-004 | ARQ over Celery for workers | Proposed |
| ADR-005 | React SPA over Next.js | Accepted |
| ADR-006 | Deterministic compliance rules + LLM interpretation | Accepted |
| ADR-007 | Vultr-only inference (no OpenAI) | Accepted (requirement) |

---

## Appendix A: Tool Registry

| Tool | Agent(s) | Description |
|---|---|---|
| `vector_search` | Retrieval | Vultr Vector Store / pgvector query |
| `vultron_rerank` | Retrieval | `/v1/rerank` on page images |
| `document_fetch` | Retrieval | Fetch chunk + page image URI |
| `metadata_filter` | Retrieval | PG structured filter |
| `policy_search` | Planning, Compliance | Shorthand policy retrieval |
| `supplier_lookup` | Planning, Risk | Supplier DB query |
| `publish_offer` | Negotiation | Publish to intelligence bus |
| `read_competitive_intelligence` | Negotiation | Subscribe to redacted signals |
| `tco_calculator` | Finance | Total cost of ownership |
| `currency_converter` | Finance | FX conversion |
| `budget_checker` | Finance | Budget variance |
| `invoice_search` | Finance | Retrieval shortcut |
| `risk_scorer` | Risk | Composite risk score |
| `country_risk_lookup` | Risk | Country risk table |
| `policy_rule_engine` | Compliance | Deterministic rules |
| `sanctions_check` | Compliance | Sanctions list check |
| `approval_matrix_lookup` | Compliance | Required approval level |
| `cite_evidence` | Decision | Attach citations to claims |
| `score_aggregator` | Decision | Weighted score computation |
| `shipping_estimator` | Finance, Negotiation | Shipping cost estimate |
| `warranty_calculator` | Finance | Extended warranty pricing |
| `delivery_estimator` | Negotiation | Lead time feasibility |

---

## Appendix B: Demo Script Outline

1. **Submit request:** 100 Dell Latitude laptops, $90K, 3 weeks, 3-year warranty, Tier 1.
2. **Dashboard:** Planning node lights up → retrieval stages appear sequentially with document counts.
3. **Negotiation:** 4 supplier cards activate; live transcript shows competitive reactions.
4. **Highlight:** "Supplier B dropped price after learning competitor at $850."
5. **Evaluation:** Finance/Risk/Compliance panels populate with scores + citations.
6. **Decision:** Recommendation with 87% confidence, $4,200 savings, 5 citations.
7. **Approval:** Approver clicks Approve → report generates.

---

*End of Architecture Document v1.0*
