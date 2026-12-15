# Decisiones Técnicas, Arquitectura y Flujo de Consulta

**Proyecto:** Asistente de Inventario Inteligente e Inclusivo — *Almacén La Esquina* (Kerna / Eva)  
**Autora:** Gisella Velásquez Rogel

---

## 1. Diagrama de Arquitectura

La arquitectura general de componentes (exposición en FastAPI, filtro anti-inyección, orquestación en Python, supervisión humana con LangGraph, Chroma DB, Google Gemini, SQLite y empaquetado Docker) se encuentra en:

![Diagrama de Arquitectura](diagrama_arquitectura.png)

El detalle de requerimientos funcionales (`RF-01` a `RF-11`), no funcionales (`RNF-01` a `RNF-04`), criterios de aceptación (`CA-01` a `CA-10`) y plan por hitos está en [ficha_diseno_funcional.md](ficha_diseno_funcional.md).

---

## 2. Diagrama de Flujo de una Consulta (`POST /consulta` — RAG)

Recorrido completo desde que el comerciante pregunta (por ejemplo, *"¿Me queda arroz?"*) hasta que recibe la respuesta y queda trazada en observabilidad:

```mermaid
flowchart TD
    A["Usuario en Kerna (puerto 8080) o Swagger (/docs)"] --> B["POST /consulta (FastAPI)"]
    B --> C{"Validación Pydantic (Consulta)"}
    C -- "Inválida" --> C1["HTTP 422 entrada_invalida (sin exponer input)"]
    C -- "Válida" --> D["Etapa 0: Filtro Anti-Inyección (validar_pregunta)"]
    D -- "Patrón sospechoso" --> D1["Registra bloqueo en JSONL y devuelve HTTP 400 consulta_bloqueada"]
    D -- "Limpia" --> E["Etapa 1: Búsqueda vectorial en Chroma (k=4, similarity)"]
    E --> F["Etapa 2: Filtrado de chunks (filtrar_documentos)"]
    F --> G{"¿Quedan chunks seguros?"}
    G -- "No" --> G1["Sin llamada al LLM: devuelve SIN_INFORMACION"]
    G -- "Sí" --> H["Inyecta stock físico real desde SQLite + arma PROMPT_RAG con <contexto>"]
    H --> I["Etapa 3: Llamada a Gemini (gemini-3.1-flash-lite)"]
    I --> J["Extrae texto, tokens y costo USD"]
    G1 --> K["Registra traza en logs/registro_auditoria.jsonl (trace_id, huella, tiempos, costo)"]
    J --> K
    K --> L["HTTP 200 Respuesta JSON (respuesta, fuentes, citas, trace_id, metricas)"]
```

### Flujo complementario: Movimiento de inventario con supervisión humana (`RF-01` / `RF-02`)

```mermaid
flowchart LR
    U["Dictado de llegada o venta"] --> E1["POST /inventario/entrada"]
    E1 --> S1["Filtro Anti-Inyección"]
    S1 --> LLM["Extractor JSON (Pydantic + Gemini 3.1)"]
    LLM --> LG["LangGraph interrupt() devuelve thread_id y tipo_movimiento"]
    LG --> H{"Confirmación del comerciante"}
    H -- "Aprobar (POST /inventario/confirmar)" --> DB["Command(resume=True) suma o descuenta en SQLite"]
    H -- "Cancelar" --> NO["Command(resume=False) stock sin cambios"]
```

---

## 3. Justificación de Decisiones Principales

### 3.1. Técnicas de IA elegidas (R3: Cadenas + RAG)

Entre las tres técnicas del curso (**cadenas**, **RAG** y **agentes**), el proyecto implementa **Cadenas** y **RAG**:

- **RAG (`src/rag_indexer.py` + `src/rag_cadena.py`):** permite responder preguntas sobre pasillos, reglas del almacén y proveedores sin reentrenar el modelo. Además, el servicio combina los fragmentos recuperados de Chroma con el resumen en tiempo real del stock físico en SQLite para responder cantidades exactas sin alucinar.
- **Cadenas (`construir_cadena_lcel` con `|` y pipeline por etapas en `ServicioRAG` + grafo `StateGraph` en `src/supervision.py`):** asegura un orden determinista de seguridad, recuperación, armado de prompt y generación, midiendo latencia por etapa.
- **Por qué no un agente autónomo libre:** el usuario principal es un adulto mayor atendiendo mostrador. Dejar que un agente decida autónomamente qué herramientas de escritura ejecutar sobre el inventario aumenta el riesgo de errores silenciosos y sube la latencia/costo por múltiples llamadas al LLM. En su lugar, las rutas de FastAPI separan explícitamente consulta, ingreso con pausa humana (`LangGraph`), ventas POS, alertas y órdenes.

