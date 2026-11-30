"""
Hybrid Keyword + Vector Embedding Engine for the ExpenseWise AI Chatbot.

Builds an in-memory, strictly per-user semantic vector index directly from
the authenticated user's PostgreSQL records (Expense, Income, Category, Budget)
plus ExpenseWise intent prototypes. Uses normalized TF-IDF + character-ngram
embeddings with cosine similarity so retrieval is fast, deterministic, private,
and works reliably with zero external model download failures.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass
from django.db.models import Q

from expense.models import Budget, Category, Expense, Income


# Lightweight plural/suffix normalizer for financial terms
STEM_RULES = (
    ('ings', 'ing'),
    ('ies', 'y'),
    ('ses', 's'),
    ('es', ''),
    ('s', ''),
    ('ing', ''),
    ('ed', ''),
)

STOPWORDS = {
    'a', 'an', 'the', 'is', 'are', 'was', 'were', 'am', 'be', 'been',
    'i', 'me', 'my', 'mine', 'we', 'our', 'you', 'your',
    'do', 'did', 'does', 'have', 'has', 'had', 'can', 'could', 'would', 'should',
    'to', 'of', 'in', 'on', 'at', 'for', 'from', 'with', 'by', 'and', 'or', 'what',
    'which', 'who', 'how', 'much', 'many', 'show', 'tell', 'give', 'get', 'list',
    'please', 'me', 'about', 'there', 'any',
}


def _normalize_token(token: str) -> str:
    """Normalize and lightly stem a word token."""
    t = token.lower().strip()
    if len(t) <= 3:
        return t
    for suffix, replacement in STEM_RULES:
        if t.endswith(suffix) and len(t) - len(suffix) >= 3:
            return t[:-len(suffix)] + replacement
    return t


def tokenize_with_ngrams(text: str) -> list[str]:
    """Extract normalized word tokens, word bigrams, and 3-4 char n-grams."""
    raw_words = re.findall(r'[a-z0-9₹]+', text.lower())
    words = [_normalize_token(w) for w in raw_words if w not in STOPWORDS and len(w) >= 2]

    features = list(words)
    # Word bigrams boost multi-word phrases like "recent income" or "income source"
    for i in range(len(words) - 1):
        features.append(f"{words[i]}_{words[i + 1]}")

    # Character n-grams catch partial words, typos, and root similarities
    for w in words:
        if len(w) >= 4:
            for n in (3, 4):
                for j in range(len(w) - n + 1):
                    features.append(f"#{w[j:j + n]}")

    return features


@dataclass
class EmbeddedDocument:
    """Single searchable vector entry scoped strictly to one user or intent."""
    doc_id: str
    doc_type: str  # 'intent', 'expense', 'income', 'budget', 'category'
    text: str
    metadata: dict
    vector: dict[str, float]


# Intent prototypes embedded alongside the user's financial data
INTENT_PROTOTYPES = [
    (
        'income_overview',
        'income incomes salary earnings money received recent income added income sources source inflow paycheck freelance bonus',
    ),
    (
        'income_sources',
        'income source sources breakdown where did my income come from salary freelance business earnings sources',
    ),
    (
        'recent_income',
        'recent income added latest income entries new income money received recently last income paycheck',
    ),
    (
        'expense_summary',
        'spend spent spending spendings expense expenses total spent monthly spending overview summary how much spent',
    ),
    (
        'recent_expenses',
        'recent expenses latest expenses last expenses newly added expenses recent purchases bills',
    ),
    (
        'recent_transactions',
        'recent transactions latest activity combined income and expenses ledger history',
    ),
    (
        'combined_overview',
        'all financial summary income and expenses spendings sources net balance overview everything',
    ),
    (
        'top_categories',
        'where did most of my money go top spending category highest category which category takes most money',
    ),
    (
        'top_expenses',
        'biggest expense largest expense highest expense top 5 expenses most expensive purchase',
    ),
    (
        'comparison',
        'compare this month with last month did spending increase decrease versus difference percentage change category increased most',
    ),
    (
        'income_vs_expenses',
        'how much money did i save savings rate net savings balance remaining income minus expenses',
    ),
    (
        'spending_trend',
        'spending trend last 6 months past 6 months changed over months monthly history',
    ),
    (
        'budget_status',
        'budget budgets monthly limit over budget remaining budget threshold on track exceeded',
    ),
    (
        'recurring_expenses',
        'recurring expenses subscriptions monthly auto pay bills repeating payments',
    ),
]


class HybridSemanticIndex:
    """
    Lightweight TF-IDF + cosine-similarity embedding index built per request
    strictly from the authenticated user's records.
    """

    def __init__(self, docs: list[tuple[str, str, str, dict]]):
        self.idf: dict[str, float] = {}
        self.documents: list[EmbeddedDocument] = []
        self._build_index(docs)

    def _build_index(self, raw_docs: list[tuple[str, str, str, dict]]):
        tokenized = [tokenize_with_ngrams(text) for _, _, text, _ in raw_docs]
        doc_count = max(len(raw_docs), 1)

        df = Counter()
        for tokens in tokenized:
            df.update(set(tokens))

        self.idf = {
            term: math.log((doc_count + 1) / (freq + 1)) + 1.0
            for term, freq in df.items()
        }

        for (doc_id, doc_type, text, meta), tokens in zip(raw_docs, tokenized):
            vec = self._vectorize_tokens(tokens)
            self.documents.append(
                EmbeddedDocument(
                    doc_id=doc_id,
                    doc_type=doc_type,
                    text=text,
                    metadata=meta,
                    vector=vec,
                )
            )

    def _vectorize_tokens(self, tokens: list[str]) -> dict[str, float]:
        if not tokens:
            return {}
        tf = Counter(tokens)
        total = len(tokens)
        weighted = {}
        norm_sq = 0.0
        for term, count in tf.items():
            idf = self.idf.get(term, 1.0)
            val = (count / total) * idf
            weighted[term] = val
            norm_sq += val * val
        norm = math.sqrt(norm_sq)
        if norm == 0:
            return {}
        return {term: val / norm for term, val in weighted.items()}

    def search(self, query: str, doc_types: set[str] | None = None, top_k: int = 8) -> list[dict]:
        """Compute hybrid cosine embedding similarity + raw keyword overlap score."""
        q_tokens = tokenize_with_ngrams(query)
        q_vec = self._vectorize_tokens(q_tokens)
        q_words = set(re.findall(r'[a-z0-9]+', query.lower()))

        results = []
        for doc in self.documents:
            if doc_types and doc.doc_type not in doc_types:
                continue

            # Cosine similarity on normalized TF-IDF embedding vectors
            cos_sim = 0.0
            if q_vec and doc.vector:
                for term, q_val in q_vec.items():
                    if term in doc.vector:
                        cos_sim += q_val * doc.vector[term]

            # Exact/substring keyword bonus
            doc_lower = doc.text.lower()
            kw_hits = sum(1 for w in q_words if len(w) >= 3 and w not in STOPWORDS and w in doc_lower)
            kw_bonus = min(kw_hits * 0.12, 0.36)

            score = round(min(cos_sim + kw_bonus, 1.0), 4)
            if score > 0.05:
                results.append({
                    'doc_id': doc.doc_id,
                    'doc_type': doc.doc_type,
                    'text': doc.text,
                    'score': score,
                    'cosine_similarity': round(cos_sim, 4),
                    'metadata': doc.metadata,
                })

        results.sort(key=lambda item: item['score'], reverse=True)
        return results[:top_k]


def build_user_semantic_index(user) -> HybridSemanticIndex:
    """
    Build a complete per-user semantic index from Expense, Income, Budget,
    and Category models (strictly filtered by `user`), plus intent prototypes.
    """
    raw_docs: list[tuple[str, str, str, dict]] = []

    for intent_id, proto_text in INTENT_PROTOTYPES:
        raw_docs.append((
            f"intent:{intent_id}",
            'intent',
            proto_text,
            {'intent': intent_id},
        ))

    # User's Categories (defaults + personal)
    categories = Category.objects.filter(Q(user=user) | Q(user__isnull=True)).order_by('name')
    for cat in categories:
        raw_docs.append((
            f"category:{cat.id}",
            'category',
            f"Category {cat.name}",
            {'id': cat.id, 'name': cat.name},
        ))

    # User's Expenses
    expenses = Expense.objects.filter(user=user).select_related('category').order_by('-date', '-created_at')
    for exp in expenses:
        text = (
            f"Expense spending {exp.title} category {exp.category.name} "
            f"amount {exp.amount} date {exp.date.strftime('%d %B %Y')} {exp.description}"
        )
        raw_docs.append((
            f"expense:{exp.id}",
            'expense',
            text,
            {
                'id': exp.id,
                'title': exp.title,
                'category': exp.category.name,
                'amount': float(exp.amount),
                'date': exp.date.strftime('%d %b %Y'),
                'description': exp.description,
            },
        ))

    # User's Income entries
    incomes = Income.objects.filter(user=user).order_by('-date', '-created_at')
    for inc in incomes:
        text = (
            f"Income earnings salary source {inc.source} "
            f"amount {inc.amount} date {inc.date.strftime('%d %B %Y')} {inc.description}"
        )
        raw_docs.append((
            f"income:{inc.id}",
            'income',
            text,
            {
                'id': inc.id,
                'source': inc.source,
                'amount': float(inc.amount),
                'date': inc.date.strftime('%d %b %Y'),
                'description': inc.description,
            },
        ))

    # User's Budgets
    budgets = Budget.objects.filter(user=user).select_related('category').order_by('-year', '-month')
    for bud in budgets:
        text = f"Budget limit category {bud.category.name} amount {bud.amount} month {bud.month} year {bud.year}"
        raw_docs.append((
            f"budget:{bud.id}",
            'budget',
            text,
            {
                'id': bud.id,
                'category': bud.category.name,
                'amount': float(bud.amount),
                'month': bud.month,
                'year': bud.year,
            },
        ))

    return HybridSemanticIndex(raw_docs)
