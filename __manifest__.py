{
    "name": "Debytex - Reporte de Producción por Turno",
    "version": "18.0.1.0.1",
    "category": "Manufacturing/Reporting",
    "summary": "Producción, reproceso e incidencias consolidadas por turno y línea",
    "description": """
        Registra el reporte operativo de producción de cada turno, precarga
        cierres y rollos desde la operación de Debytex, calcula resina,
        pigmento, aditivo, core y playo, y genera un PDF corporativo.
    """,
    "author": "Debytex",
    "website": "https://github.com/jeffrepo/debytex_mrp_shift_production_report",
    "license": "LGPL-3",
    "depends": [
        "custom_novici",
        "mail",
        "mrp",
        "mrp_workorder",
    ],
    "data": [
        "security/shift_report_security.xml",
        "security/ir.model.access.csv",
        "data/ir_sequence_data.xml",
        "views/shift_report_views.xml",
        "report/shift_report_actions.xml",
        "report/shift_report_templates.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": False,
}
