"""Tools de identificación de cliente, cobertura y reinicio remoto de router.

Movido tal cual desde sofia_v4_3.py.
"""
import json
import logging

import aiohttp
from livekit.agents import RunContext
from livekit.agents.llm import function_tool

from sofia.services.cliente_api import (
    _fetch_cliente_api,
    _fetch_evento_zona,
    normalize_celular_for_lookup,
)

logger = logging.getLogger(__name__)


@function_tool()
async def revisar_cobertura(
    context: RunContext,
    calle: str,
    numero: str,
    municipio: str,
) -> str:
    """Consulta si hay cobertura de internet en la dirección del cliente.
    Solo usa esta herramienta cuando tengas al menos calle, número y municipio.
    Y el cliente haya confirmado explícitamente que los datos son correctos.

    Args:
        calle: Nombre completo de la calle.
        numero: Número exterior de la dirección SIEMPRE en dígitos (ej: "128", nunca "ciento veintiocho"). Convierte cualquier número en texto a su forma numérica antes de pasar este argumento.
        municipio: Municipio o delegación.
    """
    logger.info("Revisando cobertura en %s, %s, %s", calle, numero, municipio)

    if context.userdata.get("_cobertura_en_progreso"):
        return ""
    context.userdata["_cobertura_en_progreso"] = True

    # Filler + HTTP en PARALELO (optimización de latencia).
    # Orden deseado:
    #   1. Arranca el audio del filler ("estoy revisando tu cobertura...").
    #   2. Mientras suena, dispara el HTTP (ambos corren a la vez, no en serie).
    #   3. Antes de retornar al LLM, esperar a que el filler haya TERMINADO de sonar;
    #      si retornamos sin esperar, el LLM puede verbalizar el resultado ENCIMA del filler.
    # El `try/except/finally` garantiza que `handle.wait_for_playout()` siempre se ejecute
    # antes de que cualquier `return` (happy path o error) propague el resultado al LLM.
    # Docs: https://docs.livekit.io/agents/build/audio/

    handle = None
    try:
        handle = await context.session.generate_reply(
            instructions="Dile al usuario que estás revisando la cobertura en su zona, de forma breve y natural."
        )

        room = context.userdata.get("_room")
        payload = {
            "call_id": room.name if room else None,
            "calle": calle,
            "numero": numero,
            "municipio": municipio,
        }
        async with aiohttp.ClientSession() as http:
            async with http.post(
                "https://lab.conbiz.ai/webhook/obbi-cobertura-livekit-mejorado",
                json=payload,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status != 200:
                    logger.error("Cobertura API returned status %s", resp.status)
                    return "No pude consultar la cobertura en este momento. Intenta de nuevo."
                data = await resp.json()
                logger.info("Cobertura raw response: %s", data)
                results = data if isinstance(data, list) else data.get("results", [])
                if not results:
                    return "No se encontró información de cobertura para esa dirección."
                first = results[0]
                inner = first.get("result") if isinstance(first.get("result"), dict) else None
                if inner and inner.get("resultado"):
                    intento = context.userdata.get("_intentos_cobertura", 0) + 1
                    context.userdata["_intentos_cobertura"] = intento
                    if intento >= 2:
                        return (
                            "No fue posible validar el domicilio tras dos intentos. "
                            "[CALL] 'transferencia_llamada_warm' sin decir nada antes — la herramienta se encarga del mensaje al cliente."
                        )
                    context.userdata["_cobertura_en_progreso"] = False
                    return inner["resultado"]
                if first.get("hay_cobertura"):
                    context.userdata.pop("_intentos_cobertura", None)
                    context.userdata["_cobertura_en_progreso"] = False
                    return json.dumps(results, ensure_ascii=False)
                return "No se encontró información de cobertura para esa dirección."
    except Exception as exc:
        logger.error("Error consultando cobertura: %s", exc)
        context.userdata["_cobertura_en_progreso"] = False
        return "El servicio de cobertura no está disponible temporalmente."
    finally:
        context.userdata["_cobertura_en_progreso"] = False
        if handle is not None:
            await handle.wait_for_playout()


@function_tool()
async def buscar_cliente(
    context: RunContext,
    identificador: str,
) -> str:
    """Busca un cliente existente en el sistema de Obbi por número de cliente o celular.
    Usa esta herramienta cuando el cliente diga que ya tiene contrato con Obbi.
    Pasa exactamente el número que el cliente proporcionó, sin modificarlo ni validar su longitud.

    Args:
        identificador: El número exacto que dijo el cliente. Puede ser su número de cliente (cualquier longitud) o su celular (10 dígitos). Python detecta el tipo automáticamente.
    """
    if not identificador:
        return "Necesito el número de cliente o celular para buscarlo."

    digits = "".join(c for c in str(identificador) if c.isdigit())
    if len(digits) == 10:
        celular = digits
        numero_cliente = None
    else:
        numero_cliente = identificador
        celular = None

    if context.userdata.get("identificado_por_sip") and context.userdata.get("cliente_data"):
        if celular:
            norm = normalize_celular_for_lookup(celular)
            stored = context.userdata.get("sip_celular_norm")
            if norm and stored and norm == stored:
                nombre = context.userdata["cliente_data"].get("nombre", "cliente")
                return (
                    f"Ya tenemos tu cuenta identificada con el número desde el que llamas ({nombre}). "
                    "No hace falta buscar de nuevo salvo que quieras usar otro número de cliente o celular."
                )

    # Filler + HTTP en PARALELO. Ver comentario completo en revisar_cobertura.
    handle = await context.session.generate_reply(
        instructions="Dile al cliente 'Un momento, voy a buscarte en el sistema.' de forma breve y natural."
    )

    room = context.userdata.get("_room")
    call_id = room.name if room else None
    payload = {"call_id": call_id}
    if numero_cliente:
        payload["idcliente"] = numero_cliente
    if celular:
        payload["celular"] = celular

    try:
        data, api_err = await _fetch_cliente_api(payload)
        if api_err:
            return api_err
        if not data:
            intento = context.userdata.get("_intentos_buscar_cliente", 0) + 1
            context.userdata["_intentos_buscar_cliente"] = intento
            if intento >= 2:
                return (
                    "No fue posible identificar al cliente tras dos intentos. "
                    "[CALL] 'transferencia_llamada_warm' sin decir nada antes — la herramienta se encarga del mensaje al cliente."
                )
            return "No se encontró ningún cliente con esa información."
        context.userdata.pop("_intentos_buscar_cliente", None)
        context.userdata["cliente_data"] = data
        nombre = data.get("nombre", "cliente")
        estatus = data.get("estatus", "")
        logger.info("Cliente encontrado: %s (%s)", nombre, estatus)
        evento_zona = await _fetch_evento_zona(data.get("id", ""), call_id)
        context.userdata["evento_zona"] = evento_zona
        return f"Cliente encontrado: {nombre}. Estatus: {estatus}."
    finally:
        if handle is not None:
            await handle.wait_for_playout()


@function_tool()
async def reiniciar_router(context: RunContext) -> str:
    """Reinicia remotamente el router del cliente.
    Usa esta herramienta ANTES de pedirle al cliente que reinicie manualmente.
    """
    cliente_data = context.userdata.get("cliente_data", {})
    servicios = cliente_data.get("servicios", [])
    ips = servicios[0].get("ip", []) if servicios else []
    router_ip = ips[0] if ips else None

    if not router_ip:
        return "No se encontró la IP del router del cliente. No es posible reiniciar remotamente."

    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                "https://livekit.conbiz.ai/mikrotik/reboot",
                json={"router_ip": router_ip},
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                if resp.status != 200:
                    logger.error("reiniciar_router: status %s", resp.status)
                    return "El reinicio remoto no pudo completarse."
                data = await resp.json()
                if data.get("success") is True:
                    logger.info("Reinicio remoto exitoso: ip=%s", router_ip)
                    return "Reinicio remoto exitoso. Dile al cliente que su equipo fue reiniciado remotamente y tardara aproximadamente 40 segundos en volver a encender. #Debes de esperar en la linea con el cliente para confirmar que el servicio volvió después del reinicio remoto."
                else:
                    logger.warning("Reinicio remoto fallido: %s", data)
                    return "El reinicio remoto no tuvo éxito. Pide al cliente que reinicie el equipo manualmente."

    except Exception as exc:
        logger.error("Error en reiniciar_router: %s", exc)
        return "No se pudo conectar con el sistema de reinicio. Pide al cliente que reinicie el equipo manualmente."
