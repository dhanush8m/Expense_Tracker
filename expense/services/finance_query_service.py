import calendar
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from django.db.models import Q, Sum, Count
from django.utils import timezone

from expense.models import Expense, Income, Category, Budget


# Questions outside Expense Tracker personal data (investment/financial advice, general trivia)
UNSUPPORTED_PATTERNS = [
    r'\b(stock|stocks|share market|equity|nifty|sensex|nasdaq|s&p)\b',
    r'\b(bitcoin|btc|crypto|cryptocurrency|ethereum|eth|coin)\b',
    r'\b(mutual fund|mutual funds|sip|etf|index fund|bonds|gold investment)\b',
    r'\b(should i buy|should i invest|where should i invest|investment advice|financial advice|tax advice|which fund)\b',
    r'\b(forex|trading strategy|options trading|futures)\b',
    r'\b(weather|recipe|joke|poem|cricket|football|movie)\b',
]

# Synonym hints mapped to possible category keywords in the user's DB
CATEGORY_SYNONYMS = {
    'transportation': ['transport', 'travel', 'commute', 'cab', 'fuel'],
    'dining': ['food', 'dining', 'restaurant'],
    'eating': ['food', 'dining'],
    'groceries': ['groceries', 'food'],
    'grocery': ['groceries', 'food'],
    'utilities': ['bills', 'utilities', 'electricity', 'water'],
    'utility': ['bills', 'utilities'],
    'medical': ['health', 'medical', 'healthcare'],
    'medicine': ['health', 'medical'],
    'clothes': ['shopping', 'clothing'],
    'rent': ['housing', 'rent', 'bills'],
    'movies': ['entertainment'],
}

GENERIC_STOPWORDS = {
    'money', 'expense', 'expenses', 'spending', 'spent', 'spend', 'income',
    'budget', 'budgets', 'category', 'categories', 'transaction', 'transactions',
    'month', 'year', 'week', 'today', 'yesterday', 'recent', 'biggest', 'largest',
    'top', 'most', 'total', 'average', 'save', 'saved', 'saving', 'savings',
    'compare', 'comparison', 'percentage', 'percent', 'anything', 'everything',
    'all', 'my', 'me', 'the', 'this', 'last', 'that', 'these', 'those',
}

MONTH_LOOKUP = {}
for idx in range(1, 13):
    MONTH_LOOKUP[calendar.month_name[idx].lower()] = idx
    MONTH_LOOKUP[calendar.month_abbr[idx].lower()] = idx


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    """Shift (year, month) by `delta` calendar months."""
    total_months = (year * 12 + (month - 1)) + delta
    new_year, zero_month = divmod(total_months, 12)
    return new_year, zero_month + 1


def _month_bounds(year: int, month: int) -> tuple[date, date]:
    """Return (first_day, last_day) for a calendar month."""
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last_day)


def _format_currency(amount: Decimal) -> str:
    """Format Decimal as clean INR string without trailing .00 if whole."""
    quantized = amount.quantize(Decimal('0.01'))
    if quantized == quantized.to_integral():
        return f"₹{int(quantized):,}"
    return f"₹{quantized:,.2f}"


def _parse_single_date(token: str, default_year: int) -> date | None:
    """Parse common human or ISO date tokens like '2026-11-01', 'November 1', '1 Nov 2026'."""
    cleaned = re.sub(r'(\d+)(st|nd|rd|th)\b', r'\1', token.strip(), flags=re.IGNORECASE)
    cleaned = cleaned.replace(',', ' ')
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()

    for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%B %d %Y', '%b %d %Y', '%d %B %Y', '%d %b %Y'):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue

    for fmt in ('%B %d', '%b %d', '%d %B', '%d %b'):
        try:
            parsed = datetime.strptime(cleaned, fmt).date()
            return date(default_year, parsed.month, parsed.day)
        except ValueError:
            continue

    return None


