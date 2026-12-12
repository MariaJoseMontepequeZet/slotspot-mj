from decimal import Decimal

ADMIN = "admin@slotspotmj.com"
OPERADOR = "operador@slotspotmj.com"
REGLAS = {"gracia_minutos": 15, "fraccion_minutos": 15, "cargo_boleto_perdido": "50.00"}


def preparar(entorno):
    entorno.crear_usuario(ADMIN, rol="admin")
    entorno.crear_usuario(OPERADOR)
    return entorno.cabeceras(ADMIN), entorno.cabeceras(OPERADOR)


def ingresar(entorno, cabeceras, placa="P-123ABC", tipo="AUT", slot=1, estancia=None):
    servicio = entorno.cliente.post(
        "/servicios", json={"placa": placa, "tipo_codigo": tipo, "slot": slot}, headers=cabeceras
    ).json()
    if estancia:
        entorno.ejecutar(
            "UPDATE servicios SET entrada = now() - %s::interval WHERE id = %s",
            (estancia, servicio["id"]),
        )
    return servicio


def salir(entorno, cabeceras, servicio, **cuerpo):
    return entorno.cliente.post(
        f"/servicios/{servicio['id']}/salida", json=cuerpo or None, headers=cabeceras
    )


class TestReglas:
    def test_las_reglas_iniciales_cobran_como_antes(self, entorno):
        _, operador = preparar(entorno)
        reglas = entorno.cliente.get("/cobro/reglas", headers=operador).json()
        assert reglas["gracia_minutos"] == 0
        assert reglas["fraccion_minutos"] == 60
        assert Decimal(reglas["cargo_boleto_perdido"]) == 0
        tipos = entorno.cliente.get("/tipos", headers=operador).json()
        assert all(t["tope_diario"] is None for t in tipos)

    def test_las_reglas_requieren_sesion(self, entorno):
        assert entorno.cliente.get("/cobro/reglas").status_code == 401
        assert entorno.cliente.put("/cobro/reglas", json=REGLAS).status_code == 401

    def test_solo_el_administrador_cambia_las_reglas(self, entorno):
        _, operador = preparar(entorno)
        respuesta = entorno.cliente.put("/cobro/reglas", json=REGLAS, headers=operador)
        assert respuesta.status_code == 403
        assert (
            entorno.consultar("SELECT gracia_minutos FROM configuracion_cobro")[0]["gracia_minutos"]
            == 0
        )

    def test_el_administrador_cambia_las_reglas_y_queda_en_la_bitacora(self, entorno):
        admin, _ = preparar(entorno)
        respuesta = entorno.cliente.put("/cobro/reglas", json=REGLAS, headers=admin)
        assert respuesta.status_code == 200, respuesta.text
        assert respuesta.json()["fraccion_minutos"] == 15
        bitacora = entorno.consultar(
            "SELECT accion, entidad, detalle FROM auditoria WHERE accion = 'reglas_cobro'"
        )
        assert bitacora[0]["entidad"] == "configuracion_cobro"
        assert bitacora[0]["detalle"]["antes"]["fraccion_minutos"] == 60
        assert bitacora[0]["detalle"]["despues"]["cargo_boleto_perdido"] == "50.00"

    def test_rechaza_reglas_fuera_de_rango(self, entorno):
        admin, _ = preparar(entorno)
        for cambio in (
            {"fraccion_minutos": 7},
            {"gracia_minutos": 121},
            {"gracia_minutos": -1},
            {"cargo_boleto_perdido": "-1"},
            {"cargo_boleto_perdido": "1.234"},
        ):
            respuesta = entorno.cliente.put(
                "/cobro/reglas", json={**REGLAS, **cambio}, headers=admin
            )
            assert respuesta.status_code == 422, cambio


