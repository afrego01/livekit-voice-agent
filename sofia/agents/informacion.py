"""AgenteInformacion — consultas de cuenta, saldo, facturación y plan usando datos ya en userdata.
Herramientas: end_call, transferencia_llamada_warm
Handoffs: handoff_to_AgenteSoporte, handoff_to_AgenteProspecto

Movido tal cual desde sofia_v4_3.py. Los imports de AgenteSoporte/AgenteProspecto
se hacen DIFERIDOS (dentro del método de handoff) para romper el ciclo de imports
entre los 4 agentes — ver plan de migración.
"""
from livekit.agents import Agent, ModelSettings, RunContext, llm
from livekit.agents.llm import function_tool

from sofia.agents.shared import _suppress_text_llm_node
from sofia.tools.common import end_call
from sofia.tools.tickets import generar_ticket_soporte_fuera_horario
from sofia.tools.transfer import transferencia_llamada_warm
from sofia.agents.prompts.informacion import INSTRUCTIONS_HEADER, INSTRUCTIONS_FOOTER


class AgenteInformacion(Agent):
    def __init__(self, chat_ctx=None, cliente_data: dict | None = None):
        if cliente_data:
            solo_nombre           = cliente_data.get("solo_nombre", "")
            nombre                = cliente_data.get("nombre", "")
            estatus               = cliente_data.get("estatus", "Desconocido")
            balance               = cliente_data.get("balance", "0.00")
            fecha_facturacion     = cliente_data.get("fecha_facturacion", "")
            fecha_auto_suspension = cliente_data.get("fecha_suspension_automatica", "")
            fecha_suspension      = cliente_data.get("fecha_suspension", "")
            fecha_contrato        = cliente_data.get("fecha_contrato", "")
            celular               = cliente_data.get("celular", "")
            email                 = cliente_data.get("email", "")

            servicios = cliente_data.get("servicios", [])
            if servicios:
                s = servicios[0]
                tipo_red = "Fibra óptica" if s.get("tipo") == "F" else "Inalámbrico"
                servicio_lines = (
                    f"  - Plan: {s.get('nombre', 'N/A')}\n"
                    f"  - Tipo de red: {tipo_red}\n"
                    f"  - Costo mensual: ${s.get('costo', 'N/A')}\n"
                    f"  - Dirección del servicio: {s.get('direccion', '')}, {s.get('localidad', '')}\n"
                )
            else:
                servicio_lines = "  Sin servicio registrado\n"

            tickets = cliente_data.get("tickets_pendientes", {})
            if isinstance(tickets, dict) and tickets.get("ticket"):
                ticket_lines = (
                    f"  - Ticket: {tickets.get('ticket', '')}\n"
                    f"  - Fecha: {tickets.get('fecha_alta', '')}\n"
                    f"  - Categoría: {tickets.get('categoria', '')}\n"
                    f"  - Atención: {tickets.get('atencion', '')}\n"
                )
            else:
                ticket_lines = "  Sin tickets pendientes\n"

            cliente_ctx = (
                f"\n## Datos del cliente identificado\n"
                f"Usa estos datos para responder. Solo verbaliza lo relevante para la consulta.\n"
                f"- Nombre: {solo_nombre or nombre}\n"
                f"- Estatus: {estatus}\n"
                f"- Saldo pendiente: ${balance}\n"
                f"- Fecha de facturación: {fecha_facturacion or 'N/A'}\n"
                f"- Fecha límite de pago (corte automático): {fecha_auto_suspension or 'N/A'}\n"
                f"- Fecha de suspensión: {fecha_suspension or 'N/A'}\n"
                f"- Fecha de contrato: {fecha_contrato or 'N/A'}\n"
                f"- Celular registrado: {celular or 'N/A'}\n"
                f"- Email: {email or 'N/A'}\n"
                f"### Servicio activo\n{servicio_lines}"
                f"### Tickets pendientes\n{ticket_lines}"
            )
        else:
            cliente_ctx = "\n## Datos del cliente\nNo se identificó al cliente previamente.\n"

        _instructions = INSTRUCTIONS_HEADER
        _instructions += cliente_ctx
        _instructions += INSTRUCTIONS_FOOTER

        super().__init__(
            instructions=_instructions,
            chat_ctx=chat_ctx,
            tools=[end_call, transferencia_llamada_warm, generar_ticket_soporte_fuera_horario],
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
    async def handoff_to_AgenteProspecto(self, context: RunContext):
        """Continuar en el flujo comercial cuando el cliente quiere contratar o pide información de cobertura."""
        from sofia.agents.prospecto import AgenteProspecto
        context.userdata["tipificacion"] = "informacion"
        return AgenteProspecto(
            chat_ctx=self.chat_ctx.copy(exclude_instructions=True)
        )

    async def on_enter(self) -> None:
        await self.session.generate_reply(
            instructions="Continúa la conversación de forma natural. Pregunta en qué le puedes ayudar con su cuenta."
        )

    async def llm_node(self, chat_ctx: llm.ChatContext, tools: list[llm.Tool], model_settings: ModelSettings):
        def _predicate(name: str | None) -> bool:
            if not name or not isinstance(name, str):
                return False
            n = name.strip()
            return (
                n.endswith("end_call")
                or n.endswith("handoff_to_AgenteSoporte")
                or n.endswith("handoff_to_AgenteProspecto")
                or n.endswith("transferencia_llamada_warm")
            )
        async for chunk in _suppress_text_llm_node(self, chat_ctx, tools, model_settings, _predicate):
            yield chunk
