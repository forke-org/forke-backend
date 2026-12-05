
import re


_GREETING_EXACT_RE = re.compile(
    r"^(?:"
    r"hi|hello|hey|hii+|heyy+|hola|namaste|"
    r"good\s+(?:morning|afternoon|evening)|"
    r"thanks|thank\s+you|thx|ty|"
    r"bye|goodbye|see\s+you|"
    r"help|who\s+are\s+you|what\s+are\s+you|"
    r"what\s+can\s+you\s+(?:do|help(?:\s+me)?\s+with)|"
    r"how\s+can\s+you\s+help(?:\s+me)?"
    r")(?:\s+(?:forke|bot|assistant))?$",
    re.IGNORECASE,
)


def is_greeting_or_smalltalk(query):
    """Return True only for pure greetings, thanks, farewells, or bot-help prompts."""
    if not isinstance(query, str):
        return False
    normalized = re.sub(r"[!?.,:;\"'`~]+", " ", query).strip()
    normalized = re.sub(r"\s+", " ", normalized)
    if not normalized:
        return False
    return bool(_GREETING_EXACT_RE.fullmatch(normalized))


def _get_history_text(history):
    """Extract conversation messages into searchable text."""

    if not history:
        return ""

    messages = []

    for message in history:
        role = message.get("role", "unknown")
        content = message.get("content", "")

        if content:
            messages.append(f"{role}: {content}")

    return "\n".join(messages)


def _resolve_commission_reference(query, history_text):
    """Resolve references such as 'that amount'."""

    reference_pattern = (
        r"\b(that amount|this amount|that fee|that commission)\b"
    )

    if not re.search(reference_pattern, query, re.IGNORECASE):
        return query

    percentage = re.search(
        r"\b(\d+(?:\.\d+)?%)",
        history_text
    )

    commission_mentioned = re.search(
        r"\bcommission\b",
        history_text,
        re.IGNORECASE
    )

    if percentage and commission_mentioned:
        reference = (
            f"Forke's {percentage.group(1)} platform "
            "commission charged to founders"
        )

        return re.sub(
            reference_pattern,
            reference,
            query,
            count=1,
            flags=re.IGNORECASE
        )

    return query


def _resolve_reservation_reference(query, history_text):
    """Resolve follow-ups about activating a task."""

    has_reference = re.search(
        r"\b(that|it|do that)\b",
        query,
        re.IGNORECASE
    )

    has_reservation_context = (
        re.search(r"\breservation\b", history_text, re.IGNORECASE)
        and re.search(r"\bactivat\w*\b", history_text, re.IGNORECASE)
    )

    if has_reference and has_reservation_context:
        if re.search(r"\b20[\s-]*minute", query, re.IGNORECASE):
            return (
                "What happens if I do not activate the claimed task "
                "within the 20-minute reservation window?"
            )

    return query


def contextualize_query(query, history=None):
    """
    Resolve context-dependent references using conversation history.
    """

    if not query:
        return query

    if not history:
        return query

    history_text = _get_history_text(history)

    if not history_text:
        return query

    contextualized = _resolve_commission_reference(
        query,
        history_text
    )

    contextualized = _resolve_reservation_reference(
        contextualized,
        history_text
    )

    if contextualized != query:
        return contextualized

    has_context_reference = re.search(
        r"\b(it|that|this|they|them|those|these|its|their|there)\b",
        query,
        re.IGNORECASE
    )
    has_followup_phrase = re.search(
        r"^(?:and|also|or|what about|how about|what if|how much|does|do|is|are|can)\b",
        query.strip(),
        re.IGNORECASE,
    ) and len(query.split()) <= 8

    if has_context_reference or has_followup_phrase:
        recent_messages = history[-4:]

        context_parts = []

        for message in recent_messages:
            content = message.get("content", "").strip()

            if content:
                context_parts.append(content)

        if context_parts:
            context = " ".join(context_parts)

            return (
                f"{query} "
                f"Relevant conversation context: {context}"
            )

    return query


def expand_query(query):
    """
    Add domain-specific retrieval terminology to supported queries.

    The original query is preserved. Expansion only adds
    terminology that is grounded in the Forke documentation.
    """

    if not query:
        return query

    expansions = []

    # Refunds and support
    if re.search(
        r"\b(refund|refunded|refunding|money back|reimbursement|"
        r"return my money)\b",
        query,
        re.IGNORECASE
    ):
        expansions.append(
            "Forke refund policy rejected work escrow release "
            "refund process disputes support contact"
        )

    # Eligibility and access requirements
    if re.search(
        r"\b(eligible|eligibility|qualify|qualification|"
        r"can i claim|claim this task|access this task)\b",
        query,
        re.IGNORECASE
    ):
        expansions.append(
            "bounty claiming eligibility access gates "
            "developer level skill tier trust score "
            "task requirements feed filtering"
        )

    # Support contact
    if re.search(
        r"\b(contact support|contact fork|support team|"
        r"help desk|customer support)\b",
        query,
        re.IGNORECASE
    ):
        expansions.append(
            "in-app support contact page support email "
            "support@forke.space"
        )

    if not expansions:
        return query

    return query + " " + " ".join(expansions)
