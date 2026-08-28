import re
import unicodedata
from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError

from ..services.calculations import compute_production_line, compute_reprocess_line


SHIFT_SELECTION = [
    ("morning", "Matutino"),
    ("evening", "Vespertino"),
    ("night", "Nocturno"),
]

COLOR_PERCENTAGES = {
    "blanco": 1.0,
    "negro": 2.8,
    "rosa pastel": 1.0,
    "azul marino": 2.0,
    "azul rey": 2.0,
    "azul bb": 1.0,
    "azul juguete": 1.5,
    "amarillo": 1.5,
    "azul quirurgico": 1.0,
    "beige": 1.0,
    "marfil / hueso": 1.0,
    "gris claro": 1.0,
    "gris raton": 1.5,
    "lila": 1.0,
    "morado": 1.5,
    "violeta": 1.5,
    "naranja": 1.5,
    "rojo": 2.0,
    "verde limon": 1.5,
    "verde oscuro": 2.0,
    "verde jade": 1.5,
    "chocolate": 2.0,
    "fucsia": 1.5,
    "cafe": 2.0,
}

INCIDENT_TYPES = [
    ("excess", "Excedentes"),
    ("reprocess", "Reproceso generado"),
    ("odoo_pending", "Registro pendiente en Odoo"),
    ("waste", "Merma"),
    ("label_error", "Error de etiquetado"),
    ("wrong_cut", "Corte incorrecto"),
    ("shortage", "Faltante"),
    ("quality", "Calidad"),
    ("maintenance", "Equipo / mantenimiento"),
    ("raw_material", "Materia prima"),
    ("safety", "Seguridad"),
    ("inventory", "Inventario"),
    ("other", "Otro"),
]

REPROCESS_REASONS = [
    ("normal_trim", "Ajuste normal / orillas"),
    ("startup", "Arranque o purga"),
    ("wrong_cut", "Error de corte"),
    ("quality", "Calidad fuera de especificación"),
    ("contamination", "Contaminación"),
    ("change", "Cambio de color / medida"),
    ("electrical", "Falla eléctrica"),
    ("mechanical", "Falla mecánica"),
    ("other", "Otro"),
]


def _normalize(value):
    normalized = unicodedata.normalize("NFKD", str(value or ""))
    return "".join(
        character for character in normalized if not unicodedata.combining(character)
    ).lower().strip()


def _to_number(value):
    match = re.search(r"-?\d+(?:[.,]\d+)?", str(value or ""))
    return float(match.group(0).replace(",", ".")) if match else 0.0


def _color_percentage(value):
    normalized = re.sub(r"\s*/\s*", " / ", _normalize(value))
    normalized = re.sub(r"\s+", " ", normalized)
    return COLOR_PERCENTAGES.get(normalized, 0.0)


