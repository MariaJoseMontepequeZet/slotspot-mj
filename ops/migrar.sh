#!/usr/bin/env bash
set -euo pipefail

# Aplica las migraciones pendientes de db/migraciones sobre la base del contenedor.
# Uso: bash ops/migrar.sh
# Es seguro repetirlo: cada migracion se aplica una sola vez, en su propia transaccion,
# con el usuario dueno de la base (POSTGRES_USER) y nunca con el rol de la API.
# Si una migracion falla, se deshace completa y el script termina con error.

export PATH="${PATH:-/usr/bin:/bin}:/usr/local/bin:/usr/bin:/bin"

raiz="$(cd "$(dirname "$0")/.." && pwd)"
contenedor="${DB_CONTENEDOR:-slotspot-db}"
export APP_DB_USER="${APP_DB_USER:-slotspot_app}"

case "$APP_DB_USER" in
    '' | [!a-z]* | *[!a-z0-9_]*)
        echo "APP_DB_USER solo admite minusculas, numeros y guion bajo, y empieza con una letra" >&2
        exit 1
        ;;
esac

psql_dueno() {
    docker exec -i -e APP_DB_USER "$contenedor" sh -c \
        'psql -v ON_ERROR_STOP=1 -q -At -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v "rol=$APP_DB_USER" "$@"' psql "$@"
}

psql_dueno <<'SQL'
SET client_min_messages = warning;
CREATE TABLE IF NOT EXISTS migraciones (
    version text PRIMARY KEY CHECK (version ~ '^[0-9]{3}_[a-z0-9_]+$'),
    aplicada_en timestamptz NOT NULL DEFAULT now()
);
SQL

aplicadas="$(echo "SELECT version FROM migraciones ORDER BY version" | psql_dueno)"

pendientes=0
for archivo in "$raiz"/db/migraciones/[0-9][0-9][0-9]_*.sql; do
    [ -e "$archivo" ] || continue
    version="$(basename "$archivo" .sql)"
    case "$version" in
        [0-9][0-9][0-9]_*[!a-z0-9_]*)
            echo "Nombre de migracion no valido: $version" >&2
            exit 1
            ;;
    esac
    if printf '%s\n' "$aplicadas" | grep -qx "$version"; then
        continue
    fi
    echo "Aplicando $version"
    {
        cat "$archivo"
        printf "\nINSERT INTO migraciones (version) VALUES ('%s');\n" "$version"
    } | psql_dueno -1
    pendientes=$((pendientes + 1))
done

echo "Migraciones listas en el contenedor $contenedor ($pendientes nuevas)"
