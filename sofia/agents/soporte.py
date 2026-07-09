"""AgenteSoporte — soporte técnico inicial para fallas de internet residencial.
Herramientas: end_call, reiniciar_router, generar_ticket_soporte, transferencia_llamada_warm, generar_ticket_soporte_fuera_horario

Movido tal cual desde sofia_v4_3.py. Los imports de AgenteProspecto/AgenteInformacion
se hacen DIFERIDOS (dentro del método de handoff) para romper el ciclo de imports
entre los 4 agentes — ver plan de migración.
"""
import logging

from livekit.agents import Agent, ModelSettings, RunContext, llm
from livekit.agents.llm import function_tool
from livekit.agents.beta.workflows import WarmTransferTask

from sofia.agents.shared import _suppress_text_llm_node
from sofia.config import WARM_TRANSFER_PHONE, WARM_TRANSFER_SIP_NUMBER, WARM_TRANSFER_TRUNK_ID
from sofia.tools.cliente import reiniciar_router
from sofia.tools.common import end_call
from sofia.tools.tickets import generar_ticket_soporte, generar_ticket_soporte_fuera_horario
from sofia.tools.transfer import transferencia_llamada_warm
from sofia.utils import _folio_en_pares
from sofia.agents.prompts.soporte import INSTRUCTIONS_FOOTER, INSTRUCTIONS_HEADER

logger = logging.getLogger(__name__)


