import sys
import time
from pathlib import Path
from typing import Any, Callable

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, llm, metricas
from src.prevencion_prompt_inyection import IntentoDeInyeccionError, validar_pregunta
from src.prompts import SISTEMA_EXTRACCION

MENSAJE_SIN_PRODUCTOS = "No se detectaron productos ni cantidades para registrar"


class ProductoExtraido(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    producto: str = Field(min_length=1)
    cantidad: float = Field(gt=0)
    unidad: str = Field(default="unidades", min_length=1)
    precio_unitario: float | None = Field(default=None, ge=0)

    @field_validator("producto", "unidad")
    @classmethod
    def a_minusculas(cls, valor: str) -> str:
        limpio = valor.strip().lower()
        if not limpio:
            raise ValueError("El campo no puede quedar vacio.")
        return limpio

    def a_dict(self) -> dict:
        return self.model_dump(exclude_none=True)


class ListaProductos(BaseModel):
    productos: list[ProductoExtraido] = Field(default_factory=list)


class ResultadoExtraccion(BaseModel):
    error: bool = False
    productos: list[ProductoExtraido] = Field(default_factory=list)
    mensaje: str
    trace_id: str | None = None

    def a_dict(self) -> dict:
        return {
            "error": self.error,
            "productos": [p.a_dict() for p in self.productos],
            "mensaje": self.mensaje,
            "trace_id": self.trace_id,
        }


def _es_error_temporal(exc: Exception) -> bool:
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    texto = f"{type(exc).__name__} {exc}".lower()
    return any(k in texto for k in ("429", "503", "504", "rate limit", "resourceexhausted", "timeout", "unavailable"))


def _invocar_con_reintentos(
    invocador: Callable[[Any], Any],
    mensajes: list,
    max_reintentos: int = config.MAX_REINTENTOS,
    espera_base: float = config.ESPERA_BASE_SEG,
) -> Any:
    for intento in range(max_reintentos):
        try:
            return invocador(mensajes)
        except Exception as exc:
            if not _es_error_temporal(exc) or intento == max_reintentos - 1:
                raise
            espera = espera_base * (2**intento)
            metricas.registrar_evento("reintento_llm", intento=intento + 1, espera_seg=espera)
            if espera > 0:
                time.sleep(espera)


def extraer_productos(
    texto: str,
    invocador_llm: Callable[[Any], Any] | None = None,
    carpeta_logs: Path | None = None,
    max_reintentos: int = config.MAX_REINTENTOS,
    espera_base: float = config.ESPERA_BASE_SEG,
) -> ResultadoExtraccion:
    tiempos: dict[str, float] = {}

    with metricas.contexto_trace(metricas.trace_id_var.get()) as tid:
        # 1. Filtro anti-inyeccion antes de llamar al modelo
        try:
            with metricas.medir(tiempos, "seguridad"):
                texto_limpio = validar_pregunta(texto)
        except IntentoDeInyeccionError:
            metricas.registrar_consulta(
                operacion="extraccion_entrada",
                tiempos=tiempos,
                entrada_texto=texto,
                estado="bloqueado_seguridad",
                carpeta_logs=carpeta_logs,
            )
            raise

        # 2. Texto vacio: no gasta tokens
        if not texto_limpio:
            metricas.registrar_consulta(
                operacion="extraccion_entrada",
                tiempos=tiempos,
                entrada_texto=texto,
                estado="sin_productos",
                extra={"n_productos": 0},
                carpeta_logs=carpeta_logs,
            )
            return ResultadoExtraccion(error=False, productos=[], mensaje=MENSAJE_SIN_PRODUCTOS, trace_id=tid)

        # 3. Llamada al modelo usando el Singleton de src/llm.py
        mensajes = [
            SystemMessage(content=SISTEMA_EXTRACCION),
            HumanMessage(content=texto_limpio),
        ]
        if invocador_llm is None:
            modelo = llm.obtener_modelo_chat()
            invocador = modelo.with_structured_output(ListaProductos, include_raw=True).invoke
        else:
            invocador = invocador_llm

        try:
            with metricas.medir(tiempos, "llm"):
                respuesta = _invocar_con_reintentos(
                    invocador,
                    mensajes,
                    max_reintentos=max_reintentos,
                    espera_base=espera_base,
                )
        except Exception as exc:
            metricas.registrar_consulta(
                operacion="extraccion_entrada",
                tiempos=tiempos,
                entrada_texto=texto_limpio,
                estado="error_llm",
                extra={"tipo_error": type(exc).__name__},
                carpeta_logs=carpeta_logs,
            )
            return ResultadoExtraccion(
                error=True,
                productos=[],
                mensaje="No se pudo procesar la solicitud en este momento. Intenta nuevamente.",
                trace_id=tid,
            )

        # 4. Extraer productos validados y uso de tokens
        usage = None
        parsed: ListaProductos | None = None
        if isinstance(respuesta, dict) and "parsed" in respuesta:
            raw = respuesta.get("raw")
            usage = getattr(raw, "usage_metadata", None)
            parsed = respuesta.get("parsed")
        elif isinstance(respuesta, ListaProductos):
            parsed = respuesta
        elif isinstance(respuesta, dict):
            try:
                parsed = ListaProductos.model_validate(respuesta)
            except ValidationError:
                parsed = ListaProductos(productos=[])

        productos = parsed.productos if parsed else []

        if not productos:
            metricas.registrar_consulta(
                operacion="extraccion_entrada",
                tiempos=tiempos,
                usage_metadata=usage,
                entrada_texto=texto_limpio,
                estado="sin_productos",
                extra={"n_productos": 0},
                carpeta_logs=carpeta_logs,
            )
            return ResultadoExtraccion(error=False, productos=[], mensaje=MENSAJE_SIN_PRODUCTOS, trace_id=tid)

        metricas.registrar_consulta(
            operacion="extraccion_entrada",
            tiempos=tiempos,
            usage_metadata=usage,
            entrada_texto=texto_limpio,
            estado="ok",
            extra={"n_productos": len(productos)},
            carpeta_logs=carpeta_logs,
        )
        return ResultadoExtraccion(
            error=False,
            productos=productos,
            mensaje=f"Se detectaron {len(productos)} producto(s) listos para confirmacion.",
            trace_id=tid,
        )


if __name__ == "__main__":
    print(f"Modelo activo: {config.MODELO_CHAT}")
    for frase in [
        "Llego el camion y me dejo 5 cajas de leche y 10 kilos de harina",
        "Hola buenos dias, que frio hace",
    ]:
        res = extraer_productos(frase)
        print(frase, "->", res.a_dict())
