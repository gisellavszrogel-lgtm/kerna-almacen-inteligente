import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding

from src import config
from src.rag_indexer import (
    VectorStoreVacio,
    buscar_chunks,
    cargar_documentos,
    cargar_vectorstore,
    generar_ids,
    indexar_corpus,
)


def test_cargar_documentos_corpus_almacen():
    docs = cargar_documentos(str(config.CARPETA_CORPUS))
    fuentes = {d.metadata["fuente"] for d in docs}
    assert "catalogo_almacen.txt" in fuentes
    assert "proveedores_y_pedidos.txt" in fuentes
    assert "politicas_almacen.txt" in fuentes


def test_indexacion_incremental_sin_duplicados(tmp_path):
    docs = cargar_documentos(str(config.CARPETA_CORPUS))
    emb = DeterministicFakeEmbedding(size=768)
    db_dir = tmp_path / "chroma_test"

    vs1 = indexar_corpus(docs, persist_directory=db_dir, es_documento=True, embeddings=emb)
    total_primera = vs1._collection.count()
    assert total_primera >= 3

    # Al volver a indexar el mismo corpus no debe duplicar chunks
    vs2 = indexar_corpus(docs, persist_directory=db_dir, es_documento=True, embeddings=emb)
    assert vs2._collection.count() == total_primera

    # cargar_vectorstore abre el indice existente correctamente
    vs3 = cargar_vectorstore(persist_directory=db_dir, embeddings=emb)
    assert vs3._collection.count() == total_primera


def test_cargar_vectorstore_lanza_error_si_no_existe(tmp_path):
    emb = DeterministicFakeEmbedding(size=768)
    with pytest.raises(VectorStoreVacio):
        cargar_vectorstore(persist_directory=tmp_path / "no_existe", embeddings=emb)


def test_generar_ids_es_determinista():
    docs = cargar_documentos(str(config.CARPETA_CORPUS))
    id1 = generar_ids(docs[0])
    id2 = generar_ids(docs[0])
    assert id1 == id2
    assert id1.startswith(docs[0].metadata["fuente"] + "_")


def test_buscar_chunks_recupera_fragmentos_con_fuente(tmp_path):
    docs = cargar_documentos(str(config.CARPETA_CORPUS))
    emb = DeterministicFakeEmbedding(size=64)
    vs = indexar_corpus(docs, persist_directory=tmp_path / "chroma_busqueda", es_documento=True, embeddings=emb)

    resultados = buscar_chunks(vs, "¿En qué pasillo está el arroz?", k=2)
    assert len(resultados) == 2
    for doc, distancia in resultados:
        assert doc.page_content.strip()
        assert "fuente" in doc.metadata
        assert isinstance(distancia, float)
