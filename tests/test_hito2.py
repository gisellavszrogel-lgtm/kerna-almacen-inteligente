from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from src.extractor import ListaProductos, ProductoExtraido
from src.servicios import (
    ProductoNoEncontradoError,
    StockInsuficienteError,
    consultar_producto,
    inicializar_db,
    listar_inventario,
    obtener_alertas_stock,
    registrar_entrada_confirmada,
    registrar_venta,
)
from src.supervision import confirmar_entrada, crear_grafo_supervision, iniciar_entrada


def test_inicializar_db_carga_catalogo_demo(tmp_path):
    db = tmp_path / "almacen.db"
    inicializar_db(db, cargar_demo=True)

    productos = listar_inventario(db)
    nombres = {p["nombre"] for p in productos}
    assert "aceite vegetal" in nombres
    assert "arroz" in nombres
    assert "leche" in nombres


def test_ca03_venta_webhook_descuenta_stock_exacto(tmp_path):
    """CA-03: 20 unidades de aceite vegetal menos 3 vendidas = 17 exactas."""
    db = tmp_path / "almacen.db"
    inicializar_db(db, cargar_demo=True)

    antes = consultar_producto("aceite vegetal", db)
    assert antes["stock_actual"] == 20.0

    res = registrar_venta("aceite vegetal", 3, ruta_db=db)
    assert res["stock_anterior"] == 20.0
    assert res["cantidad_vendida"] == 3.0
    assert res["stock_actual"] == 17.0

    despues = consultar_producto("aceite vegetal", db)
    assert despues["stock_actual"] == 17.0


def test_ca04_detecta_critico_y_calcula_cantidad_sugerida(tmp_path):
    """CA-04: stock=3, consumo=5/dia, minimo=10 -> CRITICO y sugerido >= 20."""
    db = tmp_path / "almacen.db"
    inicializar_db(db, cargar_demo=False)

    # Creamos producto con stock 38 y registramos 7 dias de ventas de 5/dia (queda stock=3)
    registrar_entrada_confirmada(
        [{"producto": "aceite vegetal", "cantidad": 38, "unidad": "unidades"}],
        ruta_db=db,
    )
    # Ajustamos stock minimo a 10
    import sqlite3

    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE catalogo_productos SET stock_minimo = 10 WHERE nombre = 'aceite vegetal'"
        )

    ahora = datetime.now(timezone.utc)
    for dia in range(0, 7):
        fecha = (ahora - timedelta(days=dia)).isoformat()
        registrar_venta("aceite vegetal", 5, ruta_db=db, fecha=fecha)

    prod = consultar_producto("aceite vegetal", db)
    assert prod["stock_actual"] == 3.0

    alertas = obtener_alertas_stock(dias_ventana=7, dias_cobertura=7, ruta_db=db)
    assert len(alertas) == 1
    alerta = alertas[0]
    assert alerta["producto"] == "aceite vegetal"
    assert alerta["estado"] == "CRITICO"
    assert alerta["consumo_diario"] == 5.0
    assert alerta["dias_restantes"] < 2.0
    assert alerta["cantidad_sugerida"] >= 20


def test_integracion_hito1_y_hito2_langgraph_actualiza_sqlite(tmp_path):
    """Confirma que LangGraph no toca SQLite hasta recibir Command(resume=True)."""
    db = tmp_path / "almacen.db"
    inicializar_db(db, cargar_demo=True)
    leche_antes = consultar_producto("leche", db)["stock_actual"]
    harina_antes = consultar_producto("harina", db)["stock_actual"]

    mock_llm = MagicMock(
        return_value=ListaProductos(
            productos=[
                ProductoExtraido(producto="leche", cantidad=5, unidad="cajas"),
                ProductoExtraido(producto="harina", cantidad=10, unidad="kilos"),
            ]
        )
    )
    app = crear_grafo_supervision(
        invocador_llm=mock_llm,
        al_confirmar=lambda prods: registrar_entrada_confirmada(prods, ruta_db=db),
        carpeta_logs=tmp_path,
    )

    pausa = iniciar_entrada(app, "Llego el camion y me dejo 5 cajas de leche y 10 kilos de harina")
    assert pausa["pausado"] is True
    # Mientras esta pausado el stock en SQLite no debe haber cambiado
    assert consultar_producto("leche", db)["stock_actual"] == leche_antes
    assert consultar_producto("harina", db)["stock_actual"] == harina_antes

    final = confirmar_entrada(app, pausa["thread_id"], aprobado=True)
    assert final["stock_actualizado"] is True
    assert consultar_producto("leche", db)["stock_actual"] == leche_antes + 5.0
    assert consultar_producto("harina", db)["stock_actual"] == harina_antes + 10.0


def test_venta_producto_inexistente_y_stock_insuficiente(tmp_path):
    db = tmp_path / "almacen.db"
    inicializar_db(db, cargar_demo=True)

    with pytest.raises(ProductoNoEncontradoError):
        registrar_venta("caviar", 1, ruta_db=db)

    with pytest.raises(StockInsuficienteError):
        registrar_venta("pan de molde", 99, ruta_db=db)


def test_supervision_venta_descuenta_stock_y_normaliza_tildes(tmp_path):
    db = tmp_path / "almacen.db"
    inicializar_db(db, cargar_demo=True)
    arroz_antes = consultar_producto("arroz", db)["stock_actual"]

    mock_llm = MagicMock(
        return_value=ListaProductos(
            productos=[ProductoExtraido(producto="arroz", cantidad=4, unidad="kilos")]
        )
    )
    app = crear_grafo_supervision(
        invocador_llm=mock_llm,
        al_confirmar=lambda prods: registrar_entrada_confirmada(prods, ruta_db=db),
        al_confirmar_venta=lambda prods: [registrar_venta(p["producto"], p["cantidad"], ruta_db=db) for p in prods],
        carpeta_logs=tmp_path,
    )

    pausa = iniciar_entrada(app, "Vendí 4 kilos de arroz")
    assert pausa["pausado"] is True
    assert pausa["tipo_movimiento"] == "salida"
    assert consultar_producto("arroz", db)["stock_actual"] == arroz_antes

    final = confirmar_entrada(app, pausa["thread_id"], aprobado=True)
    assert final["stock_actualizado"] is True
    assert final["tipo_movimiento"] == "salida"
    assert consultar_producto("arroz", db)["stock_actual"] == arroz_antes - 4.0

    # Verifica normalizacion de tildes: "azúcar" encuentra "azucar"
    res = registrar_venta("azúcar", 1, ruta_db=db)
    assert res["producto"] == "azucar"
    assert res["stock_actual"] == 1.0
