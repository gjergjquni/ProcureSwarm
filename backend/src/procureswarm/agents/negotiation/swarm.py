"""Buyer-side negotiation swarm: agents talk like procurement staff, post bids to a shared board."""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from typing import Any

from procureswarm.config import Settings
from procureswarm.integrations.llm.client import LLMClient
from procureswarm.tools.calculators import estimate_delivery_days, estimate_shipping


class SharedBidBoard:
    """Team dashboard board: buyer agents post competitor bids other agents can read."""

    def __init__(self) -> None:
        self._posts: dict[str, list[dict[str, Any]]] = {}
        self._lock = asyncio.Lock()

    async def post_bid(self, workflow_id: str, post: dict[str, Any]) -> dict[str, Any]:
        async with self._lock:
            key = f"board:{workflow_id}"
            entry = {
                **post,
                "board_id": f"bid_{len(self._posts.get(key, [])) + 1}",
            }
            self._posts.setdefault(key, []).append(entry)
            return entry

    def get_posts(self, workflow_id: str) -> list[dict[str, Any]]:
        return list(self._posts.get(f"board:{workflow_id}", []))

    def best_competitor(self, workflow_id: str, exclude_supplier_id: str) -> dict[str, Any] | None:
        best = None
        for post in self.get_posts(workflow_id):
            if post.get("supplier_id") == exclude_supplier_id:
                continue
            price = post.get("unit_price_usd")
            if price is None:
                continue
            if best is None or price < best["unit_price_usd"]:
                best = post
        return best


_boards: dict[str, SharedBidBoard] = {}


def get_board(workflow_id: str) -> SharedBidBoard:
    if workflow_id not in _boards:
        _boards[workflow_id] = SharedBidBoard()
    return _boards[workflow_id]


def _supplier_counter_offer(
    supplier: dict[str, Any],
    quantity: int,
    warranty_min: int,
    delivery_max: int,
    round_num: int,
    max_rounds: int,
    buyer_ask: dict[str, Any] | None,
    prior: dict[str, Any] | None,
) -> dict[str, Any]:
    """Commercial numbers the supplier is willing to put on the table."""
    sid = supplier["id"]
    name = supplier["name"]
    base = float(supplier["base_unit_price"])
    min_price = float(supplier["min_unit_price"])
    style = supplier.get("negotiation_style", "PRICE_LEADER")
    discount_ceiling = float(supplier.get("discount_ceiling_pct", 15)) / 100

    progress = round_num / max(max_rounds, 1)
    discount = discount_ceiling * progress
    unit_price = max(min_price, base * (1 - discount))

    target = None
    if buyer_ask and buyer_ask.get("target_price_usd"):
        target = float(buyer_ask["target_price_usd"])
    if target is not None:
        # Try to meet or beat the buyer's ask, without going below floor
        beat = target * 0.99
        unit_price = max(min_price, min(unit_price, beat))

    extras: dict[str, Any] = {}
    warranty = warranty_min
    if style == "VALUE_ADD" and (round_num >= 2 or (buyer_ask and buyer_ask.get("ask_value_add"))):
        warranty = warranty_min + 1
        extras = {"free_shipping": True, "on_site_support": "1 year"}
    elif style == "RELATIONSHIP":
        extras = {"dedicated_account_manager": True}
        unit_price = max(min_price, unit_price * 1.005)
    elif style == "AGGRESSIVE":
        unit_price = max(min_price, unit_price * 0.99)
    elif style == "PRICE_LEADER" and target is not None:
        extras["price_match"] = True

    # Never raise price vs prior offer
    if prior and unit_price > prior["unit_price_usd"]:
        unit_price = prior["unit_price_usd"]

    delivery_days = estimate_delivery_days(quantity, supplier.get("delivery_units_per_week", 50))
    delivery_days = min(delivery_days, delivery_max + random.randint(0, 2))
    shipping = 0 if extras.get("free_shipping") else estimate_shipping(quantity, supplier.get("country_code", "US"))
    total = unit_price * quantity + shipping
    payment = supplier.get("payment_terms", "NET30")
    if buyer_ask and buyer_ask.get("ask_better_terms") and style in ("VALUE_ADD", "RELATIONSHIP"):
        payment = "NET45"

    return {
        "supplier_id": sid,
        "supplier_name": name,
        "round": round_num,
        "unit_price_usd": round(unit_price, 2),
        "total_price_usd": round(total, 2),
        "warranty_years": warranty,
        "delivery_days": delivery_days,
        "payment_terms": payment,
        "shipping_cost": shipping,
        "extras": extras,
        "is_final": False,
    }


