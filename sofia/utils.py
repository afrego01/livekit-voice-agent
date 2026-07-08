"""Helpers puros y genéricos usados por varios tools/agentes/entrypoint.

Movidos tal cual desde sofia_v4_3.py.
"""
from livekit import rtc


def _folio_en_pares(folio) -> str:
    s = str(folio)
    start = len(s) % 2
    pairs = ([s[0]] if start else []) + [s[i:i+2] for i in range(start, len(s), 2)]
    return ", ".join(pairs)


def _sip_phone_from_room(room: rtc.Room) -> str | None:
    """Obtiene sip.phoneNumber del participante SIP, si existe."""
    for p in room.remote_participants.values():
        if p.kind == rtc.ParticipantKind.PARTICIPANT_KIND_SIP:
            raw = p.attributes.get("sip.phoneNumber")
            if raw:
                return raw
    return None


def _sip_trunk_phone_from_room(room: rtc.Room) -> str | None:
    """Obtiene sip.trunkPhoneNumber (número del asistente) del participante SIP, si existe."""
    for p in room.remote_participants.values():
        if p.kind == rtc.ParticipantKind.PARTICIPANT_KIND_SIP:
            return p.attributes.get("sip.trunkPhoneNumber")
    return None
