-- Pagos hechos con el esquema anterior, para probar que la migracion los conserva.
\set ON_ERROR_STOP on

INSERT INTO usuarios (nombre, email, password_hash, rol_id)
SELECT 'Prueba', 'prueba@slotspotmj.com', 'hash', id FROM roles WHERE nombre = 'admin';

INSERT INTO servicios (placa, tipo_id, slot_numero, registrado_por, estado, entrada, salida)
SELECT v.placa, t.id, v.slot, (SELECT min(id) FROM usuarios), 'finalizado',
       timestamptz '2026-01-01 10:00:00-06', timestamptz '2026-01-01 10:00:00-06' + v.estancia
FROM (VALUES
    ('P-111AAA', 'AUT', 1, interval '3 hours 5 minutes 7 seconds'),
    ('M-222BBB', 'MOT', 2, interval '20 seconds'),
    ('B-333CCC', 'BIC', 3, interval '2 hours')
) AS v (placa, codigo, slot, estancia)
JOIN tipos_vehiculo t ON t.codigo = v.codigo;

INSERT INTO pagos (servicio_id, horas, tarifa_hora, total, registrado_por)
SELECT s.id, h.horas, t.tarifa_hora, round(h.horas * t.tarifa_hora, 2), s.registrado_por
FROM servicios s
JOIN tipos_vehiculo t ON t.id = s.tipo_id
CROSS JOIN LATERAL (
    SELECT GREATEST(1, CEIL(EXTRACT(EPOCH FROM (s.salida - s.entrada)) / 3600))::integer AS horas
) h;

-- Un pago cargado a mano cuyas horas no cuadran con las fechas del servicio.
INSERT INTO servicios (placa, tipo_id, slot_numero, registrado_por, estado, entrada, salida)
SELECT 'P-444DDD', id, 4, (SELECT min(id) FROM usuarios), 'finalizado',
       timestamptz '2026-01-02 10:00:00-06', timestamptz '2026-01-02 10:30:00-06'
FROM tipos_vehiculo WHERE codigo = 'AUT';

INSERT INTO pagos (servicio_id, horas, tarifa_hora, total, registrado_por)
SELECT s.id, 3, t.tarifa_hora, round(3 * t.tarifa_hora, 2), s.registrado_por
FROM servicios s JOIN tipos_vehiculo t ON t.id = s.tipo_id
WHERE s.placa = 'P-444DDD';
