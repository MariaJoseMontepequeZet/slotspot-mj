from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, EmailStr, Field, StringConstraints

Nombre = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class LoginEntrada(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class TokenSalida(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class UsuarioNuevo(BaseModel):
    nombre: Nombre
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    rol: Literal["admin", "operador"] = "operador"


class UsuarioSalida(BaseModel):
    id: int
    nombre: str
    email: str
    rol: str
    activo: bool


def _normalizar(valor: object) -> object:
    """Quita espacios y pasa a mayúsculas antes de revisar el formato."""
    return valor.strip().upper() if isinstance(valor, str) else valor


Placa = Annotated[
    str,
    BeforeValidator(_normalizar),
    StringConstraints(pattern=r"^[A-Z]-[0-9]{3}[A-Z]{3}$"),
]
CodigoTipo = Annotated[str, BeforeValidator(_normalizar), StringConstraints(pattern=r"^[A-Z]{3}$")]


class CambioPassword(BaseModel):
    password_actual: str = Field(min_length=1, max_length=128)
    password_nueva: str = Field(min_length=8, max_length=128)


class TipoSalida(BaseModel):
    id: int
    codigo: str
    nombre: str
    prefijo_placa: str
    tarifa_hora: Decimal


class SlotSalida(BaseModel):
    numero: int
    activo: bool


class IngresoEntrada(BaseModel):
    placa: Placa
    tipo_codigo: CodigoTipo
    slot: int = Field(ge=1, le=32767)


class ServicioCambio(BaseModel):
    placa: Placa
    tipo_codigo: CodigoTipo


class ServicioSalida(BaseModel):
    id: int
    placa: str
    tipo_codigo: str
    tipo: str
    slot: int | None
    estado: Literal["activo", "finalizado"]
    entrada: datetime
    salida: datetime | None
    horas: int | None
    tarifa_hora: Decimal | None
    total: Decimal | None