class TestTarifas:
    def test_el_administrador_cambia_tarifa_y_tope(self, entorno):
        admin, operador = preparar(entorno)
        respuesta = entorno.cliente.put(
            "/tipos/aut/tarifa", json={"tarifa_hora": "12.50", "tope_diario": "80"}, headers=admin
        )
        assert respuesta.status_code == 200, respuesta.text
        assert Decimal(respuesta.json()["tope_diario"]) == Decimal(80)
        tipos = entorno.cliente.get("/tipos", headers=operador).json()
        automovil = next(t for t in tipos if t["codigo"] == "AUT")
        assert Decimal(automovil["tarifa_hora"]) == Decimal("12.50")
        bitacora = entorno.consultar("SELECT detalle FROM auditoria WHERE accion = 'tarifa'")
        assert bitacora[0]["detalle"]["antes"] == {"tarifa_hora": "15.00", "tope_diario": None}

    def test_se_puede_quitar_el_tope(self, entorno):
        admin, _ = preparar(entorno)
        entorno.cliente.put(
            "/tipos/AUT/tarifa", json={"tarifa_hora": "15", "tope_diario": "80"}, headers=admin
        )
        respuesta = entorno.cliente.put(
            "/tipos/AUT/tarifa", json={"tarifa_hora": "15", "tope_diario": None}, headers=admin
        )
        assert respuesta.json()["tope_diario"] is None

    def test_el_operador_no_cambia_tarifas(self, entorno):
        _, operador = preparar(entorno)
        respuesta = entorno.cliente.put(
            "/tipos/AUT/tarifa", json={"tarifa_hora": "1", "tope_diario": None}, headers=operador
        )
        assert respuesta.status_code == 403

    def test_tipo_inexistente_o_monto_invalido(self, entorno):
        admin, _ = preparar(entorno)
        cuerpo = {"tarifa_hora": "10", "tope_diario": None}
        assert (
            entorno.cliente.put("/tipos/XYZ/tarifa", json=cuerpo, headers=admin).status_code == 422
        )
        assert (
            entorno.cliente.put("/tipos/A1/tarifa", json=cuerpo, headers=admin).status_code == 422
        )
        negativo = {"tarifa_hora": "-1", "tope_diario": None}
        assert (
            entorno.cliente.put("/tipos/AUT/tarifa", json=negativo, headers=admin).status_code
            == 422
        )
        tope_cero = {"tarifa_hora": "10", "tope_diario": "0"}
        assert (
            entorno.cliente.put("/tipos/AUT/tarifa", json=tope_cero, headers=admin).status_code
            == 422
        )
        sin_tope = {"tarifa_hora": "10"}
        assert (
            entorno.cliente.put("/tipos/AUT/tarifa", json=sin_tope, headers=admin).status_code
            == 422
        )


