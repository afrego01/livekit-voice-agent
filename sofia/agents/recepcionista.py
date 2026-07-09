"""AgenteRecepcionista — agente inicial: identifica cliente, clasifica intención y hace handoff silencioso.
Herramientas: end_call, buscar_cliente, handoff_to_AgenteProspecto, handoff_to_AgenteSoporte, handoff_to_AgenteInformacion

Movido tal cual desde sofia_v4_3.py, incluyendo su propio llm_node — NO reusa
sofia.agents.shared._suppress_text_llm_node como sí hacen los otros 3 agentes
(código duplicado preexistente, se conserva por la decisión de parity 1:1;
limpiar esto queda para un cambio aparte).

Los imports de AgenteProspecto/AgenteSoporte/AgenteInformacion se hacen
DIFERIDOS (dentro del método de handoff) para romper el ciclo de imports
entre los 4 agentes — ver plan de migración.
"""
import asyncio
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from livekit.agents import Agent, FlushSentinel, ModelSettings, RunContext, llm
from livekit.agents.llm import function_tool

from sofia.agents.shared import _tool_name_is_recepcion_handoff
from sofia.tools.cliente import buscar_cliente
from sofia.tools.common import end_call
from sofia.tools.tickets import generar_ticket_soporte_fuera_horario
from sofia.tools.transfer import transferencia_llamada_warm
from sofia.agents.prompts.recepcionista import INSTRUCTIONS_FOOTER, INSTRUCTIONS_HEADER, SIP_BLOCK

logger = logging.getLogger(__name__)


