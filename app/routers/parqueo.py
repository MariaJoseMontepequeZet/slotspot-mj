from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Body, Depends

from app.dependencias import ConexionBD, UsuarioActual, get_usuario_actual
from app.errores import NoEncontrado
from app.esquemas import (
    Cotizacion,
    IngresoEntrada,
    SalidaEntrada,
    ServicioCambio,
    ServicioSalida,
    SlotSalida,
    TipoSalida,
)
from app.parqueo import (
    actualizar_servicio,
    buscar_servicio,
    cotizar_salida,
    listar_servicios,
    listar_slots,
    listar_tipos,
    registrar_ingreso,
    registrar_salida,
)

router = APIRouter(tags=["parqueo"], dependencies=[Depends(get_usuario_actual)])


@router.get("/tipos", response_model=list[TipoSalida])
def tipos(conexion: ConexionBD) -> list[dict]:
    return listar_tipos(conexion)


@router.get("/slots", response_model=list[SlotSalida])
def slots(conexion: ConexionBD) -> list[dict]:
    return listar_slots(conexion)


@router.get("/servicios", response_model=list[ServicioSalida])
def servicios(
    conexion: ConexionBD,
    estado: Literal["activo", "finalizado"] | None = None,
    desde: datetime | None = None,
    hasta: datetime | None = None,
) -> list[dict]:
    return listar_servicios(conexion, estado, desde, hasta)


@router.get("/servicios/{servicio_id}", response_model=ServicioSalida)
def servicio(servicio_id: int, conexion: ConexionBD) -> dict:
    encontrado = buscar_servicio(conexion, servicio_id)
    if encontrado is None:
        raise NoEncontrado("El servicio no existe.")
    return encontrado


@router.post("/servicios", response_model=ServicioSalida, status_code=201)
def ingreso(datos: IngresoEntrada, conexion: ConexionBD, usuario: UsuarioActual) -> dict:
    return registrar_ingreso(conexion, datos.placa, datos.tipo_codigo, datos.slot, usuario["id"])


@router.patch("/servicios/{servicio_id}", response_model=ServicioSalida)
def editar(
    servicio_id: int, datos: ServicioCambio, conexion: ConexionBD, usuario: UsuarioActual
) -> dict:
    return actualizar_servicio(conexion, servicio_id, datos.placa, datos.tipo_codigo, usuario["id"])


@router.get("/servicios/{servicio_id}/cobro", response_model=Cotizacion)
def cobro(servicio_id: int, conexion: ConexionBD, boleto_perdido: bool = False) -> dict:
    return cotizar_salida(conexion, servicio_id, boleto_perdido)


@router.post("/servicios/{servicio_id}/salida", response_model=ServicioSalida)
def salida(
    servicio_id: int,
    conexion: ConexionBD,
    usuario: UsuarioActual,
    datos: Annotated[SalidaEntrada | None, Body()] = None,
) -> dict:
    perdido = datos.boleto_perdido if datos else False
    return registrar_salida(conexion, servicio_id, usuario["id"], perdido)
