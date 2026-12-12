"""Reglas de cobro: minutos de gracia, fraccion, cargo por boleto perdido y tarifas.

Los limites (fracciones admitidas, gracia maxima, montos no negativos) los vigila
tambien la base de datos. Cada cambio queda en la bitacora con el valor anterior.
"""

from decimal import Decimal
from typing import Any

from psycopg import Connection

from app.parqueo import DatosInvalidos, auditar

_REGLAS = """
    SELECT gracia_minutos, fraccion_minutos, cargo_boleto_perdido, actualizado_en
    FROM configuracion_cobro WHERE id = 1
"""


def leer_reglas(conexion: Connection) -> dict[str, Any]:
    return conexion.execute(_REGLAS).fetchone()


def guardar_reglas(
    conexion: Connection,
    gracia_minutos: int,
    fraccion_minutos: int,
    cargo_boleto_perdido: Decimal,
    usuario_id: int,
) -> dict[str, Any]:
    try:
        anterior = conexion.execute(f"{_REGLAS} FOR UPDATE").fetchone()
        conexion.execute(
            """
            UPDATE configuracion_cobro
            SET gracia_minutos = %s, fraccion_minutos = %s, cargo_boleto_perdido = %s,
                actualizado_en = now(), actualizado_por = %s
            WHERE id = 1
            """,
            (gracia_minutos, fraccion_minutos, cargo_boleto_perdido, usuario_id),
        )
        auditar(
            conexion,
            usuario_id,
            "reglas_cobro",
            None,
            {
                "antes": {
                    "gracia_minutos": anterior["gracia_minutos"],
                    "fraccion_minutos": anterior["fraccion_minutos"],
                    "cargo_boleto_perdido": str(anterior["cargo_boleto_perdido"]),
                },
                "despues": {
                    "gracia_minutos": gracia_minutos,
                    "fraccion_minutos": fraccion_minutos,
                    "cargo_boleto_perdido": str(cargo_boleto_perdido),
                },
            },
            entidad="configuracion_cobro",
        )
        conexion.commit()
    except Exception:
        conexion.rollback()
        raise
    return leer_reglas(conexion)


def actualizar_tarifa(
    conexion: Connection,
    codigo: str,
    tarifa_hora: Decimal,
    tope_diario: Decimal | None,
    usuario_id: int,
) -> dict[str, Any]:
    try:
        anterior = conexion.execute(
            "SELECT id, tarifa_hora, tope_diario FROM tipos_vehiculo WHERE codigo = %s FOR UPDATE",
            (codigo,),
        ).fetchone()
        if anterior is None:
            raise DatosInvalidos(detalle=[{"campo": "codigo", "mensaje": "El tipo no existe."}])
        fila = conexion.execute(
            """
            UPDATE tipos_vehiculo SET tarifa_hora = %s, tope_diario = %s WHERE id = %s
            RETURNING id, codigo, nombre, prefijo_placa, tarifa_hora, tope_diario
            """,
            (tarifa_hora, tope_diario, anterior["id"]),
        ).fetchone()
        auditar(
            conexion,
            usuario_id,
            "tarifa",
            anterior["id"],
            {
                "codigo": codigo,
                "antes": {
                    "tarifa_hora": str(anterior["tarifa_hora"]),
                    "tope_diario": _texto(anterior["tope_diario"]),
                },
                "despues": {"tarifa_hora": str(tarifa_hora), "tope_diario": _texto(tope_diario)},
            },
            entidad="tipos_vehiculo",
        )
        conexion.commit()
    except Exception:
        conexion.rollback()
        raise
    return fila


def _texto(valor: Decimal | None) -> str | None:
    return None if valor is None else str(valor)
