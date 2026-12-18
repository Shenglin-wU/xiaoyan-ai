"""OpenRouter adapter using the shared OpenAI-compatible transport."""

from __future__ import annotations

from typing import Optional

from app.agent import model_router
from app.agent.providers.openai_compat import OpenAIAgentProvider


class OpenRouterAgentProvider(OpenAIAgentProvider):
    name = "openrouter"
    URL = "https://openrouter.ai/api/v1/chat/completions"

    def __init__(self, api_key: str, model: Optional[str] = None) -> None:
        super().__init__(api_key, model or model_router.default_model(self.name))
