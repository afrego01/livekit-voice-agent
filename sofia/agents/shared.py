"""Helpers de llm_node compartidos por AgenteSoporte, AgenteProspecto y AgenteInformacion.

AgenteRecepcionista NO usa estos helpers — reimplementa su propia versión
inline (ver recepcionista.py). Se conserva así intencionalmente (decisión:
mover primero, unificar después en un cambio aparte).

Movido tal cual desde sofia_v4_3.py, incluyendo _tool_name_is_end_call que
está definida pero no se usa en ningún lado (código muerto preexistente,
se conserva por la misma decisión de parity 1:1).
"""
import asyncio

from livekit.agents import Agent, FlushSentinel, llm

# Nombres de las tools de handoff (deben coincidir con los @function_tool de AgenteRecepcionista).
# Se usan en llm_node para detectar si este turno debe ir al TTS o no.
_RECEPCION_HANDOFF_TOOL_NAMES = frozenset(
    {"handoff_to_AgenteProspecto", "handoff_to_AgenteSoporte", "handoff_to_AgenteInformacion", "transferencia_llamada", "transferencia_llamada_warm", "end_call"}
)


def _tool_name_is_recepcion_handoff(name: str | None) -> bool:
    if not name or not isinstance(name, str):
        return False
    n = name.strip()
    if n in _RECEPCION_HANDOFF_TOOL_NAMES:
        return True
    return (
        n.endswith("handoff_to_AgenteProspecto")
        or n.endswith("handoff_to_AgenteSoporte")
        or n.endswith("handoff_to_AgenteInformacion")
        or n.endswith("transferencia_llamada")
        or n.endswith("transferencia_llamada_warm")
        or n.endswith("end_call")
    )


def _tool_name_is_end_call(name: str | None) -> bool:
    if not name or not isinstance(name, str):
        return False
    n = name.strip()
    return n == "end_call" or n.endswith("end_call")


async def _suppress_text_llm_node(agent_self, chat_ctx, tools, model_settings, predicate):
    """Helper para llm_node: suprime el texto del LLM cuando se detecta una tool que lo requiere."""
    raw = Agent.default.llm_node(agent_self, chat_ctx, tools, model_settings)
    if asyncio.iscoroutine(raw):
        raw = await raw

    # Suprimir el turno LLM post-tool (después de que end_call ya generó despedida).
    # pop() en vez de get(): se consume una sola vez, para no silenciar turnos futuros
    # si la sesión sigue viva después (ej. transferencia_llamada_warm fallida).
    if agent_self.session.userdata.pop("_suppress_post_tool_llm", False):
        async for _ in raw:
            pass
        return

    buffer: list[llm.ChatChunk | str | FlushSentinel] = []
    async for chunk in raw:
        buffer.append(chunk)

    def has_suppressed_tool(chunks) -> bool:
        for item in chunks:
            if not isinstance(item, llm.ChatChunk) or not item.delta or not item.delta.tool_calls:
                continue
            for tc in item.delta.tool_calls:
                if predicate(tc.name):
                    return True
        return False

    if not has_suppressed_tool(buffer):
        for item in buffer:
            yield item
        return

    for item in buffer:
        if isinstance(item, str):
            continue
        if isinstance(item, FlushSentinel):
            yield item
            continue
        if isinstance(item, llm.ChatChunk) and item.delta is not None:
            cleared = item.delta.model_copy(update={"content": None})
            yield item.model_copy(update={"delta": cleared})
        else:
            yield item
