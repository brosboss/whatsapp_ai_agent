# Copyright (c) 2026, WhatsApp AI Agent and contributors
# For license information, please see license.txt

"""Build system prompts from Brand Personality Rules + few-shot tone examples."""

from __future__ import annotations

import frappe

DEFAULT_TONE = (
	"Warm, ultra-polite, luxury concierge style. Concise WhatsApp phrasing. "
	"Never sound robotic or corporate."
)


def get_brand_rules():
	if not frappe.db.exists("DocType", "AI Brand Personality Rules"):
		return None
	try:
		return frappe.get_single("AI Brand Personality Rules")
	except Exception:
		return None


def get_tone_examples(category: str, limit: int = 3):
	if not frappe.db.exists("DocType", "AI Tone Example"):
		return []
	filters = {"is_active": 1}
	if category:
		filters["category"] = category
	examples = frappe.get_all(
		"AI Tone Example",
		filters=filters,
		fields=["category", "sample_user_input", "sample_my_response"],
		order_by="modified desc",
		limit=limit,
	)
	if not examples and category:
		# Fallback: any active examples
		examples = frappe.get_all(
			"AI Tone Example",
			filters={"is_active": 1},
			fields=["category", "sample_user_input", "sample_my_response"],
			order_by="modified desc",
			limit=limit,
		)
	return examples


def _parse_banned(text: str) -> list[str]:
	if not text:
		return []
	parts = []
	for line in str(text).replace(",", "\n").splitlines():
		p = line.strip()
		if p:
			parts.append(p)
	return parts


def build_system_prompt(
	category: str | None = None,
	capacity_quote: dict | None = None,
	catalog_items: list | None = None,
	conversation_summary: str | None = None,
) -> str:
	settings = frappe.get_single("WhatsApp Settings")
	rules = get_brand_rules()

	tone = (rules.core_tone_description if rules else None) or settings.system_prompt or DEFAULT_TONE
	banned = _parse_banned(rules.banned_phrases if rules else "")
	closings = (rules.signature_closings if rules else "") or ""

	parts = [
		"You are the WhatsApp concierge for a luxury bespoke couture atelier.",
		f"Tone: {tone}",
	]
	if banned:
		parts.append("Never use these phrases or tropes: " + "; ".join(banned))
	if closings:
		parts.append(f"Preferred closings (use when natural): {closings}")
	if conversation_summary:
		parts.append(f"Conversation so far: {conversation_summary}")

	examples = get_tone_examples(category or "Greeting/Closing", limit=3)
	if examples:
		parts.append("Few-shot style examples (match this voice exactly):")
		for i, ex in enumerate(examples, 1):
			parts.append(
				f"{i}. Customer: {ex.sample_user_input}\n   You: {ex.sample_my_response}"
			)

	if catalog_items:
		lines = []
		for item in catalog_items:
			price = item.get("base_price")
			price_s = f" — from {price}" if price is not None else ""
			lines.append(
				f"- {item.get('item_name') or item.get('name')} "
				f"({item.get('category') or 'Item'}){price_s}"
			)
		parts.append("Current catalog:\n" + "\n".join(lines))

	if capacity_quote:
		parts.append(
			"Authoritative delivery/capacity quote (use these exact facts; do not invent dates):\n"
			+ (capacity_quote.get("formatted_quote") or str(capacity_quote))
		)

	parts.append(
		"Keep replies short and suitable for WhatsApp (2–5 sentences). "
		"If you cannot help within catalog/policy, say a human will assist shortly."
	)
	return "\n\n".join(parts)


def strip_banned_phrases(reply: str) -> str:
	rules = get_brand_rules()
	banned = _parse_banned(rules.banned_phrases if rules else "")
	text = reply or ""
	for phrase in banned:
		# Case-insensitive simple removal
		idx = text.lower().find(phrase.lower())
		while idx >= 0:
			text = text[:idx] + text[idx + len(phrase) :]
			idx = text.lower().find(phrase.lower())
	return " ".join(text.split())
