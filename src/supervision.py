import re
import sys
import uuid
from pathlib import Path
from typing import Any, Callable, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import metricas
from src.extractor import ListaProductos, ProductoExtraido, extraer_productos


PATRON_VENTA = re.compile(
    r"\b(vend[ií]|vendimos|vendieron|vendio|vendió|venta|ventas|"
    r"salieron|sali[oó]|descuenta|descontar|descont[eé]|"
    r"resta|restar|rest[eé]|quitar|quit[eé]|se\s+llev[oó]|se\s+llevaron)\b",
    re.IGNORECASE,
)


def detectar_tipo_movimiento(texto: str) -> str:
    if PATRON_VENTA.search(texto or ""):
        return "salida"
    return "entrada"


class EstadoEntrada(TypedDict):
    texto: str
    tipo_movimiento: str
    productos: list[dict]
    mensaje: str
    trace_id: str
    error: bool
    aprobado: bool | None
    stock_actualizado: bool
    estado: str


def crear_grafo_supervision(
    invocador_llm: Callable[[Any], Any] | None = None,
    al_confirmar: Callable[[list[dict]], Any] | None = None,
    al_confirmar_venta: Callable[[list[dict]], Any] | None = None,
    checkpointer: Any = None,
    carpeta_logs: Path | None = None,
):
    def nodo_extraer(estado: EstadoEntrada) -> dict:
        resultado = extraer_productos(
            estado["texto"],
            invocador_llm=invocador_llm,
            carpeta_logs=carpeta_logs,
        )
        datos = resultado.a_dict()
        if datos["error"]:
            estado_flujo = "error"
        elif datos["productos"]:
            estado_flujo = "pendiente_confirmacion"
        else:
            estado_flujo = "sin_productos"

        return {
            "productos": datos["productos"],
            "mensaje": datos["mensaje"],
            "trace_id": datos["trace_id"] or "",
            "error": datos["error"],
            "estado": estado_flujo,
            "stock_actualizado": False,
        }

    def decidir_ruta(estado: EstadoEntrada) -> str:
        if estado["error"] or not estado["productos"]:
            return "fin"
        return "supervisar"

    def nodo_supervisar(estado: EstadoEntrada) -> dict:
        # Pausa el grafo hasta que el usuario confirme o corrija en pantalla
        es_salida = estado.get("tipo_movimiento") == "salida"
        accion = "descontarlos" if es_salida else "sumarlos"
        motivo = (
            "confirmar venta antes de descontar stock"
            if es_salida
            else "confirmar productos escuchados antes de actualizar stock"
        )
        decision = interrupt(
            {
                "motivo": motivo,
                "tipo_movimiento": estado.get("tipo_movimiento", "entrada"),
                "productos": estado["productos"],
                "mensaje_usuario": (
                    f"Entendi {len(estado['productos'])} producto(s). "
                    f"Confirmas que deseas {accion} del inventario?"
                    if es_salida
                    else f"Entendi {len(estado['productos'])} producto(s). "
                    "Confirmas que deseas sumarlos al inventario?"
                ),
            }
        )

        productos_finales = estado["productos"]
        if isinstance(decision, dict):
            aprobado = decision.get("aprobado")
            if type(aprobado) is not bool:
                raise ValueError("El campo 'aprobado' debe ser booleano.")
            if decision.get("productos") is not None:
                productos_finales = [
                    ProductoExtraido.model_validate(p).a_dict() for p in decision["productos"]
                ]
        elif type(decision) is bool:
            aprobado = decision
        else:
            raise ValueError("La decision debe ser booleana o un diccionario.")

        return {"aprobado": aprobado, "productos": productos_finales}

    def nodo_aplicar(estado: EstadoEntrada) -> dict:
        es_salida = estado.get("tipo_movimiento") == "salida"
        if estado["aprobado"]:
            if es_salida:
                if al_confirmar_venta is not None:
                    al_confirmar_venta(estado["productos"])
                metricas.registrar_evento("venta_confirmada", n_productos=len(estado["productos"]))
                return {
                    "stock_actualizado": True,
                    "estado": "confirmado",
                    "mensaje": f"Venta confirmada: {len(estado['productos'])} producto(s) descontados del stock.",
                }
            if al_confirmar is not None:
                al_confirmar(estado["productos"])
            metricas.registrar_evento("entrada_confirmada", n_productos=len(estado["productos"]))
            return {
                "stock_actualizado": True,
                "estado": "confirmado",
                "mensaje": f"Entrada confirmada: {len(estado['productos'])} producto(s) registrados.",
            }

        metricas.registrar_evento(
            "venta_rechazada" if es_salida else "entrada_rechazada",
            n_productos=len(estado["productos"]),
        )
        return {
            "stock_actualizado": False,
            "estado": "rechazado",
            "mensaje": "Operacion cancelada por el usuario. El stock no fue modificado.",
        }

    grafo = StateGraph(EstadoEntrada)
    grafo.add_node("extraer", nodo_extraer)
    grafo.add_node("supervisar", nodo_supervisar)
    grafo.add_node("aplicar", nodo_aplicar)

    grafo.add_edge(START, "extraer")
    grafo.add_conditional_edges("extraer", decidir_ruta, {"supervisar": "supervisar", "fin": END})
    grafo.add_edge("supervisar", "aplicar")
    grafo.add_edge("aplicar", END)

    return grafo.compile(checkpointer=checkpointer or InMemorySaver())


