import logging
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

from fastapi import Body, Depends, FastAPI, HTTPException

from api import errores
from api.esquemas import (
    ConfirmacionEntrada,
    Consulta,
    EntradaMercaderia,
    Respuesta,
    RespuestaAlertas,
    RespuestaConfirmacion,
    RespuestaEntrada,
    RespuestaInventario,
    RespuestaOrden,
    RespuestaVenta,
    SolicitudOrden,
    VentaWebhook,
)
from src import config, servicios
from src.rag_cadena import ServicioRAG, obtener_servicio_rag
from src.supervision import confirmar_entrada, crear_grafo_supervision, iniciar_entrada

logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    servicios.inicializar_db(obtener_ruta_db())
    yield


app = FastAPI(
    title="Almacén La Esquina - API de Inventario Inteligente",
    version="1.0.0",
    description="Asistente de inventario y reabastecimiento con FastAPI, SQLite, RAG y supervisión humana.",
    lifespan=lifespan,
)

errores.registrar(app)


def obtener_ruta_db() -> Path:
    return config.RUTA_DB


def _aplicar_ventas_confirmadas(productos: list[dict], ruta_db: Path) -> None:
    for item in productos:
        servicios.registrar_venta(item["producto"], float(item["cantidad"]), ruta_db=ruta_db)


@lru_cache(maxsize=1)
def _grafo_por_defecto():
    return crear_grafo_supervision(
        al_confirmar=lambda prods: servicios.registrar_entrada_confirmada(prods, ruta_db=obtener_ruta_db()),
        al_confirmar_venta=lambda prods: _aplicar_ventas_confirmadas(prods, ruta_db=obtener_ruta_db()),
    )


def obtener_grafo() -> Any:
    return _grafo_por_defecto()


def obtener_rag() -> ServicioRAG:
    return obtener_servicio_rag()


@app.get("/", tags=["sistema"], summary="Bienvenida")
def bienvenida():
    return {
        "respuesta": "Bienvenido a la API de Almacén La Esquina. Revisa /docs para explorar los endpoints."
    }


@app.get("/salud", tags=["sistema"], summary="Verifica que la API responda")
def salud():
    return {
        "estado": "OK",
        "modelo_chat": config.MODELO_CHAT,
        "modelo_embedding": config.MODELO_EMBEDDINGS,
    }


@app.post(
    "/inventario/entrada",
    tags=["inventario"],
    summary="Extrae productos dictados y pausa para confirmación humana",
    response_model=RespuestaEntrada,
)
def inventario_entrada(
    datos: EntradaMercaderia,
    grafo: Annotated[Any, Depends(obtener_grafo)],
):
    return iniciar_entrada(grafo, datos.texto, thread_id=datos.thread_id)


@app.post(
    "/inventario/confirmar",
    tags=["inventario"],
    summary="Confirma o rechaza una entrada pausada en LangGraph",
    response_model=RespuestaConfirmacion,
)
def inventario_confirmar(
    datos: ConfirmacionEntrada,
    grafo: Annotated[Any, Depends(obtener_grafo)],
):
    estado_previo = grafo.get_state({"configurable": {"thread_id": datos.thread_id}})
    if not estado_previo or not estado_previo.next:
        raise HTTPException(
            status_code=404,
            detail=f"No hay una entrada pendiente de confirmacion para thread_id '{datos.thread_id}'.",
        )

    corregidos = [p.model_dump(exclude_none=True) for p in datos.productos] if datos.productos is not None else None
    return confirmar_entrada(
        grafo,
        thread_id=datos.thread_id,
        aprobado=datos.aprobado,
        productos_corregidos=corregidos,
    )


@app.get(
    "/inventario/alertas",
    tags=["inventario"],
    summary="Lista productos en stock crítico y cantidad sugerida de reposición",
    response_model=RespuestaAlertas,
)
def inventario_alertas(ruta_db: Annotated[Path, Depends(obtener_ruta_db)]):
    alertas = servicios.obtener_alertas_stock(ruta_db=ruta_db)
    return {"total": len(alertas), "alertas": alertas}


@app.get(
    "/inventario/productos",
    tags=["inventario"],
    summary="Lista el inventario completo con stock actual y estado",
    response_model=RespuestaInventario,
)
def inventario_productos(ruta_db: Annotated[Path, Depends(obtener_ruta_db)]):
    filas = servicios.listar_inventario(ruta_db=ruta_db)
    criticos = {a["producto"] for a in servicios.obtener_alertas_stock(ruta_db=ruta_db)}
    productos = [
        {
            "id": f["id"],
            "nombre": f["nombre"],
            "unidad": f["unidad"],
            "stock_actual": float(f["stock_actual"]),
            "stock_minimo": float(f["stock_minimo"]),
            "precio_referencia": float(f["precio_referencia"]),
            "estado": "CRITICO" if f["nombre"] in criticos else "OK",
        }
        for f in filas
    ]
    return {"total": len(productos), "productos": productos}


@app.post(
    "/ventas/webhook",
    tags=["ventas"],
    summary="Descuenta una venta enviada desde caja/POS",
    response_model=RespuestaVenta,
)
def ventas_webhook(
    datos: VentaWebhook,
    ruta_db: Annotated[Path, Depends(obtener_ruta_db)],
):
    return servicios.registrar_venta(datos.producto, datos.cantidad, ruta_db=ruta_db)


@app.post(
    "/ordenes/generar",
    tags=["ordenes"],
    summary="Genera borrador de orden de compra listo para enviar al proveedor",
    response_model=RespuestaOrden,
)
def ordenes_generar(
    ruta_db: Annotated[Path, Depends(obtener_ruta_db)],
    datos: SolicitudOrden | None = Body(default=None),
):
    solicitud = datos or SolicitudOrden()
    return servicios.generar_borrador_orden(
        nombre_almacen=solicitud.nombre_almacen,
        proveedor=solicitud.proveedor,
        ruta_db=ruta_db,
    )


@app.post(
    "/consulta",
    tags=["consultas"],
    summary="Consulta sobre stock, catálogo y reglas del almacén",
    response_model=Respuesta,
)
def consulta(
    datos: Consulta,
    rag: Annotated[ServicioRAG, Depends(obtener_rag)],
):
    return rag.consultar(datos.pregunta, k=datos.k)
