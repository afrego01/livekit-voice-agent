"""AgenteProspecto — validar cobertura, obtener dirección y presentar paquetes.
Herramientas: end_call, revisar_cobertura, generar_prospecto, generar_prospecto_perdida,
transferencia_llamada_warm, generar_ticket_soporte_fuera_horario

Movido tal cual desde sofia_v4_3.py. Los imports de AgenteSoporte/AgenteInformacion
se hacen DIFERIDOS (dentro del método de handoff) para romper el ciclo de imports
entre los 4 agentes — ver plan de migración.
"""
from livekit.agents import Agent, ModelSettings, RunContext, llm
from livekit.agents.llm import function_tool

from sofia.agents.shared import _suppress_text_llm_node
from sofia.tools.cliente import revisar_cobertura
from sofia.tools.common import end_call
from sofia.tools.prospecto import generar_prospecto, generar_prospecto_perdida
from sofia.tools.tickets import generar_ticket_soporte_fuera_horario
from sofia.tools.transfer import transferencia_llamada_warm
from sofia.agents.prompts.prospecto import INSTRUCTIONS_PROSPECTO

class AgenteProspecto(Agent):
    def __init__(self, chat_ctx=None, cliente_data: dict | None = None):
        super().__init__(
            instructions=INSTRUCTIONS_PROSPECTO,
            chat_ctx=chat_ctx,
            tools=[end_call, revisar_cobertura, generar_prospecto, generar_prospecto_perdida, transferencia_llamada_warm, generar_ticket_soporte_fuera_horario],
        )

    @function_tool()
    async def handoff_to_AgenteSoporte(self, context: RunContext):
        """Continuar en soporte técnico cuando el cliente reporta falla, lentitud o problema con su equipo."""
        from sofia.agents.soporte import AgenteSoporte
        context.userdata["tipificacion"] = "soporte"
        return AgenteSoporte(
            chat_ctx=self.chat_ctx.copy(exclude_instructions=True),
            cliente_data=context.userdata.get("cliente_data"),
            evento_zona=context.userdata.get("evento_zona"),
        )

    @function_tool()
    async def handoff_to_AgenteInformacion(self, context: RunContext):
        """Continuar en información de cuenta cuando el cliente pregunta por saldo, pagos, facturación o plan."""
        from sofia.agents.informacion import AgenteInformacion
        context.userdata["tipificacion"] = "informacion_cuenta"
        return AgenteInformacion(
            chat_ctx=self.chat_ctx.copy(exclude_instructions=True),
            cliente_data=context.userdata.get("cliente_data"),
        )

    async def on_enter(self) -> None:
        await self.session.generate_reply(
            instructions="Continúa la conversación de forma natural. Ejecuta el paso 1 del flujo: pregunta al cliente si se comunica desde Jalisco."
        )

    async def llm_node(self, chat_ctx: llm.ChatContext, tools: list[llm.Tool], model_settings: ModelSettings):
        def _predicate(name: str | None) -> bool:
            if not name or not isinstance(name, str):
                return False
            n = name.strip()
            return (
                n.endswith("end_call")
                or n.endswith("transferencia_llamada_warm")
                or n.endswith("handoff_to_AgenteSoporte")
                or n.endswith("handoff_to_AgenteInformacion")
            )
        async for chunk in _suppress_text_llm_node(self, chat_ctx, tools, model_settings, _predicate):
            yield chunk
