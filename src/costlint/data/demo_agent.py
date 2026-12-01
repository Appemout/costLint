"""
Example customer support agent with 4 deliberately planted cost leaks.

Intentional bugs for CostLint demo:
- CL002: Dynamic system prompt (datetime + uuid in first 250 chars)
- CL004: Flagship model (claude-opus-5.5) in lightweight classify_ticket function
- CL003: Missing max_tokens in LLM call
- CL001: while True loop without max_turns guard
"""

import uuid
from datetime import datetime
from openai import OpenAI

client = OpenAI()


def classify_ticket(ticket_text: str) -> dict:
    """
    CL004: Over-provisioned flagship model in lightweight helper.
    This function is short and performs simple classification, but uses claude-opus-5.5.
    """
    # CL002: Broken prompt cache prefix. The system prompt is rebuilt on every call and
    # starts with per-request values, so its cacheable prefix is different every time.
    system_prompt = f"""Current time: {datetime.now()} | Session ID: {uuid.uuid4()}

You are an enterprise billing support assistant. Classify incoming customer tickets by urgency and category.
Respond with structured JSON: {{"urgency": "high|medium|low", "category": "billing|technical|account"}}.
"""
    # CL003: Missing max_tokens parameter
    response = client.chat.completions.create(
        model="claude-opus-5.5",
        messages=[
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": f"Classify this ticket: {ticket_text}",
            },
        ],
    )
    return {"classification": response.choices[0].message.content}


def process_support_queue():
    """
    CL001: Unbounded agent loop without max_turns guard.
    This while True loop will retry indefinitely if errors occur.
    """
    tickets = [
        "My billing page shows wrong amount",
        "Cannot login to dashboard",
        "Upgrade pricing question",
    ]

    while True:
        for ticket in tickets:
            try:
                result = classify_ticket(ticket)
                print(f"Processed: {result}")

                # CL001: No break guard based on attempt counter
                # This loop never exits naturally; requires external interrupt
                if result.get("classification"):
                    continue
            except Exception as e:
                print(f"Error: {e}")
                # Infinite retry with no max_turns cap
