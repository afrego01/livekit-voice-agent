"""Tools de tickets de soporte: normal y fuera de horario.

Movido tal cual desde sofia_v4_3.py.
"""
import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import aiohttp
from livekit.agents import RunContext
from livekit.agents.llm import function_tool

from sofia.utils import _folio_en_pares

logger = logging.getLogger(__name__)


@function_tool()
async def generar_ticket_soporte(
    context: RunContext,
    id_cliente: str,
    detalle: str,
) -> str:
    """Registra un nuevo ticket de soporte en el sistema para dar seguimiento a problemas con la conexion del cliente.
    Usa esta herramienta una vez se haya reiniciado el modem (router) y el cliente te informe que no se soluciono.

    Args:
        idcliente: id de la cuenta del cliente.
        detalle: detalle de los problemas que presenta el cliente con su conexion. TODAS las preguntas que se realizacion al cliente.
    """
    if context.userdata.get("_ticket_en_progreso"):
        ticket_id = context.userdata.get("ticket_id")
        if ticket_id:
            return (
                f"Ticket ya registrado exitosamente. El folio de seguimiento es {ticket_id}. "
                f"Díselo al cliente en pares: {_folio_en_pares(ticket_id)}."
            )
        return "El ticket ya está siendo registrado. Espera unos momentos y no llames esta herramienta de nuevo."
    context.userdata["_ticket_en_progreso"] = True
    stored_id = context.userdata.get("cliente_data", {}).get("id", "")
    if stored_id:
        id_cliente = str(stored_id)
    logger.info("Generando ticket de soporte: %s %s ", id_cliente, detalle)

    room = context.userdata.get("_room")
    payload = {
        "call_id": room.name if room else None,
        "idcliente": id_cliente,
        "detalle": detalle,
    }

    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                "https://lab.conbiz.ai/webhook/ticket-soporte",
                json=payload,
                headers={
                    "accept": "application/json",
                    "content-type": "application/json",
                },
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status != 200:
                    logger.error("Ticket api status %s", resp.status)
                    response_text = await resp.text()
                    logger.error("Response body: %s", response_text)
                    return "No pude registrar tu solicitud intenta mas tarde."

                data = await resp.json()
                logger.info("Ticket API response: %s", data)

                if isinstance(data, list):
                    data = data[0] if data else {}
                if isinstance(data, dict) and isinstance(data.get("data"), str):
                    try:
                        data = json.loads(data["data"])
                    except Exception:
                        pass

                ticket_id = data.get("id", "") if isinstance(data, dict) else ""

                if ticket_id:
                    context.userdata["ticket_id"] = str(ticket_id)
                    return (
                        f"Ticket registrado exitosamente. El folio de seguimiento es {ticket_id}. "
                        f"Díselo al cliente en pares: {_folio_en_pares(ticket_id)}."
                    )
                logger.warning("Unexpected API response format: %s", data)
                return "Ticket registrado exitosamente."

    except Exception as exc:
        logger.error("Error generando ticket: %s", exc)
        context.userdata["_ticket_en_progreso"] = False
        return "El servicio de registro no está disponible temporalmente."