### 3.2. Selección de modelos

- **Modelo de chat y extracción (`gemini-3.1-flash-lite`):** ofrece baja latencia, soporte nativo de salida estructurada con Pydantic (`with_structured_output`) y bajo costo operativo (`$0.10` USD por millón de tokens de entrada en texto y `$0.40` USD por millón de tokens de salida).
- **Modelo de embeddings (`models/gemini-embedding-001`):** entrega buena calidad semántica en español para el corpus del almacén usando la misma API key (`GEMINI_API_KEY`) sin levantar modelos pesados en CPU dentro del contenedor.

### 3.3. Parámetros del RAG (`chunk_size`, `chunk_overlap`, `k`)

| Parámetro | Valor | Justificación |
| :--- | :---: | :--- |
| `chunk_size` | `600` caracteres | Los documentos del almacén (`catalogo_almacen.txt`, `proveedores_y_pedidos.txt`, `politicas_almacen.txt`) están organizados en bloques cortos por producto, proveedor o regla. Con 600 caracteres cada fragmento conserva una unidad completa de información sin mezclar temas distintos. |
| `chunk_overlap` | `80` caracteres | Equivale aproximadamente al 13 % del chunk y evita perder contexto si una regla o ficha queda dividida cerca del borde. |
| `k` | `4` chunks | Suficiente para cubrir consultas que cruzan catálogo y políticas (por ejemplo, producto + proveedor + regla de reposición) manteniendo el prompt compacto, rápido y económico. Configurable entre `1` y `8` por petición. |
| `TIPO_BUSQUEDA` | `similarity` | En un corpus pequeño y acotado de 3 documentos, la búsqueda por similitud directa es predecible y devuelve los fragmentos más cercanos a la consulta. |
| Indexación | IDs SHA-256 incrementales | `src/rag_indexer.py` genera un hash determinista por fuente y contenido, evitando duplicados y gasto de tokens al re-ejecutar el indexador o reiniciar el contenedor. |

### 3.4. Herramientas, seguridad y observabilidad

- **FastAPI + Pydantic (`api/`):** validación automática de esquemas, errores centralizados con formato JSON único (`api/errores.py`) y documentación Swagger UI en `/docs`.
- **SQLite (`data/almacen.db` en `src/servicios.py`):** persistencia SQL real para sumas y descuentos exactos de inventario y cálculo del promedio móvil de 7 días. Permite arranque en frío dentro de Docker sin depender de credenciales ni servicios externos.
- **Chroma en volumen Docker (`chroma_data:/app/chroma_db`):** separa los datos indexados de la imagen inmutable del contenedor para no re-indexar en cada reinicio.
- **Prevención de prompt injection en 3 capas (`src/prompts.py` + `src/prevencion_prompt_inyection.py`):**
  1. Separación estricta de mensajes `system` y `human`.
  2. Contexto recuperado encerrado en delimitadores `<contexto>...</contexto>`.
  3. Detección previa por expresiones regulares (`PATRONES_SOSPECHOSOS`) tanto en la pregunta (bloqueo HTTP `400` antes de llamar al LLM) como en los fragmentos recuperados (`filtrar_documentos`).
- **Observabilidad sin fuga de PII (`src/metricas.py` -> `logs/registro_auditoria.jsonl`):** cada consulta agrega una línea JSONL con `timestamp`, `trace_id`, latencia por etapa (`tiempos_seg`), `tokens` (`entrada`, `salida`, `total`) y `costo_usd`. Por privacidad (`RNF-04` / `CA-10`), en lugar del texto crudo del usuario se registra su longitud (`entrada_len`) y su huella SHA-256 (`entrada_hash`).
- **Interfaz inclusiva Kerna (`interfaz/`):** cliente web en FastAPI + HTML (`puerto 8080`) pensado para adultos mayores, con botones grandes, fotos de cada producto, selector de tamaño de letra (`A+`), dictado por voz (`Web Speech API`), lectura en voz alta con voz neuronal femenina chilena (`edge-tts` / `es-CL-CatalinaNeural`, con controles de pausa y respaldo `speechSynthesis`), confirmación explícita de llegadas/ventas, vista de inventario completo, venta rápida y modal de pedido por WhatsApp (`RF-07`).
