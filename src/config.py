import os
from pathlib import Path

from dotenv import load_dotenv


class ConfiguracionError(RuntimeError):
    """Se lanza cuando falta una configuracion obligatoria."""


RAIZ_PROYECTO: Path = Path(__file__).resolve().parent.parent

load_dotenv(RAIZ_PROYECTO / ".env")

# Carpetas del proyecto
CARPETA_CORPUS: Path = Path(os.getenv("CARPETA_CORPUS", RAIZ_PROYECTO / "docs" / "corpus"))
CARPETA_VECTORSTORE: Path = Path(os.getenv("CARPETA_VECTORSTORE", RAIZ_PROYECTO / "chroma_db"))
CARPETA_LOGS: Path = Path(os.getenv("CARPETA_LOGS", RAIZ_PROYECTO / "logs"))
CARPETA_DATOS: Path = Path(os.getenv("CARPETA_DATOS", RAIZ_PROYECTO / "data"))
RUTA_DB: Path = Path(os.getenv("RUTA_DB", CARPETA_DATOS / "almacen.db"))

# Modelos
MODELO_CHAT: str = os.getenv("MODELO_CHAT", "gemini-3.1-flash-lite")
MODELO_EMBEDDINGS: str = os.getenv("MODELO_EMBEDDINGS", "models/gemini-embedding-001")

# Parametros RAG
CHUNK_SIZE: int = int(os.getenv("CHUNK_SIZE", "600"))
CHUNK_OVERLAP: int = int(os.getenv("CHUNK_OVERLAP", "80"))
K_POR_DEFECTO: int = int(os.getenv("K_POR_DEFECTO", "4"))
TIPO_BUSQUEDA: str = os.getenv("TIPO_BUSQUEDA", "similarity")

# Tarifas por millon de tokens (USD)
TARIFA_ENTRADA_X1M: float = float(os.getenv("TARIFA_ENTRADA_X1M", "0.10"))
TARIFA_ENTRADA_AUDIO_X1M: float = float(os.getenv("TARIFA_ENTRADA_AUDIO_X1M", "0.30"))
TARIFA_SALIDA_X1M: float = float(os.getenv("TARIFA_SALIDA_X1M", "0.40"))

# Reintentos ante fallos temporales de red o cuota
MAX_REINTENTOS: int = int(os.getenv("MAX_REINTENTOS", "3"))
ESPERA_BASE_SEG: float = float(os.getenv("ESPERA_BASE_SEG", "2.0"))

ARCHIVO_AUDITORIA: str = "registro_auditoria.jsonl"


def verificar_api_key() -> None:
    if not (os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")):
        raise ConfiguracionError("No se encontro la API KEY en las variables de entorno.")
