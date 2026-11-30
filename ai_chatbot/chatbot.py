r"""
Launcher for the ExpenseWise PySide6 AI Financial Chatbot Tester.

Run from project root:
  .\env\Scripts\python.exe ai_chatbot\chatbot.py

Or from inside ai_chatbot/:
  ..\env\Scripts\python.exe chatbot.py
"""

import sys
from pathlib import Path

PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from ai_chatbot.gui import main  # noqa: E402

if __name__ == "__main__":
    main()
