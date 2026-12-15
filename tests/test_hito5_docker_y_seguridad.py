import importlib.util
import re
from pathlib import Path

from fastapi.testclient import TestClient

RAIZ = Path(__file__).resolve().parent.parent


def test_archivos_docker_y_compose_presentes():
    for rel in [
        "Dockerfile",
        ".dockerignore",
        "compose.yml",
        "interfaz/Dockerfile",
        "interfaz/.dockerignore",
        "interfaz/main.py",
        "interfaz/index.html",
        "docs/decisiones_tecnicas.md",
        "docs/diagrama_arquitectura.png",
        "docs/ficha_diseno_funcional.md",
    ]:
        assert (RAIZ / rel).exists(), f"Falta archivo obligatorio: {rel}"

    dockerfile = (RAIZ / "Dockerfile").read_text(encoding="utf-8")
    assert "USER app" in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert "api.main:app" in dockerfile

    dockerignore = (RAIZ / ".dockerignore").read_text(encoding="utf-8")
    assert ".env" in dockerignore

    compose = (RAIZ / "compose.yml").read_text(encoding="utf-8")
    assert "service_healthy" in compose
    assert "8000:8000" in compose
    assert "8080:8000" in compose
    assert "chroma_data:/app/chroma_db" in compose
    assert "./logs:/app/logs" in compose


def test_nc4_sin_claves_expuestas_en_repositorio():
    # Verifica que no haya claves de Google/Gemini ni tokens reales en archivos del repo
    patron_clave = re.compile(r"AIza[0-9A-Za-z\-_]{20,}")
    carpetas = ["src", "api", "interfaz", "docs"]
    archivos_raiz = ["README.md", "Dockerfile", "compose.yml", ".env.example"]

    rutas = [RAIZ / a for a in archivos_raiz if (RAIZ / a).exists()]
    for carpeta in carpetas:
        base = RAIZ / carpeta
        if base.exists():
            rutas.extend(p for p in base.rglob("*") if p.is_file() and p.suffix in {".py", ".md", ".txt", ".html", ".yaml", ".yml"})

    for ruta in rutas:
        contenido = ruta.read_text(encoding="utf-8", errors="ignore")
        assert not patron_clave.search(contenido), f"Posible API key expuesta en {ruta}"


def test_interfaz_kerna_responde_html_y_salud():
    spec = importlib.util.spec_from_file_location("interfaz_main", RAIZ / "interfaz" / "main.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)

    client = TestClient(modulo.app)
    r_home = client.get("/")
    assert r_home.status_code == 200
    assert "Kerna" in r_home.text
    assert "Almacén La Esquina" in r_home.text

    r_salud = client.get("/salud")
    assert r_salud.status_code == 200
    assert r_salud.json()["estado"] == "ok"

    for foto in ("pan_de_molde.jpg", "huevos.jpg", "leche.jpg"):
        r_img = client.get(f"/imagenes/{foto}")
        assert r_img.status_code == 200
