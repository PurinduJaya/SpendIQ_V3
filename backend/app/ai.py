"""Runtime AI abstraction. The app depends on AIProvider only; concrete vendors register here."""
from abc import ABC, abstractmethod


class AIProvider(ABC):
    name: str

    @abstractmethod
    def complete(self, system: str, prompt: str, **opts) -> str: ...


class NoAIProvider(AIProvider):
    name = "none"

    def complete(self, system, prompt, **opts):
        raise RuntimeError("No AI provider configured (set AI_PROVIDER)")


REGISTRY = {"none": NoAIProvider}  # Phase 8: register anthropic / openai / azure_openai adapters


def get_provider(name: str) -> AIProvider:
    if name not in REGISTRY:
        raise ValueError(f"Unknown AI provider '{name}'")
    return REGISTRY[name]()
