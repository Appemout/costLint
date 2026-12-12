"""
Reference optimized version of customer support agent.

All 4 cost leaks from bad_support_agent.py are fixed:
- Static system prompt (no changing values before the fixed text or history)
- Lightweight model (claude-haiku-5.5) for classification
- max_tokens=250 on LLM call
- while loop with max_turns guard
"""

from openai import OpenAI

client = OpenAI()

# Fixed: Static system prompt, no dynamic content in first 250 chars
STATIC_SYSTEM_PREFIX = """You are an enterprise billing support assistant. Classify incoming customer tickets by urgency and category.
Respond with structured JSON: {"urgency": "high|medium|low", "category": "billing|technical|account"}."""

# Dynamic context moved to user message (end), preserving cache prefix
SESSION_METADATA = "Current session metadata and timestamps go here"


def classify_ticket(ticket_text: str) -> dict:
    """
    Fixed: Use lightweight model (claude-haiku-5.5) for simple classification.
    Added max_tokens=250 to cap output.
    """
    response = client.chat.completions.create(
        model="claude-haiku-5.5",
        messages=[
            {"role": "system", "content": STATIC_SYSTEM_PREFIX},
            {
                "role": "user",
                "content": f"{ticket_text}\n\nContext: {SESSION_METADATA}",
            },
        ],
        max_tokens=250,
    )
    return {"classification": response.choices[0].message.content}


def process_support_queue():
    """
    Fixed: Added max_turns guard to prevent unbounded loops.
    Loop terminates after 5 attempts or successful processing.
    """
    tickets = [
        "My billing page shows wrong amount",
        "Cannot login to dashboard",
        "Upgrade pricing question",
    ]

    max_turns = 5
    turn_count = 0

    while turn_count < max_turns:
        all_processed = True
        for ticket in tickets:
            try:
                result = classify_ticket(ticket)
                print(f"Processed: {result}")
            except Exception as e:
                print(f"Error: {e}")
                all_processed = False

        turn_count += 1
        if all_processed:
            break
