"""Tool compartida por los 4 agentes: end_call.

Movida tal cual desde sofia_v4_3.py.
"""
import asyncio
import logging

from livekit import api, rtc
from livekit.agents import RunContext
from livekit.agents.llm import function_tool

logger = logging.getLogger(__name__)


@function_tool()
async def end_call(context: RunContext) -> str:
    """Termina la llamada cuando la conversación ha concluido."""
    try:
        if context.userdata.get("_end_call_in_progress"):
            return ""
        room = context.userdata.get("_room")
        logger.info("end_call invocado (room=%s)", room.name if room else "desconocida")
        context.userdata["_end_call_in_progress"] = True
        context.userdata["razon_finalizacion"] = "assistant-ended-call"
        handle = await context.session.generate_reply(
            instructions=(
                "Despídete del cliente de forma cálida y natural. "
                "Dale las gracias por comunicarse con Obbi y deséale un excelente día. "
                "Habla con calma, sin apresurarte — como el cierre natural de una conversación."
                "[SAY]: 'Muchas gracias [nombre del cliente] por comunicarte con Obbi, que tengas un excelente día.'. "
            )
        )
        await handle.wait_for_playout()
        await asyncio.sleep(1.5)
        # Enviar SIP BYE al participante para colgar la llamada en el lado del cliente.
        if room:
            for p in room.remote_participants.values():
                if p.kind == rtc.ParticipantKind.PARTICIPANT_KIND_SIP:
                    lk_api = api.LiveKitAPI()
                    try:
                        await lk_api.room.remove_participant(
                            api.RoomParticipantIdentity(
                                room=room.name,
                                identity=p.identity,
                            )
                        )
                        logger.info("SIP participant desconectado: %s", p.identity)
                    except Exception as exc:
                        logger.error("Error al desconectar participante SIP: %s", exc)
                    finally:
                        await lk_api.aclose()
                    break
        logger.info("end_call: llamando session.shutdown(drain=True) (room=%s)", room.name if room else "desconocida")
        # Suprimir el turno LLM post-tool (después de return ""), pero NO antes,
        # para que generate_reply arriba pueda pasar por llm_node normalmente.
        context.userdata["_suppress_post_tool_llm"] = True
    except Exception as exc:
        logger.error("Error en end_call: %s", exc)
    finally:
        logger.info("end_call: shutdown(drain=True)")
        context.session.shutdown(drain=True)
        context.userdata["_suppress_post_tool_llm"] = True
    return ""
