#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

base="slotspot_prueba_$$"
vieja="slotspot_prueba_mig_$$"
sinrol="slotspot_prueba_sinrol_$$"
rol="slotspot_app_prueba_$$"
psql -v ON_ERROR_STOP=1 -q -d postgres -c "CREATE DATABASE ${base}"
psql -v ON_ERROR_STOP=1 -q -d postgres -c "CREATE DATABASE ${vieja}"
trap 'psql -q -d postgres -c "DROP DATABASE IF EXISTS ${base} WITH (FORCE)"; psql -q -d postgres -c "DROP DATABASE IF EXISTS ${vieja} WITH (FORCE)"; psql -q -d postgres -c "DROP DATABASE IF EXISTS ${sinrol} WITH (FORCE)"; psql -q -d postgres -c "DROP ROLE IF EXISTS ${rol}"' EXIT

psql -v ON_ERROR_STOP=1 -q -d "$base" -f schema.sql -f seed.sql
psql -v ON_ERROR_STOP=1 -q -d "$base" -f tests/restricciones.sql
psql -v ON_ERROR_STOP=1 -q -d "$base" -v "rol=${rol}" -v "clave=clave-de-prueba" -f roles.sql
psql -v ON_ERROR_STOP=1 -q -d "$base" -v "rol=${rol}" -f tests/permisos.sql

# Una base con el esquema anterior y pagos ya hechos debe quedar, tras las migraciones,
# igual que una base nueva creada con schema.sql, y sus pagos deben seguir siendo validos.
psql -v ON_ERROR_STOP=1 -q -d "$vieja" -f tests/esquema_v0.sql -f seed.sql -f tests/datos_v0.sql
psql -v ON_ERROR_STOP=1 -q -d "$vieja" -c "CREATE TABLE migraciones (version text PRIMARY KEY CHECK (version ~ '^[0-9]{3}_[a-z0-9_]+\$'), aplicada_en timestamptz NOT NULL DEFAULT now())"
for archivo in migraciones/[0-9][0-9][0-9]_*.sql; do
    version="$(basename "$archivo" .sql)"
    {
        cat "$archivo"
        printf "\nINSERT INTO migraciones (version) VALUES ('%s');\n" "$version"
    } | psql -1 -v ON_ERROR_STOP=1 -q -d "$vieja" -v "rol=${rol}"
done
echo "OK    las migraciones se aplican sobre una base con datos"

# En un servidor donde la API todavia entra con el usuario dueno, el rol de la API no existe.
psql -v ON_ERROR_STOP=1 -q -d postgres -c "CREATE DATABASE ${sinrol}"
psql -v ON_ERROR_STOP=1 -q -d "$sinrol" -f tests/esquema_v0.sql -f seed.sql -f tests/datos_v0.sql
for archivo in migraciones/[0-9][0-9][0-9]_*.sql; do
    psql -1 -v ON_ERROR_STOP=1 -q -d "$sinrol" -v "rol=${rol}_no_existe" -f "$archivo"
done
echo "OK    las migraciones se aplican aunque el rol de la API no exista"

estructura() {
    pg_dump --schema-only --no-owner --no-privileges "$1" \
        | grep -v -e '^--' -e '^SET ' -e '^SELECT pg_catalog' -e '^\\restrict' -e '^\\unrestrict' \
        | sed '/^$/d'
}
if ! diff <(estructura "$base") <(estructura "$vieja"); then
    echo "FALLO la base migrada no quedo igual que schema.sql" >&2
    exit 1
fi
echo "OK    la base migrada queda igual que schema.sql"

[ "$(psql -At -d "$vieja" -c "SELECT string_agg(version, ',' ORDER BY version) FROM migraciones")" \
    = "$(psql -At -d "$base" -c "SELECT string_agg(version, ',' ORDER BY version) FROM migraciones")" ] \
    || { echo "FALLO schema.sql no registra las mismas migraciones" >&2; exit 1; }
echo "OK    schema.sql registra todas las migraciones"

[ "$(psql -At -d "$vieja" -c "SELECT string_agg(horas || ':' || total, ',' ORDER BY servicio_id) FROM pagos")" = "4:60.00,1:5.00,2:4.00,3:45.00" ] \
    || { echo "FALLO los pagos anteriores cambiaron con la migracion" >&2; exit 1; }
[ "$(psql -At -d "$vieja" -c "SELECT string_agg(minutos::text, ',' ORDER BY servicio_id) FROM pagos")" = "186,1,120,180" ] \
    || { echo "FALLO los minutos de los pagos anteriores no se completaron bien" >&2; exit 1; }
echo "OK    los pagos anteriores conservan sus horas y totales"

# La API anterior sigue registrando pagos mientras se despliega la nueva.
psql -v ON_ERROR_STOP=1 -q -d "$vieja" <<'SQL'
INSERT INTO servicios (placa, tipo_id, slot_numero, registrado_por, estado, entrada, salida)
SELECT 'P-555EEE', id, 5, (SELECT min(id) FROM usuarios), 'finalizado',
       timestamptz '2026-01-03 10:00:00-06', timestamptz '2026-01-03 11:10:00-06'
FROM tipos_vehiculo WHERE codigo = 'AUT';
INSERT INTO pagos (servicio_id, horas, tarifa_hora, total, registrado_por)
SELECT s.id, 2, t.tarifa_hora, round(2 * t.tarifa_hora, 2), s.registrado_por
FROM servicios s JOIN tipos_vehiculo t ON t.id = s.tipo_id
WHERE s.placa = 'P-555EEE';
SQL
[ "$(psql -At -d "$vieja" -c "SELECT minutos || ':' || horas || ':' || total FROM pagos ORDER BY servicio_id DESC LIMIT 1")" = "70:2:30.00" ] \
    || { echo "FALLO la API anterior no puede registrar pagos despues de migrar" >&2; exit 1; }
echo "OK    la API anterior puede seguir cobrando mientras se despliega la nueva"
