def _non_negative(value):
    try:
        return max(float(value or 0.0), 0.0)
    except (TypeError, ValueError):
        return 0.0


def compute_production_line(
    *,
    gross_kg,
    width_cm=0,
    rolls=0,
    pigment_percentage=0,
    additive_enabled=False,
    additive_percentage=0,
    core_enabled=False,
    core_kg_per_linear_meter=0,
    core_kg_manual=0,
    stretch_wrap_enabled=False,
    stretch_wrap_kg_per_roll=0,
    stretch_wrap_kg_manual=0,
):
    """Mirror the production flow from the supplied HTML prototype.

    Gross Odoo production includes packaging. Core and stretch wrap are
    removed first; the remaining good textile is then split into pigment,
    additive and resin.
    """
    gross = _non_negative(gross_kg)
    width_m = _non_negative(width_cm) / 100.0
    roll_count = _non_negative(rolls)

    core_manual = _non_negative(core_kg_manual)
    core = 0.0
    if core_enabled:
        core = core_manual or (
            width_m * _non_negative(core_kg_per_linear_meter) * roll_count
        )

    wrap_manual = _non_negative(stretch_wrap_kg_manual)
    stretch_wrap = 0.0
    if stretch_wrap_enabled:
        stretch_wrap = wrap_manual or (
            _non_negative(stretch_wrap_kg_per_roll) * roll_count
        )

    textile = max(gross - core - stretch_wrap, 0.0)
    pigment = textile * (_non_negative(pigment_percentage) / 100.0)
    additive = (
        textile * (_non_negative(additive_percentage) / 100.0)
        if additive_enabled
        else 0.0
    )
    resin = max(textile - pigment - additive, 0.0)
    return {
        "gross_kg": gross,
        "core_kg": core,
        "stretch_wrap_kg": stretch_wrap,
        "textile_kg": textile,
        "pigment_kg": pigment,
        "additive_kg": additive,
        "resin_kg": resin,
    }


def compute_reprocess_line(*, quantity_kg, pigment_percentage=0):
    quantity = _non_negative(quantity_kg)
    pigment = quantity * (_non_negative(pigment_percentage) / 100.0)
    return {
        "quantity_kg": quantity,
        "pigment_kg": pigment,
        "resin_kg": max(quantity - pigment, 0.0),
    }
