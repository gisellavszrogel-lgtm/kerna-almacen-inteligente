from typing import Any, Iterable


def extraer_texto(contenido: Any) -> str:
    if contenido is None:
        return ""
    if isinstance(contenido, str):
        return contenido.strip()
    if isinstance(contenido, list):
        partes: list[str] = []
        for bloque in contenido:
            if isinstance(bloque, str):
                partes.append(bloque)
            elif isinstance(bloque, dict) and bloque.get("type", "text") == "text":
                partes.append(str(bloque.get("text", "")))
        return "".join(partes).strip()
    return str(contenido).strip()


def recortar(texto: str, maximo: int = 200) -> str:
    texto = " ".join(str(texto).split())
    if len(texto) <= maximo:
        return texto
    return texto[: maximo - 1] + "..."


def formatear_contexto(chunks_recuperados: Iterable[Any]) -> tuple[str, list[dict]]:
    lineas: list[str] = []
    citas: list[dict] = []

    for numero, doc in enumerate(chunks_recuperados, start=1):
        fuente = (doc.metadata or {}).get("fuente", "desconocida")
        texto = doc.page_content.strip()
        lineas.append(f"[{numero}] ({fuente}) {texto}")
        citas.append({"numero": numero, "fuente": fuente, "fragmento": recortar(texto, 300)})

    return "\n\n".join(lineas), citas


def fuentes_unicas(citas: Iterable[dict]) -> list[str]:
    vistas: list[str] = []
    for cita in citas:
        fuente = cita.get("fuente", "desconocida")
        if fuente not in vistas:
            vistas.append(fuente)
    return vistas
