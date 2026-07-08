# ============================================================================
# PUNTO DE ENTRADA (ENTRYPOINT)
# Reemplaza a sofia_v4_3.py como entrypoint de despliegue (ver Dockerfile).
# Orquesta: conexión + prefetch SIP, grabación, construcción de sesión,
# handlers de eventos, arranque del agente inicial y watchdogs.
# ============================================================================
import asyncio
import logging
import os
from datetime import datetime
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

# Debe cargarse ANTES de importar cualquier módulo de sofia.*: sofia/config.py lee
# las API keys con os.getenv() al momento de importarse (no de forma perezosa), así
# que si .env se carga después de esos imports, las keys quedan en None para siempre.
load_dotenv(".env")
load_dotenv("secrets.env")  # ELEVEN_API_KEY para plugin directo (no subir este archivo al repo)

from livekit import api
from livekit.agents import (
    AudioConfig,
    BackgroundAudioPlayer,
    BuiltinAudioClip,
    JobContext,
    JobRequest,
    RoomInputOptions,
    WorkerOptions,
    cli,
    metrics,
)
from livekit.plugins import noise_cancellation

from sofia.agents.recepcionista import AgenteRecepcionista
from sofia.services.cliente_api import (
    _fetch_cliente_api,
    _fetch_evento_zona,
    normalize_celular_for_lookup,
)
from sofia.session import builder, handlers, reporting, watchdogs
from sofia.utils import _sip_phone_from_room, _sip_trunk_phone_from_room

logger = logging.getLogger(__name__)


# Nombre del participante del agente al unirse a la sala (Playground, apps cliente).
# Docs: https://docs.livekit.io/agents/server/options/ (JobRequest.accept → name)
async def _accept_agent_job(req: JobRequest) -> None:
    await req.accept(name="Sofia Obbi")


async def entrypoint(ctx: JobContext):
    await ctx.connect()

    initial_userdata: dict = {
        "_room": ctx.room,
        "tipificacion": "indefinido",
        "razon_finalizacion": "indefinido",
    }
    sip_raw = None
    try:
        await asyncio.wait_for(ctx.wait_for_participant(), timeout=5.0)
        sip_raw = _sip_phone_from_room(ctx.room)
        initial_userdata["numero_asistente"] = _sip_trunk_phone_from_room(ctx.room)
        if sip_raw:
            cel = normalize_celular_for_lookup(sip_raw)
            if cel:
                initial_userdata["sip_celular_norm"] = cel
                data, api_err = await _fetch_cliente_api({"celular": cel, "call_id": ctx.room.name})
                if api_err:
                    logger.warning("SIP prefetch: %s", api_err)
                elif data and data.get("id"):
                    initial_userdata["cliente_data"] = data
                    initial_userdata["evento_zona"] = await _fetch_evento_zona(str(data.get("id", "")), ctx.room.name)
                    initial_userdata["identificado_por_sip"] = True
                    logger.info("SIP prefetch: cliente %s", data.get("nombre"))
    except Exception as exc:
        logger.warning("SIP prefetch omitido: %s", exc)

    # ── Iniciar grabación de la llamada ──────────────────────────────────────
    # Docs: https://docs.livekit.io/agents/ops/recording/
    egress_id = None
    lkapi = None
    try:
        lkapi = api.LiveKitAPI()
        egress_req = api.RoomCompositeEgressRequest(
            room_name=ctx.room.name,
            audio_only=True,
            file_outputs=[api.EncodedFileOutput(
                file_type=api.EncodedFileType.OGG,
                filepath=f"recordings/{ctx.room.name}.ogg",
                s3=api.S3Upload(
                    bucket=os.getenv("MINIO_BUCKET"),
                    region=os.getenv("MINIO_REGION", "us-east-1"),
                    access_key=os.getenv("MINIO_ACCESS_KEY"),
                    secret=os.getenv("MINIO_SECRET_KEY"),
                    endpoint=os.getenv("MINIO_ENDPOINT"),
                    force_path_style=True,
                ),
            )],
        )

        egress_res = await lkapi.egress.start_room_composite_egress(egress_req)
        egress_id = egress_res.egress_id
        logger.info("Egress iniciado: %s | room: %s | bucket: %s",
                    egress_id, ctx.room.name, os.getenv("MINIO_BUCKET"))
    except Exception as exc:
        logger.error("Error iniciando egress: %s", exc)
    finally:
        if lkapi is not None:
            await lkapi.aclose()
    # ─────────────────────────────────────────────────────────────────────────

    identificado_por_sip = bool(initial_userdata.get("identificado_por_sip"))

    session = builder.crear_session(initial_userdata)

    usage_collector = metrics.UsageCollector()
    tz_cdmx = ZoneInfo("America/Mexico_City")
    inicio_llamada = datetime.now(tz_cdmx)

    handlers.registrar(session, ctx, tz_cdmx, usage_collector)

    # ctx.add_shutdown_callback inspecciona callback.__code__.co_argcount, así que no
    # acepta functools.partial (no tiene __code__) — de ahí estos wrappers async delgados
    # en vez de partial directo. La lógica real vive en session/reporting.py.
    async def _log_usage_callback() -> None:
        await reporting.log_usage(usage_collector)

    async def _send_end_call_report_callback() -> None:
        await reporting.send_end_call_report(session, inicio_llamada, tz_cdmx)

    ctx.add_shutdown_callback(_log_usage_callback)
    ctx.add_shutdown_callback(_send_end_call_report_callback)

    # El AgenteRecepcionista es el primer agente que contesta la llamada.
    await session.start(
        agent=AgenteRecepcionista(identificado_por_sip=identificado_por_sip),
        room=ctx.room,
        room_input_options=RoomInputOptions(
            noise_cancellation=noise_cancellation.BVC(),
            delete_room_on_close=True,
        ),
    )

    # Sonido de fondo tipo call center: ambiente de oficina ocupada.
    # Se reproduce en loop en un track de audio separado, no interfiere con la voz.
    # KEYBOARD_TYPING2 se reproduce mientras el agente "piensa" (procesa la respuesta).
    # Docs: https://docs.livekit.io/agents/build/audio/#background-audio
    background_audio = BackgroundAudioPlayer(
        ambient_sound=AudioConfig(BuiltinAudioClip.OFFICE_AMBIENCE, volume=1.5),
        thinking_sound=AudioConfig(BuiltinAudioClip.KEYBOARD_TYPING2, volume=0.8),
    )
    await background_audio.start(room=ctx.room, agent_session=session)

    watchdogs.iniciar(session, tz_cdmx)


if __name__ == "__main__":
    cli.run_app(
        WorkerOptions(
            # Nombre lógico del worker para dispatch explícito (API/CLI/reglas). Debe coincidir con
            # agent_name en dispatch (p. ej. lk dispatch create --agent-name …).
            # Docs: https://docs.livekit.io/agents/server/agent-dispatch/
            # Nota: al fijar agent_name se desactiva el dispatch automático a salas; hay que despachar
            # el agente explícitamente o incluir el agente en el token según la guía de tu integración.
            agent_name="sofia-obbi",
            entrypoint_fnc=entrypoint,
            request_fnc=_accept_agent_job,
            # Default es 10s — insuficiente para que send_end_call_report (2 llamadas a
            # Gemini + POST a n8n) termine antes de que el worker mate el job a la fuerza.
            shutdown_process_timeout=30.0,
        )
    )
