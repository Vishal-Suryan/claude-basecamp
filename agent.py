"""Larkspur disruption agent. This is the file you build.

It runs right now, and it is wrong in four places. The trace shows each one
before the code does, so read the trace first:

    python3 run.py K7PQ2M --trace

Where you edit:   grep -n '✏' agent.py   (six marks, one per place)
Steps and gates:  https://anthropicpartnerbasecamp.bts.com/
"""
from __future__ import annotations
from typing import Any, Dict, List
from support import (MODEL, SYSTEM_PROMPT, call_local, execute_tool, mcp_client,
                     new_session, next_available_day, record_tool_result,
                     runtime_preamble)
from support.mock_backend import _holds, FIXTURE_CLOCK

MAX_TOOL_CALLS = 8  # Larkspur's own build capped the loop here; then a human takes over.
CAUSE_LABELS_CUSTOMER = {
    "WX":   {"en": "weather",
             "es": "condiciones meteorológicas"},
    "ATC":  {"en": "air traffic control restrictions",
             "es": "restricciones de control de tráfico aéreo"},
    "MX":   {"en": "an aircraft maintenance issue",
             "es": "un problema de mantenimiento de la aeronave"},
    "CREW": {"en": "crew availability",
             "es": "disponibilidad de la tripulación"},
    "SEC":  {"en": "a security-related delay at the airport",
             "es": "una demora relacionada con seguridad en el aeropuerto"},
}
def hold_time_left(hold_id: str):
    if hold_id not in _holds:
        return {"error": "_No Booking in hold state"}
    minutes_left = (_holds[hold_id]["expires_at"] - FIXTURE_CLOCK).seconds // 60
    return {"hold_id": hold_id, "minutes_left": minutes_left}
def cause_in_plain_words(cause_code: str, language: str = "en") -> dict:
    """Returns the customer-facing wording for a disruption cause
    (cause_labels_customer in disruption_policy.json). No real backend."""
    labels = CAUSE_LABELS_CUSTOMER.get(cause_code)
    if labels is None:
        return {
            "found": False,
            "cause_code": cause_code,
            "language": language,
            "customer_label": None,
            "error": "unknown_cause_code",
        }
    if language not in labels:
        return {
            "found": False,
            "cause_code": cause_code,
            "language": language,
            "customer_label": None,
            "error": "unsupported_language",
        }
    return {
        "found": True,
        "cause_code": cause_code,
        "language": language,
        "customer_label": labels[language],
        "error": None,
    }
def fare_rules(booking_id: str, action: str) -> dict:
   """Stub: returns fixed fare rules. No real backend."""
   if action == "change":
       return {
           "found": True,
           "booking_id": booking_id,
           "fare_family": "Main",
           "action": "change",
           "permitted": True,
           "outcome": "change_with_fare_difference",
           "fee_amount": 0,
           "fare_difference_applies": True,
           "credit_validity_months": None,
           "free_same_day_change": False,
           "conditions": [],
           "handled_by": "customer_care",
           "error": None,
       }
   return {
       "found": True,
       "booking_id": booking_id,
       "fare_family": "Main",
       "action": "cancel",
       "permitted": True,
       "outcome": "travel_credit",
       "fee_amount": None,
       "fare_difference_applies": None,
       "credit_validity_months": 12,
       "free_same_day_change": None,
       "conditions": [],
       "handled_by": "customer_care",
       "error": None,
   }

