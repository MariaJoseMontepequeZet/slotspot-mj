-- 001: reglas de cobro configurables.
--
-- Agrega minutos de gracia, cobro por fraccion, tope diario por tipo de vehiculo y
-- cargo por boleto perdido. Los valores iniciales (sin gracia, fraccion de 60 minutos,
-- sin tope y cargo 0) cobran exactamente igual que antes, asi que nada cambia hasta
-- que un administrador edite las reglas.
--
-- Cada pago guarda las reglas con las que se calculo, de modo que cambiar las reglas
-- no altera los cobros ya hechos.
--
-- La aplica ops/migrar.sh con el usuario dueno de la base, dentro de una transaccion.
-- Necesita la variable de psql :rol con el rol de la API.

-- Total de un servicio segun las reglas. Es inmutable para poder usarla en un CHECK.
CREATE FUNCTION calcular_total(
    minutos integer,
    tarifa numeric,
    gracia integer,
    fraccion integer,
    tope numeric,
    cargo numeric
) RETURNS numeric
LANGUAGE sql IMMUTABLE PARALLEL SAFE
AS $$
    SELECT round(
        CASE
            -- Dentro de la gracia no se cobra el tiempo.
            WHEN gracia > 0 AND minutos <= gracia THEN 0
            ELSE
                -- Con tope, cada dia completo cuesta el tope, o 24 horas de tarifa si es menos.
                CASE WHEN tope IS NULL THEN 0 ELSE LEAST(tope, 24 * tarifa) * (minutos / 1440) END
                + CASE
                    WHEN tope IS NOT NULL AND minutos >= 1440 AND minutos % 1440 = 0 THEN 0
                    -- El resto se cobra por fracciones iniciadas, minimo una, sin pasar del tope.
                    ELSE LEAST(
                        round(
                            GREATEST(
                                1,
                                ceil(
                                    (CASE WHEN tope IS NULL THEN minutos ELSE minutos % 1440 END)::numeric
                                    / fraccion
                                )
                            ) * tarifa * fraccion / 60,
                            2
                        ),
                        tope
                    )
                END
        END + cargo,
        2
    )
$$;

CREATE TABLE configuracion_cobro (
    id integer PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    gracia_minutos integer NOT NULL DEFAULT 0 CHECK (gracia_minutos BETWEEN 0 AND 120),
    fraccion_minutos integer NOT NULL DEFAULT 60 CHECK (fraccion_minutos IN (5, 10, 15, 20, 30, 60)),
    cargo_boleto_perdido numeric(10, 2) NOT NULL DEFAULT 0 CHECK (cargo_boleto_perdido >= 0),
    actualizado_en timestamptz NOT NULL DEFAULT now(),
    actualizado_por bigint REFERENCES usuarios (id)
);

INSERT INTO configuracion_cobro DEFAULT VALUES;

ALTER TABLE tipos_vehiculo
    ADD COLUMN tope_diario numeric(10, 2) CONSTRAINT tipos_vehiculo_tope_diario_check CHECK (tope_diario > 0);

-- Los pagos anteriores se completan con las reglas que estaban vigentes.
ALTER TABLE pagos
    ADD COLUMN minutos integer,
    ADD COLUMN gracia_minutos integer,
    ADD COLUMN fraccion_minutos integer,
    ADD COLUMN tope_diario numeric(10, 2),
    ADD COLUMN cargo_boleto_perdido numeric(10, 2) NOT NULL DEFAULT 0;

-- Si las horas guardadas no coinciden con las fechas del servicio (por ejemplo, un pago
-- cargado a mano), se toman las horas guardadas, que son las que se cobraron.
UPDATE pagos p
SET minutos = CASE
        WHEN GREATEST(1, (m.minutos + 59) / 60) = p.horas THEN m.minutos
        ELSE p.horas * 60
    END,
    gracia_minutos = 0,
    fraccion_minutos = 60
FROM servicios s
CROSS JOIN LATERAL (
    SELECT GREATEST(0, CEIL(EXTRACT(EPOCH FROM (s.salida - s.entrada)) / 60))::integer AS minutos
) m
WHERE s.id = p.servicio_id;

ALTER TABLE pagos
    ALTER COLUMN minutos SET NOT NULL,
    ALTER COLUMN gracia_minutos SET NOT NULL,
    ALTER COLUMN fraccion_minutos SET NOT NULL,
    DROP CONSTRAINT pagos_total_coherente,
    ADD CONSTRAINT pagos_minutos_check CHECK (minutos >= 0),
    ADD CONSTRAINT pagos_gracia_minutos_check CHECK (gracia_minutos >= 0),
    ADD CONSTRAINT pagos_fraccion_minutos_check CHECK (fraccion_minutos IN (5, 10, 15, 20, 30, 60)),
    ADD CONSTRAINT pagos_tope_diario_check CHECK (tope_diario > 0),
    ADD CONSTRAINT pagos_cargo_boleto_perdido_check CHECK (cargo_boleto_perdido >= 0),
    ADD CONSTRAINT pagos_horas_coherentes CHECK (horas = GREATEST(1, (minutos + 59) / 60)),
    ADD CONSTRAINT pagos_total_coherente CHECK (
        total = calcular_total(minutos, tarifa_hora, gracia_minutos, fraccion_minutos, tope_diario, cargo_boleto_perdido)
    );

-- Compatibilidad durante el despliegue: la API anterior sigue atendiendo mientras se
-- construye la nueva, y registra pagos sin minutos ni reglas. Se completan con las reglas
-- de antes (cada hora iniciada), que son las mismas con que esa API calcula el total.
CREATE FUNCTION completar_pago_sin_reglas() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.minutos IS NULL THEN
        SELECT GREATEST(0, CEIL(EXTRACT(EPOCH FROM (salida - entrada)) / 60))::integer
            INTO NEW.minutos
        FROM servicios WHERE id = NEW.servicio_id;
        IF NEW.minutos IS NULL OR GREATEST(1, (NEW.minutos + 59) / 60) <> NEW.horas THEN
            NEW.minutos := NEW.horas * 60;
        END IF;
        NEW.gracia_minutos := COALESCE(NEW.gracia_minutos, 0);
        NEW.fraccion_minutos := COALESCE(NEW.fraccion_minutos, 60);
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER pagos_completar_sin_reglas
    BEFORE INSERT ON pagos
    FOR EACH ROW EXECUTE FUNCTION completar_pago_sin_reglas();

-- El rol de la API puede no existir todavia si la API aun entra con el usuario dueno de la
-- base, que ya tiene todos los permisos. En ese caso crear_rol_app.sh los da al crearlo.
SELECT format('GRANT SELECT, UPDATE ON configuracion_cobro TO %I', :'rol')
WHERE EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'rol') \gexec
