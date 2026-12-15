from pydantic import BaseModel, ConfigDict, Field


# Consultas RAG (POST /consulta)

class Consulta(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    pregunta: str = Field(
        min_length=3,
        max_length=250,
        description="Pregunta del comerciante en lenguaje natural.",
        examples=["¿Me queda arroz?"],
    )
    k: int | None = Field(
        default=None,
        description="Cantidad de chunks a recuperar (opcional: usa la configuracion por defecto).",
        ge=1,
        le=8,
    )


class Cita(BaseModel):
    numero: int = Field(description="Numero de referencia del fragmento.")
    fuente: str = Field(description="Archivo o fuente de donde salio la informacion.")
    fragmento: str = Field(description="Extracto del fragmento recuperado.")


class Metricas(BaseModel):
    tiempo_ms: dict[str, float] | None = Field(default=None, description="Latencia por etapa en ms.")
    tiempo_total_ms: float
    tokens: dict[str, int] | None = Field(default=None, description="Tokens de entrada, salida y totales.")
    costo_estimado_usd: float | None = None
    k: int | None = None
    chunks_descartados: int | None = Field(
        default=None,
        description="Chunks descartados por el filtro de seguridad.",
    )
    version_prompt: str


class Respuesta(BaseModel):
    respuesta: str
    fuentes: list[str]
    citas: list[Cita] = []
    trace_id: str | None = None
    metricas: Metricas | None = None


# Entrada de mercaderia con confirmacion humana

class ProductoItem(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    producto: str = Field(min_length=1, examples=["leche"])
    cantidad: float = Field(gt=0, examples=[5.0])
    unidad: str = Field(default="unidades", min_length=1, examples=["cajas"])
    precio_unitario: float | None = Field(default=None, ge=0)


class EntradaMercaderia(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    texto: str = Field(
        min_length=1,
        max_length=500,
        description="Texto dictado o escrito por el comerciante al recibir mercaderia.",
        examples=["Llegó el camión y me dejó 5 cajas de leche y 10 kilos de harina"],
    )
    thread_id: str | None = Field(
        default=None,
        description="Identificador opcional del hilo de supervision en LangGraph.",
    )


class RespuestaEntrada(BaseModel):
    thread_id: str
    tipo_movimiento: str = "entrada"
    estado: str
    error: bool = False
    productos: list[ProductoItem] = []
    mensaje: str
    pausado: bool
    trace_id: str | None = None


class ConfirmacionEntrada(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    thread_id: str = Field(
        min_length=1,
        description="ID del hilo pausado devuelto por POST /inventario/entrada.",
        examples=["ent-1234abcd"],
    )
    aprobado: bool = Field(
        description="True para confirmar e ingresar al stock, False para cancelar.",
        examples=[True],
    )
    productos: list[ProductoItem] | None = Field(
        default=None,
        description="Lista opcional con correcciones manuales del comerciante.",
    )


class RespuestaConfirmacion(BaseModel):
    thread_id: str
    tipo_movimiento: str = "entrada"
    estado: str
    aprobado: bool
    stock_actualizado: bool
    productos: list[ProductoItem] = []
    mensaje: str
    pausado: bool
    trace_id: str | None = None


# Ventas desde caja / POS

class VentaWebhook(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    producto: str = Field(min_length=1, examples=["aceite vegetal"])
    cantidad: float = Field(gt=0, examples=[3.0])


class RespuestaVenta(BaseModel):
    producto: str
    unidad: str
    stock_anterior: float
    cantidad_vendida: float
    stock_actual: float


# Alertas de stock critico y catalogo

class AlertaStock(BaseModel):
    producto: str
    unidad: str
    stock_actual: float
    stock_minimo: float
    consumo_diario: float
    dias_restantes: float | None = None
    estado: str
    cantidad_sugerida: int


class RespuestaAlertas(BaseModel):
    total: int
    alertas: list[AlertaStock] = []


class ProductoInventario(BaseModel):
    id: int
    nombre: str
    unidad: str
    stock_actual: float
    stock_minimo: float
    precio_referencia: float
    estado: str


class RespuestaInventario(BaseModel):
    total: int
    productos: list[ProductoInventario] = []


# Borrador de orden de compra

class SolicitudOrden(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    proveedor: str | None = Field(
        default=None,
        description="Nombre opcional del proveedor destinatario.",
        examples=["Distribuidora Central"],
    )
    nombre_almacen: str = Field(
        default="Almacén La Esquina",
        min_length=2,
        max_length=100,
    )


class ProductoOrden(BaseModel):
    producto: str
    cantidad_sugerida: int
    unidad: str


class RespuestaOrden(BaseModel):
    hay_pedido: bool
    proveedor: str
    productos: list[ProductoOrden] = []
    mensaje: str