def _extract_time_period(text: str, today: date) -> dict | None:
    """
    Extract structured time range from a user message.
    Returns dict with keys: key, label, start_date, end_date, month, year; or None if unspecified.
    """
    lower = text.lower()

    # 1. Custom date range: "between X and Y" or "from X to Y"
    range_match = re.search(
        r'(?:between|from)\s+([a-z0-9,\-\/\s]+?)\s+(?:and|to)\s+([a-z0-9,\-\/\s]+?)(?:\?|$|\.|,|\bin\b|\bon\b)',
        lower,
    )
    if range_match:
        d1 = _parse_single_date(range_match.group(1), today.year)
        d2 = _parse_single_date(range_match.group(2), today.year)
        if d1 and d2:
            start_d, end_d = (d1, d2) if d1 <= d2 else (d2, d1)
            return {
                'key': 'custom',
                'label': f"{start_d.strftime('%d %b %Y')} to {end_d.strftime('%d %b %Y')}",
                'start_date': start_d,
                'end_date': end_d,
                'month': start_d.month if (start_d.year == end_d.year and start_d.month == end_d.month) else None,
                'year': start_d.year if start_d.year == end_d.year else None,
            }

    if re.search(r'\btoday\b', lower):
        return {
            'key': 'today',
            'label': 'today',
            'start_date': today,
            'end_date': today,
            'month': today.month,
            'year': today.year,
        }

    if re.search(r'\byesterday\b', lower):
        yest = today - timedelta(days=1)
        return {
            'key': 'yesterday',
            'label': 'yesterday',
            'start_date': yest,
            'end_date': yest,
            'month': yest.month,
            'year': yest.year,
        }

    if re.search(r'\bthis week\b', lower):
        start_w = today - timedelta(days=today.weekday())
        return {
            'key': 'this_week',
            'label': 'this week',
            'start_date': start_w,
            'end_date': today,
            'month': None,
            'year': None,
        }

    if re.search(r'\blast week\b', lower):
        start_this_w = today - timedelta(days=today.weekday())
        start_last_w = start_this_w - timedelta(days=7)
        end_last_w = start_this_w - timedelta(days=1)
        return {
            'key': 'last_week',
            'label': 'last week',
            'start_date': start_last_w,
            'end_date': end_last_w,
            'month': None,
            'year': None,
        }

    if re.search(r'\bthis month\b|\bcurrent month\b', lower):
        start_m, end_m = _month_bounds(today.year, today.month)
        return {
            'key': 'this_month',
            'label': f"this month ({today.strftime('%B %Y')})",
            'start_date': start_m,
            'end_date': end_m,
            'month': today.month,
            'year': today.year,
        }

    if re.search(r'\blast month\b|\bprevious month\b', lower):
        ly, lm = _shift_month(today.year, today.month, -1)
        start_m, end_m = _month_bounds(ly, lm)
        return {
            'key': 'last_month',
            'label': f"last month ({start_m.strftime('%B %Y')})",
            'start_date': start_m,
            'end_date': end_m,
            'month': lm,
            'year': ly,
        }

    if re.search(r'\bthis year\b|\bcurrent year\b', lower):
        return {
            'key': 'this_year',
            'label': f"this year ({today.year})",
            'start_date': date(today.year, 1, 1),
            'end_date': date(today.year, 12, 31),
            'month': None,
            'year': today.year,
        }

    if re.search(r'\blast year\b|\bprevious year\b', lower):
        py = today.year - 1
        return {
            'key': 'last_year',
            'label': f"last year ({py})",
            'start_date': date(py, 1, 1),
            'end_date': date(py, 12, 31),
            'month': None,
            'year': py,
        }

    # Explicit month name (e.g., "in October", "November 2026")
    month_pattern = r'\b(' + '|'.join(sorted(MONTH_LOOKUP.keys(), key=len, reverse=True)) + r')(?:\s+(\d{4}))?\b'
    m_match = re.search(month_pattern, lower)
    if m_match:
        m_num = MONTH_LOOKUP[m_match.group(1)]
        y_num = int(m_match.group(2)) if m_match.group(2) else today.year
        start_m, end_m = _month_bounds(y_num, m_num)
        return {
            'key': f"month_{y_num}_{m_num}",
            'label': start_m.strftime('%B %Y'),
            'start_date': start_m,
            'end_date': end_m,
            'month': m_num,
            'year': y_num,
        }

    # Explicit standalone year (e.g., "in 2026")
    y_match = re.search(r'\b(20\d{2})\b', lower)
    if y_match:
        y_num = int(y_match.group(1))
        return {
            'key': f"year_{y_num}",
            'label': f"year {y_num}",
            'start_date': date(y_num, 1, 1),
            'end_date': date(y_num, 12, 31),
            'month': None,
            'year': y_num,
        }

    return None


