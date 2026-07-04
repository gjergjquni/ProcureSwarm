# n8n Supplier Agent Integration

ProcureSwarm runs a **negotiation swarm** of 4 internal buyer agents. Each buyer agent talks to one **external n8n supplier agent** via webhook. Buyer agents stay inside ProcureSwarm (Vultr LLM). Only the supplier side lives in n8n.

## Architecture

```
ProcureSwarm swarm (internal)              n8n (external supplier agents)
─────────────────────────────              ────────────────────────────────
Buyer Agent A  ──POST buyer message──►     /webhook/dell          (Dell Technologies)
Buyer Agent B  ──POST buyer message──►     /webhook/lenovo        (Lenovo Enterprise)
Buyer Agent C  ──POST buyer message──►     /webhook/hp            (HP Business Solutions)
Buyer Agent D  ──POST buyer message──►     /webhook/apple            (Apple Inc.)

        ▲                                           │
        └──────── JSON supplier reply ◄─────────────┘

Redis blackboard — all 4 buyer agents read competitor bids each round
```

## `.env` (your instance)

```env
N8N_WEBHOOK_DELL=https://jetakrasniqi.app.n8n.cloud/webhook/dell
N8N_WEBHOOK_LENOVO=https://jetakrasniqi.app.n8n.cloud/webhook/lenovo
N8N_WEBHOOK_HP=https://jetakrasniqi.app.n8n.cloud/webhook/hp
N8N_WEBHOOK_APPLE=https://jetakrasniqi.app.n8n.cloud/webhook/apple
```

Restart backend — URLs sync to DB automatically (existing TechSupply rows rename to Apple Inc.).

## n8n: one workflow per supplier (4 total)

Each workflow:

```
Webhook (POST) → AI Agent → Respond to Webhook (JSON)
```

| Supplier | Webhook path | Negotiation style |
|----------|--------------|-------------------|
| Dell Technologies | `dell` | Price leader |
| Lenovo Enterprise | `lenovo` | Value add |
| HP Business Solutions | `hp` | Aggressive |
| Apple Inc. | `apple` | Value add (premium fleet) |

## What n8n must return

```json
{
  "message": "Thank you — we can improve versus the board leader.",
  "strategy": "UNDERCUT",
  "price_aggressiveness": 0.75,
  "match_competitor": true,
  "add_value": true,
  "extend_terms": false,
  "warranty_years": 3,
  "internal_rationale": "Competitor visible on blackboard",
  "concessions": ["AppleCare bundle", "deployment support"],
  "agent_name": "Apple n8n Agent"
}
```

ProcureSwarm computes unit prices from strategy flags — do not treat LLM dollar amounts as authoritative.

## Demo

1. `docker compose up -d redis`
2. `scripts\run.bat`
3. UI → industry preset → **Start Demo**
4. **Negotiation** + **Supplier Channels** tabs
