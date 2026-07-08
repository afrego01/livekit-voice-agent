"""Tools de registro de prospecto (con y sin cobertura).

Movido tal cual desde sofia_v4_3.py — el ~90% de código duplicado entre
generar_prospecto y generar_prospecto_perdida se conserva intencionalmente
(decisión: mover primero, limpiar después en un cambio aparte).
La API key ahora viene de config.py/.env en vez de estar hardcodeada inline
(única diferencia de comportamiento).
"""
import asyncio
import json
import logging

import aiohttp
from livekit.agents import RunContext
from livekit.agents.llm import function_tool

from sofia.config import IWISP_API_KEY
from sofia.services.whatsapp import _send_whatsapp_contratacion
from sofia.utils import _folio_en_pares

logger = logging.getLogger(__name__)


@function_tool()
async def generar_prospecto(
    context: RunContext,
    nombre: str,
    apellido: str,
    tipo: str,
    idlocalidad: int,
    domicilio: str,
    celular: str,
    detalle: str,
) -> str:
    """Registra un nuevo prospecto en el sistema para dar seguimiento a la contratación.
    Usa esta herramienta solo cuando el cliente haya confirmado que quiere contratar
    y hayas recopilado todos los datos requeridos.

    Args:
        nombre: Nombre(s) del prospecto.
        apellido: Apellido(s) del prospecto.
        tipo: Tipo de instalación: "F" para fibra óptica o "W" para wireless/inalámbrico.
        idlocalidad: ID numérico de la localidad, obtenido del resultado de 'revisar_cobertura'.
        domicilio: Dirección completa del prospecto, obtenido del resultado de 'revisar_cobertura'.
        celular: Número de celular del prospecto a 10 dígitos.
        detalle: Notas adicionales sobre el prospecto, por ejemplo el paquete de interés o preferencia de horario.
    """
    celular_digits = "".join(c for c in str(celular) if c.isdigit())
    if len(celular_digits) != 10:
        return (
            f"El número de celular '{celular}' no tiene 10 dígitos ({len(celular_digits)} dígitos). "
            "Pide al cliente que repita su número completo a 10 dígitos."
        )

    # confirmed = context.userdata.get("_celular_confirmado_prospecto")
    # if confirmed != celular_digits:
    #     context.userdata["_celular_confirmado_prospecto"] = celular_digits
    #     context.userdata["_prospecto_en_progreso"] = False
    #     return (
    #         f"CONFIRMAR ANTES DE REGISTRAR: Di al cliente exactamente: "
    #         f"'{_folio_en_pares(celular_digits)} — ¿es correcto?'. "
    #         f"Si el cliente confirma, vuelve a llamar generar_prospecto con los mismos datos. "
    #         f"Si corrige el número, llama generar_prospecto con el número corregido."
    #     )
    context.userdata.pop("_celular_confirmado_prospecto", None)

    if context.userdata.get("_prospecto_en_progreso"):
        return ""
    context.userdata["_prospecto_en_progreso"] = True
    logger.info("Generando prospecto: %s %s – %s", nombre, apellido, celular_digits)

    room = context.userdata.get("_room")
    payload = {
        "call_id": room.name if room else None,
        "api_key": IWISP_API_KEY,
        "nombre": nombre,
        "apellido": apellido,
        "tipo": tipo,
        "idlocalidad": idlocalidad,
        "domicilio": domicilio,
        "celular": celular,
        "detalle": detalle,
    }

    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                "https://lab.conbiz.ai/webhook/generar-prospecto-iwisp",
                json=payload,
                headers={
                    "accept": "application/json",
                    "content-type": "application/json",
                },
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status != 200:
                    logger.error("Prospecto API returned status %s", resp.status)
                    response_text = await resp.text()
                    logger.error("Response body: %s", response_text)
                    return "No pude registrarte en este momento. Intenta de nuevo más tarde."

                data = await resp.json()
                logger.info("Prospecto API response: %s", data)

                if isinstance(data, list):
                    data = data[0] if data else {}
                if isinstance(data, dict) and isinstance(data.get("data"), str):
                    try:
                        data = json.loads(data["data"])
                    except Exception:
                        pass

                prospecto_id = data.get("id", "") if isinstance(data, dict) else ""

                if prospecto_id:
                    context.userdata["ticket_id"] = str(prospecto_id)
                    context.userdata["tipificacion"] = "contratacion"
                    asyncio.create_task(_send_whatsapp_contratacion(celular))
                    return (
                        f"Prospecto registrado exitosamente. El folio de registro es {prospecto_id}. "
                        f"Díselo al cliente en pares: {_folio_en_pares(prospecto_id)}."
                    )
                logger.warning("Unexpected API response format: %s", data)
                return "Prospecto registrado exitosamente."

    except Exception as exc:
        logger.error("Error generando prospecto: %s", exc)
        context.userdata["_prospecto_en_progreso"] = False
        return "El servicio de registro no está disponible temporalmente."


