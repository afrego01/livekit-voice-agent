"""Transferencia de llamada: cold transfer (SIP REFER, no funcional) y warm transfer (activo).

Movido tal cual desde sofia_v4_3.py.
"""
import asyncio
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from livekit import api, rtc
from livekit.agents import AgentSession, RunContext
from livekit.agents.llm import ToolError, function_tool
from livekit.agents.beta.workflows import WarmTransferTask

from sofia.config import (
    TRANSFER_SIP_URI,
    WARM_TRANSFER_PHONE,
    WARM_TRANSFER_SIP_NUMBER,
    WARM_TRANSFER_TRUNK_ID,
    WARM_TRANSFER_WATCHDOG_TIMEOUT,
)

logger = logging.getLogger(__name__)


async def _do_sip_transfer(session: AgentSession) -> None:
    """Envía SIP REFER al participante SIP activo y cierra la sesión."""
    room = session.userdata.get("_room")
    if not room:
        logger.warning("_do_sip_transfer: room no disponible en userdata")
        await session.aclose()
        return
    sip_participant = None
    for p in room.remote_participants.values():
        if p.kind == rtc.ParticipantKind.PARTICIPANT_KIND_SIP:
            sip_participant = p
            break

    if sip_participant:
        lk_api = api.LiveKitAPI()
        try:
            await lk_api.sip.transfer_sip_participant(
                api.TransferSIPParticipantRequest(
                    room_name=room.name,
                    participant_identity=sip_participant.identity,
                    transfer_to=TRANSFER_SIP_URI,
                    play_dialtone=True,
                )
            )
            logger.info("Llamada transferida a %s", TRANSFER_SIP_URI)
        except Exception as exc:
            logger.error("Error en transferencia SIP: %s", exc)
        finally:
            await lk_api.aclose()
    else:
        logger.warning("_do_sip_transfer: no se encontró participante SIP en la sala")

    await session.aclose()


# Opción 1: Cold Transfer - Status: de momento no funciona
@function_tool()
async def transferencia_llamada(context: RunContext) -> str:
    """Transfiere la llamada a un agente humano en vivo vía troncal SIP.
    Usa esta herramienta cuando necesites transferir al cliente con un asesor.
    """
    logger.info("Iniciando transferencia de llamada a %s", TRANSFER_SIP_URI)
    handle = await context.session.generate_reply(
        instructions=(
            "Informa al cliente con empatía y brevedad que lo vas a transferir con uno de nuestros asesores "
            "para que puedan ayudarle. Pídele que por favor espere un momento en la línea. "
            "SOLO el mensaje al cliente, sin mencionar funciones ni herramientas."
        )
    )
    await handle.wait_for_playout()
    context.userdata["razon_finalizacion"] = "assistant-forwarded-call"
    context.userdata["assistant-forwarded-call"] = True
    await _do_sip_transfer(context.session)
    return "Transferencia iniciada."


async def _warm_transfer_watchdog(human_room_name: str, timeout: int = WARM_TRANSFER_WATCHDOG_TIMEOUT) -> None:
    try:
        await asyncio.sleep(timeout)
        logger.warning(
            "Warm transfer timeout (%ss): eliminando sala %s", timeout, human_room_name
        )
        from livekit.agents.job import get_job_context
        job_ctx = get_job_context()
        await job_ctx.api.room.delete_room(
            api.DeleteRoomRequest(room=human_room_name)
        )
        logger.info("Sala %s eliminada por timeout de warm transfer.", human_room_name)
    except asyncio.CancelledError:
        logger.info("Watchdog warm transfer cancelado (transfer completado a tiempo).")
        raise
    except Exception as exc:
        logger.error("Error en watchdog warm transfer: %s", exc)


