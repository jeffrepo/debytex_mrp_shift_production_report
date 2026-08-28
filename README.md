# Debytex - Reporte de Producción por Turno

Addon para Odoo 18 que consolida la producción de un turno por línea y orden
de fabricación.

## Funcionalidad

- Datos generales: fecha, turno, líder y supervisor.
- Precarga desde `produccion.turno.cierre`, `produccion.rollo.line` y los
  registros de reproceso de `custom_novici`.
- Varias órdenes por centro de trabajo o línea de producción.
- Cálculo de producción neta, pigmento, aditivo, core, playo y resina.
- Distribución del consumo entre uno o varios tipos de resina.
- Reproceso por línea, color y motivo.
- Incidencias operativas con campos específicos por tipo.
- Entrega de turno y PDF en tamaño Carta.
- Seguridad multiempresa y permisos de Fabricación.

## Instalación

1. Copiar `debytex_mrp_shift_production_report` al `addons_path`.
2. Actualizar la lista de aplicaciones.
3. Instalar **Debytex - Reporte de Producción por Turno**.

El módulo depende de `custom_novici`, `mrp`, `mrp_workorder` y `mail`.

## Uso

Abra **Fabricación > Informes > Producción por turno**. Cree un registro,
seleccione la fecha y el turno, y pulse **Cargar datos de Odoo**. Los datos
precargados pueden complementarse mientras el reporte esté en borrador.

Los pesos reales de core y playo capturados en kilogramos tienen prioridad.
Cuando no existen, el reporte puede usar los factores configurados dentro de
cada captura.
