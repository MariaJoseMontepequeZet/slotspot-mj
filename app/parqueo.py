"""Consultas del parqueo: tipos de vehiculo, slots, servicios y pagos.

Las reglas del negocio las vigila la base de datos (placa y slot unicos mientras el
servicio esta activo, prefijo de la placa, servicio finalizado inmutable y total del
pago segun las reglas de cobro). Aqui se traducen esas violaciones a errores claros
para la aplicacion web.
"""

from datetime import datetime
from typing import Any

from psycopg import Connection
from psycopg.errors import CheckViolation, UniqueViolation
from psycopg.types.json import Jsonb

from app.errores import Conflicto, ErrorApp, NoEncontrado


class DatosInvalidos(ErrorApp):
    status_code = 422
    codigo = "validacion"
    mensaje = "Los datos enviados no son válidos."


_SERVICIO = """
    SELECT s.id, s.placa, t.codigo AS tipo_codigo, t.nombre AS tipo,
           CASE WHEN s.estado = 'activo' THEN s.slot_numero END AS slot,
           s.estado, s.entrada, s.salida, p.horas, p.tarifa_hora, p.total,
           p.minutos, p.cargo_boleto_perdido
    FROM servicios s
    JOIN tipos_vehiculo t ON t.id = s.tipo_id
    LEFT JOIN pagos p ON p.servicio_id = s.id
"""


def _cobro(fin: str) -> str:
    """Consulta que calcula el cobro de un servicio con las reglas vigentes.

    `fin` es la expresion SQL del momento de salida. Cada minuto iniciado cuenta como
    minuto completo, y el total lo calcula calcular_total en la base de datos, la misma
    funcion que vigila el CHECK de pagos. Recibe dos parametros: boleto_perdido y el id.
    """
    return f"""
        SELECT x.*, GREATEST(1, (x.minutos + 59) / 60) AS horas,
               calcular_total(x.minutos, x.tarifa_hora, x.gracia_minutos, x.fraccion_minutos,
                              x.tope_diario, x.cargo_boleto_perdido) AS total
        FROM (
            SELECT s.id AS servicio_id,
                   GREATEST(0, CEIL(EXTRACT(EPOCH FROM ({fin} - s.entrada)) / 60))::integer
                       AS minutos,
                   t.tarifa_hora, t.tope_diario, c.gracia_minutos, c.fraccion_minutos,
                   CASE WHEN %s THEN c.cargo_boleto_perdido ELSE 0::numeric(10, 2) END AS cargo_boleto_perdido
            FROM servicios s
            JOIN tipos_vehiculo t ON t.id = s.tipo_id
            CROSS JOIN configuracion_cobro c
            WHERE s.id = %s
        ) x
    """


def listar_tipos(conexion: Connection) -> list[dict[str, Any]]:
    return conexion.execute(
        """
        SELECT id, codigo, nombre, prefijo_placa, tarifa_hora, tope_diario
        FROM tipos_vehiculo WHERE activo ORDER BY id
        """
    ).fetchall()


def listar_slots(conexion: Connection) -> list[dict[str, Any]]:
    return conexion.execute("SELECT numero, activo FROM slots ORDER BY numero").fetchall()


def buscar_servicio(conexion: Connection, servicio_id: int) -> dict[str, Any] | None:
    return conexion.execute(f"{_SERVICIO} WHERE s.id = %s", (servicio_id,)).fetchone()


def listar_servicios(
    conexion: Connection,
    estado: str | None = None,
    desde: datetime | None = None,
    hasta: datetime | None = None,
) -> list[dict[str, Any]]:
    condiciones: list[str] = []
    parametros: list[Any] = []
    if estado:
        condiciones.append("s.estado = %s")
        parametros.append(estado)
    if desde:
        condiciones.append("COALESCE(s.salida, s.entrada) >= %s")
        parametros.append(desde)
    if hasta:
        condiciones.append("COALESCE(s.salida, s.entrada) < %s")
        parametros.append(hasta)
    donde = f"WHERE {' AND '.join(condiciones)}" if condiciones else ""
    consulta = f"{_SERVICIO} {donde} ORDER BY COALESCE(s.salida, s.entrada) DESC, s.id DESC"
    return conexion.execute(consulta, parametros).fetchall()


