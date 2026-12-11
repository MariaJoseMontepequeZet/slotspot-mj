from typing import Annotated

from fastapi import APIRouter, Depends, Request
from psycopg_pool import ConnectionPool

from app.db import get_pool, tomar_conexion
from app.dependencias import Ajustes, UsuarioActual, UsuarioIdToken
from app.errores import CredencialesInvalidas, TokenInvalido
from app.esquemas import CambioPassword, LoginEntrada, TokenSalida, UsuarioSalida
from app.limitador import Limitador, ip_cliente
from app.repositorio import actualizar_hash, buscar_por_email, buscar_por_id
from app.seguridad import crear_token, hashear_password, necesita_rehash, verificar_password

router = APIRouter(prefix="/auth", tags=["autenticacion"])

PoolBD = Annotated[ConnectionPool, Depends(get_pool)]


@router.post("/login", response_model=TokenSalida)
def login(
    datos: LoginEntrada,
    request: Request,
    pool: PoolBD,
    ajustes: Ajustes,
    limitador: Limitador,
) -> TokenSalida:
    limitador.comprobar(ip_cliente(request, ajustes.ip_cliente_cabecera), datos.email)

    with limitador.puesto():
        with tomar_conexion(pool) as conexion:
            usuario = buscar_por_email(conexion, datos.email)
        hash_guardado = usuario["password_hash"] if usuario else None

        if not verificar_password(datos.password, hash_guardado) or not usuario["activo"]:
            limitador.registrar_fallo(datos.email)
            raise CredencialesInvalidas()

        limitador.registrar_exito(datos.email)

        if necesita_rehash(hash_guardado):
            nuevo_hash = hashear_password(datos.password)
            with tomar_conexion(pool) as conexion:
                actualizar_hash(conexion, usuario["id"], nuevo_hash)

    token = crear_token(usuario["id"], usuario["rol"], ajustes)
    return TokenSalida(access_token=token, expires_in=ajustes.jwt_expira_minutos * 60)


@router.get("/yo", response_model=UsuarioSalida)
def usuario_actual(usuario: UsuarioActual) -> dict:
    return usuario



@router.post("/password", status_code=204)
def cambiar_password(
    datos: CambioPassword,
    request: Request,
    usuario_id: UsuarioIdToken,
    pool: PoolBD,
    ajustes: Ajustes,
    limitador: Limitador,
) -> None:
    """Cambia la contrasena de la sesion actual. Exige la contrasena vigente.

    Usa los mismos limites que el inicio de sesion, y suelta la conexion a la base
    mientras calcula Argon2id, para que no se pueda adivinar la contrasena con un token
    robado ni bloquear el resto de la API.
    """
    with tomar_conexion(pool) as conexion:
        usuario = buscar_por_id(conexion, usuario_id)
    if usuario is None or not usuario["activo"]:
        raise TokenInvalido("La sesión ya no es válida.")
    limitador.comprobar(ip_cliente(request, ajustes.ip_cliente_cabecera), usuario["email"])
    with limitador.puesto():
        if not verificar_password(datos.password_actual, usuario["password_hash"]):
            limitador.registrar_fallo(usuario["email"])
            raise CredencialesInvalidas("La contraseña actual no es correcta.")
        nuevo_hash = hashear_password(datos.password_nueva)
    with tomar_conexion(pool) as conexion:
        actualizar_hash(conexion, usuario_id, nuevo_hash)