class DebytexMrpShiftReport(models.Model):
    _name = "debytex.mrp.shift.report"
    _description = "Reporte de Producción por Turno"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "report_date desc, shift, id desc"

    name = fields.Char(
        string="Referencia",
        required=True,
        readonly=True,
        copy=False,
        default=lambda self: _("Nuevo"),
        tracking=True,
    )
    report_date = fields.Date(
        string="Fecha",
        required=True,
        default=fields.Date.context_today,
        tracking=True,
    )
    shift = fields.Selection(
        selection=SHIFT_SELECTION,
        string="Turno",
        required=True,
        default="morning",
        tracking=True,
    )
    state = fields.Selection(
        selection=[("draft", "Borrador"), ("confirmed", "Confirmado")],
        string="Estado",
        required=True,
        readonly=True,
        copy=False,
        default="draft",
        tracking=True,
    )
    leader_id = fields.Many2one(
        "res.users", string="Líder de turno", required=True, tracking=True
    )
    supervisor_id = fields.Many2one(
        "res.users", string="Supervisor", required=True, tracking=True
    )
    prepared_by_id = fields.Many2one(
        "res.users",
        string="Elaboró",
        required=True,
        readonly=True,
        default=lambda self: self.env.user,
    )
    company_id = fields.Many2one(
        "res.company",
        string="Compañía",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    confirmed_at = fields.Datetime(string="Confirmado el", readonly=True, copy=False)

    include_incidents = fields.Boolean(string="Incluir incidencias en PDF")
    include_handover = fields.Boolean(string="Incluir entrega de turno en PDF")
    show_core = fields.Boolean(string="Mostrar core en PDF")
    show_stretch_wrap = fields.Boolean(string="Mostrar playo en PDF")
    handover_notes = fields.Text(string="Entrega de turno")

    core_kg_per_linear_meter = fields.Float(
        string="Core: kg por metro lineal",
        digits=(16, 6),
        help=(
            "Factor usado cuando una orden incluye core y no se capturó un peso "
            "real. Fórmula: ancho en metros × factor × rollos."
        ),
    )
    stretch_wrap_kg_per_roll = fields.Float(
        string="Playo: kg por rollo",
        digits=(16, 6),
        help=(
            "Factor usado cuando una orden incluye playo y no se capturó un peso "
            "real."
        ),
    )

    order_line_ids = fields.One2many(
        "debytex.mrp.shift.report.line",
        "report_id",
        string="Producción por línea",
        copy=True,
    )
    reprocess_line_ids = fields.One2many(
        "debytex.mrp.shift.report.reprocess",
        "report_id",
        string="Reproceso",
        copy=True,
    )
    incident_ids = fields.One2many(
        "debytex.mrp.shift.report.incident",
        "report_id",
        string="Incidencias",
        copy=True,
    )

    total_gross_kg = fields.Float(
        string="Producción Odoo (kg)", compute="_compute_totals", store=True
    )
    total_production_kg = fields.Float(
        string="Producción (kg)", compute="_compute_totals", store=True
    )
    total_reprocess_kg = fields.Float(
        string="Reproceso (kg)", compute="_compute_totals", store=True
    )
    total_production_with_reprocess_kg = fields.Float(
        string="Producción total (kg)", compute="_compute_totals", store=True
    )
    total_pigment_kg = fields.Float(
        string="Pigmento total (kg)", compute="_compute_totals", store=True
    )
    total_additive_kg = fields.Float(
        string="Aditivo total (kg)", compute="_compute_totals", store=True
    )
    total_core_kg = fields.Float(
        string="Core total (kg)", compute="_compute_totals", store=True
    )
    total_stretch_wrap_kg = fields.Float(
        string="Playo total (kg)", compute="_compute_totals", store=True
    )
    total_resin_kg = fields.Float(
        string="Resina total (kg)", compute="_compute_totals", store=True
    )
    workcenter_count = fields.Integer(
        string="Líneas", compute="_compute_totals", store=True
    )
    order_count = fields.Integer(
        string="Órdenes", compute="_compute_totals", store=True
    )
    incident_count = fields.Integer(
        string="Incidencias", compute="_compute_totals", store=True
    )

    @api.depends(
        "order_line_ids.workcenter_id",
        "order_line_ids.gross_production_kg",
        "order_line_ids.production_kg",
        "order_line_ids.pigment_kg",
        "order_line_ids.additive_kg",
        "order_line_ids.core_kg",
        "order_line_ids.stretch_wrap_kg",
        "order_line_ids.resin_kg",
        "reprocess_line_ids.quantity_kg",
        "reprocess_line_ids.pigment_kg",
        "reprocess_line_ids.resin_kg",
        "incident_ids",
    )
    def _compute_totals(self):
        for report in self:
            orders = report.order_line_ids
            reprocess = report.reprocess_line_ids
            report.total_gross_kg = sum(orders.mapped("gross_production_kg"))
            report.total_production_kg = sum(orders.mapped("production_kg"))
            report.total_reprocess_kg = sum(reprocess.mapped("quantity_kg"))
            report.total_production_with_reprocess_kg = (
                report.total_production_kg + report.total_reprocess_kg
            )
            report.total_pigment_kg = sum(orders.mapped("pigment_kg")) + sum(
                reprocess.mapped("pigment_kg")
            )
            report.total_additive_kg = sum(orders.mapped("additive_kg"))
            report.total_core_kg = sum(orders.mapped("core_kg"))
            report.total_stretch_wrap_kg = sum(orders.mapped("stretch_wrap_kg"))
            report.total_resin_kg = sum(orders.mapped("resin_kg")) + sum(
                reprocess.mapped("resin_kg")
            )
            report.workcenter_count = len(orders.mapped("workcenter_id"))
            report.order_count = len(orders)
            report.incident_count = len(report.incident_ids)

    @api.model_create_multi
    def create(self, vals_list):
        for values in vals_list:
            if values.get("name", _("Nuevo")) == _("Nuevo"):
                values["name"] = self.env["ir.sequence"].next_by_code(
                    "debytex.mrp.shift.report"
                ) or _("Nuevo")
        return super().create(vals_list)

    def copy_data(self, default=None):
        default = dict(default or {})
        default.update({"name": _("Nuevo"), "state": "draft", "confirmed_at": False})
        return super().copy_data(default)

    @api.constrains("core_kg_per_linear_meter", "stretch_wrap_kg_per_roll")
    def _check_factors(self):
        for report in self:
            if (
                report.core_kg_per_linear_meter < 0
                or report.stretch_wrap_kg_per_roll < 0
            ):
                raise ValidationError(_("Los factores de empaque no pueden ser negativos."))

    def _validate_resin_allocations(self):
        for report in self:
            for line in report.order_line_ids:
                if line.resin_allocation_ids:
                    total = sum(line.resin_allocation_ids.mapped("percentage"))
                    if abs(total - 100.0) > 0.01:
                        raise ValidationError(
                            _(
                                "La distribución de resina de %s debe sumar 100%%; "
                                "actualmente suma %.2f%%."
                            )
                            % (line.display_name, total)
                        )
            for line in report.reprocess_line_ids:
                if line.resin_allocation_ids:
                    total = sum(line.resin_allocation_ids.mapped("percentage"))
                    if abs(total - 100.0) > 0.01:
                        raise ValidationError(
                            _(
                                "La distribución de resina del reproceso %s debe "
                                "sumar 100%%; actualmente suma %.2f%%."
                            )
                            % (line.display_name, total)
                        )

    def action_confirm(self):
        for report in self:
            if not report.order_line_ids:
                raise UserError(_("Agregue al menos una orden de producción."))
            report._validate_resin_allocations()
            report.write(
                {"state": "confirmed", "confirmed_at": fields.Datetime.now()}
            )
        return True

    def action_set_draft(self):
        self.write({"state": "draft"})
        return True

    def action_print_report(self):
        self.ensure_one()
        if not self.order_line_ids:
            raise UserError(_("Agregue al menos una orden de producción."))
        self._validate_resin_allocations()
        return self.env.ref(
            "debytex_mrp_shift_production_report.action_report_mrp_shift_production"
        ).report_action(self)

    def _shift_utc_bounds(self):
        self.ensure_one()
        local_tz = pytz.timezone(self.env.user.tz or "America/Guatemala")
        start_times = {
            "morning": time(6, 0),
            "evening": time(14, 0),
            "night": time(22, 0),
        }
        local_start = local_tz.localize(
            datetime.combine(self.report_date, start_times[self.shift])
        )
        local_end = local_start + timedelta(hours=8)
        return (
            local_start.astimezone(pytz.UTC).replace(tzinfo=None),
            local_end.astimezone(pytz.UTC).replace(tzinfo=None),
        )

    def action_load_from_odoo(self):
        self.ensure_one()
        if self.state != "draft":
            raise UserError(_("Regrese el reporte a borrador para actualizarlo."))
        start_utc, end_utc = self._shift_utc_bounds()
        closures = self.env["produccion.turno.cierre"].search(
            [
                ("fecha_inicio", ">=", start_utc),
                ("fecha_inicio", "<", end_utc),
                ("production_id.company_id", "=", self.company_id.id),
            ],
            order="fecha_inicio, id",
        )
        if not closures:
            raise UserError(
                _(
                    "No se encontraron cierres iniciados en el turno seleccionado. "
                    "Puede agregar las órdenes manualmente o revisar fecha y turno."
                )
            )

        order_model = self.env["debytex.mrp.shift.report.line"]
        existing_orders = {
            line.turn_closure_id.id: line
            for line in self.order_line_ids
            if line.turn_closure_id
        }
        loaded_orders = self.env["debytex.mrp.shift.report.line"]
        for closure in closures:
            values = order_model._values_from_closure(closure)
            if not values.get("workcenter_id"):
                raise UserError(
                    _(
                        "La orden %(production)s del cierre %(closure)s no tiene "
                        "línea de producción asignada."
                    )
                    % {
                        "production": closure.production_id.display_name,
                        "closure": closure.display_name,
                    }
                )
            order_line = existing_orders.get(closure.id)
            if order_line:
                order_line.write(values)
            else:
                values["report_id"] = self.id
                order_line = order_model.create(values)
            loaded_orders |= order_line
            order_line._load_resin_allocations_from_closure()

        reprocess_model = self.env["debytex.mrp.shift.report.reprocess"]
        existing_reprocess = {
            line.source_reprocess_id.id: line
            for line in self.reprocess_line_ids
            if line.source_reprocess_id
        }
        for closure in closures:
            for source in closure.reproceso_ids:
                values = reprocess_model._values_from_source(source, closure)
                line = existing_reprocess.get(source.id)
                if line:
                    line.write(values)
                else:
                    values["report_id"] = self.id
                    reprocess_model.create(values)

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Datos actualizados"),
                "message": _(
                    "Se cargaron %(closures)s cierres y %(orders)s órdenes del turno."
                )
                % {"closures": len(closures), "orders": len(loaded_orders)},
                "type": "success",
                "sticky": False,
            },
        }

    def _report_sections(self):
        self.ensure_one()
        workcenters = (
            self.order_line_ids.mapped("workcenter_id")
            | self.reprocess_line_ids.mapped("workcenter_id")
        ).sorted(
            key=lambda workcenter: (workcenter.name or "", workcenter.id)
        )
        return [
            {
                "workcenter": workcenter,
                "orders": self.order_line_ids.filtered(
                    lambda line, wc=workcenter: line.workcenter_id == wc
                ),
                "reprocess": self.reprocess_line_ids.filtered(
                    lambda line, wc=workcenter: line.workcenter_id == wc
                ),
            }
            for workcenter in workcenters
        ]


