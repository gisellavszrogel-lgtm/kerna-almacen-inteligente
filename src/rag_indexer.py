# Indexa los documentos del corpus del almacen en Chroma
import argparse
import hashlib
import os
import sys
from pathlib import Path

from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, llm

CARPETA_CORPUS = str(config.CARPETA_CORPUS)
CARPETA_DB = str(config.CARPETA_VECTORSTORE)
CHUNK_SIZE = int(config.CHUNK_SIZE)
CHUNK_OVERLAP = int(config.CHUNK_OVERLAP)


class VectorStoreVacio(Exception):
    """Se lanza cuando la base vectorial no existe o no tiene chunks indexados."""


def cargar_documentos(carpeta=CARPETA_CORPUS):
    documentos = []

    for nombre in sorted(os.listdir(carpeta)):
        if not nombre.endswith(".txt"):
            continue

        ruta = os.path.join(carpeta, nombre)
        with open(ruta, "r", encoding="utf-8") as f:
            contenido = f.read()

        documentos.append(Document(page_content=contenido, metadata={"fuente": nombre}))
        print(f"Cargado: {nombre} ({len(contenido)} caracteres)")

    return documentos


def verificar_integridad(chunks, corpus_original):
    vacios = [i for i, c in enumerate(chunks) if not c.page_content.strip()]
    textos = [c.page_content for c in chunks]
    hay_duplicados = len(textos) != len(set(textos))

    if vacios:
        raise ValueError(f"Se detectaron chunks vacios en los indices: {vacios}")

    if hay_duplicados:
        print("Advertencia: Se detectaron chunks duplicados.")

    total_chars_chunks = sum(len(c.page_content) for c in chunks)
    total_chars_corpus = sum(len(d) for d in corpus_original)
    print(
        f"Integridad | Chunks: {len(chunks)} | Caracteres (corpus/chunks): "
        f"{total_chars_corpus} / {total_chars_chunks}"
    )


def generar_ids(chunk):
    fuente = chunk.metadata.get("fuente", "desconocida")
    texto = f"{fuente}|{chunk.page_content}".encode("utf-8")
    huella = hashlib.sha256(texto).hexdigest()[:16]
    return f"{fuente}_{huella}"


def indexar_corpus(
    corpus,
    persist_directory=CARPETA_DB,
    chunk_size=CHUNK_SIZE,
    chunk_overlap=CHUNK_OVERLAP,
    es_documento=False,
    embeddings=None,
):
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
    )

    if not es_documento:
        chunks = splitter.create_documents(corpus)
        textos_originales = corpus
    else:
        chunks = splitter.split_documents(corpus)
        textos_originales = [d.page_content for d in corpus]

    verificar_integridad(chunks, textos_originales)

    chunks_por_id = {generar_ids(chunk): chunk for chunk in chunks}

    modelo_emb = embeddings or llm.obtener_embeddings()
    vector_store = Chroma(persist_directory=str(persist_directory), embedding_function=modelo_emb)
    guardados = vector_store.get()
    ids_guardados = set(guardados["ids"])

    ids_nuevos = [id_ for id_ in chunks_por_id if id_ not in ids_guardados]
    sin_cambios = len(chunks_por_id) - len(ids_nuevos)
    print(f"Chunks nuevos: {len(ids_nuevos)} | Sin cambios: {sin_cambios}")

    if ids_nuevos:
        vector_store.add_documents(
            documents=[chunks_por_id[id_] for id_ in ids_nuevos],
            ids=ids_nuevos,
        )
    else:
        print("No hay chunks nuevos: no se gastaron tokens")

    print(f"Chunks indexados: {vector_store._collection.count()}")
    return vector_store


def cargar_vectorstore(persist_directory=CARPETA_DB, embeddings=None):
    if not os.path.exists(persist_directory):
        raise VectorStoreVacio(
            "No existe la base vectorial. Ejecuta primero: python -m src.rag_indexer"
        )

    modelo_emb = embeddings or llm.obtener_embeddings()
    vector_store = Chroma(persist_directory=str(persist_directory), embedding_function=modelo_emb)

    if vector_store._collection.count() == 0:
        raise VectorStoreVacio(
            "La base vectorial esta vacia. Ejecuta primero: python -m src.rag_indexer"
        )

    return vector_store


def inspeccionar_chunks(vector_store):
    datos = vector_store.get()
    total = len(datos["ids"])
    print(f"-- INVENTARIO DE CHUNKS EN CHROMA (Total: {total}) --")

    for i, (chunk_id, texto, meta) in enumerate(
        zip(datos["ids"], datos["documents"], datos["metadatas"]), start=1
    ):
        resumen = texto.replace("\n", " ")[:100]
        print(f"[{i}] ID: {chunk_id}")
        print(f"Fuente/Metadata: {meta}")
        print(f"Contenido: {resumen}\n")


def buscar_chunks(vector_store, pregunta, k=config.K_POR_DEFECTO):
    resultados = vector_store.similarity_search_with_score(pregunta, k=k)
    print(f"-- BUSQUEDA DE PRUEBA: '{pregunta}' (top {len(resultados)} chunks) --")
    for i, (doc, distancia) in enumerate(resultados, start=1):
        fuente = (doc.metadata or {}).get("fuente", "desconocida")
        resumen = doc.page_content.replace("\n", " ")[:160]
        print(f"[{i}] Fuente: {fuente} | Distancia: {distancia:.4f}")
        print(f"    Fragmento: {resumen}\n")
    return resultados


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Indexa y consulta el corpus del almacen en Chroma")
    parser.add_argument(
        "--inspeccionar",
        action="store_true",
        help="Lista todos los chunks guardados",
    )
    parser.add_argument(
        "--buscar",
        type=str,
        default=None,
        help="Ejecuta una busqueda de prueba y muestra los chunks recuperados",
    )
    parser.add_argument(
        "--k",
        type=int,
        default=config.K_POR_DEFECTO,
        help="Cantidad de chunks a recuperar al usar --buscar",
    )
    opciones = parser.parse_args()

    if opciones.inspeccionar:
        vs = cargar_vectorstore(CARPETA_DB)
        inspeccionar_chunks(vs)
    elif opciones.buscar:
        vs = cargar_vectorstore(CARPETA_DB)
        buscar_chunks(vs, opciones.buscar, k=opciones.k)
    else:
        documentos = cargar_documentos(CARPETA_CORPUS)
        indexar_corpus(
            corpus=documentos,
            persist_directory=CARPETA_DB,
            chunk_size=CHUNK_SIZE,
            chunk_overlap=CHUNK_OVERLAP,
            es_documento=True,
        )
