# Latencia, tokens, costo y trazabilidad sin datos sensibles

import contextvars
import hashlib
import json
import logging
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config

trace_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("trace_id", default=None)

logger = logging.getLogger("almacen_inteligente")
logger.setLevel(logging.INFO)
if not logger.handlers:
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(_handler)
logger.propagate = True


def nuevo_trace_id() -> str:
    return f"trace-{uuid.uuid4().hex[:8]}"


def generar_huella(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()[:12]


@contextmanager
def contexto_trace(trace_id: str | None = None) -> Iterator[str]:
    tid = trace_id or nuevo_trace_id()
    token = trace_id_var.set(tid)
    try:
        yield tid
    finally:
        trace_id_var.reset(token)


@contextmanager
def medir(tiempos: dict, etapa: str) -> Iterator[None]:
    inicio = time.perf_counter()
    try:
        yield
    finally:
        tiempos[etapa] = round(time.perf_counter() - inicio, 4)


def aprox_tokens(texto: str) -> int:
    return len(texto) // 4


def calcular_costo(
    tokens_entrada: int,
    tokens_salida: int,
    tarifa_entrada_x1M: float = config.TARIFA_ENTRADA_X1M,
    tarifa_salida_x1M: float = config.TARIFA_SALIDA_X1M,
) -> float:
    costo_entrada = (max(0, tokens_entrada) / 1_000_000) * tarifa_entrada_x1M
    costo_salida = (max(0, tokens_salida) / 1_000_000) * tarifa_salida_x1M
    return round(costo_entrada + costo_salida, 6)


def resumir_uso(
    usage_metadata: dict | None,
    tipo_entrada: str = "texto",
) -> tuple[dict | None, float | None]:
    if not usage_metadata:
        return None, None
    tokens = {
        "entrada": int(usage_metadata.get("input_tokens", 0)),
        "salida": int(usage_metadata.get("output_tokens", 0)),
        "total": int(usage_metadata.get("total_tokens", 0)),
    }
    tarifa_in = (
        config.TARIFA_ENTRADA_AUDIO_X1M
        if tipo_entrada == "audio"
        else config.TARIFA_ENTRADA_X1M
    )
    costo = calcular_costo(tokens["entrada"], tokens["salida"], tarifa_entrada_x1M=tarifa_in)
    return tokens, costo


def guardar_jsonl(
    registro: dict,
    nombre_archivo: str = config.ARCHIVO_AUDITORIA,
    carpeta: Path | None = None,
) -> Path:
    destino = carpeta or config.CARPETA_LOGS
    destino.mkdir(parents=True, exist_ok=True)
    ruta = destino / nombre_archivo
    with open(ruta, "a", encoding="utf-8") as archivo:
        archivo.write(json.dumps(registro, ensure_ascii=False, default=str) + "\n")
    return ruta


def registrar_evento(evento: str, **campos) -> dict:
    payload = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "evento": evento,
        "trace_id": trace_id_var.get(),
        **campos,
    }
    logger.info(json.dumps(payload, ensure_ascii=False, default=str))
    return payload


def registrar_consulta(
    operacion: str,
    tiempos: dict,
    usage_metadata: dict | None = None,
    entrada_texto: str = "",
    tipo_entrada: str = "texto",
    estado: str = "ok",
    extra: dict | None = None,
    carpeta_logs: Path | None = None,
) -> dict:
    # Guarda solo longitud y huella hash para no exponer texto crudo ni PII
    tokens, costo = resumir_uso(usage_metadata, tipo_entrada=tipo_entrada)
    tiempo_total = round(sum(tiempos.values()), 4)

    registro = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "trace_id": trace_id_var.get() or nuevo_trace_id(),
        "modelo": config.MODELO_CHAT,
        "operacion": operacion,
        "estado": estado,
        "entrada_len": len(entrada_texto),
        "entrada_hash": generar_huella(entrada_texto) if entrada_texto else None,
        "tiempos_seg": dict(tiempos),
        "tiempo_total_seg": tiempo_total,
        "tokens": tokens or {"entrada": 0, "salida": 0, "total": 0},
        "costo_usd": costo if costo is not None else 0.0,
    }
    if extra:
        registro.update(extra)

    guardar_jsonl(registro, config.ARCHIVO_AUDITORIA, carpeta=carpeta_logs)
    registrar_evento(
        "auditoria_registrada",
        operacion=operacion,
        estado=estado,
        tiempo_total_seg=tiempo_total,
        total_tokens=registro["tokens"]["total"],
        costo_usd=registro["costo_usd"],
    )
    return registro


if __name__ == "__main__":
    tiempos = {}
    with contexto_trace():
        with medir(tiempos, "prueba"):
            time.sleep(0.01)
        reg = registrar_consulta(
            operacion="prueba_local",
            tiempos=tiempos,
            usage_metadata={"input_tokens": 150, "output_tokens": 45, "total_tokens": 195},
            entrada_texto="Llegaron 5 cajas de leche",
        )
        print("Guardado:", reg)
    print("trace_id fuera del contexto:", trace_id_var.get())
