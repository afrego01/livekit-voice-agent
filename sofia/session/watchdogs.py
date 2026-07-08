"""Watchdogs de duración máxima y silencio de la llamada.

Movido tal cual desde el entrypoint() de sofia_v4_3.py (líneas 2094-2188),
convertido de closures inline a funciones que reciben `session`/`tz_cdmx`
como parámetros explícitos en vez de capturarlos por clausura.
"""
import asyncio
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from livekit import api, rtc
from livekit.agents import AgentSession

from sofia.config import MAX_CALL_DURATION, SILENCE_THRESHOLD

logger = logging.getLogger(__name__)


def iniciar(session: AgentSession, tz_cdmx: ZoneInfo) -> None:
    session.userdata["_last_user_speech"] = datetime.now(tz_cdmx)
    session.userdata["_last_assistant_speech"] = datetime.now(tz_cdmx)
    session.userdata["_agent_is_speaking"] = False
    session.userdata["_silence_prompts_sent"] = 0

    asyncio.create_task(_max_duration_watchdog(session))
    asyncio.create_task(_silence_watchdog(session, tz_cdmx))


async def _max_duration_watchdog(session: AgentSession) -> None:
    await asyncio.sleep(MAX_CALL_DURATION)
    if session.userdata.get("razon_finalizacion", "indefinido") != "indefinido":
        return
    logger.info("Llamada alcanzó duración máxima de 10 minutos, cerrando sesión.")
    session.userdata["razon_finalizacion"] = "exceeded-max-duration"
    try:
        handle = await session.generate_reply(
            instructions="Informa al cliente de forma muy breve y amable que el tiempo máximo de la llamada ha sido alcanzado y despídete."
        )
        await handle.wait_for_playout()
    except Exception as exc:
        logger.warning("Error generando despedida por duración máxima: %s", exc)
    room = session.userdata.get("_room")
    if room:
        for p in room.remote_participants.values():
            if p.kind == rtc.ParticipantKind.PARTICIPANT_KIND_SIP:
                lk_api = api.LiveKitAPI()
                try:
                    await lk_api.room.remove_participant(
                        api.RoomParticipantIdentity(room=room.name, identity=p.identity)
                    )
                except Exception as exc:
                    logger.error("Error desconectando SIP en duración máxima: %s", exc)
                finally:
                    await lk_api.aclose()
                break
    session.shutdown(drain=True)


async def _silence_watchdog(session: AgentSession, tz_cdmx: ZoneInfo) -> None:
    await asyncio.sleep(20)  # margen inicial para el saludo
    while True:
        await asyncio.sleep(1)
        if session.userdata.get("razon_finalizacion", "indefinido") != "indefinido":
            return
        if session.userdata.get("_agent_is_speaking", False):
            continue
        last_user = session.userdata.get("_last_user_speech")
        last_assistant = session.userdata.get("_last_assistant_speech")
        if not last_user:
            continue
        # El silencio real empieza cuando el último en hablar fue el cliente,
        # no mientras Sofia sigue hablando o acaba de terminar.
        last = max(last_user, last_assistant) if last_assistant else last_user
        elapsed = (datetime.now(tz_cdmx) - last).total_seconds()
        if elapsed < SILENCE_THRESHOLD:
            continue
        prompts_sent = session.userdata.get("_silence_prompts_sent", 0)
        if prompts_sent < 2:
            session.userdata["_silence_prompts_sent"] = prompts_sent + 1
            session.userdata["_last_user_speech"] = datetime.now(tz_cdmx)
            logger.info("Silencio detectado, intento %d/2", prompts_sent + 1)
            try:
                handle = await session.generate_reply(
                    instructions="Pregunta al cliente '¿Sigue ahí?' de forma breve y natural."
                )
                await handle.wait_for_playout()
            except Exception as exc:
                logger.warning("Error en prompt de silencio: %s", exc)
        else:
            logger.info("Sin respuesta tras 2 intentos, finalizando llamada por silencio.")
            session.userdata["razon_finalizacion"] = "silence-timed-out"
            try:
                handle = await session.generate_reply(
                    instructions="Informa al cliente brevemente que al no recibir respuesta vas a terminar la llamada. Despídete amablemente."
                )
                await handle.wait_for_playout()
            except Exception as exc:
                logger.warning("Error despedida por silencio: %s", exc)
            room = session.userdata.get("_room")
            if room:
                for p in room.remote_participants.values():
                    if p.kind == rtc.ParticipantKind.PARTICIPANT_KIND_SIP:
                        lk_api = api.LiveKitAPI()
                        try:
                            await lk_api.room.remove_participant(
                                api.RoomParticipantIdentity(room=room.name, identity=p.identity)
                            )
                        except Exception as exc:
                            logger.error("Error desconectando SIP por silencio: %s", exc)
                        finally:
                            await lk_api.aclose()
                        break
            session.shutdown(drain=True)
            return
