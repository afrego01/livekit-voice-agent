"""Envío de mensaje de WhatsApp (Gupshup) al registrar un prospecto.

Movido tal cual desde sofia_v4_3.py. La API key ahora viene de config.py/.env
en vez de estar hardcodeada inline (única diferencia de comportamiento).
"""
import json
import logging

import aiohttp

from sofia.config import GUPSHUP_API_KEY

logger = logging.getLogger(__name__)


async def _send_whatsapp_contratacion(numero: str) -> None:
    digits = "".join(c for c in str(numero) if c.isdigit())

    if len(digits) == 10:
        destination = f"521{digits}"
    elif len(digits) == 12 and digits.startswith("52"):
        destination = f"1{digits}"
    elif len(digits) == 13 and digits.startswith("521"):
        destination = digits
    else:
        logger.error("Celular inválido (%d dígitos): %s — se omite envío de WhatsApp", len(digits), digits)
        return

    logger.info("Enviando mensaje de contratación a %s", destination)
    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                "https://api.gupshup.io/wa/api/v1/template/msg",
                headers={
                    "Cache-Control": "no-cache",
                    "Content-Type": "application/x-www-form-urlencoded",
                    "apikey": GUPSHUP_API_KEY,
                },
                data={
                    "source": "5213347777474",
                    "destination": destination,
                    "template": json.dumps({"id": "337c16c7-38fd-4956-8de3-5fcfe4ae24d1", "params": []}),
                },
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status == 200:
                    logger.info("Mensaje de contratación enviado a %s", destination)
                else:
                    logger.error("Gupshup returned status %s", resp.status)
    except Exception as exc:
        logger.error("Error enviando mensaje de contratación: %s", exc)
