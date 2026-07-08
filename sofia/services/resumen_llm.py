"""Resumen de llamada y extracción de nombre del cliente vía Gemini.

Movido tal cual desde sofia_v4_3.py.
"""
import logging

from livekit.agents import inference, llm

logger = logging.getLogger(__name__)


async def _generate_summary(transcripcion: str) -> str | None:
    """Genera un resumen de la llamada usando Gemini."""
    if not transcripcion:
        return None
    try:
        lm = inference.LLM(model="google/gemini-2.5-flash")
        chat_ctx = llm.ChatContext()
        chat_ctx.add_message(
            role="user",
            content=(
                "Eres un asistente que resume llamadas de atención a cliente de un ISP. "
                "En máximo 2 oraciones, resume qué pasó en esta llamada:\n\n" + transcripcion
            ),
        )
        result = ""
        async with lm.chat(chat_ctx=chat_ctx) as stream:
            async for chunk in stream:
                if chunk.delta and chunk.delta.content:
                    result += chunk.delta.content
        return result.strip() or None
    except Exception as exc:
        logger.error("Error generando resumen: %s", exc)
        return None


async def _obtener_nombre_cliente(transcripcion: str) -> str | None:
    """Extrae el nombre del cliente desde la transcripción."""
    if not transcripcion:
        return None
    try:
        lm = inference.LLM(model="google/gemini-2.5-flash")
        chat_ctx = llm.ChatContext()
        chat_ctx.add_message(
            role="user",
            content=(
                "Eres un asistente que extrae información de clientes. "
                "Extrae solo el nombre del CLIENTE, no de 'Sofia', si no detectas el nombre del cliente dejalo como 'cliente sin nombre' de la siguiente transcripción:\n\n" + transcripcion
            ),
        )
        result = ""
        async with lm.chat(chat_ctx=chat_ctx) as stream:
            async for chunk in stream:
                if chunk.delta and chunk.delta.content:
                    result += chunk.delta.content
        return result.strip() or None
    except Exception as exc:
        logger.error("Error obteniendo nombre del cliente: %s", exc)
        return None