async def _buyer_message(
    llm: LLMClient,
    buyer_name: str,
    supplier: dict[str, Any],
    request: dict[str, Any],
    round_num: int,
    max_rounds: int,
    prior_offer: dict[str, Any] | None,
    board_best: dict[str, Any] | None,
    board_posts: list[dict[str, Any]],
) -> dict[str, Any]:
    """Procurement employee agent speaking to one supplier."""
    system = (
        f"You are {buyer_name}, a procurement specialist at Acme Corporation. "
        f"You are on a live call/email thread with {supplier['name']}. "
        "Talk like a real employee: professional, direct, commercial. "
        "If another supplier posted a better bid on the team board, use that leverage — "
        "ask them to outbid, match, or offer better warranty/delivery/payment terms. "
        "Do not invent exact competitor prices that are not on the board."
    )
    board_summary = [
        {
            "posted_by": p.get("posted_by"),
            "supplier": p.get("supplier_name"),
            "unit_price_usd": p.get("unit_price_usd"),
            "warranty_years": p.get("warranty_years"),
            "note": p.get("note"),
        }
        for p in board_posts[-6:]
    ]
    user = (
        f"Round {round_num}/{max_rounds}\n"
        f"Buyer request: {request.get('title')} | budget ${request.get('constraints', {}).get('budget_usd')} | "
        f"qty {sum(li.get('quantity', 0) for li in request.get('line_items', []))}\n"
        f"This supplier's last offer: {prior_offer}\n"
        f"Best competing bid on team board: {board_best}\n"
        f"Recent board posts: {board_summary}\n\n"
        "Return JSON:\n"
        "{\n"
        '  "message": "what you say to the supplier",\n'
        '  "intent": "OPENING_ASK|PRESSURE_OUTBID|ASK_VALUE_ADD|FINAL_PUSH",\n'
        '  "target_price_usd": number or null,\n'
        '  "ask_value_add": boolean,\n'
        '  "ask_better_terms": boolean,\n'
        '  "board_reference": "short note about competitor leverage used, or null"\n'
        "}"
    )
    try:
        data = await llm.chat_json(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            purpose="negotiation",
            temperature=0.45,
            max_tokens=700,
        )
    except Exception:
        if board_best and prior_offer:
            data = {
                "message": (
                    f"Hi {supplier['name']} team — our board shows {board_best.get('supplier_name')} "
                    f"at ${board_best.get('unit_price_usd')}/unit. Can you beat that price or improve "
                    f"warranty/delivery versus your last offer of ${prior_offer.get('unit_price_usd')}/unit?"
                ),
                "intent": "PRESSURE_OUTBID",
                "target_price_usd": float(board_best["unit_price_usd"]) * 0.98,
                "ask_value_add": True,
                "ask_better_terms": True,
                "board_reference": f"{board_best.get('supplier_name')} at ${board_best.get('unit_price_usd')}",
            }
        elif prior_offer:
            data = {
                "message": (
                    f"Thanks for the ${prior_offer.get('unit_price_usd')}/unit offer. "
                    "We need a more competitive package to stay in the running — can you improve price or terms?"
                ),
                "intent": "FINAL_PUSH" if round_num >= max_rounds else "PRESSURE_OUTBID",
                "target_price_usd": float(prior_offer["unit_price_usd"]) * 0.97,
                "ask_value_add": True,
                "ask_better_terms": True,
                "board_reference": None,
            }
        else:
            data = {
                "message": (
                    f"Hello {supplier['name']}, we're sourcing {request.get('title')}. "
                    "Please send your best unit price, warranty, delivery, and payment terms for this volume."
                ),
                "intent": "OPENING_ASK",
                "target_price_usd": None,
                "ask_value_add": False,
                "ask_better_terms": False,
                "board_reference": None,
            }
    data["speaker"] = "BUYER"
    data["buyer_name"] = buyer_name
    data["supplier_id"] = supplier["id"]
    data["supplier_name"] = supplier["name"]
    data["round"] = round_num
    return data


