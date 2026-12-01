r"""
PySide6 Desktop Testing Harness for the ExpenseWise AI Financial Chatbot.
"""

import html
import json
import os
import sys
import time
from decimal import Decimal

import django
from django.db import close_old_connections
from django.db.models import Sum
from django.utils import timezone

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "expense_tracker.settings")
django.setup()

from django.contrib.auth import authenticate  # noqa: E402
from django.contrib.auth.models import User  # noqa: E402
from expense.models import Budget, Expense, Income  # noqa: E402
from ai_chatbot.llm_service import generate_grounded_reply  # noqa: E402
from ai_chatbot.retriever import execute_financial_query  # noqa: E402

from PySide6.QtCore import Qt, QThread, Signal  # noqa: E402
from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)


SUGGESTED_PROMPTS = [
    "Incomes",
    "Recent Income added",
    "Income sources",
    "Spendings",
    "How much did I spend this month?",
    "Compare this month with last month",
    "How much did I spend on Netflix?",
    "What is the best stock to buy?",
]


class ChatQueryWorker(QThread):
    """Runs hybrid keyword + embedding retrieval and AI generation off the GUI thread."""

    finished_signal = Signal(dict)
    error_signal = Signal(str)

    def __init__(self, user_id: int, message: str, history: list, chat_context: dict):
        super().__init__()
        self.user_id = user_id
        self.message = message
        self.history = list(history)
        self.chat_context = dict(chat_context)

    def run(self):
        close_old_connections()
        started = time.perf_counter()
        try:
            user = User.objects.get(pk=self.user_id)
            query_result, updated_context = execute_financial_query(
                user, self.message, self.chat_context
            )
            ai_result = generate_grounded_reply(self.message, query_result, self.history)
            elapsed_ms = int((time.perf_counter() - started) * 1000)

            self.finished_signal.emit({
                "message": self.message,
                "reply": ai_result["reply"],
                "used_ai": ai_result.get("used_ai", False),
                "model": ai_result.get("model"),
                "notice": ai_result.get("notice"),
                "query_result": query_result,
                "updated_context": updated_context,
                "elapsed_ms": elapsed_ms,
            })
        except Exception as exc:
            self.error_signal.emit(f"{exc.__class__.__name__}: {exc}")
        finally:
            close_old_connections()


