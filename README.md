# Sofia — Agente de voz LiveKit para Obbi

Agente de voz conversacional construido sobre [LiveKit Agents](https://docs.livekit.io/agents/) para la atención telefónica (SIP) de Obbi, proveedor de internet residencial en Guadalajara, Jalisco. Sofia identifica al cliente, clasifica la intención de la llamada y hace *handoff* silencioso entre 4 agentes especializados según lo que necesite: soporte técnico, información de cuenta, contratación/cobertura, o transferencia a un asesor humano.

## Estructura del proyecto

```
livekit-voice-agent/
├── main.py                      # entrypoint (usado por Dockerfile y por `uv run`)
├── sofia_v4_3.py                # versión monolítica anterior — respaldo, no se toca
├── Dockerfile
├── pyproject.toml / uv.lock
├── livekit.toml                 # config de proyecto/agent ID para LiveKit CLI
├── .env                         # credenciales y API keys (no versionado)
└── sofia/                       # paquete principal
    ├── config.py
    ├── utils.py
    ├── agents/
    │   ├── shared.py
    │   ├── recepcionista.py
    │   ├── soporte.py
    │   ├── prospecto.py
    │   ├── informacion.py
    │   └── prompts/
    │       ├── recepcionista.py
    │       ├── soporte.py
    │       ├── prospecto.py
    │       └── informacion.py
    ├── tools/
    │   ├── common.py
    │   ├── transfer.py
    │   ├── tickets.py
    │   ├── cliente.py
    │   └── prospecto.py
    ├── services/
    │   ├── cliente_api.py
    │   ├── whatsapp.py
    │   └── resumen_llm.py
    └── session/
        ├── builder.py
        ├── handlers.py
        ├── watchdogs.py
        └── reporting.py
```

### Por qué esta forma de organizarlo

El código no se dividió por dominio de negocio "puro" (una carpeta por agente con todo adentro) porque la mayoría de las herramientas (`end_call`, `transferencia_llamada_warm`, `generar_ticket_soporte_fuera_horario`, etc.) las usan 3 o 4 de los 4 agentes al mismo tiempo — separarlas por agente habría significado duplicar código o forzar una carpeta "compartida" enorme. En cambio, se usa una estructura híbrida:

- **`agents/`** contiene solo lo que de verdad es específico de cada agente: su lógica de construcción de contexto a partir de datos del cliente, y sus métodos de `handoff_to_*`. El texto del prompt (`instructions`) en sí vive aparte, en `agents/prompts/`.
- **`tools/`** y **`services/`** contienen lo que se comparte entre agentes.
- **`session/`** contiene la plomería del ciclo de vida de la llamada — no es lógica de negocio de ningún agente, es la infraestructura que arma y sostiene la sesión completa.

---

## `main.py` (raíz)

Punto de entrada del proceso — es lo que ejecuta `uv run main.py {start|dev|console|download-files}` y lo que referencia el `Dockerfile`. Vive en la raíz (no dentro de `sofia/`) para que `uv run` resuelva los imports `from sofia...` contra la raíz del repo en vez de contra la carpeta del script.

Orquesta, en orden:
1. Conexión a la sala y prefetch del cliente si la llamada viene por SIP (busca al cliente por su número antes de que el agente diga nada).
2. Arranque de la grabación de la llamada (egress a S3/MinIO).
3. Construcción de la sesión (`sofia.session.builder`).
4. Registro de event handlers y watchdogs (`sofia.session.handlers`, `sofia.session.watchdogs`).
5. Registro de los shutdown callbacks de reporte (`sofia.session.reporting`).
6. Arranque del primer agente (`AgenteRecepcionista`) y el audio de fondo.
7. Bloque `WorkerOptions` / `cli.run_app` — cómo se registra el worker ante LiveKit Cloud.

**Nota técnica importante**: `load_dotenv(".env")` se llama *antes* de cualquier import de `sofia.*`. Varios módulos (`sofia/config.py`) leen variables de entorno como constantes de nivel de módulo, así que si el `.env` se carga después de esos imports, las keys quedan en `None` para siempre en ese proceso.

---

## `sofia/config.py`

Constantes centralizadas: URIs y números de teléfono para cold/warm transfer, IDs de trunk SIP, thresholds (duración máxima de llamada, umbral de silencio), y las API keys de iWisp/Gupshup leídas vía `os.getenv(...)` (agregar `IWISP_API_KEY` y `GUPSHUP_API_KEY` al `.env`).

## `sofia/utils.py`

Helpers puros sin dependencias de negocio, usados por varios módulos: formatear un folio en pares de dígitos para lectura en voz (`_folio_en_pares`), y extraer el número telefónico o el número del trunk desde un participante SIP de la sala.

---

## `sofia/agents/` — los 4 agentes conversacionales

Cada uno es una clase que hereda de `livekit.agents.Agent`. Contienen su `instructions` (prompt), su `on_enter` (qué dice al tomar control de la conversación), sus tools propias, y sus métodos `handoff_to_*` (que devuelven una instancia de otro agente para transferirle el control).

| Archivo | Agente | Rol |
|---|---|---|
| `recepcionista.py` | `AgenteRecepcionista` | Primer agente que contesta. Identifica al cliente (`buscar_cliente`), clasifica la intención y hace handoff silencioso al agente correcto. Tiene su propio `llm_node` (no reusa `shared.py`) para evitar que el TTS hable un preámbulo antes de un handoff. |
| `soporte.py` | `AgenteSoporte` | Soporte técnico: diagnóstico guiado, reinicio remoto de router, generación de tickets. Arma su prompt dinámicamente con los datos del cliente, eventos de zona y tickets pendientes. |
| `prospecto.py` | `AgenteProspecto` | Ventas: valida cobertura, presenta paquetes, registra prospectos (con y sin cobertura). |
| `informacion.py` | `AgenteInformacion` | Consultas de cuenta: saldo, fechas de pago/corte, plan contratado — responde con datos ya obtenidos, sin llamar herramientas adicionales. |
| `shared.py` | — | `_suppress_text_llm_node`: helper de `llm_node` que usan `AgenteSoporte`, `AgenteProspecto` e `AgenteInformacion` para no verbalizar texto en el mismo turno en que se dispara un handoff o transferencia. |

**Ciclo de imports entre agentes**: los 4 agentes se hacen *handoff* entre sí (cada uno puede transferir a los otros tres), así que cada `handoff_to_*` importa la clase destino de forma diferida — `from sofia.agents.prospecto import AgenteProspecto` **dentro** del método, no al inicio del archivo. Esto evita un ciclo de imports real al momento de cargar el paquete.

### `sofia/agents/prompts/` — el texto de los prompts, separado del código

Cada agente tenía su `instructions` como un string gigante (3 000-11 000 caracteres) escrito inline dentro de `__init__`, mezclado con la lógica de armado de contexto (`cliente_ctx`, `zona_ctx`, etc.). Esto se partió en constantes dentro de `agents/prompts/<agente>.py`, y el archivo del agente solo las importa y concatena:

| Archivo | Exporta | Uso |
|---|---|---|
| `prompts/recepcionista.py` | `INSTRUCTIONS_HEADER`, `SIP_BLOCK`, `INSTRUCTIONS_FOOTER` | `HEADER + sip_block + FOOTER`, donde `sip_block` es `SIP_BLOCK` solo si la llamada ya viene identificada por SIP. |
| `prompts/soporte.py` | `INSTRUCTIONS_HEADER`, `INSTRUCTIONS_FOOTER` | `HEADER`, luego se intercala `cliente_ctx` / `zona_ctx` / `ticket_ctx`, y al final `FOOTER`. |
| `prompts/informacion.py` | `INSTRUCTIONS_HEADER`, `INSTRUCTIONS_FOOTER` | Mismo patrón que `soporte.py`, con `cliente_ctx` en medio. |
| `prompts/prospecto.py` | `INSTRUCTIONS_PROSPECTO` | No tiene contexto dinámico intercalado, así que es una sola constante completa. |

Por qué separarlo: el prompt es contenido de negocio (lo que dice Sofia, sus reglas de conversación), no lógica de control — cambiarle una frase no debería requerir tocar un archivo que también define `__init__`, tools y `handoff_to_*`. Además, con textos de ese tamaño, tenerlos como constantes con nombre hace mucho más fácil ver en el diff de un PR *qué* cambió en el prompt sin que se pierda entre código.

---

## `sofia/tools/` — herramientas (`@function_tool`) que el LLM puede invocar

Funciones que el modelo decide llamar según la conversación. Reciben `RunContext` y leen/escriben `context.userdata`.

| Archivo | Contiene |
|---|---|
| `common.py` | `end_call` — la usan los 4 agentes. |
| `transfer.py` | `transferencia_llamada` (cold transfer, no funcional actualmente), `transferencia_llamada_warm` (activa, con watchdog de timeout). |
| `tickets.py` | `generar_ticket_soporte`, `generar_ticket_soporte_fuera_horario`. |
| `cliente.py` | `buscar_cliente`, `revisar_cobertura`, `reiniciar_router`. |
| `prospecto.py` | `generar_prospecto`, `generar_prospecto_perdida` (código ~90% duplicado entre ambas, conservado tal cual — limpieza pendiente para otro cambio). |

## `sofia/services/` — integraciones externas puras

A diferencia de `tools/`, estas funciones **no** son `@function_tool` ni reciben `RunContext` — son clientes HTTP normales que no saben que existe LiveKit. Las usan tanto las tools como `main.py` directamente (por ejemplo, el prefetch de cliente por SIP antes de que arranque cualquier agente).

| Archivo | Contiene |
|---|---|
| `cliente_api.py` | Búsqueda de cliente (`buscar-cliente-obbi`), consulta de eventos de zona, normalización de teléfono. |
| `whatsapp.py` | Envío de plantilla de WhatsApp (Gupshup) al registrar un prospecto. |
| `resumen_llm.py` | Resumen de la llamada y extracción del nombre del cliente vía Gemini, usados en el reporte de fin de llamada. |

## `sofia/session/` — ciclo de vida de la llamada

No es lógica de ningún agente en particular: es la plomería que arma y sostiene la sesión completa, desde que se conecta hasta que se cierra.

| Archivo | Contiene |
|---|---|
| `builder.py` | `crear_session(userdata)` — arma el `AgentSession`: STT con fallback (Deepgram Flux + AssemblyAI), LLM con fallback (GPT-4.1-mini + Gemini), TTS (Cartesia), VAD, turn-handling. |
| `handlers.py` | `registrar(session, ctx, tz_cdmx, usage_collector)` — event handlers: métricas, transcript acumulado, estado del agente (hablando/no), desconexión de participante SIP. |
| `watchdogs.py` | `iniciar(session, tz_cdmx)` — duración máxima de llamada (10 min) y detección de silencio prolongado (pregunta "¿sigue ahí?" y cuelga tras 2 intentos). |
| `reporting.py` | `log_usage` y `send_end_call_report` — shutdown callbacks que arman y envían el reporte de fin de llamada al webhook de n8n. |

---

## Cómo correrlo

```bash
uv run main.py download-files   # descarga modelos/plugins (Cartesia, Silero) — también corre en el Dockerfile
uv run main.py console          # prueba local en terminal, sala simulada (sin egress ni datos SIP reales)
uv run main.py dev              # modo desarrollo con hot-reload, conecta a LiveKit Cloud real
uv run main.py start            # modo producción — el que usa el Dockerfile
```

Variables de entorno requeridas en `.env`: credenciales de LiveKit, `CARTESIA_API_KEY_OBBI`, `VOICE_ID`, `MINIO_*` (grabación), `IWISP_API_KEY`, `GUPSHUP_API_KEY`.

## Deuda técnica conocida (decisión: mover primero, limpiar después)

- `generar_prospecto` y `generar_prospecto_perdida` comparten ~90% del código.
- `AgenteRecepcionista.llm_node` reimplementa su propia versión en vez de reusar `sofia.agents.shared._suppress_text_llm_node`.

Ambos se dejaron tal cual intencionalmente durante la migración de estructura, para no mezclar "mover archivos" con "cambiar comportamiento" en el mismo cambio.