async def _supplier_message(
    llm: LLMClient,
    supplier: dict[str, Any],
    request: dict[str, Any],
    buyer_msg: dict[str, Any],
    offer: dict[str, Any],
    round_num: int,
) -> dict[str, Any]:
    """Supplier-side reply (simulated vendor rep)."""
    system = (
        f"You are the account manager for {supplier['name']}. "
        f"Negotiation style: {supplier.get('negotiation_style')}. "
        "Respond to the buyer's message professionally. "
        "You MUST quote only the offer numbers provided — do not invent different prices."
    )
    user = (
        f"Buyer said: {buyer_msg.get('message')}\n"
        f"Your commercial offer (authoritative): {offer}\n"
        f"Round: {round_num}\n\n"
        "Return JSON: {message, concessions: string[]}"
    )
    try:
        data = await llm.chat_json(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            purpose="negotiation",
            temperature=0.4,
            max_tokens=600,
        )
    except Exception:
        data = {
            "message": (
                f"We can offer ${offer['unit_price_usd']:.2f}/unit with "
                f"{offer['warranty_years']}-year warranty and {offer['delivery_days']}-day delivery "
                f"on {offer['payment_terms']} terms."
            ),
            "concessions": list((offer.get("extras") or {}).keys()),
        }
    data["speaker"] = "SUPPLIER"
    data["supplier_id"] = supplier["id"]
    data["supplier_name"] = supplier["name"]
    data["round"] = round_num
    return data


def _buyer_board_note(buyer_name: str, supplier: dict[str, Any], offer: dict[str, Any]) -> str:
    """What the buyer agent writes on the shared team board for other agents."""
    extras = ", ".join((offer.get("extras") or {}).keys())
    extra_bit = f" Extras: {extras}." if extras else ""
    return (
        f"{buyer_name} posted: {supplier['name']} is at ${offer['unit_price_usd']}/unit, "
        f"{offer['warranty_years']}yr warranty, {offer['delivery_days']}-day delivery, "
        f"{offer['payment_terms']}.{extra_bit} Use this to pressure your supplier."
    )


