"""Model-independent LLM access for workflow nodes.

Nodes call `get_llm().generate(instructions, prompt, output_type)` and never
import a vendor SDK. The default provider reuses the project's existing stack
(OpenAI Agents SDK + ai_agents/gemini_model.py), so Gemini stays the default
model with zero behaviour change; `LLM_PROVIDER=openai_compatible` points the
same code at any Chat-Completions-compatible endpoint. Tests install a
deterministic provider with set_llm().
"""
import asyncio
import logging
from typing import Optional, Protocol, Type, TypeVar

from pydantic import BaseModel

from config.settings import settings

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

MAX_ATTEMPTS = 3
BACKOFF_SECONDS = 4.0


class LLMUnavailableError(RuntimeError):
    """Configuration problem (missing key) -- not retryable."""


class LLMProvider(Protocol):
    name: str

    async def generate(
        self,
        *,
        instructions: str,
        prompt: str,
        output_type: Type[T],
        tier: str = "default",
        agent_name: str = "SDLC Agent",
    ) -> T: ...


class AgentsSDKProvider:
    """Existing stack: openai-agents Agent + Runner over an OpenAI-compatible
    Chat Completions endpoint (Gemini by default)."""

    def __init__(self) -> None:
        self.name = settings.llm_provider

    def _model(self, tier: str):
        from agents import OpenAIChatCompletionsModel
        from openai import AsyncOpenAI

        from ai_agents.gemini_model import DEFAULT_GEMINI_MODEL, LIGHT_GEMINI_MODEL, get_gemini_model

        if settings.llm_provider == "gemini":
            if not settings.gemini_api_key:
                raise LLMUnavailableError("GEMINI_API_KEY is not configured")
            default = settings.llm_model or DEFAULT_GEMINI_MODEL
            light = settings.llm_light_model or LIGHT_GEMINI_MODEL
            return get_gemini_model(light if tier == "light" else default)

        if settings.llm_provider == "openai_compatible":
            api_key = settings.llm_api_key or settings.openai_API_Key
            if not api_key or not settings.llm_model:
                raise LLMUnavailableError("LLM_API_KEY and LLM_MODEL must be set for the openai_compatible provider")
            client = AsyncOpenAI(api_key=api_key, base_url=settings.llm_base_url or None)
            model = settings.llm_light_model if (tier == "light" and settings.llm_light_model) else settings.llm_model
            return OpenAIChatCompletionsModel(model=model, openai_client=client)

        raise LLMUnavailableError(f"Unknown LLM_PROVIDER '{settings.llm_provider}'")

    async def generate(self, *, instructions, prompt, output_type, tier="default", agent_name="SDLC Agent"):
        from agents import Agent, Runner

        agent = Agent(name=agent_name, instructions=instructions, model=self._model(tier), output_type=output_type)
        last_error: Optional[Exception] = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                result = await Runner.run(agent, prompt)
                return result.final_output
            except LLMUnavailableError:
                raise
            except Exception as error:  # rate limits, 5xx, malformed structured output
                last_error = error
                logger.warning("%s attempt %s/%s failed: %s", agent_name, attempt, MAX_ATTEMPTS, error)
                if attempt < MAX_ATTEMPTS:
                    await asyncio.sleep(BACKOFF_SECONDS * attempt)
        raise RuntimeError(f"{agent_name} failed after {MAX_ATTEMPTS} attempts: {last_error}") from last_error


_provider: Optional[LLMProvider] = None


def get_llm() -> LLMProvider:
    global _provider
    if _provider is None:
        _provider = AgentsSDKProvider()
    return _provider


def set_llm(provider: Optional[LLMProvider]) -> None:
    """Swap the provider (tests, or a future router)."""
    global _provider
    _provider = provider