class AgenteSoporte(Agent):
    def __init__(self, chat_ctx=None, cliente_data: dict | None = None, evento_zona: str | None = None):
        if cliente_data:
            # Datos generales
            nombre        = cliente_data.get("nombre", "")
            solo_nombre   = cliente_data.get("solo_nombre", "")
            solo_apellido = cliente_data.get("solo_apellido", "")
            id_cliente    = cliente_data.get("id", "")
            tipo          = cliente_data.get("tipo", "")
            estatus       = cliente_data.get("estatus", "Desconocido")
            balance       = cliente_data.get("balance", "0.00")
            email         = cliente_data.get("email", "")
            telefono      = cliente_data.get("telefono", "")
            celular       = cliente_data.get("celular", "")
            direccion     = cliente_data.get("direccion", "")
            localidad     = cliente_data.get("localidad", "")
            rfc           = cliente_data.get("rfc", "")
            identificacion= cliente_data.get("identificacion_oficial", "")
            codigo_postal = cliente_data.get("codigo_postal", "")
            grupo_fact    = cliente_data.get("grupo_facturacion", "")
            fecha_contrato        = cliente_data.get("fecha_contrato", "")
            fecha_facturacion     = cliente_data.get("fecha_facturacion", "")
            fecha_suspension      = cliente_data.get("fecha_suspension", "")
            fecha_auto_suspension = cliente_data.get("fecha_suspension_automatica", "")

            # Servicio / equipo
            servicios = cliente_data.get("servicios", [])
            servicio_lines = ""
            if servicios:
                s = servicios[0]
                tipo_red = "Fibra óptica" if s.get("tipo") == "F" else "Inalámbrico"
                servicio_lines = (
                    f"  - ID servicio: {s.get('id', '')}\n"
                    f"  - Nombre del plan: {s.get('nombre', '')}\n"
                    f"  - Tipo de red: {tipo_red} ({s.get('tipo', '')})\n"
                    f"  - Plan ID: {s.get('plan', '')}\n"
                    f"  - Costo mensual: ${s.get('costo', '')}\n"
                    f"  - Dirección del servicio: {s.get('direccion', '')}, {s.get('localidad', '')}\n"
                    f"  - Folio: {s.get('folio') or 'N/A'}\n"
                    f"  --- CPE (antena/radio) ---\n"
                    f"  - CPE marca: {s.get('cpe_marca', '')}\n"
                    f"  - CPE modelo: {s.get('cpe_modelo', '')}\n"
                    f"  - CPE MAC: {s.get('cpe_mac', '')}\n"
                    f"  - CPE serie: {s.get('cpe_numero_serie', '')}\n"
                    f"  --- Router ---\n"
                    f"  - Router marca: {s.get('router_marca', '')}\n"
                    f"  - Router modelo: {s.get('router_modelo', '')}\n"
                    f"  - Router MAC: {s.get('router_mac') or 'N/A'}\n"
                    f"  - Router serie: {s.get('router_numero_serie') or 'N/A'}\n"
                    f"  - Router IP: {s.get('ip', [None])[0] or 'N/A'}\n"
                    f"  --- ONU ---\n"
                    f"  - ONU MAC: {s.get('onu_mac') or 'N/A'}\n"
                    f"  - ONU serie: {s.get('onu_numero_serie') or 'N/A'}\n"
                    f"  - ONU modelo: {s.get('onu_modelo') or 'N/A'}\n"
                    f"  - ONU marca: {s.get('onu_marca') or 'N/A'}\n"
                )

            cliente_ctx = (
                f"\n## Datos del cliente identificado\n"
                f"Usa estos datos como contexto interno. Solo verbaliza lo que sea relevante para la consulta.\n"
                f"### Cuenta\n"
                f"- ID cliente: {id_cliente}\n"
                f"- Nombre completo: {nombre}\n"
                f"- Nombre: {solo_nombre} | Apellido: {solo_apellido}\n"
                f"- Tipo de cuenta: {tipo}\n"
                f"- Estatus: {estatus}\n"
                f"- Balance pendiente: ${balance}\n"
                f"- Email: {email or 'N/A'}\n"
                f"- Teléfono: {telefono or 'N/A'}\n"
                f"- Celular: {celular or 'N/A'}\n"
                f"- Dirección: {direccion}, {localidad}\n"
                f"- Código postal: {codigo_postal or 'N/A'}\n"
                f"- RFC: {rfc or 'N/A'}\n"
                f"- Identificación oficial: {identificacion or 'N/A'}\n"
                f"- Grupo de facturación: {grupo_fact or 'N/A'}\n"
                f"- Fecha de contrato: {fecha_contrato or 'N/A'}\n"
                f"- Fecha de facturación: {fecha_facturacion or 'N/A'}\n"
                f"- Fecha de suspensión programada: {fecha_suspension or 'N/A'}\n"
                f"- Fecha límite de pago (suspensión automática): {fecha_auto_suspension or 'N/A'}\n"
                f"### Servicio y equipo\n"
                f"{servicio_lines or '  Sin servicio registrado'}\n"
            )

            tickets = cliente_data.get("tickets_pendientes", {})
            ticket_pendiente = isinstance(tickets, dict) and bool(tickets.get("ticket"))
        else:
            cliente_ctx = "\n## Datos del cliente\nNo se identificó al cliente previamente.\n"
            tickets = {}
            ticket_pendiente = False

        # Sección de evento de zona pre-fetched
        if evento_zona:
            zona_ctx = (
                f"\n## Estado de zona (verificado automáticamente)\n"
                f"HAY UNA AFECTACIÓN ACTIVA en la zona del cliente: {evento_zona}\n"
                f"Esta información ya fue verificada.\n"
            )
        else:
            zona_ctx = (
                "\n## Estado de zona (verificado automáticamente)\n"
                "No hay afectaciones activas que afecten al cliente en este momento.\n"
                "NO necesitas llamar ninguna herramienta adicional para verificar la zona.\n"
            )

        # Sección de ticket pendiente pre-fetched
        if ticket_pendiente:
            ticket_ctx = (
                f"\n## Ticket pendiente (verificado automáticamente)\n"
                f"El cliente YA TIENE UN TICKET ABIERTO:\n"
                f"  - Folio: {tickets.get('ticket', '')} (en pares: {_folio_en_pares(tickets.get('ticket', ''))})\n"
                f"  - Fecha de alta: {tickets.get('fecha_alta', '')}\n"
                f"  - Categoría: {tickets.get('categoria', '')}\n"
                f"  - Atención: {tickets.get('atencion', '')}\n"
                f"Esta información ya fue verificada.\n"
            )
        else:
            ticket_ctx = (
                "\n## Ticket pendiente (verificado automáticamente)\n"
                "El cliente no tiene tickets pendientes registrados.\n"
                "NO necesitas llamar ninguna herramienta adicional para verificar esto.\n"
            )

        _instructions = INSTRUCTIONS_HEADER 
        _instructions += cliente_ctx
        _instructions += zona_ctx
        _instructions += ticket_ctx
        _instructions += INSTRUCTIONS_FOOTER

        self._evento_zona = evento_zona
        self._ticket_pendiente = ticket_pendiente
        self._ticket_info = tickets if ticket_pendiente else {}
        self._estatus = (cliente_data or {}).get("estatus", "Activo")

        super().__init__(
            instructions=_instructions,
            chat_ctx=chat_ctx,
            tools=[end_call, reiniciar_router, generar_ticket_soporte, transferencia_llamada_warm, generar_ticket_soporte_fuera_horario],
        )

    @function_tool()
    async def handoff_to_AgenteProspecto(self, context: RunContext):
        """Continuar en el flujo comercial cuando el cliente pide información sobre contratación, cobertura o precios."""
        from sofia.agents.prospecto import AgenteProspecto
        context.userdata["tipificacion"] = "informacion"
        return AgenteProspecto(
            chat_ctx=self.chat_ctx.copy(exclude_instructions=True)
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
        if self._estatus != "Activo":
            transfer_ok = False
            try:
                handle = await self.session.generate_reply(
                    instructions=(
                        f"Informa al cliente con empatía que su cuenta se encuentra {self._estatus.lower()} en este momento. "
                        f"Dile que lo vas a transferir con uno de nuestros asesores para que puedan ayudarle y que por favor espere un momento en la línea. "
                        f"IMPORTANTE: tu respuesta debe ser SOLO el mensaje al cliente, sin mencionar ninguna función ni código."
                    )
                )
                await handle.wait_for_playout()
                self.session.userdata["razon_finalizacion"] = "assistant-forwarded-call"
                self.session.userdata["assistant-forwarded-call"] = True
                await WarmTransferTask(
                    sip_call_to=WARM_TRANSFER_PHONE,
                    sip_trunk_id=WARM_TRANSFER_TRUNK_ID,
                    sip_number=WARM_TRANSFER_SIP_NUMBER,
                    extra_instructions="Transfiere al cliente con un asesor. Su cuenta no está activa y necesita atención humana.",
                )
                transfer_ok = True
            except Exception as exc:
                logger.error("Error en on_enter de AgenteSoporte: %s", exc)
                self.session.shutdown(drain=True)
            finally:
                if not transfer_ok:
                    self.session.shutdown(drain=True)
            return
        if self._evento_zona:
            await self.session.generate_reply(
                instructions=(
                    f"Informa al cliente con empatía que hay una afectación activa en su zona: {self._evento_zona}. "
                    f"Dile que ya estamos al tanto y que el equipo técnico está trabajando en ello. "
                    f"NO hagas diagnóstico ni preguntes sobre su problema. "
                    f"Pregunta si tiene alguna otra duda o si puede esperar a que se resuelva."
                )
            )
        elif self._ticket_pendiente:
            folio = self._ticket_info.get("ticket", "")
            await self.session.generate_reply(
                instructions=(
                    f"Informa al cliente con empatía que ya existe un caso de soporte registrado a su nombre, "
                    f"con folio {_folio_en_pares(folio)}, categoría {self._ticket_info.get('categoria', '')} "
                    f"y fecha de alta {self._ticket_info.get('fecha_alta', '')}, y que el equipo técnico ya le está dando seguimiento. "
                    f"Aclara que no es necesario abrir un caso nuevo. "
                    f"NO hagas diagnóstico ni preguntes sobre su problema. "
                    f"Pregunta si tiene alguna otra duda o si lo puedes ayudar con algo más."
                )
            )
        else:
            await self.session.generate_reply(
                instructions="Continúa la conversación de forma natural. Pregunta brevemente cuál es el problema con su servicio de internet."
            )

    async def llm_node(self, chat_ctx: llm.ChatContext, tools: list[llm.Tool], model_settings: ModelSettings):
        def _predicate(name: str | None) -> bool:
            if not name or not isinstance(name, str):
                return False
            n = name.strip()
            return (
                n.endswith("end_call")
                or n.endswith("transferencia_llamada_warm")
                or n.endswith("handoff_to_AgenteProspecto")
                or n.endswith("handoff_to_AgenteInformacion")
            )
        async for chunk in _suppress_text_llm_node(self, chat_ctx, tools, model_settings, _predicate):
            yield chunk
