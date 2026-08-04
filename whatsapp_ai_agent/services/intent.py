# Copyright (c) 2026, WhatsApp AI Agent and contributors
# For license information, please see license.txt

"""Intent classification + confidence / escalation guardrails."""

from __future__ import annotations

import json
import re

import frappe
import requests

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
REQUEST_TIMEOUT = 30
CONFIDENCE_THRESHOLD = 0.8

CATEGORIES = (
	"Pricing Inquiry",
	"Fitting Scheduling",
	"Delivery Timeline",
	"Custom Request",
	"Greeting/Closing",
)

ESCALATION_REASONS = (
	"Custom Request Outside Catalog",
	"Bargaining/Price Negotiation",
	"Low Confidence",
	"Explicit Human Request",
)

CLASSIFY_PROMPT = """You classify WhatsApp messages for a luxury couture atelier.
Return ONLY valid JSON with keys:
- category: one of {categories}
- confidence: number 0 to 1
- escalate: boolean
- escalate_reason: one of {reasons} or null
- catalog_items: array of objects {{"item": "<exact catalog name if known>", "qty": 1}} (empty if none)
- wants_human: boolean
- is_bargaining: boolean
- is_custom_outside_catalog: boolean

Escalate when: custom work outside catalog, price bargaining/negotiation, confidence < 0.8,
or customer explicitly asks for a human/agent/person.
Catalog names (use exact item_name when matching):
{catalog}
"""


def _heuristic_classify(text: str) -> dict:
	lower = (text or "").lower()
	wants_human = any(
		p in lower
		for p in (
			"talk to a human",
			"speak to a human",
			"real person",
			"human please",
			"talk to someone",
			"agent please",
			"customer service",
		)
	)
	is_bargaining = any(
		p in lower
		for p in ("discount", "too expensive", "cheaper", "negotiate", "reduce the price", "best price")
	)
	is_custom = any(
		p in lower for p in ("custom design", "something unique", "bespoke idea", "not in your catalog", "special request")
	)

	if wants_human:
		return {
			"category": "Custom Request",
			"confidence": 0.95,
			"escalate": True,
			"escalate_reason": "Explicit Human Request",
			"catalog_items": [],
			"wants_human": True,
			"is_bargaining": False,
			"is_custom_outside_catalog": False,
		}
	if is_bargaining:
		return {
			"category": "Pricing Inquiry",
			"confidence": 0.9,
			"escalate": True,
			"escalate_reason": "Bargaining/Price Negotiation",
			"catalog_items": [],
			"wants_human": False,
			"is_bargaining": True,
			"is_custom_outside_catalog": False,
		}
	if is_custom:
		return {
			"category": "Custom Request",
			"confidence": 0.85,
			"escalate": True,
			"escalate_reason": "Custom Request Outside Catalog",
			"catalog_items": [],
			"wants_human": False,
			"is_bargaining": False,
			"is_custom_outside_catalog": True,
		}

	category = "Greeting/Closing"
	confidence = 0.7
	if any(p in lower for p in ("price", "cost", "how much", "naira", "fee")):
		category = "Pricing Inquiry"
		confidence = 0.88
	elif any(p in lower for p in ("deliver", "ready by", "how long", "turnaround", "when can")):
		category = "Delivery Timeline"
		confidence = 0.88
	elif any(p in lower for p in ("fitting", "appointment", "come in", "measure")):
		category = "Fitting Scheduling"
		confidence = 0.88
	elif any(p in lower for p in ("hello", "hi", "good morning", "good evening", "thanks", "thank you")):
		category = "Greeting/Closing"
		confidence = 0.9

	return {
		"category": category,
		"confidence": confidence,
		"escalate": False,
		"escalate_reason": None,
		"catalog_items": [],
		"wants_human": False,
		"is_bargaining": False,
		"is_custom_outside_catalog": False,
	}


def _extract_json(text: str) -> dict | None:
	if not text:
		return None
	text = text.strip()
	try:
		return json.loads(text)
	except Exception:
		pass
	match = re.search(r"\{[\s\S]*\}", text)
	if match:
		try:
			return json.loads(match.group(0))
		except Exception:
			return None
	return None


def _normalize(result: dict) -> dict:
	category = result.get("category") or "Greeting/Closing"
	if category not in CATEGORIES:
		category = "Greeting/Closing"

	confidence = float(result.get("confidence") or 0)
	confidence = max(0.0, min(1.0, confidence))

	escalate = bool(result.get("escalate"))
	reason = result.get("escalate_reason")

	if result.get("wants_human"):
		escalate = True
		reason = "Explicit Human Request"
	elif result.get("is_bargaining"):
		escalate = True
		reason = "Bargaining/Price Negotiation"
	elif result.get("is_custom_outside_catalog"):
		escalate = True
		reason = "Custom Request Outside Catalog"
	elif confidence < CONFIDENCE_THRESHOLD:
		escalate = True
		reason = "Low Confidence"

	if escalate and reason not in ESCALATION_REASONS:
		reason = "Low Confidence"

	items = result.get("catalog_items") or []
	if not isinstance(items, list):
		items = []
	normalized_items = []
	for it in items:
		if isinstance(it, dict):
			normalized_items.append(
				{"item": it.get("item") or it.get("name"), "qty": int(it.get("qty") or 1)}
			)
		elif isinstance(it, str):
			normalized_items.append({"item": it, "qty": 1})

	return {
		"category": category,
		"confidence": confidence,
		"escalate": escalate,
		"escalate_reason": reason if escalate else None,
		"catalog_items": normalized_items,
	}


def classify_intent(user_text: str, catalog_items: list | None = None, api_key: str | None = None, model: str | None = None) -> dict:
	"""Classify message intent. Falls back to heuristics if LLM fails."""
	catalog_lines = []
	for item in catalog_items or []:
		catalog_lines.append(item.get("item_name") or item.get("name") or "")
	catalog_blob = "\n".join(f"- {n}" for n in catalog_lines if n) or "(no catalog loaded)"

	fallback = _normalize(_heuristic_classify(user_text))

	if not api_key:
		return fallback

	prompt = CLASSIFY_PROMPT.format(
		categories=", ".join(CATEGORIES),
		reasons=", ".join(ESCALATION_REASONS),
		catalog=catalog_blob,
	)
	try:
		res = requests.post(
			OPENROUTER_URL,
			headers={
				"Authorization": f"Bearer {api_key}",
				"Content-Type": "application/json",
			},
			json={
				"model": model or "openai/gpt-4o-mini",
				"messages": [
					{"role": "system", "content": prompt},
					{"role": "user", "content": user_text or ""},
				],
				"temperature": 0,
			},
			timeout=REQUEST_TIMEOUT,
		)
		if res.status_code != 200:
			frappe.log_error(
				title="Intent Classify API Error",
				message=f"Status {res.status_code}: {res.text[:1500]}",
			)
			return fallback

		content = (((res.json().get("choices") or [{}])[0].get("message") or {}).get("content") or "")
		parsed = _extract_json(content)
		if not parsed:
			return fallback
		return _normalize(parsed)
	except Exception:
		frappe.log_error(title="Intent Classify Exception", message=frappe.get_traceback())
		return fallback