@function_tool()
async def generar_ticket_soporte_fuera_horario(
    context: RunContext,
    numero_telefono: str,
    nombre_cliente: str,
    detalle_intento_transferencia: str,
) -> str:
    """Registra un ticket de seguimiento cuando el cliente intentó hablar con un asesor humano
    pero no fue posible contactarlo — ya sea por estar fuera de horario laboral o porque
    ningún asesor contestó la transferencia.
    Usa esta herramienta cuando el cliente acepte dejar sus datos para seguimiento.
    IMPORTANTE: Antes de llamar esta herramienta SIEMPRE debes:
    1. Pedir al cliente su nombre completo.
    2. Pedir su número de teléfono a 10 dígitos y llamar esta herramienta de inmediato con
       el número exactamente como el cliente lo dijo — NO cuentes los dígitos tú mismo ni
       confirmes el número por tu cuenta antes de llamar la herramienta: la herramienta valida
       la longitud y pide la confirmación en pares automáticamente, y te dirá exactamente
       qué decir si el número está incompleto o necesita confirmación.
    NUNCA uses datos del contexto ni inventes información.

    Args:
        numero_telefono: Número de teléfono a 10 dígitos tal como lo dijo el cliente, sin validar.
        nombre_cliente: Nombre completo proporcionado por el cliente en esta conversación.
        detalle_intento_transferencia: Motivo por el que el cliente quería hablar con un asesor.
    """
    if context.userdata.get("_ticket_fuera_horario_en_progreso"):
        return ""

    ahora = datetime.now(ZoneInfo("America/Mexico_City"))
    es_horario_laboral = ahora.weekday() < 5 and 9 <= ahora.hour < 18
    mensaje_seguimiento = (
        "Un asesor se comunicará con usted a la brevedad."
        if es_horario_laboral
        else "Un asesor se comunicará en horario laboral (lunes a viernes 9 AM - 6 PM)."
    )

    digits = "".join(c for c in str(numero_telefono) if c.isdigit())
    if len(digits) != 10:
        return (
            f"El número de teléfono '{numero_telefono}' no tiene 10 dígitos ({len(digits)} dígitos). "
            "Pide al cliente que repita su número completo a 10 dígitos y confírmalo en pares antes de continuar."
        )

    confirmed = context.userdata.get("_celular_confirmado_fuera_horario")
    if confirmed != digits:
        context.userdata["_celular_confirmado_fuera_horario"] = digits
        context.userdata["_ticket_fuera_horario_en_progreso"] = False
        return (
            f"CONFIRMAR ANTES DE REGISTRAR: Di al cliente exactamente: "
            f"'{_folio_en_pares(digits)} — ¿es correcto?'. "
            f"Si el cliente confirma, vuelve a llamar generar_ticket_soporte_fuera_horario con los mismos datos. "
            f"Si corrige el número, llama generar_ticket_soporte_fuera_horario con el número corregido."
        )
    context.userdata.pop("_celular_confirmado_fuera_horario", None)

    context.userdata["_ticket_fuera_horario_en_progreso"] = True
    logger.info(
        "Generando ticket fuera de horario: %s %s", nombre_cliente, numero_telefono
    )

    room = context.userdata.get("_room")
    payload = {
        "call_id": room.name if room else None,
        "numero_telefono": numero_telefono,
        "nombre_cliente": nombre_cliente,
        "detalle_intento_transferencia": detalle_intento_transferencia,
    }

    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                "https://lab.conbiz.ai/webhook/ticket-soporte-fuera-horario",
                json=payload,
                headers={
                    "accept": "application/json",
                    "content-type": "application/json",
                },
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status != 200:
                    logger.error("Ticket fuera horario API status %s", resp.status)
                    return "No pude registrar la solicitud, intenta más tarde."

                data = await resp.json()
                logger.info("Ticket fuera horario API response: %s", data)

                if isinstance(data, list):
                    data = data[0] if data else {}
                if isinstance(data, dict) and isinstance(data.get("data"), str):
                    try:
                        data = json.loads(data["data"])
                    except Exception:
                        pass

                ticket_id = data.get("id", "") if isinstance(data, dict) else ""

                if ticket_id:
                    context.userdata["ticket_id"] = str(ticket_id)
                    return (
                        f"Ticket registrado exitosamente. El folio de seguimiento es {ticket_id}. "
                        + mensaje_seguimiento
                    )
                logger.warning("Unexpected API response format: %s", data)
                return "Datos registrados exitosamente. " + mensaje_seguimiento

    except Exception as exc:
        logger.error("Error generando ticket fuera de horario: %s", exc)
        context.userdata["_ticket_fuera_horario_en_progreso"] = False
        return "El servicio de registro no está disponible temporalmente."
