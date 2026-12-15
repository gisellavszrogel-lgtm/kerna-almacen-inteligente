"""Interfaz web inclusiva Kerna para el Asistente de Inventario de Almacenes de Barrio."""

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

API_URL = os.environ.get("API_URL", "http://api:8000").rstrip("/")
VOZ_EVA = os.environ.get("VOZ_EVA", "es-CL-CatalinaNeural")
BASE_DIR = Path(__file__).parent
INDEX_HTML = BASE_DIR / "index.html"
IMAGENES_DIR = BASE_DIR / "imagenes"
IMAGENES_DIR.mkdir(exist_ok=True)

app = FastAPI(title="Kerna - Interfaz Inclusiva de Inventario", version="1.0.0")
app.mount("/imagenes", StaticFiles(directory=str(IMAGENES_DIR)), name="imagenes")


def _llamar_api(ruta: str, metodo: str = "GET", cuerpo: dict | None = None):
    data = json.dumps(cuerpo).encode("utf-8") if cuerpo is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    peticion = urllib.request.Request(
        f"{API_URL}{ruta}",
        data=data,
        headers=headers,
        method=metodo,
    )
    try:
        with urllib.request.urlopen(peticion, timeout=30) as respuesta:
            return JSONResponse(
                json.loads(respuesta.read().decode("utf-8")),
                status_code=respuesta.status,
            )
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {"codigo": f"http_{e.code}", "mensaje": raw or "Error desde la API."}
        return JSONResponse(payload, status_code=e.code)
    except OSError:
        return JSONResponse(
            {"codigo": "api_no_disponible", "mensaje": "No se pudo contactar a la API."},
            status_code=502,
        )


@app.get("/", response_class=HTMLResponse)
def inicio():
    return INDEX_HTML.read_text(encoding="utf-8")


@app.get("/salud")
def salud():
    return {"estado": "ok", "servicio": "interfaz-inventario", "api": API_URL}


@app.post("/api/consultar")
async def api_consultar(request: Request):
    cuerpo = await request.json()
    return _llamar_api("/consulta", metodo="POST", cuerpo=cuerpo)


@app.post("/api/entrada")
async def api_entrada(request: Request):
    cuerpo = await request.json()
    return _llamar_api("/inventario/entrada", metodo="POST", cuerpo=cuerpo)


@app.post("/api/confirmar")
async def api_confirmar(request: Request):
    cuerpo = await request.json()
    return _llamar_api("/inventario/confirmar", metodo="POST", cuerpo=cuerpo)


@app.get("/api/alertas")
def api_alertas():
    return _llamar_api("/inventario/alertas", metodo="GET")


@app.get("/api/productos")
def api_productos():
    return _llamar_api("/inventario/productos", metodo="GET")


@app.post("/api/venta")
async def api_venta(request: Request):
    cuerpo = await request.json()
    return _llamar_api("/ventas/webhook", metodo="POST", cuerpo=cuerpo)


@app.post("/api/orden")
async def api_orden(request: Request):
    cuerpo = await request.json()
    return _llamar_api("/ordenes/generar", metodo="POST", cuerpo=cuerpo)


@app.post("/api/voz")
async def api_voz(request: Request):
    cuerpo = await request.json()
    texto = str(cuerpo.get("texto", "")).strip()
    if not texto:
        return JSONResponse({"codigo": "texto_vacio", "mensaje": "No hay texto para leer."}, status_code=400)
    try:
        import edge_tts

        comunicador = edge_tts.Communicate(texto[:1200], voice=VOZ_EVA, rate="-2%")
        fragmentos = bytearray()
        async for chunk in comunicador.stream():
            if chunk["type"] == "audio":
                fragmentos.extend(chunk["data"])
        if not fragmentos:
            return JSONResponse({"codigo": "sin_audio", "mensaje": "No se pudo generar el audio."}, status_code=503)
        return Response(content=bytes(fragmentos), media_type="audio/mpeg")
    except Exception:
        return JSONResponse(
            {"codigo": "voz_no_disponible", "mensaje": "Usando voz de respaldo del navegador."},
            status_code=503,
        )


# Rutas de compatibilidad directa por GET
@app.get("/preguntar")
def preguntar(texto: str):
    return _llamar_api("/consulta", metodo="POST", cuerpo={"pregunta": texto})


@app.get("/alertas")
def alertas():
    return _llamar_api("/inventario/alertas", metodo="GET")


@app.get("/orden")
def orden():
    return _llamar_api(
        "/ordenes/generar",
        metodo="POST",
        cuerpo={
            "nombre_almacen": "Almacén La Esquina",
            "proveedor": "Distribuidora Central",
        },
    )
