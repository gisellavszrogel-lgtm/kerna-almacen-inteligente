# Gestor de inventario en SQLite, ventas, alertas y ordenes de compra

import math
import sqlite3
import sys
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config


class ProductoNoEncontradoError(Exception):
    pass


class StockInsuficienteError(Exception):
    pass


# Datos simulados iniciales para arranque en frio (sin datos reales)
PRODUCTOS_DEMO = [
    # Productos con buen stock (OK)
    ("aceite vegetal", "unidades", 20.0, 10.0, 2190.0),
    ("arroz", "kilos", 15.0, 8.0, 1490.0),
    ("harina", "kilos", 12.0, 6.0, 1290.0),
    ("cafe", "frascos", 14.0, 5.0, 4290.0),
    ("te", "cajas", 18.0, 6.0, 1890.0),
    ("sal", "bolsas", 16.0, 5.0, 790.0),
    # Productos con stock critico inicial (CRITICO)
    ("pan de molde", "unidades", 3.0, 10.0, 2490.0),
    ("huevos", "bandejas", 4.0, 8.0, 3200.0),
    ("leche", "cajas", 6.0, 10.0, 1150.0),
    ("fideos", "paquetes", 2.0, 8.0, 990.0),
    ("azucar", "kilos", 2.0, 6.0, 1390.0),
]

# Salidas recientes simuladas (nombre, cantidad_por_dia) para calcular promedio movil
VENTAS_DEMO_DIARIAS = [
    ("pan de molde", 5.0),
    ("huevos", 3.0),
    ("leche", 3.0),
    ("fideos", 2.0),
    ("azucar", 2.0),
    ("aceite vegetal", 2.0),
    ("arroz", 2.0),
]


def _conectar(ruta_db: Path | str | None = None) -> sqlite3.Connection:
    ruta = Path(ruta_db) if ruta_db is not None else config.RUTA_DB
    ruta.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(ruta)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _ahora_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalizar_nombre(nombre: str) -> str:
    limpio = str(nombre).strip().lower()
    sin_tildes = "".join(
        c for c in unicodedata.normalize("NFKD", limpio) if not unicodedata.combining(c)
    )
    return " ".join(sin_tildes.split())


def inicializar_db(ruta_db: Path | str | None = None, cargar_demo: bool = True) -> Path:
    ruta = Path(ruta_db) if ruta_db is not None else config.RUTA_DB
    with _conectar(ruta) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS catalogo_productos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nombre TEXT NOT NULL UNIQUE,
                unidad TEXT NOT NULL DEFAULT 'unidades',
                stock_actual REAL NOT NULL DEFAULT 0,
                stock_minimo REAL NOT NULL DEFAULT 5,
                precio_referencia REAL NOT NULL DEFAULT 0,
                creado_en TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS movimientos_inventario (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                producto_id INTEGER NOT NULL,
                tipo_movimiento TEXT NOT NULL CHECK(tipo_movimiento IN ('entrada', 'salida')),
                cantidad REAL NOT NULL CHECK(cantidad > 0),
                precio_unitario REAL,
                creado_en TEXT NOT NULL,
                FOREIGN KEY (producto_id) REFERENCES catalogo_productos(id)
            );
            """
        )

        if cargar_demo:
            total = conn.execute("SELECT COUNT(*) FROM catalogo_productos").fetchone()[0]
            if total == 0:
                _sembrar_demo(conn)
    return ruta


def _sembrar_demo(conn: sqlite3.Connection) -> None:
    ahora = datetime.now(timezone.utc)
    for nombre, unidad, stock, minimo, precio in PRODUCTOS_DEMO:
        conn.execute(
            """
            INSERT INTO catalogo_productos (nombre, unidad, stock_actual, stock_minimo, precio_referencia, creado_en)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (nombre, unidad, stock, minimo, precio, ahora.isoformat()),
        )

    for nombre, cant_diaria in VENTAS_DEMO_DIARIAS:
        fila = conn.execute(
            "SELECT id FROM catalogo_productos WHERE nombre = ?", (nombre,)
        ).fetchone()
        if not fila:
            continue
        for dia in range(0, 7):
            fecha = (ahora - timedelta(days=dia)).isoformat()
            conn.execute(
                """
                INSERT INTO movimientos_inventario (producto_id, tipo_movimiento, cantidad, precio_unitario, creado_en)
                VALUES (?, 'salida', ?, NULL, ?)
                """,
                (fila["id"], cant_diaria, fecha),
            )


def listar_inventario(ruta_db: Path | str | None = None) -> list[dict]:
    with _conectar(ruta_db) as conn:
        filas = conn.execute(
            """
            SELECT id, nombre, unidad, stock_actual, stock_minimo, precio_referencia, creado_en
            FROM catalogo_productos
            ORDER BY nombre
            """
        ).fetchall()
        return [dict(f) for f in filas]