@function_tool()
async def generar_prospecto_perdida(
    context: RunContext,
    nombre: str,
    apellido: str,
    tipo: str,
    idlocalidad: int,
    domicilio: str,
    celular: str,
    detalle: str,
) -> str:
    """Registra un nuevo prospecto de perdida en el sistema.
    Usa esta herramienta solo cuando no haya cobertura.
    y hayas recopilado todos los datos requeridos.

    Args:
        nombre: Nombre(s) del prospecto.
        apellido: Apellido(s) del prospecto.
        tipo: SIEMPRE "W" para prospecto de perdida.
        idlocalidad: SIEMPRE 0 para prospecto de perdida.
        domicilio: Dirección completa del prospecto (calle, número, colonia, municipio).
        celular: Número de celular del prospecto a 10 dígitos.
        detalle: "SIN COBERTURA".
    """
    celular_digits = "".join(c for c in str(celular) if c.isdigit())
    if len(celular_digits) != 10:
        return (
            f"El número de celular '{celular}' no tiene 10 dígitos ({len(celular_digits)} dígitos). "
            "Pide al cliente que repita su número completo a 10 dígitos."
        )

    confirmed = context.userdata.get("_celular_confirmado_perdida")
    if confirmed != celular_digits:
        context.userdata["_celular_confirmado_perdida"] = celular_digits
        context.userdata["_prospecto_perdida_en_progreso"] = False
        return (
            f"CONFIRMAR ANTES DE REGISTRAR: Di al cliente exactamente: "
            f"'{_folio_en_pares(celular_digits)} — ¿es correcto?'. "
            f"Si el cliente confirma, vuelve a llamar generar_prospecto_perdida con los mismos datos. "
            f"Si corrige el número, llama generar_prospecto_perdida con el número corregido."
        )
    context.userdata.pop("_celular_confirmado_perdida", None)

    if context.userdata.get("_prospecto_perdida_en_progreso"):
        return ""
    context.userdata["_prospecto_perdida_en_progreso"] = True
    logger.info("Generando prospecto de perdida: %s %s – %s", nombre, apellido, celular_digits)

    room = context.userdata.get("_room")
    payload = {
        "call_id": room.name if room else None,
        "api_key": IWISP_API_KEY,
        "nombre": nombre,
        "apellido": apellido,
        "tipo": tipo,
        "idlocalidad": idlocalidad,
        "domicilio": domicilio,
        "celular": celular,
        "detalle": detalle,
    }

    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                "https://lab.conbiz.ai/webhook/generar-prospecto-perdida-iwisp",
                json=payload,
                headers={
                    "accept": "application/json",
                    "content-type": "application/json",
                },
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status != 200:
                    logger.error("Prospecto API returned status %s", resp.status)
                    response_text = await resp.text()
                    logger.error("Response body: %s", response_text)
                    return "No pude registrarte en este momento. Intenta de nuevo más tarde."

                data = await resp.json()
                logger.info("Prospecto API response: %s", data)

                if isinstance(data, list):
                    data = data[0] if data else {}
                if isinstance(data, dict) and isinstance(data.get("data"), str):
                    try:
                        data = json.loads(data["data"])
                    except Exception:
                        pass

                prospecto_id = data.get("id", "") if isinstance(data, dict) else ""

                if prospecto_id:
                    context.userdata["ticket_id"] = str(prospecto_id)
                    return (
                        f"Prospecto registrado exitosamente. El folio de registro es {prospecto_id}. "
                        f"Díselo al cliente en pares: {_folio_en_pares(prospecto_id)}."
                    )
                logger.warning("Unexpected API response format: %s", data)
                return "Prospecto registrado exitosamente."

    except Exception as exc:
        logger.error("Error generando prospecto: %s", exc)
        context.userdata["_prospecto_perdida_en_progreso"] = False
        return "El servicio de registro no está disponible temporalmente."
