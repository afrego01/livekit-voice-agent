"""Construcción del AgentSession: STT/LLM/TTS/VAD/turn-handling.

Movido tal cual desde el entrypoint() de sofia_v4_3.py (líneas 1843-1958),
convertido de bloque inline a función con `userdata` como parámetro explícito.
"""
import os

from livekit.agents import AgentSession, TurnHandlingOptions, inference, llm, stt, tts
from livekit.plugins import cartesia, silero


def crear_session(userdata: dict) -> AgentSession:
    tts_engine = cartesia.TTS(
        api_key=os.getenv("CARTESIA_API_KEY_OBBI"),
        model="sonic-3.5",
        language="es",
        voice=os.getenv("VOICE_ID", "b4b8e2af-6139-466e-a93a-30c20d2e1fc5"),
        sample_rate=int(os.getenv("SAMPLE_RATE", 16000)),
        pronunciation_dict_id="pdict_TTsEuT9fD3AU8zX2QP5pAB",
        speed=float(os.getenv("VOICE_SPEED", 1.2)),
        volume=1.0,
        emotion="calm",
        api_version="2026-03-01",
    )

    return AgentSession(
        userdata=userdata,

        stt=stt.FallbackAdapter(
            [
                inference.STT(
                    model="deepgram/flux-general-multi",  # ✅ Soporta español
                    language="es",
                    extra_kwargs={
                        "keyterm": [
                            "Obbi",
                            "Tlajomulco",
                            "Tlajomulco de Zúñiga",
                            "Zúñiga",
                            "Villa Fontana Aqua",
                            "Valle de Tejeda",
                            "Mar del Norte",
                            "Lago Victoria",
                            "Maracaibo",
                            "Valle de Sangoné",
                            "Sangoné",
                            "Coto",
                            "edificio",
                            "buzón",
                            "particular",
                            "robaron",
                            "recibo",
                            "cuatrocientos",
                            "Permítame",
                            "credencial",
                            "Albazur",
                            "fibra óptica",
                            "Pontevedra",
                            "domicilio aparte",
                            "fraccionamiento",
                            "privada",
                            "andador",
                            "manzana",
                            "lote",
                            "departamento",
                            "planta baja",
                            "primer piso",
                            "segundo piso",
                            "entre calles",
                            "esquina",
                            "referencia",
                            "número de casa",
                            "número de lote",
                            "Ixtlahuacán",
                            "reportar",
                            "contraseña",
                            "WiFi",
                            "ingresar",
                            "procedimiento",
                            "conexión",
                            "agente real",
                            "pagando",
                            "cansado",
                            "Tesistán",
                            "señal",
                            "lento",
                            "intermitente",
                            "Zapopan",
                            "router",
                            "módem",
                            "Zapotlanejo",
                            "visita técnica",
                            "tlaquepaque",
                            "Tonalá",
                        ],
                        "eager_eot_threshold": 0.5,
                        "eot_threshold": 0.6,
                    },
                ),
                inference.STT(
                    model="assemblyai/universal-streaming",
                    language="es",
                ),
            ]
        ),

        llm=llm.FallbackAdapter(
            [
                inference.LLM(
                    model="openai/gpt-4.1",
                    extra_kwargs={"temperature": 0.3},
                ),
                inference.LLM(model="google/gemini-2.5-flash"),
            ]
        ),

        tts=tts_engine,

        vad=silero.VAD.load(),

        # ✅ Turn detection + Adaptive interruption
        turn_handling=TurnHandlingOptions(
            turn_detection="stt", 
            endpointing={
                "mode": "fixed",
                "min_delay": 0.1,
                "max_delay": 2.0,
            },
            interruption={
                "mode": "adaptive",  
                "min_duration": 0.4,
                "min_words": 0,
            },
            preemptive_generation={
                "enabled": True,
                "preemptive_tts": True,
            }
        ),
    )