class DebytexMrpShiftReportLine(models.Model):
    _name = "debytex.mrp.shift.report.line"
    _description = "Orden del Reporte de Producción por Turno"
    _order = "sequence, workcenter_id, id"
    _rec_name = "production_id"

    _sql_constraints = [
        (
            "report_closure_unique",
            "unique(report_id, turn_closure_id)",
            "El cierre de turno ya está incluido en este reporte.",
        ),
    ]

    report_id = fields.Many2one(
        "debytex.mrp.shift.report",
        string="Reporte",
        required=True,
        ondelete="cascade",
        index=True,
    )
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one(related="report_id.company_id", store=True, index=True)
    workcenter_id = fields.Many2one(
        "mrp.workcenter",
        string="Línea de producción",
        required=True,
        ondelete="restrict",
        check_company=True,
    )
    production_id = fields.Many2one(
        "mrp.production",
        string="Orden de fabricación",
        ondelete="set null",
        check_company=True,
    )
    turn_closure_id = fields.Many2one(
        "produccion.turno.cierre",
        string="Cierre de turno",
        ondelete="set null",
    )
    partner_id = fields.Many2one("res.partner", string="Cliente", ondelete="set null")
    product_id = fields.Many2one(
        "product.product", string="Producto", ondelete="set null", check_company=True
    )
    product_description = fields.Char(string="Descripción del producto")
    grammage = fields.Float(string="Gramaje (g/m²)")
    width_cm = fields.Float(string="Ancho (cm)")
    roll_length_m = fields.Float(string="Longitud (m)")
    roll_count = fields.Float(string="Rollos producidos", digits=(16, 0))
    color_name = fields.Char(string="Color")
    pigment_percentage = fields.Float(string="Pigmento (%)")
    additive_enabled = fields.Boolean(string="Incluye aditivo")
    additive_percentage = fields.Float(string="Aditivo (%)")
    core_enabled = fields.Boolean(string="Incluye core")
    core_kg_manual = fields.Float(
        string="Core real (kg)",
        help="Si se deja en cero se usa el factor configurado en el reporte.",
    )
    stretch_wrap_enabled = fields.Boolean(string="Incluye playo")
    stretch_wrap_kg_manual = fields.Float(
        string="Playo real (kg)",
        help="Si se deja en cero se usa el factor configurado en el reporte.",
    )
    gross_production_kg = fields.Float(string="Producción Odoo (kg)")
    production_kg = fields.Float(
        string="Producción (kg)", compute="_compute_results", store=True
    )
    pigment_kg = fields.Float(
        string="Pigmento (kg)", compute="_compute_results", store=True
    )
    additive_kg = fields.Float(
        string="Aditivo (kg)", compute="_compute_results", store=True
    )
    core_kg = fields.Float(string="Core (kg)", compute="_compute_results", store=True)
    stretch_wrap_kg = fields.Float(
        string="Playo (kg)", compute="_compute_results", store=True
    )
    resin_kg = fields.Float(
        string="Resina (kg)", compute="_compute_results", store=True
    )
    resin_allocation_ids = fields.One2many(
        "debytex.mrp.shift.report.resin.allocation",
        "order_line_id",
        string="Resina utilizada",
        copy=True,
    )

    @api.depends(
        "gross_production_kg",
        "width_cm",
        "roll_count",
        "pigment_percentage",
        "additive_enabled",
        "additive_percentage",
        "core_enabled",
        "core_kg_manual",
        "stretch_wrap_enabled",
        "stretch_wrap_kg_manual",
        "report_id.core_kg_per_linear_meter",
        "report_id.stretch_wrap_kg_per_roll",
    )
    def _compute_results(self):
        for line in self:
            values = compute_production_line(
                gross_kg=line.gross_production_kg,
                width_cm=line.width_cm,
                rolls=line.roll_count,
                pigment_percentage=line.pigment_percentage,
                additive_enabled=line.additive_enabled,
                additive_percentage=line.additive_percentage,
                core_enabled=line.core_enabled,
                core_kg_per_linear_meter=line.report_id.core_kg_per_linear_meter,
                core_kg_manual=line.core_kg_manual,
                stretch_wrap_enabled=line.stretch_wrap_enabled,
                stretch_wrap_kg_per_roll=line.report_id.stretch_wrap_kg_per_roll,
                stretch_wrap_kg_manual=line.stretch_wrap_kg_manual,
            )
            line.production_kg = values["textile_kg"]
            line.pigment_kg = values["pigment_kg"]
            line.additive_kg = values["additive_kg"]
            line.core_kg = values["core_kg"]
            line.stretch_wrap_kg = values["stretch_wrap_kg"]
            line.resin_kg = values["resin_kg"]

    @api.constrains(
        "gross_production_kg",
        "width_cm",
        "roll_length_m",
        "roll_count",
        "pigment_percentage",
        "additive_percentage",
        "core_kg_manual",
        "stretch_wrap_kg_manual",
    )
    def _check_values(self):
        for line in self:
            numeric_values = (
                line.gross_production_kg,
                line.width_cm,
                line.roll_length_m,
                line.roll_count,
                line.pigment_percentage,
                line.additive_percentage,
                line.core_kg_manual,
                line.stretch_wrap_kg_manual,
            )
            if any(value < 0 for value in numeric_values):
                raise ValidationError(_("Las cantidades y porcentajes no pueden ser negativos."))
            additive = line.additive_percentage if line.additive_enabled else 0.0
            if line.pigment_percentage + additive > 100.0:
                raise ValidationError(
                    _("La suma de pigmento y aditivo no puede superar 100%.")
                )

    @api.onchange("production_id")
    def _onchange_production_id(self):
        if not self.production_id:
            return
        values = self._values_from_production(self.production_id)
        for field_name, value in values.items():
            if field_name in self._fields:
                setattr(self, field_name, value)

    @api.onchange("turn_closure_id")
    def _onchange_turn_closure_id(self):
        if not self.turn_closure_id:
            return
        values = self._values_from_closure(self.turn_closure_id)
        for field_name, value in values.items():
            if field_name in self._fields:
                setattr(self, field_name, value)

    @api.onchange("color_name")
    def _onchange_color_name(self):
        if self.color_name and not self.pigment_percentage:
            self.pigment_percentage = _color_percentage(self.color_name)

    @api.model
    def _values_from_closure(self, closure):
        values = self._values_from_production(closure.production_id)
        values.update(
            {
                "turn_closure_id": closure.id,
                "gross_production_kg": closure.peso_total_kg or 0.0,
                "roll_count": closure.total_rollos_turno or 0.0,
            }
        )
        material_values = self._packaging_consumption_values(closure)
        values.update(material_values)
        return values

    @api.model
    def _values_from_production(self, production):
        product = production.product_id
        snapshot = self._product_snapshot_values(product)
        workcenter = False
        if "workcenter_id" in production._fields and production.workcenter_id:
            workcenter = production.workcenter_id
        elif production.workorder_ids:
            workorder = production.workorder_ids.filtered(
                lambda order: order.state not in ("done", "cancel")
            )[:1] or production.workorder_ids[:1]
            workcenter = workorder.workcenter_id

        partner = False
        if "sale_order_id" in production._fields and production.sale_order_id:
            partner = production.sale_order_id.partner_id
        elif production.origin and "sale.order" in self.env.registry:
            sale_order = self.env["sale.order"].search(
                [("name", "=", production.origin.split(",")[0].strip())], limit=1
            )
            partner = sale_order.partner_id

        values = {
            "production_id": production.id,
            "workcenter_id": workcenter.id if workcenter else False,
            "partner_id": partner.id if partner else False,
            "product_id": product.id,
            "product_description": product.display_name,
        }
        values.update(snapshot)
        if (
            "line_report_target_grammage" in production._fields
            and production.line_report_target_grammage
        ):
            values["grammage"] = production.line_report_target_grammage
        if "line_report_additive_percentage" in production._fields:
            additive_percentage = production.line_report_additive_percentage or 0.0
            values.update(
                {
                    "additive_enabled": bool(additive_percentage),
                    "additive_percentage": additive_percentage,
                }
            )
        return values

    @api.model
    def _product_snapshot_values(self, product):
        attributes = {}
        for value in product.product_template_attribute_value_ids:
            attributes[_normalize(value.attribute_id.name)] = value.name or ""
        template = product.product_tmpl_id
        grammage = _to_number(
            self._first_scalar(template, ("gramaje", "x_gramaje"))
            or attributes.get("gramaje")
            or attributes.get("peso")
        )
        width = _to_number(
            self._first_scalar(template, ("ancho", "x_ancho"))
            or attributes.get("ancho")
        )
        length = _to_number(
            self._first_scalar(
                template,
                ("metros_x_rollo", "x_metros_x_rollo", "longitud_rollo"),
            )
            or attributes.get("metros x rollo")
            or attributes.get("metrosxrollo")
            or attributes.get("longitud")
        )
        color = (
            attributes.get("color")
            or self._first_text(template, ("color_name", "x_color", "color"))
            or ""
        )
        return {
            "grammage": grammage,
            "width_cm": width,
            "roll_length_m": length,
            "color_name": color,
            "pigment_percentage": _color_percentage(color),
        }

    @staticmethod
    def _first_scalar(record, field_names):
        for field_name in field_names:
            field = record._fields.get(field_name)
            if field and field.type in ("float", "integer", "char", "text"):
                value = record[field_name]
                if value not in (False, None, ""):
                    return value
        return False

    @staticmethod
    def _first_text(record, field_names):
        for field_name in field_names:
            field = record._fields.get(field_name)
            if not field or field.type not in (
                "char",
                "text",
                "selection",
                "many2one",
            ):
                continue
            value = record[field_name]
            if value:
                return value.display_name if field.type == "many2one" else str(value)
        return ""

    @api.model
    def _quantity_in_kg(self, consumption):
        kg_uom = self.env.ref("uom.product_uom_kgm", raise_if_not_found=False)
        product_uom = consumption.product_id.uom_id
        if not kg_uom or product_uom.category_id != kg_uom.category_id:
            return 0.0
        return product_uom._compute_quantity(
            consumption.cantidad_consumida or 0.0, kg_uom
        )

    @api.model
    def _packaging_consumption_values(self, closure):
        core = 0.0
        stretch_wrap = 0.0
        for consumption in closure.consumo_material_ids:
            name = _normalize(consumption.product_id.display_name)
            quantity = self._quantity_in_kg(consumption)
            if any(token in name for token in ("core", "tubo", "nucleo")):
                core += quantity
            elif "playo" in name:
                stretch_wrap += quantity
        return {
            "core_enabled": bool(core),
            "core_kg_manual": core,
            "stretch_wrap_enabled": bool(stretch_wrap),
            "stretch_wrap_kg_manual": stretch_wrap,
        }

    def _load_resin_allocations_from_closure(self):
        allocation_model = self.env[
            "debytex.mrp.shift.report.resin.allocation"
        ]
        for line in self:
            if not line.turn_closure_id:
                continue
            manual = line.resin_allocation_ids.filtered(
                lambda allocation: not allocation.source_consumption_id
            )
            if manual:
                continue
            line.resin_allocation_ids.unlink()
            resin_consumptions = []
            for consumption in line.turn_closure_id.consumo_material_ids:
                name = _normalize(consumption.product_id.display_name)
                if not any(
                    token in name
                    for token in (
                        "resina",
                        "resin",
                        "axlene",
                        "baskem",
                        "braskem",
                        "profax",
                        "exxon",
                        "southern",
                    )
                ):
                    continue
                quantity = line._quantity_in_kg(consumption)
                if quantity > 0:
                    resin_consumptions.append((consumption, quantity))
            total = sum(quantity for _consumption, quantity in resin_consumptions)
            for consumption, quantity in resin_consumptions:
                allocation_model.create(
                    {
                        "order_line_id": line.id,
                        "resin_product_id": consumption.product_id.id,
                        "percentage": quantity / total * 100.0,
                        "source_consumption_id": consumption.id,
                    }
                )


