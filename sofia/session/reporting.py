"""Reporte de fin de llamada (webhook n8n) y log de uso — shutdown callbacks.

Movido tal cual desde el entrypoint() de sofia_v4_3.py (líneas 2000-2063),
convertido de closures inline a funciones que reciben `session`/`inicio_llamada`/
`tz_cdmx`/`usage_collector` como parámetros explícitos (vía functools.partial al
registrarlas con ctx.add_shutdown_callback) en vez de capturarlos por clausura.
"""
import asyncio
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import aiohttp
from livekit.agents import AgentSession, metrics

from sofia.services.resumen_llm import _generate_summary, _obtener_nombre_cliente

logger = logging.getLogger(__name__)


async def log_usage(usage_collector: metrics.UsageCollector) -> None:
    summary = usage_collector.get_summary()
    logger.info("Usage summary: %s", summary)


async def send_end_call_report(session: AgentSession, inicio_llamada: datetime, tz_cdmx: ZoneInfo) -> None:
    logger.info("send_end_call_report: shutdown callback invocado")
    fin_llamada = datetime.now(tz_cdmx)
    duracion = int((fin_llamada - inicio_llamada).total_seconds())

    ud = session.userdata or {}
    cliente_data = ud.get("cliente_data") or {}
    room = ud.get("_room")

    transcript_lines = ud.get("_transcript") or []
    transcripcion = "\n".join(transcript_lines) or None

    resumen, nombre_cliente_transcripcion = await asyncio.gather(
        _generate_summary(transcripcion),
        _obtener_nombre_cliente(transcripcion),
    )

    payload = {
        "cliente": {
            "id": cliente_data.get("id"),
            "nombre": cliente_data.get("nombre"),
            "celular": cliente_data.get("celular"),
        } if cliente_data.get("id") else None,
        "llamada": {
            "call_id": room.name if room else None,
            "celular_caller": ud.get("sip_celular_norm"),
            "nombre_cliente": cliente_data.get("nombre") or nombre_cliente_transcripcion,
            "numero_asistente": ud.get("numero_asistente"),
            "nombre_asistente": "Sofia",
            "razon_finalizacion": ud.get("razon_finalizacion") or "customer-ended-call",
            "tipificacion": ud.get("tipificacion", "indefinido"),
            "inicio": inicio_llamada.isoformat(),
            "fin": fin_llamada.isoformat(),
            "duracion_segundos": duracion,
            "assistant-forwarded-call": bool(ud.get("assistant-forwarded-call", False)),
            "llamada_transferida": bool(ud.get("llamada_transferida", False)),
            "ticketID": ud.get("ticket_id"),
        },
        "resumen": {
            "transcripcion": transcripcion,
            "grabacion": "url_grabacion",
            "resumen": resumen,
        },
    }

    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                "https://lab.conbiz.ai/webhook/end-call-report",
                json=payload,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                body = await resp.text()
                logger.info(
                    "End-call report — status=%s body=%s",
                    resp.status,
                    body[:500],
                )
    except Exception as exc:
        logger.error("Error enviando end-call report: %s", exc)