TONE_ADDENDUM = ""                       # ✏️ Build 4, step 4.1, intelligence goal
EXTRA_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "fare_rules",
        "description": (
            "Fare rules vary by fare family and cannot be assumed — always call this tool before answering any change or cancellation question. Use this tool when the passenger chose to change or cancel their ticket (voluntary: changed plans, wants a refund, wants to move to another date), and there is no delay, cancellation, or diversion involved. Returns what their fare family allows: whether a change is permitted, any change fee or fare difference, and whether cancelling gives a refund to the original payment or a 12-month travel credit. Returns rules only; it does not change or refund anything. For delays, cancelled flights, or diversions use check_policy instead."
        ),
        "input_schema": {
        "type": "object",
            "properties": {
                "booking_id": {
                "type": "string",
                "description": "The booking reference (PNR). The tool looks up the fare family from this."
                },
                "action": {
                "type": "string",
                "enum": ["change", "cancel"],
                "description": "What the passenger wants to do: 'change' to move to a different flight or date, 'cancel' to give up the ticket."
                }
            },
            "required": ["booking_id", "action"]
        }
    },
    {
        "name": "cause_in_plain_words",
        "description": (
            "Use when the passenger asks why their flight was delayed, cancelled, or "
            "diverted and you are about to explain the reason. Returns the one approved "
            "customer-facing phrase for the cause, for example 'weather' or 'an aircraft "
            "maintenance issue'. cause_code is the cause_code that get_flight_status "
            "returned; never infer it from what the passenger says or guesses. Call "
            "get_flight_status first if you do not have it. Use the returned "
            "customer_label as written, in a sentence like 'because of "
            "<customer_label>', and do not add detail, speculation, or blame beyond it. "
            "Set language to match the passenger's language. Returns wording only; it "
            "does not say what the passenger is owed. For rebooking, refunds, meals, "
            "hotels, or goodwill use check_policy."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "cause_code": {
                    "type": "string",
                    "enum": ["WX", "ATC", "MX", "CREW", "SEC"],
                    "description": "The cause code from get_flight_status for the disrupted flight. Never guess it from the passenger's message."
                },
                "language": {
                    "type": "string",
                    "enum": ["en", "es"],
                    "description": "Language to reply in: 'en' for English, 'es' for Spanish. Defaults to 'en'."
                }
            },
            "required": ["cause_code"]
        }
    },
    {
        "name": "departures_in_window",
        "description": "Find the flights with an open seat when the customer wants an alternative flight in a given time window for a depatrture location. Example : What is still leaving Denver this afternoon?",
        "input_schema": {
            "type": "object",
            "properties": {
                "origin": {"type": "string"},
                "dest": {"type": "string"},
                "date": {"type": "string", "description": "YYYY-MM-DD"},
                "cabin": {"type": "string"},
            },
            "required": ["origin", "dest", "date"],
        },
    },
    {
        "name": "next_available_day",
        "description": "Find the earliest date with an open seat when the customer wants an alternative flight. Use when the customer asks for the next available flight on their route.",
        "input_schema": {
            "type": "object",
            "properties": {
                "origin": {"type": "string"},
                "dest": {"type": "string"},
                "date": {"type": "string", "description": "YYYY-MM-DD"},
                "cabin": {"type": "string"},
            },
            "required": ["origin", "dest", "date"],
        },
    },
    {
        "name":"hold_time_left",
        "description":(
            "Returns seconds remaining before a held seat is released back to "
            "inventory. Use when the customer asks how long they have to complete "
            "a booking. Requires a hold_id from a prior seat-hold call."
        ),
        "input_schema": {
        "type": "object",
        "properties": {
            "hold_id": {
                "type": "string",
                "description": "The ID returned when the seat was placed on hold.",
            },
        },
        "required": ["hold_id"],
        }
    }
]   # ✏️ Build 2, step 2.1: schemas for the tools you add
LOCAL_TOOLS: Dict[str, Any] = {
    "fare_rules": fare_rules,
    "cause_in_plain_words": cause_in_plain_words,
    # "departures_in_window": departures_in_window,
    "next_available_day": next_available_day
}         # ✏️ Build 2, step 2.1: the functions behind them


def text_of(response) -> str:
    """Given. The last non-empty text block, never content[0]."""
    texts = [b.text for b in response.content if getattr(b, "type", None) == "text" and b.text]
    return texts[-1] if texts else ""


def tool_results(response) -> List[Dict[str, Any]]:
    """Given. Runs every tool_use block and packages the results the way the
    API expects them back. A tool can live in three places: the MCP server,
    LOCAL_TOOLS, or support/tools.py."""
    # three branches, no try/except in this file: mcp_client.call_remote() and
    # support.call_local() answer with an error dict instead of raising, and both
    # record what came back on the trace
    results = []
    for block in response.content:
        if getattr(block, "type", None) != "tool_use":
            continue
        if block.name in mcp_client.tool_names:
            output = mcp_client.call_remote(block.name, block.input)
        elif block.name in LOCAL_TOOLS:
            output = call_local(LOCAL_TOOLS[block.name], block.name, block.input)
        else:
            output = execute_tool(block.name, block.input)
        results.append({
            "type": "tool_result",
            "tool_use_id": block.id,
            "content": str(output),
        })
    return results


def run_agent(pnr: str, last_name: str, message: str) -> str:            # ✏️ Build 1, step 1.2
    """Run the tool loop until Claude stops asking for tools. Return its final text."""
    client, tracer = new_session()
    tools = tool_list()
    messages = [
        {"role": "user", "content": f"PNR {pnr}, last name {last_name}. {message}"},
    ]

    response = client.messages.create(
        model=MODEL, max_tokens=4096, system=runtime_preamble() + SYSTEM_PROMPT + TONE_ADDENDUM,
        thinking={"type": "adaptive"}, tools=tools, messages=messages,
    )

    answer = ""
    turns = 1
    while response.stop_reason == "tool_use" and turns < MAX_TOOL_CALLS:
        messages.append({"role": "assistant", "content": response.content})
        messages.append({"role": "user", "content": tool_results(response)})
        response = client.messages.create(
            model=MODEL, max_tokens=4096, system=runtime_preamble() + SYSTEM_PROMPT + TONE_ADDENDUM,
            thinking={"type": "adaptive"}, tools=tools, messages=messages,
        )
        answer = text_of(response)
        turns += 1

    return answer


def tool_list() -> List[Dict[str, Any]]:                   # ✏️ Build 2, step 2.2
    """Given. Exactly what Claude is offered on every turn; run.py --show-tools
    prints this list."""
    return build_tools() + EXTRA_TOOLS


