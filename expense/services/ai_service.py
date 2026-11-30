"""Re-export grounded LLM service from dedicated `ai_chatbot` package."""

from ai_chatbot.llm_service import format_deterministic_reply, generate_grounded_reply

__all__ = ['format_deterministic_reply', 'generate_grounded_reply']
