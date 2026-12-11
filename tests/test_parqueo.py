from decimal import Decimal

OPERADOR = "operador@slotspotmj.com"


def ingresar(entorno, cabeceras, placa="P-123ABC", tipo="AUT", slot=1):
    return entorno.cliente.post(
        "/servicios", json={"placa": placa, "tipo_codigo": tipo, "slot": slot}, headers=cabeceras
    )


class TestCatalogos:
    def test_tipos_y_slots_requieren_sesion(self, entorno):
        assert entorno.cliente.get("/tipos").status_code == 401
        assert entorno.cliente.get("/slots").status_code == 401
        assert entorno.cliente.get("/servicios").status_code == 401

    def test_lista_tipos_con_tarifa_y_los_20_slots(self, entorno):
        entorno.crear_usuario(OPERADOR)
        cabeceras = entorno.cabeceras(OPERADOR)
        tipos = entorno.cliente.get("/tipos", headers=cabeceras).json()
        automovil = next(t for t in tipos if t["codigo"] == "AUT")
        assert automovil["prefijo_placa"] == "P"
        assert Decimal(automovil["tarifa_hora"]) == Decimal("15.00")
        slots = entorno.cliente.get("/slots", headers=cabeceras).json()
        assert [s["numero"] for s in slots] == list(range(1, 21))


class TestIngreso:
    def test_registra_un_ingreso(self, entorno):
        entorno.crear_usuario(OPERADOR)
        respuesta = ingresar(entorno, entorno.cabeceras(OPERADOR), placa="p-123abc")
        assert respuesta.status_code == 201, respuesta.text
        cuerpo = respuesta.json()
        assert cuerpo["placa"] == "P-123ABC"
        assert cuerpo["tipo"] == "Automóvil"
        assert cuerpo["slot"] == 1
        assert cuerpo["estado"] == "activo"
        assert cuerpo["total"] is None
        auditoria = entorno.consultar("SELECT accion FROM auditoria")
        assert [fila["accion"] for fila in auditoria] == ["ingreso"]

    def test_rechaza_un_slot_ocupado(self, entorno):
        entorno.crear_usuario(OPERADOR)
        cabeceras = entorno.cabeceras(OPERADOR)
        ingresar(entorno, cabeceras)
        respuesta = ingresar(entorno, cabeceras, placa="P-999XYZ")
        assert respuesta.status_code == 409
        assert respuesta.json()["error"]["detalle"]["motivo"] == "slot_ocupado"

    def test_rechaza_una_placa_ya_estacionada(self, entorno):
        entorno.crear_usuario(OPERADOR)
        cabeceras = entorno.cabeceras(OPERADOR)
        ingresar(entorno, cabeceras)
        respuesta = ingresar(entorno, cabeceras, slot=2)
        assert respuesta.status_code == 409
        assert respuesta.json()["error"]["detalle"] == {"motivo": "placa_activa", "slot": 1}

    def test_rechaza_un_prefijo_que_no_es_del_tipo(self, entorno):
        entorno.crear_usuario(OPERADOR)
        respuesta = ingresar(entorno, entorno.cabeceras(OPERADOR), placa="M-123ABC", tipo="AUT")
        assert respuesta.status_code == 422
        assert respuesta.json()["error"]["detalle"][0]["campo"] == "placa"

    def test_rechaza_slot_inexistente_tipo_inexistente_y_placa_mal_formada(self, entorno):
        entorno.crear_usuario(OPERADOR)
        cabeceras = entorno.cabeceras(OPERADOR)
        assert ingresar(entorno, cabeceras, slot=21).status_code == 422
        assert ingresar(entorno, cabeceras, tipo="XYZ").status_code == 422
        assert ingresar(entorno, cabeceras, placa="P-12ABC").status_code == 422
        assert entorno.consultar("SELECT count(*) AS n FROM servicios")[0]["n"] == 0


class TestEdicion:
    def test_cambia_placa_y_tipo_de_un_servicio_activo(self, entorno):
        entorno.crear_usuario(OPERADOR)
        cabeceras = entorno.cabeceras(OPERADOR)
        servicio = ingresar(entorno, cabeceras).json()
        respuesta = entorno.cliente.patch(
            f"/servicios/{servicio['id']}",
            json={"placa": "M-456DEF", "tipo_codigo": "MOT"},
            headers=cabeceras,
        )
        assert respuesta.status_code == 200, respuesta.text
        assert respuesta.json()["tipo"] == "Moto"
        assert respuesta.json()["slot"] == 1

    def test_no_permite_tomar_la_placa_de_otro_vehiculo(self, entorno):
        entorno.crear_usuario(OPERADOR)
        cabeceras = entorno.cabeceras(OPERADOR)
        ingresar(entorno, cabeceras)
        otro = ingresar(entorno, cabeceras, placa="P-777AAA", slot=2).json()
        respuesta = entorno.cliente.patch(
            f"/servicios/{otro['id']}",
            json={"placa": "P-123ABC", "tipo_codigo": "AUT"},
            headers=cabeceras,
        )
        assert respuesta.status_code == 409


