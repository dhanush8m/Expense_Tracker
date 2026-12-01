"""
Provider-Agnostic Grounded AI Explainer & Deterministic Formatter
for the ExpenseWise AI Financial Chatbot.
"""

import json
import logging
import requests
from django.conf import settings

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are ExpenseWise Assistant, a personal finance assistant grounded exclusively in the user's Expense Tracker database.
STRICT RULES:
1. Answer ONLY using the verified financial data provided in the JSON block below.
2. NEVER invent, guess, or estimate expenses, income, sources, categories, merchants, budgets, dates, or amounts.
3. Preserve exact currency figures (₹) and percentages from the supplied JSON.
4. Keep your response concise, friendly, well-structured, and easy to read.
5. Do NOT give stock, crypto, mutual fund, or general investment advice.
6. Do NOT use emojis.
"""


GEMINI_FALLBACK_MODELS = [
    'gemini-flash-lite-latest',
    'gemini-3.5-flash-lite',
    'gemini-3.8-flash',
    'gemini-flash-latest',
]


def _resolve_provider_and_model(api_key: str, configured_provider: str, configured_model: str) -> tuple[str, str]:
    provider = configured_provider
    if not provider:
        if api_key.startswith('gsk_'):
            provider = 'groq'
        elif api_key.startswith('sk-'):
            provider = 'openai'
        else:
            # Both AIza... and AQ... keys from Google AI Studio work via Gemini v1beta
            provider = 'gemini'

    default_models = {
        'gemini': GEMINI_FALLBACK_MODELS[0],
        'vertex': GEMINI_FALLBACK_MODELS[0],
        'openai': 'gpt-4o-mini',
        'groq': 'llama-3.3-70b-versatile',
    }
    model = configured_model or default_models.get(provider, GEMINI_FALLBACK_MODELS[0])
    return provider, model


def format_deterministic_reply(data: dict) -> str:
    """Format verified Django ORM / embedding retrieval results without hallucination."""
    intent = data.get('intent')

    if intent in {'greeting', 'thank_you', 'farewell', 'unsupported', 'recurring_expenses'}:
        return data.get('message', "I don't have enough data in this application to answer that.")

    # ── Income Overview / Recent Income / Income Sources ──────────────────
    if intent in {'income_overview', 'recent_income', 'income_sources'}:
        if data.get('no_data'):
            return f"You have no recorded income entries for {data['period_label']}."

        lines = [
            f"Income summary ({data['period_label']}): {data['total_income_formatted']} across {data['income_count']} entry/entries (average {data['average_income_formatted']})."
        ]
        if data.get('sources_breakdown'):
            src_summary = ", ".join(
                f"{s['source']} ({s['amount_formatted']}, {s['percentage']}%)"
                for s in data['sources_breakdown'][:5]
            )
            lines.append(f"By source: {src_summary}.")
        if data.get('recent_incomes'):
            lines.append("Recent income entries:")
            for inc in data['recent_incomes'][:5]:
                note = f" - {inc['description']}" if inc.get('description') else ""
                lines.append(f"- {inc['source']}: +{inc['amount_formatted']} ({inc['date']}){note}")
        return "\n".join(lines)

    # ── Combined Overview ─────────────────────────────────────────────────
    if intent == 'combined_overview':
        if data.get('no_data'):
            return f"No income or expense records found for {data['period_label']}."
        lines = [
            f"Financial overview ({data['period_label']}):",
            f"- Total Income: +{data['total_income_formatted']} ({data['income_count']} entry/entries)",
            f"- Total Expenses: -{data['total_expenses_formatted']} ({data['expense_count']} transaction(s))",
            f"- Net Balance: {data['net_balance_formatted']}",
        ]
        if data.get('top_categories'):
            cats = ", ".join(f"{c['category']}: {c['amount_formatted']} ({c['percentage']}%)" for c in data['top_categories'][:3])
            lines.append(f"Top spending categories: {cats}.")
        if data.get('recent_incomes'):
            incs = ", ".join(f"{i['source']} (+{i['amount_formatted']}, {i['date']})" for i in data['recent_incomes'][:3])
            lines.append(f"Recent incomes: {incs}.")
        if data.get('recent_expenses'):
            exps = ", ".join(f"{e['title']} (-{e['amount_formatted']}, {e['date']})" for e in data['recent_expenses'][:3])
            lines.append(f"Recent expenses: {exps}.")
        return "\n".join(lines)

    # ── Merchant / Source Search ──────────────────────────────────────────
    if intent == 'merchant_search':
        if data.get('no_match'):
            return f"I couldn't find any {data['merchant']} transactions in your recorded expenses or income ({data['period_label']})."
        lines = []
        if data.get('expense_count', 0) > 0:
            lines.append(
                f"Expenses matching '{data['merchant']}' ({data['period_label']}): {data['expense_total_formatted']} across {data['expense_count']} transaction(s)."
            )
            for tx in data.get('expenses', [])[:3]:
                lines.append(f"- {tx['title']} ({tx['category']}): -{tx['amount_formatted']} ({tx['date']})")
        if data.get('income_count', 0) > 0:
            lines.append(
                f"Income matching '{data['merchant']}' ({data['period_label']}): {data['income_total_formatted']} across {data['income_count']} entry/entries."
            )
            for tx in data.get('incomes', [])[:3]:
                lines.append(f"- {tx['source']}: +{tx['amount_formatted']} ({tx['date']})")
        return "\n".join(lines)

    # ── Semantic Record Search ────────────────────────────────────────────
    if intent == 'semantic_record_search':
        if data.get('no_data'):
            return "I couldn't find any matching records in your Expense Tracker."
        lines = [f"Matching records from your Expense Tracker for '{data['query']}':"]
        if data.get('matched_incomes'):
            lines.append(f"Income matches (subtotal {data['matched_incomes_total_formatted']}):")
            for inc in data['matched_incomes']:
                lines.append(f"- {inc['source']}: +{inc['amount_formatted']} ({inc['date']})")
        if data.get('matched_expenses'):
            lines.append(f"Expense matches (subtotal {data['matched_expenses_total_formatted']}):")
            for exp in data['matched_expenses']:
                lines.append(f"- {exp['title']} ({exp['category']}): -{exp['amount_formatted']} ({exp['date']})")
        return "\n".join(lines)

    # ── Expense Summary ───────────────────────────────────────────────────
    if intent == 'expense_summary':
        if data.get('no_data'):
            return f"You have no recorded expenses for {data['period_label']}."
        lines = [
            f"For {data['period_label']}, you spent {data['total_expenses_formatted']} across {data['transaction_count']} transaction(s) (average {data['average_formatted']})."
        ]
        if data.get('largest_expense'):
            lg = data['largest_expense']
            lines.append(f"Largest expense: {lg['title']} ({lg['amount_formatted']}, {lg['category']} on {lg['date']}).")
        if data.get('top_categories'):
            top_list = ", ".join(f"{c['category']} ({c['amount_formatted']}, {c['percentage']}%)" for c in data['top_categories'][:3])
            lines.append(f"Top categories: {top_list}.")
        if data.get('recent_expenses'):
            rec = ", ".join(f"{r['title']} ({r['amount_formatted']}, {r['date']})" for r in data['recent_expenses'][:3])
            lines.append(f"Recent spending: {rec}.")
        return "\n".join(lines)

    # ── Category Analysis ─────────────────────────────────────────────────
    if intent == 'category_analysis':
        if data.get('no_data'):
            return f"You have no recorded {data['category']} expenses for {data['period_label']}."
        msg = (
            f"You spent {data['total_formatted']} on {data['category']} ({data['period_label']}) "
            f"across {data['transaction_count']} transaction(s), averaging {data['average_formatted']} "
            f"({data['percentage_of_total_spending']}% of your {data['overall_spending_formatted']} total spending)."
        )
        if data.get('largest_expense'):
            lg = data['largest_expense']
            msg += f"\nLargest transaction: {lg['title']} ({lg['amount_formatted']} on {lg['date']})."
        if data.get('budget'):
            b = data['budget']
            status = "exceeded" if b['exceeded'] else f"{b['remaining_formatted']} remaining"
            msg += f"\nMonthly budget limit: {b['limit_formatted']} ({status})."
        return msg

    # ── Comparison ────────────────────────────────────────────────────────
    if intent == 'comparison':
        if data.get('no_data'):
            return f"There are no recorded expenses in {data['period_a_label']} or {data['period_b_label']} to compare."
        pct_text = f" ({'+' if data['difference'] > 0 else ''}{data['percent_change']}%)" if data.get('percent_change') is not None else ""
        lines = [
            f"Spending comparison ({data['scope']}):",
            f"- {data['period_a_label']}: {data['period_a_formatted']}",
            f"- {data['period_b_label']}: {data['period_b_formatted']}",
            f"- Change: {data['direction']} by {data['difference_abs_formatted']}{pct_text}.",
        ]
        if data.get('top_increased_category'):
            inc = data['top_increased_category']
            lines.append(
                f"Largest category increase: {inc['category']} (+{inc['difference_formatted']}, from {inc['previous_formatted']} to {inc['current_formatted']})."
            )
        return "\n".join(lines)

    # ── Top Expenses ──────────────────────────────────────────────────────
    if intent == 'top_expenses':
        if data.get('no_data'):
            return f"No recorded expenses found for {data['period_label']}."
        lines = [f"Top {len(data['expenses'])} expense(s) ({data['period_label']}):"]
        for idx, item in enumerate(data['expenses'], start=1):
            lines.append(f"{idx}. {item['title']} — {item['amount_formatted']} ({item['category']}, {item['date']})")
        return "\n".join(lines)

    # ── Top Categories ────────────────────────────────────────────────────
    if intent == 'top_categories':
        if data.get('no_data'):
            return f"No recorded expenses found for {data['period_label']}."
        top = data['top_category']
        lines = [
            f"Most of your spending ({data['period_label']}) went to {top['category']} at {top['amount_formatted']} ({top['percentage']}% of {data['total_expenses_formatted']})."
        ]
        if len(data.get('categories', [])) > 1:
            others = ", ".join(f"{c['category']}: {c['amount_formatted']} ({c['percentage']}%)" for c in data['categories'][1:4])
            lines.append(f"Other categories: {others}.")
        return "\n".join(lines)

    # ── Income vs Expenses ────────────────────────────────────────────────
    if intent == 'income_vs_expenses':
        if data.get('no_data'):
            return f"No income or expense records found for {data['period_label']}."
        rate_str = f" (savings rate: {data['savings_rate']}%)" if data.get('savings_rate') is not None else ""
        return (
            f"Income vs Expenses ({data['period_label']}):\n"
            f"- Income: {data['total_income_formatted']} ({data['income_count']} entry/entries)\n"
            f"- Expenses: {data['total_expenses_formatted']} ({data['expense_count']} transaction(s))\n"
            f"- Net saved/remaining: {data['net_savings_formatted']}{rate_str}."
        )

    # ── Recent Transactions / Expenses ────────────────────────────────────
    if intent in {'recent_transactions', 'recent_expenses'}:
        if data.get('no_data'):
            return "You haven't recorded any matching transactions yet."
        lines = [f"Your {len(data['items'])} most recent transaction(s):"]
        for item in data['items']:
            sign = "+" if item['type'] == 'income' else "-"
            lines.append(f"- {item['title']} ({item['category']}): {sign}{item['amount_formatted']} on {item['date']}")
        return "\n".join(lines)

    # ── 6-Month Spending Trend ────────────────────────────────────────────
    if intent == 'spending_trend':
        if data.get('no_data'):
            return f"You have no recorded expenses over the last {data['months_count']} months."
        lines = [f"Spending trend over the last {data['months_count']} months (total {data['total_formatted']}, average {data['average_monthly_formatted']}/month):"]
        for pt in data['monthly_points']:
            lines.append(f"- {pt['month']}: {pt['amount_formatted']}")
        return "\n".join(lines)

    # ── Budget Status ─────────────────────────────────────────────────────
    if intent == 'budget_status':
        if data.get('no_data'):
            return f"You have no budgets set for {data['period_label']}."
        lines = [f"Budget status for {data['period_label']}:"]
        for b in data['budgets']:
            state = "Limit exceeded" if b['exceeded'] else f"{b['remaining_formatted']} left"
            lines.append(f"- {b['category']}: {b['spent_formatted']} / {b['limit_formatted']} ({b['percent_used']}%, {state})")
        return "\n".join(lines)

    return "I analyzed your Expense Tracker records, but couldn't format a summary for that question."


def _call_gemini(api_key: str, model: str, user_prompt: str, history: list[dict], timeout: int, endpoint_base: str) -> str:
    url = f"{endpoint_base}/{model}:generateContent"
    contents = []
    for turn in history[-4:]:
        role = 'model' if turn.get('role') == 'assistant' else 'user'
        contents.append({'role': role, 'parts': [{'text': turn.get('content', '')}]})
    contents.append({'role': 'user', 'parts': [{'text': user_prompt}]})

    payload = {
        'system_instruction': {'parts': [{'text': SYSTEM_PROMPT}]},
        'contents': contents,
        'generationConfig': {'temperature': 0.2, 'maxOutputTokens': 380},
    }
    resp = requests.post(url, params={'key': api_key}, json=payload, timeout=timeout)
    resp.raise_for_status()
    body = resp.json()
    candidates = body.get('candidates') or []
    if not candidates:
        raise ValueError("Empty Gemini candidates")
    parts = candidates[0].get('content', {}).get('parts') or []
    text = "".join(p.get('text', '') for p in parts).strip()
    if not text:
        raise ValueError("Empty Gemini response text")
    return text


def _call_openai_compatible(base_url: str, api_key: str, model: str, user_prompt: str, history: list[dict], timeout: int) -> str:
    messages = [{'role': 'system', 'content': SYSTEM_PROMPT}]
    for turn in history[-4:]:
        role = turn.get('role')
        if role in ('user', 'assistant'):
            messages.append({'role': role, 'content': turn.get('content', '')})
    messages.append({'role': 'user', 'content': user_prompt})

    resp = requests.post(
        base_url,
        headers={'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'},
        json={'model': model, 'messages': messages, 'temperature': 0.2, 'max_tokens': 380},
        timeout=timeout,
    )
    resp.raise_for_status()
    body = resp.json()
    choices = body.get('choices') or []
    if not choices:
        raise ValueError("Empty completion choices")
    text = (choices[0].get('message', {}).get('content') or '').strip()
    if not text:
        raise ValueError("Empty completion content")
    return text


def generate_grounded_reply(user_message: str, query_result: dict, history: list[dict]) -> dict:
    """Generate a grounded reply using the AI provider, falling back to verified deterministic text."""
    intent = query_result.get('intent')

    if intent in {'greeting', 'thank_you', 'farewell', 'unsupported', 'recurring_expenses'} or query_result.get('no_match') or query_result.get('no_data'):
        return {'reply': format_deterministic_reply(query_result), 'used_ai': False}

    api_key = getattr(settings, 'AI_API_KEY', '')
    if not api_key:
        return {'reply': format_deterministic_reply(query_result), 'used_ai': False}

    provider, model = _resolve_provider_and_model(
        api_key,
        getattr(settings, 'AI_PROVIDER', ''),
        getattr(settings, 'AI_MODEL', ''),
    )
    timeout = getattr(settings, 'AI_TIMEOUT_SECONDS', 15)

    # Strip verbose retrieval telemetry before sending payload to LLM
    llm_payload = {k: v for k, v in query_result.items() if k != 'retrieval'}
    user_prompt = (
        f"User question: {user_message}\n\n"
        f"Verified Expense Tracker data (JSON):\n{json.dumps(llm_payload, ensure_ascii=False)}"
    )

    try:
        if provider == 'openai':
            reply = _call_openai_compatible(
                'https://api.openai.com/v1/chat/completions', api_key, model, user_prompt, history, timeout
            )
            return {'reply': reply, 'used_ai': True, 'model': model}
        if provider == 'groq':
            reply = _call_openai_compatible(
                'https://api.groq.com/openai/v1/chat/completions', api_key, model, user_prompt, history, timeout
            )
            return {'reply': reply, 'used_ai': True, 'model': model}

        endpoint_base = (
            'https://aiplatform.googleapis.com/v1/publishers/google/models'
            if provider == 'vertex'
            else 'https://generativelanguage.googleapis.com/v1beta/models'
        )
        candidate_models = [model] + [m for m in GEMINI_FALLBACK_MODELS if m != model]
        last_exc = None
        for candidate in candidate_models:
            try:
                reply = _call_gemini(api_key, candidate, user_prompt, history, timeout, endpoint_base)
                return {'reply': reply, 'used_ai': True, 'model': candidate}
            except requests.HTTPError as exc:
                status_code = exc.response.status_code if exc.response is not None else None
                last_exc = exc
                if status_code in (404, 429, 503):
                    logger.warning("Gemini model %s returned HTTP %s; trying fallback model", candidate, status_code)
                    continue
                raise
            except requests.Timeout as exc:
                last_exc = exc
                logger.warning("Gemini model %s timed out; trying fallback model", candidate)
                continue

        if last_exc is not None:
            raise last_exc
        raise ValueError("No Gemini model succeeded")

    except requests.Timeout:
        logger.warning("AI provider request timed out (%s)", provider)
        return {
            'reply': format_deterministic_reply(query_result),
            'used_ai': False,
            'notice': 'AI response timed out; showing verified tracker calculations.',
        }
    except requests.HTTPError as exc:
        status_code = exc.response.status_code if exc.response is not None else None
        logger.warning("AI provider HTTP error (%s, status=%s)", provider, status_code)
        notice = (
            'AI rate limit reached; showing verified tracker calculations.'
            if status_code == 429
            else 'AI service temporarily unavailable; showing verified tracker calculations.'
        )
        return {
            'reply': format_deterministic_reply(query_result),
            'used_ai': False,
            'notice': notice,
        }
    except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
        logger.warning("AI provider failure (%s): %s", provider, exc.__class__.__name__)
        return {
            'reply': format_deterministic_reply(query_result),
            'used_ai': False,
            'notice': 'AI service temporarily unavailable; showing verified tracker calculations.',
        }
