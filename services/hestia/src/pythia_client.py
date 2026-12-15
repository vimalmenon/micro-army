"""Compatibility shim; Pythia now lives behind rag-orchestrator."""

import rag_client


async def generate_text(prompt: str, system: str = "") -> str:
    return await rag_client.generate_text(prompt, system=system)


async def generate(
    question: str, context: str, history: list[dict] | None = None
) -> str:
    return await rag_client.generate(question, context, history=history)
