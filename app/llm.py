"""
LLM client. Reuse the CRM's OpenAI provider (existing DPA). Do NOT add DeepSeek
for Indian financial PII — that's the DPDP constraint from the plan.
"""
from __future__ import annotations

from langchain_openai import ChatOpenAI

from app.config import get_settings


def make_model(temperature: float = 0.2) -> ChatOpenAI:
    s = get_settings()
    return ChatOpenAI(
        api_key=s.openai_api_key,
        model=s.analyser_openai_model,
        temperature=temperature,
    )