class TestCobro:
    def test_sin_cambios_cobra_igual_que_antes(self, entorno):
        _, operador = preparar(entorno)
        servicio = ingresar(entorno, operador, estancia="2 hours 1 minute")
        cuerpo = salir(entorno, operador, servicio).json()
        assert cuerpo["horas"] == 3
        assert cuerpo["minutos"] == 122
        assert Decimal(cuerpo["total"]) == Decimal("45.00")
        assert Decimal(cuerpo["cargo_boleto_perdido"]) == 0

    def test_dentro_de_la_gracia_no_se_cobra(self, entorno):
        admin, operador = preparar(entorno)
        entorno.cliente.put("/cobro/reglas", json=REGLAS, headers=admin)
        servicio = ingresar(entorno, operador, estancia="10 minutes")
        assert Decimal(salir(entorno, operador, servicio).json()["total"]) == 0

    def test_cobra_por_fraccion(self, entorno):
        admin, operador = preparar(entorno)
        entorno.cliente.put("/cobro/reglas", json=REGLAS, headers=admin)
        servicio = ingresar(entorno, operador, estancia="69 minutes 30 seconds")
        cuerpo = salir(entorno, operador, servicio).json()
        # 70 minutos iniciados son 5 fracciones de 15 minutos a 3.75 cada una.
        assert cuerpo["minutos"] == 70
        assert Decimal(cuerpo["total"]) == Decimal("18.75")

    def test_aplica_el_tope_diario(self, entorno):
        admin, operador = preparar(entorno)
        entorno.cliente.put(
            "/tipos/AUT/tarifa", json={"tarifa_hora": "15", "tope_diario": "100"}, headers=admin
        )
        servicio = ingresar(entorno, operador, estancia="24 hours 59 minutes 30 seconds")
        assert Decimal(salir(entorno, operador, servicio).json()["total"]) == Decimal("115.00")

    def test_un_tope_alto_no_encarece_el_dia_completo(self, entorno):
        admin, operador = preparar(entorno)
        entorno.cliente.put(
            "/tipos/BIC/tarifa", json={"tarifa_hora": "2", "tope_diario": "60"}, headers=admin
        )
        servicio = ingresar(
            entorno,
            operador,
            placa="B-123ABC",
            tipo="BIC",
            estancia="23 hours 59 minutes 30 seconds",
        )
        # 24 horas a 2 son 48, menos que el tope de 60.
        assert Decimal(salir(entorno, operador, servicio).json()["total"]) == Decimal("48.00")

    def test_suma_el_boleto_perdido(self, entorno):
        admin, operador = preparar(entorno)
        entorno.cliente.put("/cobro/reglas", json=REGLAS, headers=admin)
        servicio = ingresar(entorno, operador, estancia="29 minutes 30 seconds")
        cuerpo = salir(entorno, operador, servicio, boleto_perdido=True).json()
        # 2 fracciones de 15 minutos a 3.75 mas el cargo de 50.
        assert Decimal(cuerpo["cargo_boleto_perdido"]) == Decimal("50.00")
        assert Decimal(cuerpo["total"]) == Decimal("57.50")
        detalle = entorno.consultar("SELECT detalle FROM auditoria WHERE accion = 'salida'")
        assert detalle[0]["detalle"]["boleto_perdido"] == "50.00"

    def test_el_pago_guarda_las_reglas_con_que_se_cobro(self, entorno):
        admin, operador = preparar(entorno)
        entorno.cliente.put("/cobro/reglas", json=REGLAS, headers=admin)
        servicio = ingresar(entorno, operador, estancia="70 minutes")
        salir(entorno, operador, servicio)
        cambio = {**REGLAS, "fraccion_minutos": 60}
        entorno.cliente.put("/cobro/reglas", json=cambio, headers=admin)
        guardado = entorno.cliente.get(f"/servicios/{servicio['id']}", headers=operador).json()
        assert Decimal(guardado["total"]) == Decimal("18.75")
        pago = entorno.consultar("SELECT fraccion_minutos, gracia_minutos FROM pagos")[0]
        assert pago == {"fraccion_minutos": 15, "gracia_minutos": 15}

    def test_cotiza_sin_cerrar_el_servicio(self, entorno):
        admin, operador = preparar(entorno)
        entorno.cliente.put("/cobro/reglas", json=REGLAS, headers=admin)
        servicio = ingresar(entorno, operador, estancia="69 minutes 30 seconds")
        respuesta = entorno.cliente.get(f"/servicios/{servicio['id']}/cobro", headers=operador)
        assert respuesta.status_code == 200, respuesta.text
        assert Decimal(respuesta.json()["total"]) == Decimal("18.75")
        assert respuesta.json()["cargo_boleto_perdido"] == "0.00"
        perdido = entorno.cliente.get(
            f"/servicios/{servicio['id']}/cobro?boleto_perdido=true", headers=operador
        ).json()
        assert Decimal(perdido["total"]) == Decimal("68.75")
        assert entorno.consultar("SELECT count(*) AS n FROM pagos")[0]["n"] == 0
        assert (
            entorno.cliente.get(f"/servicios/{servicio['id']}", headers=operador).json()["estado"]
            == "activo"
        )

    def test_no_cotiza_un_servicio_cerrado_o_inexistente(self, entorno):
        _, operador = preparar(entorno)
        servicio = ingresar(entorno, operador)
        salir(entorno, operador, servicio)
        cerrado = entorno.cliente.get(f"/servicios/{servicio['id']}/cobro", headers=operador)
        assert cerrado.status_code == 409
        assert entorno.cliente.get("/servicios/999/cobro", headers=operador).status_code == 404

    def test_la_salida_sin_cuerpo_sigue_funcionando(self, entorno):
        _, operador = preparar(entorno)
        servicio = ingresar(entorno, operador)
        respuesta = entorno.cliente.post(f"/servicios/{servicio['id']}/salida", headers=operador)
        assert respuesta.status_code == 200, respuesta.text
        assert Decimal(respuesta.json()["total"]) == Decimal("15.00")