class DebytexMrpShiftReportReprocess(models.Model):
    _name = "debytex.mrp.shift.report.reprocess"
    _description = "Reproceso del Reporte de Producción por Turno"
    _order = "sequence, workcenter_id, id"
    _rec_name = "production_id"

    _sql_constraints = [
        (
            "report_source_reprocess_unique",
            "unique(report_id, source_reprocess_id)",
            "El registro de reproceso ya está incluido en este reporte.",
        ),
    ]

    report_id = fields.Many2one(
        "debytex.mrp.shift.report",
        string="Reporte",
        required=True,
        ondelete="cascade",
        index=True,
    )
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one(related="report_id.company_id", store=True, index=True)
    workcenter_id = fields.Many2one(
        "mrp.workcenter",
        string="Línea de producción",
        required=True,
        ondelete="restrict",
        check_company=True,
    )
    production_id = fields.Many2one(
        "mrp.production",
        string="Orden de fabricación",
        ondelete="set null",
        check_company=True,
    )
    turn_closure_id = fields.Many2one(
        "produccion.turno.cierre", string="Cierre de turno", ondelete="set null"
    )
    source_reprocess_id = fields.Many2one(
        "sub.producto.reproceso.turno",
        string="Registro de reproceso Odoo",
        ondelete="set null",
        copy=False,
    )
    quantity_kg = fields.Float(string="Reproceso (kg)", required=True)
    color_name = fields.Char(string="Color")
    pigment_percentage = fields.Float(string="Pigmento (%)")
    pigment_kg = fields.Float(
        string="Pigmento (kg)", compute="_compute_results", store=True
    )
    resin_kg = fields.Float(
        string="Resina (kg)", compute="_compute_results", store=True
    )
    reason = fields.Selection(selection=REPROCESS_REASONS, string="Motivo")
    notes = fields.Text(string="Observación")
    resin_allocation_ids = fields.One2many(
        "debytex.mrp.shift.report.resin.allocation",
        "reprocess_line_id",
        string="Resina utilizada",
        copy=True,
    )

    @api.depends("quantity_kg", "pigment_percentage")
    def _compute_results(self):
        for line in self:
            values = compute_reprocess_line(
                quantity_kg=line.quantity_kg,
                pigment_percentage=line.pigment_percentage,
            )
            line.pigment_kg = values["pigment_kg"]
            line.resin_kg = values["resin_kg"]

    @api.constrains("quantity_kg", "pigment_percentage")
    def _check_values(self):
        for line in self:
            if line.quantity_kg < 0 or not 0 <= line.pigment_percentage <= 100:
                raise ValidationError(
                    _("El reproceso debe ser positivo y el pigmento estar entre 0 y 100%.")
                )

    @api.onchange("color_name")
    def _onchange_color_name(self):
        if self.color_name and not self.pigment_percentage:
            self.pigment_percentage = _color_percentage(self.color_name)

    @api.model
    def _values_from_source(self, source, closure):
        product_name = source.product_id.display_name or ""
        parts = product_name.split("/")
        color = parts[1] if len(parts) > 1 else ""
        production = closure.production_id
        workcenter = False
        if "workcenter_id" in production._fields and production.workcenter_id:
            workcenter = production.workcenter_id
        elif production.workorder_ids:
            workorder = production.workorder_ids.filtered(
                lambda order: order.state not in ("done", "cancel")
            )[:1] or production.workorder_ids[:1]
            workcenter = workorder.workcenter_id
        return {
            "workcenter_id": workcenter.id if workcenter else False,
            "production_id": production.id,
            "turn_closure_id": closure.id,
            "source_reprocess_id": source.id,
            "quantity_kg": source.cantidad_reproceso or 0.0,
            "color_name": color,
            "pigment_percentage": _color_percentage(color),
        }