def iniciar_entrada(
    app: Any,
    texto: str,
    thread_id: str | None = None,
    tipo_movimiento: str | None = None,
) -> dict:
    tid = thread_id or f"ent-{uuid.uuid4().hex[:8]}"
    tipo = tipo_movimiento or detectar_tipo_movimiento(texto)
    config = {"configurable": {"thread_id": tid}}
    estado_inicial: EstadoEntrada = {
        "texto": texto,
        "tipo_movimiento": tipo,
        "productos": [],
        "mensaje": "",
        "trace_id": "",
        "error": False,
        "aprobado": None,
        "stock_actualizado": False,
        "estado": "iniciado",
    }
    resultado = app.invoke(estado_inicial, config=config)

    if "__interrupt__" in resultado:
        interrupcion = resultado["__interrupt__"][0].value
        return {
            "thread_id": tid,
            "tipo_movimiento": tipo,
            "estado": "pendiente_confirmacion",
            "error": False,
            "productos": resultado["productos"],
            "mensaje": interrupcion["mensaje_usuario"],
            "interrupcion": interrupcion,
            "trace_id": resultado["trace_id"],
            "pausado": True,
        }

    return {
        "thread_id": tid,
        "tipo_movimiento": tipo,
        "estado": resultado["estado"],
        "error": resultado["error"],
        "productos": resultado["productos"],
        "mensaje": resultado["mensaje"],
        "trace_id": resultado["trace_id"],
        "pausado": False,
    }


def confirmar_entrada(
    app: Any,
    thread_id: str,
    aprobado: bool,
    productos_corregidos: list[dict] | None = None,
) -> dict:
    config = {"configurable": {"thread_id": thread_id}}
    payload: Any = (
        {"aprobado": aprobado, "productos": productos_corregidos}
        if productos_corregidos is not None
        else aprobado
    )
    final = app.invoke(Command(resume=payload), config=config)
    return {
        "thread_id": thread_id,
        "tipo_movimiento": final.get("tipo_movimiento", "entrada"),
        "estado": final["estado"],
        "aprobado": final["aprobado"],
        "stock_actualizado": final["stock_actualizado"],
        "productos": final["productos"],
        "mensaje": final["mensaje"],
        "trace_id": final["trace_id"],
        "pausado": "__interrupt__" in final,
    }


if __name__ == "__main__":
    def _mock(_mensajes):
        return ListaProductos(
            productos=[
                ProductoExtraido(producto="leche", cantidad=5, unidad="cajas"),
                ProductoExtraido(producto="harina", cantidad=10, unidad="kilos"),
            ]
        )

    app_demo = crear_grafo_supervision(
        invocador_llm=_mock,
        al_confirmar=lambda prods: print("Guardando en stock:", prods),
    )
    pausa = iniciar_entrada(app_demo, "Llego el camion con 5 cajas de leche y 10 kilos de harina")
    print("Pausado:", pausa)
    final = confirmar_entrada(app_demo, pausa["thread_id"], aprobado=True)
    print("Final:", final)