class AgenteRecepcionista(Agent):
    def __init__(self, *, identificado_por_sip: bool = False) -> None:
        self._identificado_por_sip = identificado_por_sip
        
        sip_block = SIP_BLOCK if identificado_por_sip else ""
        _instructions = INSTRUCTIONS_HEADER + sip_block + INSTRUCTIONS_FOOTER

        super().__init__(
            instructions=_instructions,
            tools=[end_call, buscar_cliente, transferencia_llamada_warm, generar_ticket_soporte_fuera_horario],
        )

    async def llm_node(
        self,
        chat_ctx: llm.ChatContext,
        tools: list[llm.Tool],
        model_settings: ModelSettings,
    ):
        """Salida del LLM con manejo especial de handoffs.

        Por qué existe este override (documentación interna):
        - El pipeline de LiveKit (`perform_llm_inference` en generation.py) envía a TTS cada
          fragmento de `delta.content` en cuanto llega, y los `tool_calls` pueden venir en
          chunks posteriores.
        - El modelo suele generar primero una frase tipo "claro, te ayudo con precios…" y
          después el `tool_call` del handoff; ese preámbulo ya se sintetizó en voz.
        - Vaciar solo el `return` de la tool no evita eso: el problema es el texto del
          asistente en el stream, no el string de resultado del tool.

        Qué hacemos:
        - Acumulamos todo el stream del turno (solo en AgenteRecepcionista).
        - Si en algún chunk aparece un handoff (`handoff_to_AgenteProspecto` o
          `handoff_to_AgenteSoporte`), reemitimos los chunks dejando `delta.content` vacío
          para que no haya audio de ese turno; los `tool_calls` se mantienen para que el
          handoff se ejecute igual.
        - Si no hay handoff, reemitimos el buffer sin cambios.

        Coste: el audio de ese turno empieza cuando terminó el stream del LLM (ligera
        latencia extra solo en el recepcionista). Suele ser aceptable porque el turno es
        corto.

        Referencia API: `Agent.llm_node` — punto de extensión documentado en LiveKit.
        """
        # Misma firma y delegación base que `Agent.default.llm_node`.
        raw = Agent.default.llm_node(self, chat_ctx, tools, model_settings)
        if asyncio.iscoroutine(raw):
            raw = await raw

        if self.session.userdata.pop("_suppress_post_tool_llm", False):
            async for _ in raw:
                pass
            return

        buffer: list[llm.ChatChunk | str | FlushSentinel] = []
        async for chunk in raw:
            buffer.append(chunk)

        def _buffer_includes_handoff(chunks: list[llm.ChatChunk | str | FlushSentinel]) -> bool:
            for item in chunks:
                if not isinstance(item, llm.ChatChunk) or not item.delta or not item.delta.tool_calls:
                    continue
                for tc in item.delta.tool_calls:
                    if _tool_name_is_recepcion_handoff(tc.name):
                        return True
            return False

        def _collect_tool_names(chunks: list[llm.ChatChunk | str | FlushSentinel]) -> list[str]:
            out: list[str] = []
            for item in chunks:
                if not isinstance(item, llm.ChatChunk) or not item.delta or not item.delta.tool_calls:
                    continue
                for tc in item.delta.tool_calls:
                    out.append(tc.name or "")
            return out

        if not _buffer_includes_handoff(buffer):
            for item in buffer:
                yield item
            return

        logger.info(
            "Recepcionista: handoff detectado; omitiendo texto del turno para TTS. tool_calls=%s",
            _collect_tool_names(buffer),
        )

        # Handoff: no enviar texto a TTS en este turno; sí ejecutar tools vía tool_calls.
        for item in buffer:
            if isinstance(item, str):
                # Algunos proveedores pueden emitir solo strings; con handoff no debe hablarse.
                continue
            if isinstance(item, FlushSentinel):
                yield item
                continue
            if isinstance(item, llm.ChatChunk) and item.delta is not None:
                cleared = item.delta.model_copy(update={"content": None})
                yield item.model_copy(update={"delta": cleared})
            else:
                yield item

    async def on_enter(self) -> None:
        hora_cdmx = datetime.now(ZoneInfo("America/Mexico_City")).hour
        if hora_cdmx < 12:
            saludo = "buenos días"
        elif hora_cdmx < 19:
            saludo = "buenas tardes"
        else:
            saludo = "buenas noches"

        cd = self.session.userdata.get("cliente_data") or {}
        if self._identificado_por_sip and cd.get("id"):
            nombre = (cd.get("solo_nombre") or "").strip() or (
                (cd.get("nombre") or "cliente").split()[0] if (cd.get("nombre") or "").split() else "cliente"
            )
            await self.session.generate_reply(
                instructions=(
                    f"Saluda al cliente diciendo exactamente: "
                    f"'Hola, {saludo}, gracias por comunicarse con Obbi. Habla Sofía. "
                    f"Tengo una cuenta registrada a nombre de {nombre}, ¿me comunico con el titular o con quién tengo el gusto?' "
                    f"No agregues nada más en este primer mensaje."
                )
            )
            return

        await self.session.generate_reply(
            instructions=(
                f"Saluda al cliente diciendo exactamente: "
                f"'Hola {saludo}, gracias por comunicarse con Obbi. Habla Sofía, ¿ya eres cliente de Obbi o te comunicas para información sobre nuestros servicios?' "
                f"No agregues nada más en este primer mensaje."
            )
        )

    @function_tool()
    async def handoff_to_AgenteProspecto(self, context: RunContext):
        """Continuar en el flujo comercial: cobertura, paquetes, precios o contratación."""
        from sofia.agents.prospecto import AgenteProspecto
        context.userdata["tipificacion"] = "informacion"
        return AgenteProspecto(
            chat_ctx=self.chat_ctx.copy(exclude_instructions=True)
        )

    @function_tool()
    async def handoff_to_AgenteSoporte(self, context: RunContext):
        """Continuar en soporte técnico: fallas, lentitud, desconexiones o problemas con equipo."""
        from sofia.agents.soporte import AgenteSoporte
        context.userdata["tipificacion"] = "soporte"
        return AgenteSoporte(
            chat_ctx=self.chat_ctx.copy(exclude_instructions=True),
            cliente_data=context.userdata.get("cliente_data"),
            evento_zona=context.userdata.get("evento_zona"),
        )

    @function_tool()
    async def handoff_to_AgenteInformacion(self, context: RunContext):
        """Continuar en información de cuenta: saldo, pagos, facturación, fecha de corte o plan contratado."""
        from sofia.agents.informacion import AgenteInformacion
        context.userdata["tipificacion"] = "informacion_cuenta"
        return AgenteInformacion(
            chat_ctx=self.chat_ctx.copy(exclude_instructions=True),
            cliente_data=context.userdata.get("cliente_data"),
        )