class DebytexMrpShiftResinAllocation(models.Model):
    _name = "debytex.mrp.shift.report.resin.allocation"
    _description = "Distribución de Resina del Reporte por Turno"
    _order = "id"
    _rec_name = "name"

    order_line_id = fields.Many2one(
        "debytex.mrp.shift.report.line",
        string="Orden",
        ondelete="cascade",
        index=True,
    )
    reprocess_line_id = fields.Many2one(
        "debytex.mrp.shift.report.reprocess",
        string="Reproceso",
        ondelete="cascade",
        index=True,
    )
    report_id = fields.Many2one(
        "debytex.mrp.shift.report",
        string="Reporte",
        compute="_compute_report_id",
        store=True,
        index=True,
    )
    resin_product_id = fields.Many2one(
        "product.product", string="Producto de resina", ondelete="set null"
    )
    resin_name = fields.Char(string="Tipo de resina")
    percentage = fields.Float(string="Participación (%)", required=True, default=100.0)
    allocated_kg = fields.Float(
        string="Resina asignada (kg)", compute="_compute_allocated_kg", store=True
    )
    source_consumption_id = fields.Many2one(
        "consumo.material.turno",
        string="Consumo de origen",
        readonly=True,
        ondelete="set null",
        copy=False,
    )
    name = fields.Char(string="Descripción", compute="_compute_name")

    @api.depends("order_line_id.report_id", "reprocess_line_id.report_id")
    def _compute_report_id(self):
        for allocation in self:
            allocation.report_id = (
                allocation.order_line_id.report_id
                or allocation.reprocess_line_id.report_id
            )

    @api.depends("resin_product_id", "resin_name", "percentage")
    def _compute_name(self):
        for allocation in self:
            resin = allocation.resin_product_id.display_name or allocation.resin_name
            allocation.name = "%s %.2f%%" % (resin or _("Resina"), allocation.percentage)

    @api.depends(
        "percentage",
        "order_line_id.resin_kg",
        "reprocess_line_id.resin_kg",
    )
    def _compute_allocated_kg(self):
        for allocation in self:
            base = (
                allocation.order_line_id.resin_kg
                if allocation.order_line_id
                else allocation.reprocess_line_id.resin_kg
            )
            allocation.allocated_kg = base * allocation.percentage / 100.0

    @api.constrains(
        "order_line_id",
        "reprocess_line_id",
        "resin_product_id",
        "resin_name",
        "percentage",
    )
    def _check_allocation(self):
        for allocation in self:
            if bool(allocation.order_line_id) == bool(allocation.reprocess_line_id):
                raise ValidationError(
                    _("La asignación debe pertenecer a una orden o a un reproceso.")
                )
            if not allocation.resin_product_id and not allocation.resin_name:
                raise ValidationError(_("Indique el tipo o producto de resina."))
            if not 0 < allocation.percentage <= 100:
                raise ValidationError(
                    _("La participación de resina debe ser mayor a 0 y hasta 100%.")
                )


