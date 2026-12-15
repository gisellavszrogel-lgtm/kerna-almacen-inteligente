import logging

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.config import ConfiguracionError
from src.prevencion_prompt_inyection import IntentoDeInyeccionError
from src.rag_indexer import VectorStoreVacio
from src.servicios import ProductoNoEncontradoError, StockInsuficienteError

logger = logging.getLogger("almacen.api")

CODIGOS_HTTP = {404: "no_encontrado", 405: "metodo_no_permitido"}


def error(estado: int, codigo: str, mensaje: str, **extra) -> JSONResponse:
    return JSONResponse(status_code=estado, content={"codigo": codigo, "mensaje": mensaje, **extra})


async def error_http(request, exc: StarletteHTTPException):
    codigo = CODIGOS_HTTP.get(exc.status_code, f"http_{exc.status_code}")
    return error(exc.status_code, codigo, str(exc.detail))


async def entrada_invalida(request, exc: RequestValidationError):
    # 422: la peticion no cumple con la estructura de Pydantic
    campos = []
    for e in exc.errors():
        partes = [p for p in e["loc"][1:] if isinstance(p, str)]
        campos.append(
            {
                "campo": ".".join(partes) or "cuerpo",
                "problema": e["msg"],
                # No incluimos e["input"] para no devolver ni loguear datos sensibles
            }
        )
    return error(
        422,
        "entrada_invalida",
        "La peticion no cumple el formato esperado.",
        campos=campos,
    )


async def consulta_bloqueada(request, exc: IntentoDeInyeccionError):
    # 400: el filtro de seguridad detecto un posible prompt injection
    logger.warning("Consulta bloqueada por posible prompt injection")
    return error(400, "consulta_bloqueada", str(exc))


async def producto_no_encontrado(request, exc: ProductoNoEncontradoError):
    return error(404, "producto_no_encontrado", str(exc))


async def stock_insuficiente(request, exc: StockInsuficienteError):
    return error(409, "stock_insuficiente", str(exc))


async def valor_invalido(request, exc: ValueError):
    return error(400, "valor_invalido", str(exc))


async def servicio_no_disponible(request, exc: Exception):
    # 503: falta indexar el corpus o falta configuracion de entorno
    codigo = (
        "indice_no_disponible"
        if isinstance(exc, VectorStoreVacio)
        else "configuracion_incompleta"
    )
    logger.error("Servicio no disponible: %s", exc)
    return error(503, codigo, str(exc))


async def error_interno(request, exc: Exception):
    logger.exception("Error interno %s %s", request.method, request.url.path)
    return error(500, "error_interno", "Ocurrio un error inesperado. Intenta nuevamente.")


def registrar(app) -> None:
    app.add_exception_handler(StarletteHTTPException, error_http)
    app.add_exception_handler(RequestValidationError, entrada_invalida)
    app.add_exception_handler(IntentoDeInyeccionError, consulta_bloqueada)
    app.add_exception_handler(ProductoNoEncontradoError, producto_no_encontrado)
    app.add_exception_handler(StockInsuficienteError, stock_insuficiente)
    app.add_exception_handler(ValueError, valor_invalido)
    app.add_exception_handler(VectorStoreVacio, servicio_no_disponible)
    app.add_exception_handler(ConfiguracionError, servicio_no_disponible)
    app.add_exception_handler(Exception, error_interno)
