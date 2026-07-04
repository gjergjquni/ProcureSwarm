import time

import httpx

payload = {
    "title": "100x Dell Latitude 7450",
    "category": "IT_HARDWARE",
    "line_items": [{"description": "Dell Latitude 7450", "quantity": 100, "unit_of_measure": "EA"}],
    "constraints": {
        "budget_usd": 90000,
        "delivery_days_max": 21,
        "warranty_years_min": 3,
        "preferred_supplier_tier": "TIER_1",
    },
}

r = httpx.get("http://localhost:8000/health", timeout=10)
print("health", r.json())

r = httpx.get("http://localhost:8000/v1/suppliers", timeout=10)
print("suppliers", len(r.json()))

r = httpx.post("http://localhost:8000/v1/procurement/request", json=payload, timeout=30)
print("create", r.status_code, r.json())
wf = r.json()["workflow_id"]

for i in range(40):
    time.sleep(1)
    w = httpx.get(f"http://localhost:8000/v1/workflow/{wf}", timeout=10).json()
    print(f"poll {i}: {w['status']} node={w.get('current_node')}")
    if w["status"] in ("AWAITING_APPROVAL", "COMPLETED", "FAILED"):
        break

rec = httpx.get(f"http://localhost:8000/v1/recommendation/{wf}", timeout=10)
print("rec status", rec.status_code)
if rec.status_code == 200:
    d = rec.json()
    print("recommendation", d.get("supplier_name"), d.get("confidence"), d.get("savings_usd"))

neg = httpx.get(f"http://localhost:8000/v1/workflow/{wf}/negotiation", timeout=10).json()
print("negotiation events", len(neg.get("events", [])))

ret = httpx.get(f"http://localhost:8000/v1/workflow/{wf}/retrieval", timeout=10).json()
print("retrieval stages", len(ret))