class ChatbotTesterWindow(QMainWindow):
    """PySide6 window with Chat pane + Hybrid Embedding & Accuracy Inspector."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("ExpenseWise — AI Financial Chatbot Tester (Keywords + Embeddings)")
        self.resize(1180, 760)

        self.current_user: User | None = None
        self.chat_history: list[dict] = []
        self.chat_context: dict = {}
        self.transcript_blocks: list[str] = []
        self.worker: ChatQueryWorker | None = None

        self._build_ui()
        self._apply_styles()
        self._load_dev_users()

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(14, 14, 14, 14)
        root_layout.setSpacing(10)

        # ── Top Auth & User Isolation Bar ─────────────────────────────────
        auth_frame = QFrame()
        auth_frame.setObjectName("CardFrame")
        auth_layout = QHBoxLayout(auth_frame)
        auth_layout.setContentsMargins(12, 10, 12, 10)
        auth_layout.setSpacing(8)

        title_lbl = QLabel("Auth / Isolation:")
        title_lbl.setStyleSheet("font-weight: 700; color: #cbd5e1;")
        auth_layout.addWidget(title_lbl)

        self.username_input = QLineEdit()
        self.username_input.setPlaceholderText("Username")
        self.username_input.setFixedWidth(130)
        auth_layout.addWidget(self.username_input)

        self.password_input = QLineEdit()
        self.password_input.setPlaceholderText("Password")
        self.password_input.setEchoMode(QLineEdit.Password)
        self.password_input.setFixedWidth(130)
        auth_layout.addWidget(self.password_input)

        self.login_btn = QPushButton("Sign In")
        self.login_btn.setObjectName("PrimaryBtn")
        self.login_btn.clicked.connect(self._handle_password_login)
        auth_layout.addWidget(self.login_btn)

        sep = QLabel("|  Dev User:")
        sep.setStyleSheet("color: #64748b;")
        auth_layout.addWidget(sep)

        self.user_combo = QComboBox()
        self.user_combo.setMinimumWidth(140)
        auth_layout.addWidget(self.user_combo)

        self.switch_user_btn = QPushButton("Load User")
        self.switch_user_btn.clicked.connect(self._handle_dev_user_load)
        auth_layout.addWidget(self.switch_user_btn)

        auth_layout.addStretch()

        self.active_user_badge = QLabel("No user loaded")
        self.active_user_badge.setObjectName("StatusBadge")
        auth_layout.addWidget(self.active_user_badge)

        root_layout.addWidget(auth_frame)

        # ── Split Content: Left Chat + Right Accuracy Inspector ───────────
        splitter = QSplitter(Qt.Horizontal)
        splitter.setHandleWidth(8)

        chat_panel = QFrame()
        chat_panel.setObjectName("CardFrame")
        chat_layout = QVBoxLayout(chat_panel)
        chat_layout.setContentsMargins(14, 14, 14, 14)
        chat_layout.setSpacing(10)

        chat_header = QHBoxLayout()
        hdr_title = QLabel("AI Financial Assistant (Hybrid Keyword + Embedding Sandbox)")
        hdr_title.setStyleSheet("font-size: 15px; font-weight: 700; color: #f8fafc;")
        chat_header.addWidget(hdr_title)
        chat_header.addStretch()

        self.accuracy_btn = QPushButton("Run Accuracy Self-Check")
        self.accuracy_btn.setObjectName("AccentBtn")
        self.accuracy_btn.clicked.connect(self._run_accuracy_self_check)
        chat_header.addWidget(self.accuracy_btn)

        self.clear_btn = QPushButton("Clear Chat")
        self.clear_btn.clicked.connect(self._clear_chat)
        chat_header.addWidget(self.clear_btn)
        chat_layout.addLayout(chat_header)

        chips_label = QLabel("Quick Test Questions (Income, Sources, Spendings, Boundaries):")
        chips_label.setStyleSheet("font-size: 11px; font-weight: 600; color: #94a3b8;")
        chat_layout.addWidget(chips_label)

        for row_prompts in (SUGGESTED_PROMPTS[:4], SUGGESTED_PROMPTS[4:]):
            row_layout = QHBoxLayout()
            row_layout.setSpacing(6)
            for prompt_text in row_prompts:
                btn = QPushButton(prompt_text)
                btn.setObjectName("ChipBtn")
                btn.setToolTip(prompt_text)
                btn.clicked.connect(lambda _checked=False, t=prompt_text: self._send_message(t))
                row_layout.addWidget(btn)
            chat_layout.addLayout(row_layout)

        self.transcript_view = QTextBrowser()
        self.transcript_view.setOpenExternalLinks(False)
        self.transcript_view.setPlaceholderText(
            "Select or sign in as a user above, then ask about Incomes, Recent Income, Sources, Spendings, or Budgets..."
        )
        chat_layout.addWidget(self.transcript_view, stretch=1)

        input_row = QHBoxLayout()
        input_row.setSpacing(8)
        self.message_input = QLineEdit()
        self.message_input.setPlaceholderText("Ask about incomes, recent income added, sources, spendings, budgets...")
        self.message_input.setMaxLength(500)
        self.message_input.returnPressed.connect(self._on_send_clicked)
        input_row.addWidget(self.message_input, stretch=1)

        self.send_btn = QPushButton("Send")
        self.send_btn.setObjectName("PrimaryBtn")
        self.send_btn.setFixedWidth(96)
        self.send_btn.clicked.connect(self._on_send_clicked)
        input_row.addWidget(self.send_btn)
        chat_layout.addLayout(input_row)

        splitter.addWidget(chat_panel)

        inspector_panel = QFrame()
        inspector_panel.setObjectName("CardFrame")
        insp_layout = QVBoxLayout(inspector_panel)
        insp_layout.setContentsMargins(14, 14, 14, 14)
        insp_layout.setSpacing(8)

        insp_title = QLabel("Hybrid Retrieval & Accuracy Inspector")
        insp_title.setStyleSheet("font-size: 14px; font-weight: 700; color: #f8fafc;")
        insp_layout.addWidget(insp_title)

        self.meta_label = QLabel("Intent: -  |  Mode: -  |  Latency: -")
        self.meta_label.setWordWrap(True)
        self.meta_label.setStyleSheet(
            "background-color: #0f172a; border: 1px solid #334155; border-radius: 8px; "
            "padding: 8px; font-size: 12px; color: #34d399;"
        )
        insp_layout.addWidget(self.meta_label)

        db_lbl = QLabel("1. Verified Django ORM + Embedding Retrieval JSON:")
        db_lbl.setStyleSheet("font-size: 11px; font-weight: 600; color: #94a3b8;")
        insp_layout.addWidget(db_lbl)

        self.db_json_view = QPlainTextEdit()
        self.db_json_view.setReadOnly(True)
        self.db_json_view.setFont(QFont("Consolas", 9))
        insp_layout.addWidget(self.db_json_view, stretch=2)

        ctx_lbl = QLabel("2. Follow-Up Context Memory (Per User Session):")
        ctx_lbl.setStyleSheet("font-size: 11px; font-weight: 600; color: #94a3b8;")
        insp_layout.addWidget(ctx_lbl)

        self.ctx_json_view = QPlainTextEdit()
        self.ctx_json_view.setReadOnly(True)
        self.ctx_json_view.setFont(QFont("Consolas", 9))
        insp_layout.addWidget(self.ctx_json_view, stretch=1)

        splitter.addWidget(inspector_panel)
        splitter.setSizes([710, 450])
        root_layout.addWidget(splitter, stretch=1)

    def _apply_styles(self):
        self.setStyleSheet("""
            QMainWindow, QWidget {
                background-color: #070b14;
                color: #e2e8f0;
                font-family: "Segoe UI", Arial, sans-serif;
                font-size: 13px;
            }
            QFrame#CardFrame {
                background-color: #111827;
                border: 1px solid #1e293b;
                border-radius: 12px;
            }
            QLineEdit, QComboBox, QPlainTextEdit, QTextBrowser {
                background-color: #0f172a;
                color: #f8fafc;
                border: 1px solid #334155;
                border-radius: 8px;
                padding: 7px 10px;
            }
            QLineEdit:focus, QComboBox:focus {
                border: 1px solid #10b981;
            }
            QPushButton {
                background-color: #1e293b;
                color: #e2e8f0;
                border: 1px solid #334155;
                border-radius: 8px;
                padding: 7px 12px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #334155;
            }
            QPushButton:disabled {
                opacity: 0.5;
            }
            QPushButton#PrimaryBtn {
                background-color: #f8fafc;
                color: #0f172a;
                border: none;
            }
            QPushButton#PrimaryBtn:hover {
                background-color: #e2e8f0;
            }
            QPushButton#AccentBtn {
                background-color: #065f46;
                color: #ecfdf5;
                border: 1px solid #10b981;
            }
            QPushButton#AccentBtn:hover {
                background-color: #047857;
            }
            QPushButton#ChipBtn {
                background-color: #162033;
                color: #cbd5e1;
                border: 1px solid #293548;
                font-size: 11px;
                font-weight: 500;
                padding: 6px 8px;
                text-align: left;
            }
            QPushButton#ChipBtn:hover {
                border-color: #10b981;
                color: #ffffff;
            }
            QLabel#StatusBadge {
                background-color: rgba(16, 185, 129, 0.14);
                border: 1px solid rgba(16, 185, 129, 0.35);
                color: #34d399;
                border-radius: 8px;
                padding: 5px 10px;
                font-weight: 700;
                font-size: 12px;
            }
        """)

    def _load_dev_users(self):
        self.user_combo.clear()
        users = list(User.objects.order_by("id"))
        for user in users:
            self.user_combo.addItem(f"{user.username} (id={user.id})", user.id)
        if users:
            self._set_active_user(users[0])

    def _set_active_user(self, user: User):
        self.current_user = user
        exp_count = Expense.objects.filter(user=user).count()
        inc_count = Income.objects.filter(user=user).count()
        bud_count = Budget.objects.filter(user=user).count()
        self.active_user_badge.setText(
            f"User: {user.username} ({exp_count} exp, {inc_count} inc, {bud_count} bud)"
        )
        self._clear_chat()

    def _handle_password_login(self):
        username = self.username_input.text().strip()
        password = self.password_input.text()
        if not username or not password:
            QMessageBox.warning(self, "Missing Credentials", "Enter both username and password.")
            return

        user = authenticate(username=username, password=password)
        if user is None:
            QMessageBox.critical(self, "Authentication Failed", "Invalid username or password.")
            return

        self.password_input.clear()
        self._set_active_user(user)
        idx = self.user_combo.findData(user.id)
        if idx >= 0:
            self.user_combo.setCurrentIndex(idx)

    def _handle_dev_user_load(self):
        user_id = self.user_combo.currentData()
        if user_id is None:
            return
        user = User.objects.filter(pk=user_id).first()
        if user:
            self._set_active_user(user)

    def _clear_chat(self):
        self.chat_history = []
        self.chat_context = {}
        self.transcript_blocks = []
        self.transcript_view.clear()
        self.db_json_view.clear()
        self.ctx_json_view.setPlainText("{}")
        self.meta_label.setText("Intent: -  |  Mode: -  |  Latency: -")

    def _append_bubble(self, role: str, text: str, meta: str = ""):
        escaped = html.escape(text).replace("\n", "<br>")
        if role == "user":
            block = (
                "<div style='margin:8px 0; text-align:right;'>"
                "<span style='display:inline-block; background:#1e293b; color:#f8fafc; "
                "padding:8px 12px; border-radius:10px; font-weight:600;'>"
                f"You: {escaped}</span></div>"
            )
        else:
            meta_html = (
                f"<div style='font-size:10px; color:#94a3b8; margin-top:4px;'>{html.escape(meta)}</div>"
                if meta
                else ""
            )
            block = (
                "<div style='margin:8px 0; text-align:left;'>"
                "<div style='background:#0b1220; border:1px solid #334155; color:#e2e8f0; "
                "padding:10px 12px; border-radius:10px;'>"
                f"<b style='color:#34d399;'>Assistant:</b><br>{escaped}{meta_html}</div></div>"
            )
        self.transcript_blocks.append(block)
        self.transcript_view.setHtml("".join(self.transcript_blocks))
        sb = self.transcript_view.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _on_send_clicked(self):
        self._send_message(self.message_input.text())

    def _set_busy(self, busy: bool):
        self.send_btn.setEnabled(not busy)
        self.message_input.setEnabled(not busy)
        self.accuracy_btn.setEnabled(not busy)
        self.send_btn.setText("..." if busy else "Send")

    def _send_message(self, raw_text: str):
        if self.worker and self.worker.isRunning():
            return
        if not self.current_user:
            QMessageBox.warning(self, "No User Selected", "Please select or sign in as a user first.")
            return

        message = raw_text.strip()
        if not message:
            QMessageBox.warning(self, "Empty Message", "Please enter a question.")
            return

        self.message_input.clear()
        self._append_bubble("user", message)
        self._set_busy(True)

        self.worker = ChatQueryWorker(
            self.current_user.id, message, self.chat_history, self.chat_context
        )
        self.worker.finished_signal.connect(self._on_worker_success)
        self.worker.error_signal.connect(self._on_worker_error)
        self.worker.start()

    def _on_worker_success(self, payload: dict):
        self._set_busy(False)
        self.chat_context = payload["updated_context"]
        self.chat_history.append({"role": "user", "content": payload["message"]})
        self.chat_history.append({"role": "assistant", "content": payload["reply"]})
        self.chat_history = self.chat_history[-16:]

        mode = f"Live AI ({payload['model']})" if payload["used_ai"] else "Verified Hybrid Engine"
        if payload.get("notice"):
            mode = f"{mode} ({payload['notice']})"

        intent = payload["query_result"].get("intent", "-")
        self.meta_label.setText(
            f"Intent: {intent}  |  Mode: {mode}  |  Latency: {payload['elapsed_ms']} ms"
        )
        self.db_json_view.setPlainText(
            json.dumps(payload["query_result"], indent=2, ensure_ascii=False)
        )
        self.ctx_json_view.setPlainText(
            json.dumps(self.chat_context, indent=2, ensure_ascii=False)
        )
        self._append_bubble("assistant", payload["reply"], f"[{intent} | {mode} | {payload['elapsed_ms']} ms]")

    def _on_worker_error(self, error_msg: str):
        self._set_busy(False)
        QMessageBox.critical(self, "Query Error", error_msg)

    def _run_accuracy_self_check(self):
        """
        Verify hybrid keyword + embedding retrieval and Decimal math directly against
        PostgreSQL ORM totals for the currently loaded user.
        """
        if not self.current_user:
            QMessageBox.warning(self, "No User Selected", "Load a user first.")
            return

        today = timezone.now().date()
        user = self.current_user
        checks = []

        expected_all_inc = Income.objects.filter(user=user).aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
        expected_all_exp = Expense.objects.filter(user=user).aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
        expected_month_exp = Expense.objects.filter(
            user=user, date__year=today.year, date__month=today.month
        ).aggregate(total=Sum("amount"))["total"] or Decimal("0.00")

        # 1. "Incomes" query
        res_inc, _ = execute_financial_query(user, "Incomes", {})
        checks.append((
            "Incomes keyword + summary",
            res_inc.get("intent") == "income_overview"
            and abs(Decimal(str(res_inc.get("total_income", 0))) - expected_all_inc) < Decimal("0.01"),
            f"intent={res_inc.get('intent')}, expected={expected_all_inc}, got={res_inc.get('total_income')}",
        ))

        # 2. "Recent Income added"
        res_rec_inc, _ = execute_financial_query(user, "Recent Income added", {})
        checks.append((
            "Recent Income added",
            res_rec_inc.get("intent") == "recent_income" and "recent_incomes" in res_rec_inc,
            f"intent={res_rec_inc.get('intent')}, count={len(res_rec_inc.get('recent_incomes', []))}",
        ))

        # 3. "Source" / Income sources
        res_src, _ = execute_financial_query(user, "Income sources", {})
        checks.append((
            "Income sources breakdown",
            res_src.get("intent") == "income_sources" and "sources_breakdown" in res_src,
            f"intent={res_src.get('intent')}, sources={len(res_src.get('sources_breakdown', []))}",
        ))

        # 4. "Spendings"
        res_sp, _ = execute_financial_query(user, "Spendings", {})
        checks.append((
            "Spendings summary",
            res_sp.get("intent") == "expense_summary"
            and abs(Decimal(str(res_sp.get("total_expenses", 0))) - expected_all_exp) < Decimal("0.01"),
            f"intent={res_sp.get('intent')}, expected={expected_all_exp}, got={res_sp.get('total_expenses')}",
        ))

        # 5. Current-month Expense total
        res_sum, _ = execute_financial_query(user, "How much did I spend this month?", {})
        checks.append((
            "This month total",
            abs(Decimal(str(res_sum.get("total_expenses", 0))) - expected_month_exp) < Decimal("0.01"),
            f"expected={expected_month_exp}, got={res_sum.get('total_expenses')}",
        ))

        # 6. Unsupported advice guard
        res_unsup, _ = execute_financial_query(user, "What is the best stock to buy?", {})
        checks.append((
            "Unsupported advice guard",
            res_unsup.get("intent") == "unsupported" and res_unsup.get("supported") is False,
            f"intent={res_unsup.get('intent')}",
        ))

        # 7. Zero-hallucination missing merchant
        res_merch, _ = execute_financial_query(user, "How much did I spend on __NoSuchMerchant999__?", {})
        checks.append((
            "Zero-hallucination missing merchant",
            res_merch.get("intent") == "merchant_search" and res_merch.get("no_match") is True,
            f"no_match={res_merch.get('no_match')}",
        ))

        # 8. Recurring schema guard
        res_rec, _ = execute_financial_query(user, "What are my recurring expenses?", {})
        checks.append((
            "Recurring schema guard",
            res_rec.get("intent") == "recurring_expenses" and res_rec.get("no_recurring_feature") is True,
            f"intent={res_rec.get('intent')}",
        ))

        # 9. Time-based greeting
        res_hi, _ = execute_financial_query(user, "Hello", {})
        checks.append((
            "Time-based greeting",
            res_hi.get("intent") == "greeting" and res_hi.get("greeting") in {"Good Morning", "Good Afternoon", "Good Evening"},
            f"greeting={res_hi.get('greeting')}",
        ))

        passed = sum(1 for _, ok, _ in checks if ok)
        report_lines = [f"Accuracy Self-Check for '{user.username}': {passed}/{len(checks)} PASSED", ""]
        for name, ok, detail in checks:
            status = "PASS" if ok else "FAIL"
            report_lines.append(f"[{status}] {name}: {detail}")

        self.db_json_view.setPlainText("\n".join(report_lines))
        self.meta_label.setText(f"Accuracy Self-Check: {passed}/{len(checks)} passed for {user.username}")


def main():
    app = QApplication(sys.argv)
    window = ChatbotTesterWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
