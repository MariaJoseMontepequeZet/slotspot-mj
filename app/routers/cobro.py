from fastapi import APIRouter, Depends

from app.cobro import actualizar_tarifa, guardar_reglas, leer_reglas
from app.dependencias import ConexionBD, UsuarioActual, get_usuario_actual, requiere_admin
from app.esquemas import CodigoTipo, ReglasCobro, ReglasCobroSalida, TarifaEntrada, TipoSalida

router = APIRouter(tags=["cobro"], dependencies=[Depends(get_usuario_actual)])


@router.get("/cobro/reglas", response_model=ReglasCobroSalida)
def reglas(conexion: ConexionBD) -> dict:
    return leer_reglas(conexion)


@router.put(
    "/cobro/reglas",
    response_model=ReglasCobroSalida,
    dependencies=[Depends(requiere_admin)],
)
def cambiar_reglas(datos: ReglasCobro, conexion: ConexionBD, usuario: UsuarioActual) -> dict:
    return guardar_reglas(
        conexion,
        datos.gracia_minutos,
        datos.fraccion_minutos,
        datos.cargo_boleto_perdido,
        usuario["id"],
    )


@router.put(
    "/tipos/{codigo}/tarifa",
    response_model=TipoSalida,
    dependencies=[Depends(requiere_admin)],
)
def cambiar_tarifa(
    codigo: CodigoTipo, datos: TarifaEntrada, conexion: ConexionBD, usuario: UsuarioActual
) -> dict:
    return actualizar_tarifa(conexion, codigo, datos.tarifa_hora, datos.tope_diario, usuario["id"])