def _match_user_category(text: str, user_categories: list[Category]) -> Category | None:
    """Match a category mentioned in text against the user's available categories."""
    lower = text.lower()

    # Direct match (longest category names first)
    for cat in sorted(user_categories, key=lambda c: len(c.name), reverse=True):
        if re.search(r'\b' + re.escape(cat.name.lower()) + r'\b', lower):
            return cat

    # Synonym match against existing user categories
    for word, aliases in CATEGORY_SYNONYMS.items():
        if re.search(r'\b' + re.escape(word) + r'\b', lower):
            for alias in aliases:
                for cat in user_categories:
                    if alias in cat.name.lower():
                        return cat

    return None


def _extract_merchant_term(text: str) -> str | None:
    """Extract a potential merchant or item term from queries like 'spend on Netflix'."""
    cleaned = re.sub(
        r'\b(today|yesterday|this week|last week|this month|last month|this year|last year)\b',
        '',
        text,
        flags=re.IGNORECASE,
    )
    month_pat = r'\b(?:in|for|during)\s+(' + '|'.join(sorted(MONTH_LOOKUP.keys(), key=len, reverse=True)) + r')(?:\s+\d{4})?\b'
    cleaned = re.sub(month_pat, '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'[?!.,"\']', ' ', cleaned)

    patterns = [
        r'(?:spent|spend|spending|paid|pay)\s+(?:on|at|for|to)\s+([a-zA-Z0-9&\-\s]{2,40})$',
        r'(?:merchant|store|vendor|transactions?\s+(?:for|at|on))\s+([a-zA-Z0-9&\-\s]{2,40})$',
    ]
    for pat in patterns:
        match = re.search(pat, cleaned.strip(), flags=re.IGNORECASE)
        if match:
            candidate = re.sub(r'\s+', ' ', match.group(1)).strip()
            words = [w.lower() for w in candidate.split()]
            if candidate and not all(w in GENERIC_STOPWORDS for w in words):
                # Strip trailing prepositions/articles
                filtered = [w for w in candidate.split() if w.lower() not in {'the', 'a', 'an', 'in', 'for'}]
                term = ' '.join(filtered).strip()
                if len(term) >= 2 and term.lower() not in GENERIC_STOPWORDS:
                    return term
    return None


def _is_unsupported_question(text: str) -> bool:
    """Detect out-of-scope financial advice or general non-tracker queries."""
    lower = text.lower()
    for pat in UNSUPPORTED_PATTERNS:
        if re.search(pat, lower):
            return True
    return False


def _filter_by_period(qs, period: dict | None):
    """Apply inclusive date bounds when a period dict is provided."""
    if not period:
        return qs
    return qs.filter(date__gte=period['start_date'], date__lte=period['end_date'])


def _compute_category_breakdown(exp_qs, total_spent: Decimal) -> list[dict]:
    """Return sorted per-category totals and percentage shares."""
    rows = (
        exp_qs.values('category__id', 'category__name')
        .annotate(total=Sum('amount'), count=Count('id'))
        .order_by('-total')
    )
    breakdown = []
    for row in rows:
        amt = row['total'] or Decimal('0.00')
        pct = float((amt / total_spent) * 100) if total_spent > 0 else 0.0
        breakdown.append({
            'category': row['category__name'],
            'amount': float(amt),
            'amount_formatted': _format_currency(amt),
            'count': row['count'],
            'percentage': round(pct, 1),
        })
    return breakdown


def _resolve_plan(message: str, user, session_context: dict) -> dict:
    """
    Determine intent, time period, category, and merchant using the user's message
    and short conversation context for follow-ups.
    """
    today = timezone.now().date()
    lower = message.lower().strip()

    if _is_unsupported_question(lower):
        return {'intent': 'unsupported'}

    user_categories = list(
        Category.objects.filter(Q(user=user) | Q(user__isnull=True)).order_by('name')
    )
    period = _extract_time_period(message, today)
    matched_category = _match_user_category(message, user_categories)

    # Check if this is a short follow-up like "What about last month?" or "And food?"
    is_short_followup = (
        len(lower.split()) <= 6
        and bool(re.match(r'^(what about|how about|and|what of|same for)\b', lower))
        and session_context
    )

    # 1. Recurring expenses check (explicitly unsupported in current DB schema)
    if re.search(r'\brecurring\b|\bsubscriptions?\b|\bauto[- ]?pay\b', lower):
        return {'intent': 'recurring_expenses'}

    # 2. 6-month / multi-month trend
    if re.search(r'\btrend\b|\blast\s+6\s+months\b|\bpast\s+6\s+months\b|\bchanged over\b', lower):
        return {'intent': 'spending_trend', 'months': 6}

    # 3. Comparison (this month vs last month, increase, which category increased most)
    if re.search(r'\bcompare\b|\bcompared\b|\bversus\b|\bvs\b|\bincrease\b|\bdecreased?\b|\bmore than last\b|\bless than last\b', lower):
        curr_start, curr_end = _month_bounds(today.year, today.month)
        ly, lm = _shift_month(today.year, today.month, -1)
        prev_start, prev_end = _month_bounds(ly, lm)
        return {
            'intent': 'comparison',
            'period_a': {
                'key': 'this_month',
                'label': f"this month ({curr_start.strftime('%B %Y')})",
                'start_date': curr_start,
                'end_date': curr_end,
                'month': today.month,
                'year': today.year,
            },
            'period_b': {
                'key': 'last_month',
                'label': f"last month ({prev_start.strftime('%B %Y')})",
                'start_date': prev_start,
                'end_date': prev_end,
                'month': lm,
                'year': ly,
            },
            'category': matched_category,
        }

    # 4. Budget status
    if re.search(r'\bbudget\b|\bbudgets\b|\bover limit\b|\bwithin limit\b', lower):
        target_period = period or _extract_time_period('this month', today)
        return {
            'intent': 'budget_status',
            'period': target_period,
            'category': matched_category,
        }

    # 5. Recent transactions/expenses
    if re.search(r'\brecent\b|\blatest\b|\blast\s+\d+\s+(expenses|transactions)\b', lower):
        return {
            'intent': 'recent_transactions',
            'period': period,
            'include_income': 'transaction' in lower or 'income' in lower,
            'limit': 5,
        }

    # 6. Top / Biggest expenses
    if re.search(r'\bbiggest\b|\blargest\b|\bhighest\b|\btop\s*\d*\s*(expenses?|spending|purchases?)\b', lower):
        num_match = re.search(r'\btop\s*(\d+)\b', lower)
        limit = min(int(num_match.group(1)), 10) if num_match else (1 if re.search(r'\b(was|is)\s+(my|the)\s+(biggest|largest|highest)\b', lower) else 5)
        return {
            'intent': 'top_expenses',
            'period': period,
            'category': matched_category,
            'limit': limit,
        }

    # 7. Income vs Expenses / Savings / Net Balance
    if re.search(r'\bincome\b|\bsave\b|\bsaved\b|\bsavings\b|\bearn\b|\bearned\b|\bnet balance\b|\bbalance\b', lower):
        return {
            'intent': 'income_vs_expenses',
            'period': period,
        }

    # 8. Top spending categories ("Where did most of my money go?", "What category did I spend the most on?")
    if re.search(r'\bwhere did most\b|\bmost of my money\b|\btakes most\b|\bhighest category\b|\bwhich category\b|\bwhat category\b|\btop categor', lower):
        return {
            'intent': 'top_categories',
            'period': period,
        }

    # 9. Category-specific analysis
    if matched_category:
        resolved_period = period if period is not None else (session_context.get('last_period') if is_short_followup else None)
        return {
            'intent': 'category_analysis',
            'category': matched_category,
            'period': resolved_period,
        }

    # 10. Follow-up resolution (e.g. "What about last month?")
    if is_short_followup:
        prev_intent = session_context.get('last_intent')
        prev_cat_id = session_context.get('last_category_id')
        prev_merchant = session_context.get('last_merchant')
        resolved_period = period or session_context.get('last_period')

        prev_cat = None
        if prev_cat_id:
            prev_cat = Category.objects.filter(
                Q(user=user) | Q(user__isnull=True), id=prev_cat_id
            ).first()

        if prev_intent == 'category_analysis' and prev_cat:
            return {'intent': 'category_analysis', 'category': prev_cat, 'period': resolved_period}
        if prev_intent == 'merchant_search' and prev_merchant:
            return {'intent': 'merchant_search', 'merchant': prev_merchant, 'period': resolved_period}
        if prev_intent in {'expense_summary', 'income_vs_expenses', 'top_categories', 'top_expenses'}:
            return {'intent': prev_intent, 'period': resolved_period, 'limit': 5}

    # 11. Merchant / item search (e.g. "How much did I spend on Netflix?")
    merchant_term = _extract_merchant_term(message)
    if merchant_term:
        return {
            'intent': 'merchant_search',
            'merchant': merchant_term,
            'period': period,
        }

    # 12. General Expense Summary (default for spend/summary questions)
    if re.search(r'\bspend\b|\bspent\b|\bspending\b|\bexpense\b|\bexpenses\b|\bsummary\b|\boverview\b|\bhow much\b', lower) or period:
        return {
            'intent': 'expense_summary',
            'period': period or _extract_time_period('this month', today),
        }

    return {'intent': 'unsupported'}


def _serialize_period(period: dict | None) -> dict | None:
    """Convert date objects in period dict to ISO strings for session storage."""
    if not period:
        return None
    return {
        'key': period['key'],
        'label': period['label'],
        'start_date': period['start_date'].isoformat(),
        'end_date': period['end_date'].isoformat(),
        'month': period.get('month'),
        'year': period.get('year'),
    }


def _deserialize_period(raw: dict | None) -> dict | None:
    """Restore date objects from serialized session period dict."""
    if not raw:
        return None
    return {
        'key': raw['key'],
        'label': raw['label'],
        'start_date': date.fromisoformat(raw['start_date']),
        'end_date': date.fromisoformat(raw['end_date']),
        'month': raw.get('month'),
        'year': raw.get('year'),
    }


def execute_financial_query(user, message: str, session_context: dict | None = None) -> tuple[dict, dict]:
    """
    Execute strict user-scoped ORM queries and Decimal calculations for the user's question.
    Returns (query_result_dict, updated_session_context).
    """
    original_ctx = dict(session_context or {})
    parsed_ctx = dict(original_ctx)
    if parsed_ctx.get('last_period'):
        parsed_ctx['last_period'] = _deserialize_period(parsed_ctx['last_period'])

    plan = _resolve_plan(message, user, parsed_ctx)
    intent = plan['intent']
    today = timezone.now().date()

    new_context = {
        'last_intent': intent,
        'last_category_id': plan['category'].id if plan.get('category') else None,
        'last_merchant': plan.get('merchant'),
        'last_period': _serialize_period(plan.get('period')),
    }

    if intent == 'unsupported':
        return {
            'intent': 'unsupported',
            'supported': False,
            'message': (
                "I can help analyze the financial information recorded in your Expense Tracker, "
                "but I don't have enough data in this application to answer that."
            ),
        }, original_ctx

    if intent == 'recurring_expenses':
        return {
            'intent': 'recurring_expenses',
            'supported': True,
            'no_recurring_feature': True,
            'message': (
                "Your Expense Tracker does not currently have a recurring-expenses or subscription "
                "tracking model, so I cannot list recurring bills without guessing. You can ask about "
                "a specific merchant (for example, 'How much did I spend on Netflix?') to check your "
                "recorded expenses."
            ),
        }, new_context

    if intent == 'expense_summary':
        period = plan['period']
        exp_qs = _filter_by_period(Expense.objects.filter(user=user).select_related('category'), period)
        agg = exp_qs.aggregate(total=Sum('amount'), count=Count('id'))
        total = agg['total'] or Decimal('0.00')
        count = agg['count'] or 0
        avg = (total / count) if count > 0 else Decimal('0.00')
        largest = exp_qs.order_by('-amount', '-date').first()
        top_cats = _compute_category_breakdown(exp_qs, total)[:5]

        return {
            'intent': intent,
            'supported': True,
            'period_label': period['label'] if period else 'all time',
            'total_expenses': float(total),
            'total_expenses_formatted': _format_currency(total),
            'transaction_count': count,
            'average_formatted': _format_currency(avg),
            'largest_expense': {
                'title': largest.title,
                'amount_formatted': _format_currency(largest.amount),
                'category': largest.category.name,
                'date': largest.date.strftime('%d %b %Y'),
            } if largest else None,
            'top_categories': top_cats,
            'no_data': count == 0,
        }, new_context

    if intent == 'category_analysis':
        cat = plan['category']
        period = plan.get('period')
        all_exp_qs = _filter_by_period(Expense.objects.filter(user=user), period)
        cat_exp_qs = all_exp_qs.filter(category=cat).select_related('category')

        overall_total = all_exp_qs.aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
        cat_agg = cat_exp_qs.aggregate(total=Sum('amount'), count=Count('id'))
        cat_total = cat_agg['total'] or Decimal('0.00')
        cat_count = cat_agg['count'] or 0
        cat_avg = (cat_total / cat_count) if cat_count > 0 else Decimal('0.00')
        largest = cat_exp_qs.order_by('-amount', '-date').first()
        pct_of_spending = float((cat_total / overall_total) * 100) if overall_total > 0 else 0.0

        budget_info = None
        if period and period.get('month') and period.get('year'):
            budget = Budget.objects.filter(
                user=user, category=cat, month=period['month'], year=period['year']
            ).first()
            if budget:
                budget_info = {
                    'limit_formatted': _format_currency(budget.amount),
                    'remaining_formatted': _format_currency(budget.amount - cat_total),
                    'exceeded': cat_total > budget.amount,
                }

        return {
            'intent': intent,
            'supported': True,
            'category': cat.name,
            'period_label': period['label'] if period else 'all recorded time',
            'total_amount': float(cat_total),
            'total_formatted': _format_currency(cat_total),
            'transaction_count': cat_count,
            'average_formatted': _format_currency(cat_avg),
            'percentage_of_total_spending': round(pct_of_spending, 1),
            'overall_spending_formatted': _format_currency(overall_total),
            'largest_expense': {
                'title': largest.title,
                'amount_formatted': _format_currency(largest.amount),
                'date': largest.date.strftime('%d %b %Y'),
            } if largest else None,
            'budget': budget_info,
            'no_data': cat_count == 0,
        }, new_context

    if intent == 'comparison':
        pa = plan['period_a']
        pb = plan['period_b']
        cat = plan.get('category')

        qs_a = _filter_by_period(Expense.objects.filter(user=user).select_related('category'), pa)
        qs_b = _filter_by_period(Expense.objects.filter(user=user).select_related('category'), pb)
        if cat:
            qs_a = qs_a.filter(category=cat)
            qs_b = qs_b.filter(category=cat)

        total_a = qs_a.aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
        total_b = qs_b.aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
        diff = total_a - total_b
        pct_change = float((diff / total_b) * 100) if total_b > 0 else None

        # Per-category changes to answer "Which category increased the most?"
        map_a = {r['category__name']: r['total'] for r in qs_a.values('category__name').annotate(total=Sum('amount'))}
        map_b = {r['category__name']: r['total'] for r in qs_b.values('category__name').annotate(total=Sum('amount'))}
        all_cat_names = set(map_a.keys()) | set(map_b.keys())
        category_changes = []
        for cname in all_cat_names:
            val_a = map_a.get(cname, Decimal('0.00'))
            val_b = map_b.get(cname, Decimal('0.00'))
            delta = val_a - val_b
            category_changes.append({
                'category': cname,
                'current_formatted': _format_currency(val_a),
                'previous_formatted': _format_currency(val_b),
                'difference': float(delta),
                'difference_formatted': _format_currency(abs(delta)),
                'direction': 'increased' if delta > 0 else ('decreased' if delta < 0 else 'unchanged'),
            })
        category_changes.sort(key=lambda x: x['difference'], reverse=True)

        return {
            'intent': intent,
            'supported': True,
            'scope': cat.name if cat else 'All categories',
            'period_a_label': pa['label'],
            'period_a_formatted': _format_currency(total_a),
            'period_b_label': pb['label'],
            'period_b_formatted': _format_currency(total_b),
            'difference': float(diff),
            'difference_abs_formatted': _format_currency(abs(diff)),
            'direction': 'increased' if diff > 0 else ('decreased' if diff < 0 else 'unchanged'),
            'percent_change': round(pct_change, 1) if pct_change is not None else None,
            'category_changes': category_changes[:5],
            'top_increased_category': category_changes[0] if (category_changes and category_changes[0]['difference'] > 0) else None,
            'no_data': total_a == 0 and total_b == 0,
        }, new_context

    if intent == 'top_expenses':
        period = plan.get('period')
        cat = plan.get('category')
        limit = plan.get('limit', 5)
        exp_qs = _filter_by_period(Expense.objects.filter(user=user).select_related('category'), period)
        if cat:
            exp_qs = exp_qs.filter(category=cat)
        top_items = list(exp_qs.order_by('-amount', '-date')[:limit])

        return {
            'intent': intent,
            'supported': True,
            'period_label': period['label'] if period else 'all recorded time',
            'limit': limit,
            'expenses': [
                {
                    'title': e.title,
                    'amount_formatted': _format_currency(e.amount),
                    'category': e.category.name,
                    'date': e.date.strftime('%d %b %Y'),
                }
                for e in top_items
            ],
            'no_data': len(top_items) == 0,
        }, new_context

    if intent == 'top_categories':
        period = plan.get('period')
        exp_qs = _filter_by_period(Expense.objects.filter(user=user).select_related('category'), period)
        total = exp_qs.aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
        categories = _compute_category_breakdown(exp_qs, total)

        return {
            'intent': intent,
            'supported': True,
            'period_label': period['label'] if period else 'all recorded time',
            'total_expenses_formatted': _format_currency(total),
            'top_category': categories[0] if categories else None,
            'categories': categories[:6],
            'no_data': len(categories) == 0,
        }, new_context

    if intent == 'income_vs_expenses':
        period = plan.get('period')
        inc_qs = _filter_by_period(Income.objects.filter(user=user), period)
        exp_qs = _filter_by_period(Expense.objects.filter(user=user), period)

        inc_agg = inc_qs.aggregate(total=Sum('amount'), count=Count('id'))
        exp_agg = exp_qs.aggregate(total=Sum('amount'), count=Count('id'))
        total_inc = inc_agg['total'] or Decimal('0.00')
        total_exp = exp_agg['total'] or Decimal('0.00')
        net = total_inc - total_exp
        savings_rate = float((net / total_inc) * 100) if total_inc > 0 else None

        return {
            'intent': intent,
            'supported': True,
            'period_label': period['label'] if period else 'all recorded time',
            'total_income_formatted': _format_currency(total_inc),
            'income_count': inc_agg['count'] or 0,
            'total_expenses_formatted': _format_currency(total_exp),
            'expense_count': exp_agg['count'] or 0,
            'net_savings': float(net),
            'net_savings_formatted': _format_currency(net),
            'savings_rate': round(savings_rate, 1) if savings_rate is not None else None,
            'recent_income_sources': [
                {'source': i.source, 'amount_formatted': _format_currency(i.amount), 'date': i.date.strftime('%d %b %Y')}
                for i in inc_qs.order_by('-date')[:5]
            ],
            'no_data': (inc_agg['count'] or 0) == 0 and (exp_agg['count'] or 0) == 0,
        }, new_context

    if intent == 'recent_transactions':
        period = plan.get('period')
        limit = plan.get('limit', 5)
        exp_qs = _filter_by_period(Expense.objects.filter(user=user).select_related('category'), period).order_by('-date', '-created_at')[:limit]
        items = [
            {
                'type': 'expense',
                'title': e.title,
                'category': e.category.name,
                'amount_formatted': _format_currency(e.amount),
                'date': e.date.strftime('%d %b %Y'),
            }
            for e in exp_qs
        ]
        if plan.get('include_income'):
            inc_qs = _filter_by_period(Income.objects.filter(user=user), period).order_by('-date', '-created_at')[:limit]
            for i in inc_qs:
                items.append({
                    'type': 'income',
                    'title': i.source,
                    'category': 'Income',
                    'amount_formatted': _format_currency(i.amount),
                    'date': i.date.strftime('%d %b %Y'),
                })
            items.sort(key=lambda x: datetime.strptime(x['date'], '%d %b %Y'), reverse=True)
            items = items[:limit]

        return {
            'intent': intent,
            'supported': True,
            'period_label': period['label'] if period else 'most recent',
            'items': items,
            'no_data': len(items) == 0,
        }, new_context

    if intent == 'spending_trend':
        months_count = plan.get('months', 6)
        monthly_points = []
        total_6m = Decimal('0.00')
        for offset in range(-(months_count - 1), 1):
            y, m = _shift_month(today.year, today.month, offset)
            start_m, end_m = _month_bounds(y, m)
            m_total = Expense.objects.filter(
                user=user, date__gte=start_m, date__lte=end_m
            ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
            total_6m += m_total
            monthly_points.append({
                'month': start_m.strftime('%b %Y'),
                'amount': float(m_total),
                'amount_formatted': _format_currency(m_total),
            })

        avg_monthly = total_6m / months_count
        return {
            'intent': intent,
            'supported': True,
            'months_count': months_count,
            'monthly_points': monthly_points,
            'total_formatted': _format_currency(total_6m),
            'average_monthly_formatted': _format_currency(avg_monthly),
            'no_data': total_6m == 0,
        }, new_context

    if intent == 'budget_status':
        period = plan['period']
        b_month = period.get('month') or today.month
        b_year = period.get('year') or today.year
        budgets_qs = Budget.objects.filter(user=user, month=b_month, year=b_year).select_related('category')
        if plan.get('category'):
            budgets_qs = budgets_qs.filter(category=plan['category'])

        start_m, end_m = _month_bounds(b_year, b_month)
        budget_rows = []
        for b in budgets_qs:
            spent = Expense.objects.filter(
                user=user, category=b.category, date__gte=start_m, date__lte=end_m
            ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
            pct = round(float((spent / b.amount) * 100), 1) if b.amount > 0 else 0.0
            budget_rows.append({
                'category': b.category.name,
                'limit_formatted': _format_currency(b.amount),
                'spent_formatted': _format_currency(spent),
                'remaining_formatted': _format_currency(b.amount - spent),
                'percent_used': pct,
                'exceeded': spent > b.amount,
            })

        return {
            'intent': intent,
            'supported': True,
            'period_label': start_m.strftime('%B %Y'),
            'budgets': budget_rows,
            'no_data': len(budget_rows) == 0,
        }, new_context

    if intent == 'merchant_search':
        term = plan['merchant']
        period = plan.get('period')
        exp_qs = _filter_by_period(
            Expense.objects.filter(user=user).select_related('category').filter(
                Q(title__icontains=term) | Q(description__icontains=term)
            ),
            period,
        )
        agg = exp_qs.aggregate(total=Sum('amount'), count=Count('id'))
        total = agg['total'] or Decimal('0.00')
        count = agg['count'] or 0
        matches = list(exp_qs.order_by('-date')[:5])

        return {
            'intent': intent,
            'supported': True,
            'merchant': term,
            'period_label': period['label'] if period else 'all recorded time',
            'total_formatted': _format_currency(total),
            'transaction_count': count,
            'transactions': [
                {
                    'title': e.title,
                    'amount_formatted': _format_currency(e.amount),
                    'category': e.category.name,
                    'date': e.date.strftime('%d %b %Y'),
                }
                for e in matches
            ],
            'no_match': count == 0,
        }, new_context

    return {
        'intent': 'unsupported',
        'supported': False,
        'message': (
            "I can help analyze the financial information recorded in your Expense Tracker, "
            "but I don't have enough data in this application to answer that."
        ),
    }, original_ctx