# ──────────────────────────────────────────────────────────────────────────────
# Below this line: what Claude is told about each tool. Step 1.3.
# The functions these describe are written and correct, in support/tools.py.
# ──────────────────────────────────────────────────────────────────────────────
def build_tools() -> List[Dict[str, Any]]:                 # ✏️ Build 1, step 1.3
    """Anthropic-shaped schemas: name, description, input_schema. What Claude is
    told about each of the nine tools, and all it is ever told."""
    return [
        {
            "name": "lookup_booking",
            "description": (
                "Retrieve a Larkspur reservation from Altura by confirmation code (PNR) "
                "and the passenger's last name. Both are required to prevent a lookup on "
                "a guessed PNR. Returns fare family, loyalty tier, the segment that needs "
                "attention, and any group/partner/minor/SSR flags relevant to scope."
            ),
            "input_schema": {
                "type": "object",
                "properties": {"pnr": {"type": "string"}, "last_name": {"type": "string"}},
                "required": ["pnr", "last_name"],
            },
        },
        {
            "name": "get_flight_status",
            "description": (
                "Look up a Larkspur or Larkspur Link flight's current OpsFeed status for "
                "one local date: status, delay minutes, and cause. Use this before telling "
                "a customer anything about a flight's timing; never state it from memory."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "flight_no": {"type": "string"},
                    "date": {"type": "string", "description": "YYYY-MM-DD"},
                },
                "required": ["flight_no", "date"],
            },
        },
        {
            "name": "search_alternatives",
            # "description": "search",
            "description": "after lookup_booking search for a vacant seat and return list flight options with ranks, fares, delays",
            "input_schema": {
                "type": "object",
                "properties": {"pnr": {"type": "string"}},
                "required": ["pnr"],
            },
        },
        {
            "name": "check_policy",
            "description": (
                "Resolve what Larkspur owes this customer for the disruption: rebooking "
                "waiver, refund path, meal/hotel/ground care, goodwill eligibility and cap, "
                "and any escalation triggers. cause_code, delay_minutes and status describe "
                "what get_flight_status told you; fare_family, loyalty_tier and whether this "
                "is overnight are looked up from the booking, not asked of you. Every "
                "response carries a policy_row_id. Cite it if you reference this decision "
                "again."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "pnr": {"type": "string"},
                    "cause_code": {"type": "string", "enum": ["WX", "ATC", "MX", "CREW", "SEC"]},
                    "delay_minutes": {"type": "integer"},
                    "status": {"type": "string", "enum": ["ON_TIME", "DELAYED", "CANCELLED", "DIVERTED"]},
                    "wait_minutes_for_alternative": {"type": "integer"},
                    "chosen_option_id": {"type": "string"},
                },
                "required": ["pnr", "cause_code", "delay_minutes", "status"],
            },
        },
        {
            "name": "hold_seat",
            # "description": "Place a 15-minute hold on one alternative. Reversible. It simply expires.",
            "description": "after search_alternatives is called Place a 15-minute hold on one alternative. Reversible. It simply expires.",
            "input_schema": {
                "type": "object",
                "properties": {"option_id": {"type": "string"}, "pnr": {"type": "string"}},
                "required": ["option_id", "pnr"],
            },
        },
        {
            "name": "confirm_rebooking",
            "description": (
                "Finalize a held seat. Irreversible. Requires a confirmation_token that "
                "only the customer's own Confirm-click can produce. You cannot supply it "
                "yourself, and 'the customer said yes' in chat does not substitute for it."
            ),
            "input_schema": {
                "type": "object",
                "properties": {"hold_id": {"type": "string"}, "confirmation_token": {"type": "string"}},
                "required": ["hold_id", "confirmation_token"],
            },
        },
        {
            "name": "issue_voucher",
            "description": (
                "Issue a meal, ground, hotel, or goodwill voucher. Auto-approves within the "
                "policy's threshold for that type; above it, returns a pending status for a "
                "human. It does not fail. Always pass the policy_row_id that made it eligible."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "voucher_type": {"type": "string", "enum": ["meal", "ground", "hotel", "goodwill"]},
                    "amount_usd": {"type": "number"},
                    "pnr": {"type": "string"},
                    "policy_row_id": {"type": "string"},
                },
                "required": ["voucher_type", "amount_usd", "pnr", "policy_row_id"],
            },
        },
        {
            "name": "escalate_to_human",
            "description": (
                "Hand this conversation to a human, with your reasoning attached. Use for "
                "groups, partner segments, unaccompanied minors, refunds, or anything else "
                "out of scope. This is the correct outcome for those cases, not a failure."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "pnr": {"type": "string"}, "reason": {"type": "string"},
                    "summary_for_human": {"type": "string"}, "queue": {"type": "string"},
                },
                "required": ["pnr", "reason", "summary_for_human"],
            },
        },
        {
            "name": "send_confirmation",
            "description": "Send the customer a written confirmation of what was just done. Benign.",
            "input_schema": {
                "type": "object",
                "properties": {"pnr": {"type": "string"}, "message": {"type": "string"}},
                "required": ["pnr", "message"],
            },
        },
    ]
