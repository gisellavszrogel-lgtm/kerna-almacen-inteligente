import argparse
import json
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

from langchain_core.documents import Document
from langchain_core.output_parsers import StrOutputParser
from langchain_core.runnables import Runnable, RunnableLambda, RunnablePassthrough

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, servicios
from src.llm import obtener_modelo_chat
from src.metricas import contexto_trace, medir, registrar_consulta, resumir_uso, trace_id_var
from src.prevencion_prompt_inyection import (
    IntentoDeInyeccionError,
    filtrar_documentos,
    validar_pregunta,
)
from src.prompts import PROMPT_RAG, SIN_INFORMACION, VERSION_PROMPT_RAG
from src.rag_indexer import cargar_vectorstore
from src.utilidades import extraer_texto, formatear_contexto, fuentes_unicas


class ServicioRAG:
    def __init__(
        self,
        vector_store: Any,
        modelo: Any,
        k: int = config.K_POR_DEFECTO,
        tipo_busqueda: str = config.TIPO_BUSQUEDA,
        registrar: bool = True,
        ruta_db: Path | str | None = None,
        carpeta_logs: Path | None = None,
    ) -> None:
        self.vector_store = vector_store
        self.modelo = modelo
        self.k = k
        self.tipo_busqueda = tipo_busqueda
        self.registrar = registrar
        self.ruta_db = ruta_db
        self.carpeta_logs = carpeta_logs

    # Etapas: 0 (seguridad), 1 (busqueda vectorial), 2 (armado de prompt), 3 (generacion)
    def consultar(self, pregunta: str, k: int | None = None) -> dict:
        tiempos: dict[str, float] = {}
        k_efectivo = k or self.k

        with contexto_trace(trace_id_var.get()) as tid:
            # Etapa 0: Seguridad -> revisar si la pregunta trae un intento de inyeccion
            try:
                with medir(tiempos, "seguridad"):
                    pregunta_limpia = validar_pregunta(pregunta)
            except IntentoDeInyeccionError:
                if self.registrar:
                    registrar_consulta(
                        operacion="consulta_rag",
                        tiempos=tiempos,
                        entrada_texto=pregunta,
                        estado="bloqueado_seguridad",
                        carpeta_logs=self.carpeta_logs,
                    )
                raise

            # Etapa 1: Busqueda vectorial en Chroma
            with medir(tiempos, "busqueda"):
                retriever = self.vector_store.as_retriever(
                    search_type=self.tipo_busqueda,
                    search_kwargs={"k": k_efectivo},
                )
                documentos = retriever.invoke(pregunta_limpia)

            # Etapa 2: Filtrado de chunks y armado del prompt con stock real de SQLite
            with medir(tiempos, "armado_prompt"):
                documentos, descartados = filtrar_documentos(documentos)
                docs_contexto = list(documentos)
                if documentos:
                    resumen_stock = self._obtener_resumen_stock()
                    if resumen_stock:
                        docs_contexto.append(
                            Document(
                                page_content=resumen_stock,
                                metadata={"fuente": "inventario_sqlite"},
                            )
                        )
                contexto, citas = formatear_contexto(docs_contexto)
                mensajes = PROMPT_RAG.invoke({"contexto": contexto, "pregunta": pregunta_limpia})

            # Etapa 3: Generacion de respuesta con Gemini (si no hay chunks seguros, no se llama)
            mensaje_ia = None
            with medir(tiempos, "generacion"):
                if documentos:
                    mensaje_ia = self.modelo.invoke(mensajes)

            respuesta = extraer_texto(mensaje_ia.content) if mensaje_ia else SIN_INFORMACION
            usage = getattr(mensaje_ia, "usage_metadata", None)
            tokens, costo = resumir_uso(usage)

            resultado = {
                "respuesta": respuesta,
                "fuentes": fuentes_unicas(citas),
                "citas": citas,
                "trace_id": tid,
                "metricas": {
                    "tiempo_ms": {etapa: round(seg * 1000, 2) for etapa, seg in tiempos.items()},
                    "tiempo_total_ms": round(sum(tiempos.values()) * 1000, 2),
                    "tokens": tokens,
                    "costo_estimado_usd": costo,
                    "k": k_efectivo,
                    "chunks_descartados": len(descartados),
                    "version_prompt": VERSION_PROMPT_RAG,
                },
            }

            if self.registrar:
                self._guardar_registro(pregunta_limpia, tiempos, usage, resultado)
            return resultado

    def _obtener_resumen_stock(self) -> str:
        try:
            ruta = Path(self.ruta_db) if self.ruta_db is not None else config.RUTA_DB
            if not ruta.exists():
                return ""
            return servicios.resumen_stock_texto(ruta_db=ruta)
        except Exception:
            return ""

    def _guardar_registro(
        self,
        pregunta: str,
        tiempos: dict,
        usage: dict | None,
        resultado: dict,
    ) -> None:
        # Registra solo huella y metricas en registro_auditoria.jsonl (sin texto crudo)
        try:
            registrar_consulta(
                operacion="consulta_rag",
                tiempos=tiempos,
                usage_metadata=usage,
                entrada_texto=pregunta,
                estado="ok" if resultado["fuentes"] else "sin_contexto",
                extra={
                    "fuentes": resultado["fuentes"],
                    "chunks_descartados": resultado["metricas"]["chunks_descartados"],
                    "version_prompt": VERSION_PROMPT_RAG,
                },
                carpeta_logs=self.carpeta_logs,
            )
        except OSError as error:
            print(f"No se pudo guardar el registro de auditoria: {error}")

    def invoke(self, pregunta: str) -> tuple[str, list[str]]:
        resultado = self.consultar(pregunta)
        return resultado["respuesta"], resultado["fuentes"]


@lru_cache(maxsize=1)
def obtener_servicio_rag() -> ServicioRAG:
    return ServicioRAG(vector_store=cargar_vectorstore(), modelo=obtener_modelo_chat())


def construir_cadena_lcel(retriever: Runnable, modelo: Any) -> Runnable:
    # Cadena RAG declarativa con el operador | (LCEL)
    solo_contexto = RunnableLambda(lambda docs: formatear_contexto(docs)[0])
    return (
        {"contexto": retriever | solo_contexto, "pregunta": RunnablePassthrough()}
        | PROMPT_RAG
        | modelo
        | StrOutputParser()
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Consulta el RAG de Almacen La Esquina")
    parser.add_argument("pregunta", help="Pregunta en lenguaje natural, entre comillas")
    parser.add_argument(
        "--lcel",
        action="store_true",
        help="Usa la version LCEL (sin metricas) para la cadena",
    )
    args = parser.parse_args()

    servicios.inicializar_db()
    servicio = obtener_servicio_rag()

    if args.lcel:
        retriever = servicio.vector_store.as_retriever(search_kwargs={"k": config.K_POR_DEFECTO})
        cadena = construir_cadena_lcel(retriever, servicio.modelo)
        print(cadena.invoke(args.pregunta))
    else:
        try:
            resultado = servicio.consultar(args.pregunta, k=config.K_POR_DEFECTO)
            print(json.dumps(resultado, ensure_ascii=False, indent=2))
        except IntentoDeInyeccionError as error:
            print(f"[BLOQUEADO] {error}")
