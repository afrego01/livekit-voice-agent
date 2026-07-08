"""Constantes centralizadas: URIs SIP, IDs de trunk, thresholds y API keys.

Movido tal cual desde sofia_v4_3.py (sin cambiar valores), salvo las dos API
keys que antes estaban hardcodeadas inline y ahora se leen de .env.
"""
import os

# ============================================================================
# OPCIÓN 1: Cold Transfer (SIP REFER) - Status: de momento no funciona
# Requiere que la troncal del proveedor soporte SIP REFER.
# Docs: https://docs.livekit.io/sip/transfer-cold/
# ============================================================================

# URI SIP destino para transferencia a agente humano.
# Cambiar este valor cuando se tenga la troncal real.
TRANSFER_SIP_URI = "sip:523347777474@35.223.15.15"

# ============================================================================
# OPCIÓN 2: Warm Transfer (sin SIP REFER) - Status: activo
# No depende de que la troncal soporte REFER. LiveKit marca al destino vía
# llamada saliente, el agente AI da contexto, y luego une las partes.
# Requiere: LIVEKIT_SIP_OUTBOUND_TRUNK y LIVEKIT_SIP_NUMBER en .env
# Docs: https://docs.livekit.io/telephony/features/transfers/warm/
# ============================================================================

# Número de destino para warm transfer.
WARM_TRANSFER_PHONE = "523379797979"
# WARM_TRANSFER_PHONE = "523333940084"
# ID del trunk saliente configurado en LiveKit Cloud.
WARM_TRANSFER_TRUNK_ID = "ST_JpMYqLiBtAuG"
# Número que verá el asesor cuando Sofia le llame (caller ID).
WARM_TRANSFER_SIP_NUMBER = "523321012739"

# Watchdog de warm transfer: segundos antes de eliminar la sala del asesor si no contesta.
WARM_TRANSFER_WATCHDOG_TIMEOUT = 300

# Duración máxima de una llamada antes de cerrarla automáticamente (segundos).
MAX_CALL_DURATION = 600

# Segundos de silencio antes de preguntar "¿Sigue ahí?".
SILENCE_THRESHOLD = 15

# API keys — antes hardcodeadas inline, ahora en .env.
# Agrega estas entradas a tu .env:
#   IWISP_API_KEY=K6af151cb2117238abfe62cb8bd5b7ba0
#   GUPSHUP_API_KEY=sk_ccc3668dac67411bb7b5cb268acff288
IWISP_API_KEY = os.getenv("IWISP_API_KEY")
GUPSHUP_API_KEY = os.getenv("GUPSHUP_API_KEY")