class DebytexMrpShiftReportIncident(models.Model):
    _name = "debytex.mrp.shift.report.incident"
    _description = "Incidencia del Reporte de Producción por Turno"
    _order = "sequence, id"

    report_id = fields.Many2one(
        "debytex.mrp.shift.report",
        string="Reporte",
        required=True,
        ondelete="cascade",
        index=True,
    )
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one(related="report_id.company_id", store=True, index=True)
    workcenter_id = fields.Many2one(
        "mrp.workcenter", string="Línea de producción", ondelete="set null"
    )
    order_line_id = fields.Many2one(
        "debytex.mrp.shift.report.line",
        string="Orden / cliente",
        ondelete="set null",
        domain="[('report_id', '=', report_id), ('workcenter_id', '=', workcenter_id)]",
    )
    incident_type = fields.Selection(
        selection=INCIDENT_TYPES,
        string="Tipo",
        required=True,
        default="excess",
    )
    description = fields.Text(string="Qué pasó", required=True)
    action_taken = fields.Text(string="Acción tomada")
    responsible_id = fields.Many2one(
        "res.users",
        string="Responsable del seguimiento",
        default=lambda self: self.env.user,
    )
    state = fields.Selection(
        selection=[
            ("open", "Abierta"),
            ("tracking", "En seguimiento"),
            ("closed", "Cerrada"),
        ],
        string="Estado",
        required=True,
        default="open",
    )

    excess_origin = fields.Selection(
        selection=[
            ("execution_error", "Error de ejecución"),
            ("axis_use", "Aprovechamiento de eje"),
            ("operating_adjustment", "Ajuste operativo"),
            ("authorized_change", "Cambio autorizado"),
            ("other", "Otro"),
        ],
        string="Origen del excedente",
        default="execution_error",
    )
    error_status = fields.Selection(
        selection=[("no", "No"), ("yes", "Sí"), ("review", "En revisión")],
        string="¿Se considera error?",
        default="no",
    )
    planned_description = fields.Text(string="Planeado")
    executed_description = fields.Text(string="Ejecutado")
    material_result = fields.Text(string="Resultado material")

    reprocess_line_id = fields.Many2one(
        "debytex.mrp.shift.report.reprocess",
        string="Reproceso relacionado",
        domain="[('report_id', '=', report_id)]",
        ondelete="set null",
    )
    reprocess_origin = fields.Selection(
        selection=REPROCESS_REASONS,
        string="Origen del reproceso",
        default="normal_trim",
    )
    reprocess_notes = fields.Text(string="Motivo / observación")

    odoo_concept = fields.Selection(
        selection=[
            ("reprocess", "Reproceso"),
            ("production", "Producción"),
            ("out", "Salida"),
            ("in", "Entrada"),
            ("adjustment", "Ajuste"),
            ("other", "Otro"),
        ],
        string="Concepto no registrado",
        default="reprocess",
    )
    odoo_status = fields.Selection(
        selection=[
            ("pending", "Pendiente"),
            ("review", "En revisión"),
            ("corrected", "Corregido"),
        ],
        string="Estado en Odoo",
        default="pending",
    )
    linked_reprocess_ids = fields.Many2many(
        "debytex.mrp.shift.report.reprocess",
        "debytex_shift_incident_reprocess_rel",
        "incident_id",
        "reprocess_id",
        string="Reprocesos vinculados",
        domain="[('report_id', '=', report_id)]",
    )
    odoo_affected_qty_manual = fields.Float(string="Cantidad afectada manual (kg)")
    odoo_affected_qty = fields.Float(
        string="Cantidad afectada (kg)", compute="_compute_odoo_affected_qty", store=True
    )
    odoo_notes = fields.Text(string="Observación Odoo")

    waste_quantity = fields.Char(string="Cantidad / material")
    waste_reason = fields.Text(string="Motivo de merma")
    waste_destination = fields.Selection(
        selection=[
            ("waste", "Merma"),
            ("reprocess", "Reproceso"),
            ("review", "En revisión"),
            ("other", "Otro"),
        ],
        string="Destino",
        default="waste",
    )

    wrong_label = fields.Char(string="Etiqueta incorrecta")
    correct_label = fields.Char(string="Etiqueta correcta")
    affected_rolls = fields.Integer(string="Rollos afectados")

    @api.depends(
        "odoo_concept",
        "odoo_affected_qty_manual",
        "linked_reprocess_ids.quantity_kg",
    )
    def _compute_odoo_affected_qty(self):
        for incident in self:
            if incident.odoo_concept == "reprocess" and incident.linked_reprocess_ids:
                incident.odoo_affected_qty = sum(
                    incident.linked_reprocess_ids.mapped("quantity_kg")
                )
            else:
                incident.odoo_affected_qty = incident.odoo_affected_qty_manual

    @api.onchange("order_line_id")
    def _onchange_order_line_id(self):
        if self.order_line_id:
            self.workcenter_id = self.order_line_id.workcenter_id

    @api.constrains("affected_rolls", "odoo_affected_qty_manual")
    def _check_values(self):
        for incident in self:
            if incident.affected_rolls < 0 or incident.odoo_affected_qty_manual < 0:
                raise ValidationError(_("Las cantidades afectadas no pueden ser negativas."))