async def run_negotiation_swarm(
    suppliers: list[dict[str, Any]],
    request: dict[str, Any],
    workflow_id: str,
    max_rounds: int = 4,
    settings: Settings | None = None,
    on_progress: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """
    Parallel buyer agents (procurement staff), each assigned to one supplier.
    They talk like employees, post bids to a shared board, and pressure suppliers
    to outbid competitors visible on that board.
    """
    board = get_board(workflow_id)
    llm = LLMClient(settings) if settings and settings.use_live_llm else None
    quantity = sum(li.get("quantity", 0) for li in request.get("line_items", [])) or 100
    constraints = request.get("constraints", {})
    warranty_min = int(constraints.get("warranty_years_min", 3))
    delivery_max = int(constraints.get("delivery_days_max", 21))

    # Round-robin style: run threads in parallel, but board posts accumulate across rounds
    # We interleave by round so agents can see each other's posts mid-negotiation.
    offers_history: dict[str, list[dict[str, Any]]] = {s["id"]: [] for s in suppliers}
    events: list[dict[str, Any]] = []
    transcripts: dict[str, list[dict[str, Any]]] = {s["id"]: [] for s in suppliers}
    buyer_names = {
        s["id"]: f"Buyer Agent {chr(65 + i)}"  # Buyer Agent A, B, C...
        for i, s in enumerate(suppliers)
    }

    async def emit_progress(round_num: int) -> None:
        if not on_progress:
            return
        interim_offers = {}
        for supplier in suppliers:
            sid = supplier["id"]
            if offers_history[sid]:
                interim = offers_history[sid][-1].copy()
                interim["buyer_agent"] = buyer_names[sid]
                interim_offers[sid] = interim
        await on_progress(
            {
                "suppliers": suppliers,
                "offers": interim_offers,
                "all_offers": offers_history,
                "events": events,
                "board_posts": board.get_posts(workflow_id),
                "threads": [
                    {
                        "buyer_agent": buyer_names[s["id"]],
                        "supplier_id": s["id"],
                        "supplier_name": s["name"],
                        "messages": transcripts[s["id"]],
                        "final_offer": interim_offers.get(s["id"]),
                    }
                    for s in suppliers
                ],
                "rounds_completed": round_num,
                "current_round": round_num,
                "converged": False,
            }
        )

    for round_num in range(1, max_rounds + 1):
        # Within a round, run buyer↔supplier dialogues in parallel
        async def one_round(supplier: dict[str, Any]) -> dict[str, Any]:
            sid = supplier["id"]
            buyer_name = buyer_names[sid]
            prior = offers_history[sid][-1] if offers_history[sid] else None
            board_posts = board.get_posts(workflow_id)
            board_best = board.best_competitor(workflow_id, sid)

            if llm:
                buyer_msg = await _buyer_message(
                    llm, buyer_name, supplier, request, round_num, max_rounds, prior, board_best, board_posts
                )
            else:
                buyer_msg = {
                    "message": (
                        f"Can you beat {board_best['supplier_name']} at ${board_best['unit_price_usd']}/unit?"
                        if board_best
                        else "Please send your opening commercial offer."
                    ),
                    "intent": "PRESSURE_OUTBID" if board_best else "OPENING_ASK",
                    "target_price_usd": (board_best["unit_price_usd"] * 0.98) if board_best else None,
                    "ask_value_add": bool(board_best),
                    "ask_better_terms": bool(board_best),
                    "board_reference": (
                        f"{board_best['supplier_name']} @ ${board_best['unit_price_usd']}" if board_best else None
                    ),
                }

            buyer_text = (
                buyer_msg.get("message")
                or buyer_msg.get("text")
                or (
                    f"Hi {supplier['name']} — our board shows {board_best['supplier_name']} at "
                    f"${board_best['unit_price_usd']}/unit. Can you outbid them or improve terms?"
                    if board_best
                    else f"Hello {supplier['name']}, please send your best commercial offer for this RFP."
                )
            )
            buyer_event = {
                "event_type": "BUYER_MESSAGE",
                "speaker": "BUYER",
                "buyer_name": buyer_name,
                "supplier_id": sid,
                "supplier_name": supplier["name"],
                "round": round_num,
                "message": buyer_text,
                "intent": buyer_msg.get("intent") or ("PRESSURE_OUTBID" if board_best else "OPENING_ASK"),
                "board_reference": buyer_msg.get("board_reference")
                or (
                    f"{board_best['supplier_name']} @ ${board_best['unit_price_usd']}" if board_best else None
                ),
                "target_price_usd": buyer_msg.get("target_price_usd")
                or (float(board_best["unit_price_usd"]) * 0.98 if board_best else None),
            }

            offer = _supplier_counter_offer(
                supplier, quantity, warranty_min, delivery_max, round_num, max_rounds, buyer_event, prior
            )
            # Supplier replies: live LLM on opening + when buyer applies board leverage
            use_supplier_llm = bool(llm) and (round_num == 1 or board_best is not None)
            if use_supplier_llm:
                supplier_msg = await _supplier_message(llm, supplier, request, buyer_event, offer, round_num)
            else:
                supplier_msg = {}

            extras_txt = ""
            if offer.get("extras"):
                extras_txt = " Including " + ", ".join(offer["extras"].keys()) + "."
            supplier_text = (
                supplier_msg.get("message")
                or supplier_msg.get("text")
                or (
                    f"Thanks for the note. We can do ${offer['unit_price_usd']:.2f}/unit with "
                    f"{offer['warranty_years']}-year warranty, {offer['delivery_days']}-day delivery, "
                    f"and {offer['payment_terms']} terms.{extras_txt}"
                )
            )
            supplier_event = {
                "event_type": "SUPPLIER_MESSAGE",
                "speaker": "SUPPLIER",
                "supplier_id": sid,
                "supplier_name": supplier["name"],
                "round": round_num,
                "message": supplier_text,
                "concessions": supplier_msg.get("concessions", []),
                **offer,
            }

            note = _buyer_board_note(buyer_name, supplier, offer)

            board_entry = await board.post_bid(
                workflow_id,
                {
                    "event_type": "BOARD_POST",
                    "posted_by": buyer_name,
                    "supplier_id": sid,
                    "supplier_name": supplier["name"],
                    "round": round_num,
                    "unit_price_usd": offer["unit_price_usd"],
                    "warranty_years": offer["warranty_years"],
                    "delivery_days": offer["delivery_days"],
                    "payment_terms": offer["payment_terms"],
                    "extras": offer.get("extras", {}),
                    "note": note,
                    "message": f"[BOARD] {buyer_name}: {note}",
                },
            )
            return {
                "supplier_id": sid,
                "offer": offer,
                "events": [buyer_event, supplier_event, board_entry],
            }

        # Sequential within round groups of suppliers so first posters seed the board,
        # then remaining agents can pressure — still feels like a team.
        # First supplier alone, then the rest in parallel reading the board.
        if suppliers:
            first = await one_round(suppliers[0])
            events.extend(first["events"])
            offers_history[first["supplier_id"]].append(first["offer"])
            transcripts[first["supplier_id"]].extend(first["events"])
            await emit_progress(round_num)

            if len(suppliers) > 1:
                rest = await asyncio.gather(*[one_round(s) for s in suppliers[1:]])
                for result in rest:
                    events.extend(result["events"])
                    offers_history[result["supplier_id"]].append(result["offer"])
                    transcripts[result["supplier_id"]].extend(result["events"])
                await emit_progress(round_num)

        prices = [offers_history[s["id"]][-1]["unit_price_usd"] for s in suppliers if offers_history[s["id"]]]
        if round_num >= 2 and prices and (max(prices) - min(prices)) / max(min(prices), 1) < 0.02:
            break

    final_offers = {}
    for supplier in suppliers:
        sid = supplier["id"]
        if offers_history[sid]:
            final = offers_history[sid][-1].copy()
            final["is_final"] = True
            final["buyer_agent"] = buyer_names[sid]
            final_offers[sid] = final

    board_posts = board.get_posts(workflow_id)
    return {
        "offers": final_offers,
        "all_offers": offers_history,
        "events": events,
        "board_posts": board_posts,
        "transcripts": {
            buyer_names[sid]: transcripts[sid] for sid in transcripts
        },
        "threads": [
            {
                "buyer_agent": buyer_names[s["id"]],
                "supplier_id": s["id"],
                "supplier_name": s["name"],
                "messages": transcripts[s["id"]],
                "final_offer": final_offers.get(s["id"]),
            }
            for s in suppliers
        ],
        "rounds_completed": max((len(v) for v in offers_history.values()), default=0),
        "converged": True,
        "agent": "negotiation_swarm",
        "model": settings.vultr_negotiation_model if settings else None,
    }