@function_tool()
async def transferencia_llamada_warm(context: RunContext) -> str:
    """Transfiere la llamada a un agente humano (warm transfer).
    Usa esta herramienta cuando necesites transferir al cliente con un asesor.
    """
    ahora = datetime.now(ZoneInfo("America/Mexico_City"))
    if ahora.weekday() >= 5 or not (9 <= ahora.hour < 18):
        return (
            "FUERA DE HORARIO: Los asesores humanos no están disponibles en este momento. "
            "Informa al cliente que el horario de atención es de lunes a viernes de 9 AM a 6 PM hora de Ciudad de México. "
            "Ofrécele registrar sus datos para que un asesor le contacte: si acepta, "
            "pídele PRIMERO su nombre completo y LUEGO su número de teléfono a 10 dígitos — "
            "NUNCA uses datos del contexto ni inventes información. "
            "Una vez que el cliente proporcione ambos datos, llama directamente generar_ticket_soporte_fuera_horario — "
            "NO confirmes el número antes de llamar, el sistema lo pedirá automáticamente."
        )
    logger.info("Iniciando warm transfer a %s (trunk: %s)", WARM_TRANSFER_PHONE, WARM_TRANSFER_TRUNK_ID)
    handle = await context.session.generate_reply(
        instructions=(
            "Informa al cliente con empatía y brevedad que lo vas a transferir con uno de nuestros asesores. "
            "Pídele que por favor espere un momento en la línea. "
            "SOLO el mensaje al cliente, sin mencionar funciones ni herramientas."
        )
    )
    await handle.wait_for_playout()
    await asyncio.sleep(2)
    context.userdata["razon_finalizacion"] = "assistant-forwarded-call"
    context.userdata["assistant-forwarded-call"] = True

    # Construir resumen de la llamada para el asesor con la transcripción acumulada.
    transcript_lines = context.userdata.get("_transcript", [])
    transcript_text = "\n".join(transcript_lines) if transcript_lines else "Sin transcripción disponible."
    extra = (
        "Eres Sofia, agente virtual de atención a cliente de Obbi. "
        "Estás transfiriendo a un cliente con un asesor humano. "
        "Cuando el asesor conteste, dale un resumen breve de la conversación y el motivo de la transferencia. "
        "Transcripción de la llamada:\n\n" + transcript_text + "\n\n"
        "Cuando el asesor confirme que está listo para atender al cliente, usa connect_to_caller."
    )

    caller_room = context.userdata.get("_room")
    human_room_name = f"{caller_room.name}-human-agent" if caller_room else "unknown-human-agent"
    watchdog_task = asyncio.create_task(
        _warm_transfer_watchdog(human_room_name, timeout=WARM_TRANSFER_WATCHDOG_TIMEOUT)
    )

    caller_number = WARM_TRANSFER_SIP_NUMBER
    # caller_number = context.userdata.get("sip_celular_norm") or WARM_TRANSFER_SIP_NUMBER
    try:
        result = await WarmTransferTask(
            sip_call_to=WARM_TRANSFER_PHONE,
            sip_trunk_id=WARM_TRANSFER_TRUNK_ID,
            sip_number=caller_number,
            extra_instructions=extra,
        )
        watchdog_task.cancel()
        logger.info("Warm transfer exitoso: %s", result.human_agent_identity)
        context.userdata["llamada_transferida"] = True
        handle2 = await context.session.generate_reply(
            instructions="Informa al cliente brevemente que ya lo conectaste con el asesor y despídete."
        )
        await handle2.wait_for_playout()

        context.session.input.set_audio_enabled(False)
        context.session.output.set_audio_enabled(False)
        context.session.output.set_transcription_enabled(False)
        await context.session.current_agent.update_tools([])
    except (ToolError, Exception) as exc:
        if not watchdog_task.done():
            watchdog_task.cancel()
        logger.error("Warm transfer fallido: %s", exc)
        handle2 = await context.session.generate_reply(
            instructions=(
                "Informa al cliente con empatía que en este momento no fue posible conectar con un asesor. "
                "Pregúntale si desea dejar su nombre y número de teléfono para que un asesor lo contacte "
                "más tarde. Espera su respuesta antes de continuar — no te despidas todavía. "
                "Si el cliente acepta, pide su nombre completo y luego su número a 10 dígitos, y llama "
                "generar_ticket_soporte_fuera_horario. Si el cliente no acepta, despídete amablemente."
            )
        )
        await handle2.wait_for_playout()
        context.userdata["_suppress_post_tool_llm"] = True
        return ""
    finally:
        if not watchdog_task.done():
            watchdog_task.cancel()

            try:
                await watchdog_task
            except asyncio.CancelledError:
                logger.info("Watchdog warm transfer cancelado (transfer completado a tiempo).")
                pass
        context.session.input.set_audio_enabled(False)
        context.session.output.set_audio_enabled(False)
        context.session.output.set_transcription_enabled(False)
        await context.session.current_agent.update_tools([])

    context.userdata["_suppress_post_tool_llm"] = True
    return ""