def consultar_producto(nombre: str, ruta_db: Path | str | None = None) -> dict | None:
    clave = _normalizar_nombre(nombre)
    with _conectar(ruta_db) as conn:
        fila = conn.execute(
            "SELECT * FROM catalogo_productos WHERE nombre = ?", (clave,)
        ).fetchone()
        if fila is None:
            fila = conn.execute(
                "SELECT * FROM catalogo_productos WHERE nombre LIKE ? ORDER BY nombre LIMIT 1",
                (f"%{clave}%",),
            ).fetchone()
        return dict(fila) if fila else None


def registrar_entrada_confirmada(
    productos: list[dict],
    ruta_db: Path | str | None = None,
) -> list[dict]:
    # Suma al stock real los productos confirmados por el comerciante
    actualizados = []
    ahora = _ahora_iso()

    with _conectar(ruta_db) as conn:
        for item in productos:
            nombre = _normalizar_nombre(item["producto"])
            cantidad = float(item["cantidad"])
            unidad = _normalizar_nombre(item.get("unidad", "unidades"))
            precio = item.get("precio_unitario")

            if cantidad <= 0:
                raise ValueError(f"Cantidad invalida para '{nombre}': debe ser mayor a cero.")

            fila = conn.execute(
                "SELECT id, stock_actual, unidad FROM catalogo_productos WHERE nombre = ?",
                (nombre,),
            ).fetchone()

            if fila is None:
                cur = conn.execute(
                    """
                    INSERT INTO catalogo_productos (nombre, unidad, stock_actual, stock_minimo, precio_referencia, creado_en)
                    VALUES (?, ?, ?, 5.0, ?, ?)
                    """,
                    (nombre, unidad, cantidad, float(precio or 0), ahora),
                )
                producto_id = cur.lastrowid
                stock_nuevo = cantidad
            else:
                producto_id = fila["id"]
                stock_nuevo = round(float(fila["stock_actual"]) + cantidad, 2)
                conn.execute(
                    "UPDATE catalogo_productos SET stock_actual = ? WHERE id = ?",
                    (stock_nuevo, producto_id),
                )
                unidad = fila["unidad"]

            conn.execute(
                """
                INSERT INTO movimientos_inventario (producto_id, tipo_movimiento, cantidad, precio_unitario, creado_en)
                VALUES (?, 'entrada', ?, ?, ?)
                """,
                (producto_id, cantidad, precio, ahora),
            )
            actualizados.append(
                {
                    "producto": nombre,
                    "cantidad_agregada": cantidad,
                    "stock_actual": stock_nuevo,
                    "unidad": unidad,
                }
            )
    return actualizados


def registrar_venta(
    producto: str,
    cantidad: float,
    ruta_db: Path | str | None = None,
    fecha: str | None = None,
) -> dict:
    # Descuenta del inventario una venta recibida desde caja/POS
    clave = _normalizar_nombre(producto)
    if cantidad <= 0:
        raise ValueError("La cantidad vendida debe ser mayor a cero.")

    with _conectar(ruta_db) as conn:
        fila = conn.execute(
            "SELECT id, nombre, unidad, stock_actual FROM catalogo_productos WHERE nombre = ?",
            (clave,),
        ).fetchone()
        if fila is None:
            fila = conn.execute(
                "SELECT id, nombre, unidad, stock_actual FROM catalogo_productos WHERE nombre LIKE ? ORDER BY nombre LIMIT 1",
                (f"%{clave}%",),
            ).fetchone()
        if fila is None:
            raise ProductoNoEncontradoError(f"No existe el producto '{clave}' en el inventario.")

        stock_anterior = float(fila["stock_actual"])
        if cantidad > stock_anterior:
            raise StockInsuficienteError(
                f"Stock insuficiente de '{clave}': disponible {stock_anterior}, solicitado {cantidad}."
            )

        stock_nuevo = round(stock_anterior - cantidad, 2)
        conn.execute(
            "UPDATE catalogo_productos SET stock_actual = ? WHERE id = ?",
            (stock_nuevo, fila["id"]),
        )
        conn.execute(
            """
            INSERT INTO movimientos_inventario (producto_id, tipo_movimiento, cantidad, precio_unitario, creado_en)
            VALUES (?, 'salida', ?, NULL, ?)
            """,
            (fila["id"], cantidad, fecha or _ahora_iso()),
        )

    return {
        "producto": fila["nombre"],
        "unidad": fila["unidad"],
        "stock_anterior": stock_anterior,
        "cantidad_vendida": float(cantidad),
        "stock_actual": stock_nuevo,
    }