class TestSalida:
    def test_cobra_al_menos_una_hora_y_libera_el_slot(self, entorno):
        entorno.crear_usuario(OPERADOR)
        cabeceras = entorno.cabeceras(OPERADOR)
        servicio = ingresar(entorno, cabeceras).json()
        respuesta = entorno.cliente.post(f"/servicios/{servicio['id']}/salida", headers=cabeceras)
        assert respuesta.status_code == 200, respuesta.text
        cuerpo = respuesta.json()
        assert cuerpo["estado"] == "finalizado"
        assert cuerpo["slot"] is None
        assert cuerpo["horas"] == 1
        assert Decimal(cuerpo["total"]) == Decimal("15.00")
        assert ingresar(entorno, cabeceras, placa="P-222BBB").status_code == 201

    def test_redondea_la_fraccion_hacia_arriba(self, entorno):
        entorno.crear_usuario(OPERADOR)
        cabeceras = entorno.cabeceras(OPERADOR)
        servicio = ingresar(entorno, cabeceras, placa="C-123ABC", tipo="CAM").json()
        entorno.ejecutar(
            "UPDATE servicios SET entrada = now() - interval '2 hours 1 minute' WHERE id = %s",
            (servicio["id"],),
        )
        cuerpo = entorno.cliente.post(
            f"/servicios/{servicio['id']}/salida", headers=cabeceras
        ).json()
        assert cuerpo["horas"] == 3
        assert Decimal(cuerpo["total"]) == Decimal("60.00")

    def test_no_cobra_dos_veces(self, entorno):
        entorno.crear_usuario(OPERADOR)
        cabeceras = entorno.cabeceras(OPERADOR)
        servicio = ingresar(entorno, cabeceras).json()
        entorno.cliente.post(f"/servicios/{servicio['id']}/salida", headers=cabeceras)
        repetida = entorno.cliente.post(f"/servicios/{servicio['id']}/salida", headers=cabeceras)
        assert repetida.status_code == 409
        assert entorno.consultar("SELECT count(*) AS n FROM pagos")[0]["n"] == 1

    def test_salida_de_un_servicio_inexistente(self, entorno):
        entorno.crear_usuario(OPERADOR)
        respuesta = entorno.cliente.post(
            "/servicios/999/salida", headers=entorno.cabeceras(OPERADOR)
        )
        assert respuesta.status_code == 404


class TestListado:
    def test_filtra_por_estado(self, entorno):
        entorno.crear_usuario(OPERADOR)
        cabeceras = entorno.cabeceras(OPERADOR)
        primero = ingresar(entorno, cabeceras).json()
        ingresar(entorno, cabeceras, placa="M-111AAA", tipo="MOT", slot=2)
        entorno.cliente.post(f"/servicios/{primero['id']}/salida", headers=cabeceras)

        activos = entorno.cliente.get("/servicios?estado=activo", headers=cabeceras).json()
        finalizados = entorno.cliente.get(
            "/servicios?estado=finalizado", headers=cabeceras
        ).json()
        assert [s["placa"] for s in activos] == ["M-111AAA"]
        assert [s["placa"] for s in finalizados] == ["P-123ABC"]
        assert len(entorno.cliente.get("/servicios", headers=cabeceras).json()) == 2


class TestCambioPassword:
    def test_cambia_la_contrasena_con_la_actual(self, entorno):
        entorno.crear_usuario(OPERADOR)
        respuesta = entorno.cliente.post(
            "/auth/password",
            json={"password_actual": "Contraseña-segura-1", "password_nueva": "Nueva-clave-99"},
            headers=entorno.cabeceras(OPERADOR),
        )
        assert respuesta.status_code == 204
        assert entorno.token(OPERADOR, "Nueva-clave-99")

    def test_rechaza_una_contrasena_actual_incorrecta(self, entorno):
        entorno.crear_usuario(OPERADOR)
        respuesta = entorno.cliente.post(
            "/auth/password",
            json={"password_actual": "equivocada", "password_nueva": "Nueva-clave-99"},
            headers=entorno.cabeceras(OPERADOR),
        )
        assert respuesta.status_code == 401
        assert entorno.token(OPERADOR)

    def test_requiere_sesion(self, entorno):
        respuesta = entorno.cliente.post(
            "/auth/password", json={"password_actual": "x", "password_nueva": "Nueva-clave-99"}
        )
        assert respuesta.status_code == 401
