#!/usr/bin/env bash
set -euo pipefail

# Requiere un contenedor PostgreSQL real (DB_CONTENEDOR, por defecto slotspot-db) ya listo y vacio.
# Simula el servidor de hoy: esquema anterior, rol de la API y pagos hechos; luego migra.

raiz="$(cd "$(dirname "$0")/../.." && pwd)"
contenedor="${DB_CONTENEDOR:-slotspot-db}"
export DB_CONTENEDOR="$contenedor"
export APP_DB_USER="slotspot_app"

ok() { echo "OK    $1"; }

fallar() {
    echo "FALLO $1" >&2
    exit 1
}

admin() { docker exec -i "$contenedor" sh -c 'psql -v ON_ERROR_STOP=1 -q -At -U "$POSTGRES_USER" -d "$POSTGRES_DB"'; }

admin < "$raiz/db/tests/esquema_v0.sql"
admin < "$raiz/db/seed.sql"
admin < "$raiz/db/tests/datos_v0.sql"
# En el servidor el rol de la API ya existe, creado con los permisos de la version anterior.
echo "CREATE ROLE slotspot_app LOGIN; GRANT SELECT, INSERT ON pagos TO slotspot_app;" | admin

bash "$raiz/ops/migrar.sh" > /dev/null
ok "migra una base con el esquema anterior"

[ "$(echo "SELECT string_agg(version, ',') FROM migraciones" | admin)" = "001_reglas_cobro" ] || fallar "no registro la migracion"
ok "registra la migracion aplicada"

salida="$(bash "$raiz/ops/migrar.sh")"
case "$salida" in *"(0 nuevas)"*) ;; *) fallar "repitio una migracion: $salida" ;; esac
ok "se puede repetir sin aplicar dos veces"

[ "$(echo "SELECT string_agg(horas || ':' || total, ',' ORDER BY servicio_id) FROM pagos" | admin)" = "4:60.00,1:5.00,2:4.00,3:45.00" ] \
    || fallar "los pagos anteriores cambiaron"
ok "los pagos anteriores conservan sus totales"

[ "$(echo "SELECT has_table_privilege('slotspot_app', 'configuracion_cobro', 'UPDATE')" | admin)" = "t" ] \
    || fallar "el rol de la API no puede cambiar las reglas"
ok "el rol de la API puede cambiar las reglas de cobro"