def obtener_alertas_stock(
    dias_ventana: int = 7,
    dias_cobertura: int = 7,
    ruta_db: Path | str | None = None,
) -> list[dict]:
    # Detecta stock critico y calcula reposicion sugerida por promedio movil
    desde = (datetime.now(timezone.utc) - timedelta(days=dias_ventana)).isoformat()
    alertas = []

    with _conectar(ruta_db) as conn:
        productos = conn.execute(
            "SELECT id, nombre, unidad, stock_actual, stock_minimo FROM catalogo_productos ORDER BY nombre"
        ).fetchall()

        for prod in productos:
            total_salidas = conn.execute(
                """
                SELECT COALESCE(SUM(cantidad), 0)
                FROM movimientos_inventario
                WHERE producto_id = ? AND tipo_movimiento = 'salida' AND creado_en >= ?
                """,
                (prod["id"], desde),
            ).fetchone()[0]

            consumo_diario = round(float(total_salidas) / dias_ventana, 2)
            stock_actual = float(prod["stock_actual"])
            stock_minimo = float(prod["stock_minimo"])
            dias_restantes = round(stock_actual / consumo_diario, 2) if consumo_diario > 0 else None

            es_critico = (stock_actual < stock_minimo) or (
                dias_restantes is not None and dias_restantes < 2.0
            )
            if not es_critico:
                continue

            # Objetivo de stock: cubrir la semana de consumo o al menos el doble del stock minimo
            objetivo = max(stock_minimo * 2, consumo_diario * dias_cobertura)
            cantidad_sugerida = max(1, math.ceil(objetivo - stock_actual))

            alertas.append(
                {
                    "producto": prod["nombre"],
                    "unidad": prod["unidad"],
                    "stock_actual": stock_actual,
                    "stock_minimo": stock_minimo,
                    "consumo_diario": consumo_diario,
                    "dias_restantes": dias_restantes,
                    "estado": "CRITICO",
                    "cantidad_sugerida": cantidad_sugerida,
                }
            )

    alertas.sort(key=lambda a: (a["dias_restantes"] is None, a["dias_restantes"] or 999, a["stock_actual"]))
    return alertas


def resumen_stock_texto(ruta_db: Path | str | None = None) -> str:
    # Resume el stock actual de SQLite en texto plano para el contexto RAG
    productos = listar_inventario(ruta_db=ruta_db)
    if not productos:
        return "Inventario actual sin productos registrados."

    lineas = ["Stock fisico actual en Almacen La Esquina (datos en tiempo real):"]
    for item in productos:
        stock = item["stock_actual"]
        stock_txt = int(stock) if float(stock).is_integer() else stock
        estado = "CRITICO" if float(stock) < float(item["stock_minimo"]) else "OK"
        lineas.append(
            f"- {item['nombre']}: {stock_txt} {item['unidad']} "
            f"(minimo: {item['stock_minimo']}, estado: {estado})"
        )
    return "\n".join(lineas)


def generar_borrador_orden(
    nombre_almacen: str = "Almacén La Esquina",
    proveedor: str | None = None,
    alertas: list[dict] | None = None,
    ruta_db: Path | str | None = None,
) -> dict:
    # Redacta un borrador formal de orden de compra a partir de las alertas criticas
    lista_alertas = alertas if alertas is not None else obtener_alertas_stock(ruta_db=ruta_db)
    destinatario = proveedor.strip() if proveedor and proveedor.strip() else "proveedor"

    if not lista_alertas:
        return {
            "hay_pedido": False,
            "proveedor": destinatario,
            "productos": [],
            "mensaje": "No hay productos en estado crítico por el momento. No es necesario generar una orden de compra.",
        }

    partes = []
    productos_orden = []
    for item in lista_alertas:
        nombre_titulo = str(item["producto"]).strip().title()
        cantidad = int(item["cantidad_sugerida"])
        unidad = str(item["unidad"]).strip()
        partes.append(f"{cantidad} {unidad} de {nombre_titulo}")
        productos_orden.append(
            {
                "producto": item["producto"],
                "cantidad_sugerida": cantidad,
                "unidad": unidad,
            }
        )

    if len(partes) == 1:
        detalle = partes[0]
    else:
        detalle = ", ".join(partes[:-1]) + f" y {partes[-1]}"

    saludo = f"Estimado {destinatario}" if destinatario.lower() == "proveedor" else f"Estimado equipo de {destinatario}"
    mensaje = (
        f"{saludo}, {nombre_almacen} solicita el siguiente pedido de reposición: "
        f"{detalle}. Saludos cordiales."
    )

    return {
        "hay_pedido": True,
        "proveedor": destinatario,
        "productos": productos_orden,
        "mensaje": mensaje,
    }


if __name__ == "__main__":
    ruta = inicializar_db()
    print(f"Base SQLite lista en: {ruta}")
    print("\nInventario actual:")
    for item in listar_inventario():
        print(f" - {item['nombre']}: {item['stock_actual']} {item['unidad']} (min {item['stock_minimo']})")

    print("\nAlertas de stock critico:")
    for alerta in obtener_alertas_stock():
        print(
            f" ! {alerta['producto']} [{alerta['estado']}] "
            f"stock={alerta['stock_actual']}, consumo/dia={alerta['consumo_diario']}, "
            f"sugerido pedir={alerta['cantidad_sugerida']} {alerta['unidad']}"
        )
