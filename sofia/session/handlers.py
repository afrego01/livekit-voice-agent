"""Event handlers de session/room: métricas, transcript, estado del agente, desconexión.

Movido tal cual desde el entrypoint() de sofia_v4_3.py (líneas 1965-1998, 2068-2072),
convertido de closures inline a una función que recibe session/ctx/tz_cdmx/usage_collector
como parámetros explícitos en vez de capturarlos por clausura.
"""
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from livekit import rtc
from livekit.agents import AgentSession, JobContext, MetricsCollectedEvent, metrics

logger = logging.getLogger(__name__)


def registrar(
    session: AgentSession,
    ctx: JobContext,
    tz_cdmx: ZoneInfo,
    usage_collector: metrics.UsageCollector,
) -> None:
    @session.on("metrics_collected")
    def _on_metrics_collected(ev: MetricsCollectedEvent):
        metrics.log_metrics(ev.metrics)
        usage_collector.collect(ev.metrics)

    @session.on("conversation_item_added")
    def _on_conversation_item_added(ev) -> None:
        try:
            item = ev.item
            if getattr(item, "role", None) not in ("user", "assistant"):
                return
            role_label = "agent" if item.role == "assistant" else "user"
            content = getattr(item, "content", "") or ""
            if isinstance(content, list):
                content = " ".join(
                    c if isinstance(c, str) else getattr(c, "text", "")
                    for c in content if c
                )
            content = str(content).strip()
            if content:
                session.userdata.setdefault("_transcript", []).append(f"{role_label}: {content}")
            if role_label == "user" and content:
                session.userdata["_last_user_speech"] = datetime.now(tz_cdmx)
                session.userdata["_silence_prompts_sent"] = 0
        except Exception as exc:
            logger.warning("Transcript event error: %s", exc)

    @session.on("agent_state_changed")
    def _on_agent_state_changed(ev) -> None:
        if ev.new_state == "speaking":
            session.userdata["_agent_is_speaking"] = True
        elif ev.old_state == "speaking":
            session.userdata["_agent_is_speaking"] = False
            session.userdata["_last_assistant_speech"] = datetime.now(tz_cdmx)

    @ctx.room.on("participant_disconnected")
    def _on_participant_disconnected(participant: rtc.RemoteParticipant):
        if participant.kind == rtc.ParticipantKind.PARTICIPANT_KIND_SIP:
            if session.userdata.get("razon_finalizacion", "indefinido") == "indefinido":
                session.userdata["razon_finalizacion"] = "customer-ended-call"
