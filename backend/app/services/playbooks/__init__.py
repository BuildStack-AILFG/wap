"""Playbook helpers: turn the data in data.py into flow graphs and resolved segment rules. No database access here."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

from app.services.playbooks.data import INDUSTRIES, PLAYBOOKS  # noqa: F401

PLAYBOOK_FEATURE = "playbooks"


def get(industry: str) -> dict:
    return PLAYBOOKS.get(industry, PLAYBOOKS["other"])


def faq_topic_names(pb: dict) -> list[str]:
    """The FAQ topic names of a playbook, in order."""
    return [row["topic"] for row in pb["faq_topics"]]


def resolve_value(value: Any, today: date) -> Any:
    """A {days_ago: N} placeholder becomes an ISO date N days before `today`. Other values pass through."""
    if isinstance(value, dict) and "days_ago" in value:
        return (today - timedelta(days=int(value["days_ago"]))).isoformat()
    return value


def resolve_rules(rules: list[dict], today: date) -> list[dict]:
    return [{**r, "value": resolve_value(r.get("value"), today)} for r in rules]


def flow_graph(texts: list[str]) -> dict:
    """start -> send_message (one per text) -> end. Only node types the flow engine validates."""
    nodes = [{"id": "start", "type": "start", "position": {"x": 80, "y": 120}, "data": {"trigger": "incoming_message", "label": "Start"}}]
    edges: list[dict] = []
    prev = "start"
    for i, text in enumerate(texts):
        nid = f"msg{i + 1}"
        nodes.append({"id": nid, "type": "send_message", "position": {"x": 80, "y": 120 + 120 * (i + 1)}, "data": {"text": text, "label": "Message"}})
        edges.append({"id": f"e-{prev}-{nid}", "source": prev, "target": nid, "sourceHandle": "next"})
        prev = nid
    end_id = "end"
    nodes.append({"id": end_id, "type": "end", "position": {"x": 80, "y": 120 + 120 * (len(texts) + 1)}, "data": {"label": "End"}})
    edges.append({"id": f"e-{prev}-end", "source": prev, "target": end_id, "sourceHandle": "next"})
    return {"nodes": nodes, "edges": edges}


def new_id() -> str:
    return str(uuid.uuid4())
