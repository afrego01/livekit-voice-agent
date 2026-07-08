"""Integración con el webhook de búsqueda de cliente y eventos de zona.

Movido tal cual desde sofia_v4_3.py. Lo usan tanto tools/cliente.py (la tool
buscar_cliente) como main.py (prefetch de cliente por SIP al conectar).
"""
import json
import logging

import aiohttp

logger = logging.getLogger(__name__)


async def _fetch_evento_zona(id_cliente: str, call_id: str | None = None) -> str:
    """Consulta el endpoint de eventos y devuelve el resultado como string para el prompt."""
    if not id_cliente:
        return ""
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                "https://lab.conbiz.ai/webhook/eventos-iwisp",
                json={"id_cliente": id_cliente, "call_id": call_id},
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status != 200:
                    logger.warning("_fetch_evento_zona: status %s", resp.status)
                    return ""
                data = await resp.json()
                if isinstance(data, list):
                    data = data[0] if data else {}
                if isinstance(data, dict) and isinstance(data.get("data"), str):
                    try:
                        data = json.loads(data["data"])
                    except Exception:
                        pass
                if not isinstance(data, dict) or not data.get("ticket"):
                    logger.info("_fetch_evento_zona: sin afectación para cliente %s", id_cliente)
                    return ""
                categoria = data.get("categoria", "")
                detalle = data.get("detalle", "")
                celula = data.get("celula", "")
                tiempo = data.get("tiempo_restante", "")
                resumen = f"Ticket #{data['ticket']}: {categoria} - {detalle}"
                if celula:
                    resumen += f" (zona: {celula})"
                if tiempo:
                    resumen += f". Tiempo estimado: {tiempo}"
                logger.info("_fetch_evento_zona: afectación activa para cliente %s: %s", id_cliente, resumen)
                return resumen
    except Exception as exc:
        logger.error("_fetch_evento_zona: %s", exc)
        return ""


def normalize_celular_for_lookup(phone: str) -> str | None:
    """Normaliza a 10 dígitos nacionales (MX) para el webhook buscar-cliente-obbi."""
    if not phone or not str(phone).strip():
        return None
    digits = "".join(c for c in str(phone) if c.isdigit())
    if not digits:
        return None
    # E.164 México: 52 + 10 dígitos
    if len(digits) >= 12 and digits.startswith("52"):
        digits = digits[-10:]
    elif len(digits) > 10:
        digits = digits[-10:]
    if len(digits) != 10:
        return None
    return digits


async def _fetch_cliente_api(
    payload: dict,
) -> tuple[dict | None, str | None]:
    """POST buscar-cliente-obbi.

    Returns:
        (cliente_dict, None) si hay cliente.
        (None, None) si la respuesta es válida pero no hay coincidencia.
        (None, mensaje_usuario) si falla HTTP o el cuerpo no se puede usar.
    """
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                "https://lab.conbiz.ai/webhook/buscar-cliente-obbi",
                json=payload,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status != 200:
                    logger.error("buscar_cliente API returned status %s", resp.status)
                    return None, "No pude consultar el sistema en este momento."
                data = await resp.json()
                if isinstance(data, list):
                    data = data[0] if data else {}
                if isinstance(data, dict) and isinstance(data.get("data"), str):
                    try:
                        data = json.loads(data["data"])
                    except Exception:
                        pass
                if not data or not data.get("id"):
                    return None, None
                return data, None
    except Exception as exc:
        logger.error("Error buscando cliente (API): %s", exc)
        return None, "El servicio de búsqueda no está disponible temporalmente."