def _tipo_por_codigo(conexion: Connection, codigo: str) -> dict[str, Any]:
    tipo = conexion.execute(
        "SELECT id, prefijo_placa FROM tipos_vehiculo WHERE codigo = %s AND activo", (codigo,)
    ).fetchone()
    if tipo is None:
        raise DatosInvalidos(detalle=[{"campo": "tipo_codigo", "mensaje": "El tipo no existe."}])
    return tipo


def _comprobar_prefijo(placa: str, tipo: dict[str, Any]) -> None:
    if placa[0] != tipo["prefijo_placa"]:
        mensaje = f"La placa de este tipo debe empezar con {tipo['prefijo_placa']}."
        raise DatosInvalidos(detalle=[{"campo": "placa", "mensaje": mensaje}])


def _placa_activa(conexion: Connection, placa: str, excepto: int | None = None) -> None:
    fila = conexion.execute(
        "SELECT slot_numero FROM servicios WHERE placa = %s AND estado = 'activo' AND id <> %s",
        (placa, excepto or 0),
    ).fetchone()
    if fila:
        raise Conflicto(
            f"La placa {placa} ya está en el slot {fila['slot_numero']}.",
            detalle={"motivo": "placa_activa", "slot": fila["slot_numero"]},
        )


def auditar(
    conexion: Connection,
    usuario_id: int,
    accion: str,
    entidad_id: int | None,
    detalle: dict,
    entidad: str = "servicios",
) -> None:
    conexion.execute(
        """
        INSERT INTO auditoria (usuario_id, accion, entidad, entidad_id, detalle)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (usuario_id, accion, entidad, entidad_id, Jsonb(detalle)),
    )


def registrar_ingreso(
    conexion: Connection, placa: str, tipo_codigo: str, slot: int, usuario_id: int
) -> dict[str, Any]:
    try:
        tipo = _tipo_por_codigo(conexion, tipo_codigo)
        _comprobar_prefijo(placa, tipo)

        fila_slot = conexion.execute(
            "SELECT activo FROM slots WHERE numero = %s", (slot,)
        ).fetchone()
        if fila_slot is None or not fila_slot["activo"]:
            raise DatosInvalidos(detalle=[{"campo": "slot", "mensaje": "El slot no existe."}])

        ocupante = conexion.execute(
            "SELECT placa FROM servicios WHERE slot_numero = %s AND estado = 'activo'", (slot,)
        ).fetchone()
        if ocupante:
            raise Conflicto(
                f"El slot {slot} está ocupado por {ocupante['placa']}.",
                detalle={"motivo": "slot_ocupado", "placa": ocupante["placa"]},
            )
        _placa_activa(conexion, placa)

        fila = conexion.execute(
            """
            INSERT INTO servicios (placa, tipo_id, slot_numero, registrado_por)
            VALUES (%s, %s, %s, %s) RETURNING id
            """,
            (placa, tipo["id"], slot, usuario_id),
        ).fetchone()
        auditar(conexion, usuario_id, "ingreso", fila["id"], {"placa": placa, "slot": slot})
        conexion.commit()
    except UniqueViolation as error:
        # Dos ingresos simultaneos: la base de datos rechaza el segundo.
        conexion.rollback()
        raise Conflicto("El slot o la placa acaban de ocuparse. Actualiza la vista.") from error
    except Exception:
        conexion.rollback()
        raise
    return buscar_servicio(conexion, fila["id"])


def _servicio_activo_bloqueado(conexion: Connection, servicio_id: int) -> dict[str, Any]:
    fila = conexion.execute(
        "SELECT id, estado FROM servicios WHERE id = %s FOR UPDATE", (servicio_id,)
    ).fetchone()
    if fila is None:
        raise NoEncontrado("El servicio no existe.")
    if fila["estado"] != "activo":
        raise Conflicto(
            "El servicio ya está finalizado.", detalle={"motivo": "servicio_finalizado"}
        )
    return fila


def actualizar_servicio(
    conexion: Connection, servicio_id: int, placa: str, tipo_codigo: str, usuario_id: int
) -> dict[str, Any]:
    try:
        _servicio_activo_bloqueado(conexion, servicio_id)
        tipo = _tipo_por_codigo(conexion, tipo_codigo)
        _comprobar_prefijo(placa, tipo)
        _placa_activa(conexion, placa, excepto=servicio_id)
        conexion.execute(
            "UPDATE servicios SET placa = %s, tipo_id = %s WHERE id = %s",
            (placa, tipo["id"], servicio_id),
        )
        auditar(conexion, usuario_id, "edicion", servicio_id, {"placa": placa})
        conexion.commit()
    except UniqueViolation as error:
        conexion.rollback()
        raise Conflicto("La placa acaba de registrarse en otro slot.") from error
    except Exception:
        conexion.rollback()
        raise
    return buscar_servicio(conexion, servicio_id)


def cotizar_salida(
    conexion: Connection, servicio_id: int, boleto_perdido: bool = False
) -> dict[str, Any]:
    """Lo que se cobraria si el vehiculo saliera ahora, sin cerrar el servicio."""
    fila = conexion.execute("SELECT estado FROM servicios WHERE id = %s", (servicio_id,)).fetchone()
    if fila is None:
        raise NoEncontrado("El servicio no existe.")
    if fila["estado"] != "activo":
        raise Conflicto(
            "El servicio ya está finalizado.", detalle={"motivo": "servicio_finalizado"}
        )
    return conexion.execute(_cobro("now()"), (boleto_perdido, servicio_id)).fetchone()


def registrar_salida(
    conexion: Connection, servicio_id: int, usuario_id: int, boleto_perdido: bool = False
) -> dict[str, Any]:
    """Finaliza el servicio y registra su pago en una sola transaccion.

    La hora de salida y el cobro se calculan en el servidor, con la tarifa y las reglas
    vigentes, para que el total no dependa del reloj ni de los datos del navegador. El
    pago guarda las reglas con que se calculo.
    """
    try:
        _servicio_activo_bloqueado(conexion, servicio_id)
        conexion.execute(
            "UPDATE servicios SET estado = 'finalizado', salida = now() WHERE id = %s",
            (servicio_id,),
        )
        pago = conexion.execute(
            f"""
            INSERT INTO pagos (servicio_id, minutos, horas, tarifa_hora, gracia_minutos,
                               fraccion_minutos, tope_diario, cargo_boleto_perdido, total,
                               registrado_por)
            SELECT servicio_id, minutos, horas, tarifa_hora, gracia_minutos,
                   fraccion_minutos, tope_diario, cargo_boleto_perdido, total, %s
            FROM ({_cobro("s.salida")}) cobro
            RETURNING minutos, horas, total, cargo_boleto_perdido
            """,
            (usuario_id, boleto_perdido, servicio_id),
        ).fetchone()
        detalle = {"minutos": pago["minutos"], "horas": pago["horas"], "total": str(pago["total"])}
        if boleto_perdido:
            detalle["boleto_perdido"] = str(pago["cargo_boleto_perdido"])
        auditar(conexion, usuario_id, "salida", servicio_id, detalle)
        conexion.commit()
    except CheckViolation as error:
        conexion.rollback()
        raise Conflicto("No se pudo cerrar el servicio.") from error
    except Exception:
        conexion.rollback()
        raise
    return buscar_servicio(conexion, servicio_id)
