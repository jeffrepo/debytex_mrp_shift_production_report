from odoo.tests.common import TransactionCase, tagged

from ..services.calculations import compute_production_line, compute_reprocess_line


@tagged("post_install", "-at_install")
class TestShiftReportCalculations(TransactionCase):
    def test_production_flow_matches_prototype(self):
        values = compute_production_line(
            gross_kg=1000,
            width_cm=200,
            rolls=10,
            pigment_percentage=2,
            additive_enabled=True,
            additive_percentage=1,
            core_enabled=True,
            core_kg_per_linear_meter=0.5,
            stretch_wrap_enabled=True,
            stretch_wrap_kg_per_roll=0.2,
        )
        self.assertAlmostEqual(values["core_kg"], 10.0)
        self.assertAlmostEqual(values["stretch_wrap_kg"], 2.0)
        self.assertAlmostEqual(values["textile_kg"], 988.0)
        self.assertAlmostEqual(values["pigment_kg"], 19.76)
        self.assertAlmostEqual(values["additive_kg"], 9.88)
        self.assertAlmostEqual(values["resin_kg"], 958.36)

    def test_real_packaging_weight_has_priority(self):
        values = compute_production_line(
            gross_kg=100,
            width_cm=200,
            rolls=10,
            core_enabled=True,
            core_kg_per_linear_meter=0.5,
            core_kg_manual=7,
        )
        self.assertEqual(values["core_kg"], 7.0)
        self.assertEqual(values["textile_kg"], 93.0)

    def test_reprocess_is_split_into_pigment_and_resin(self):
        values = compute_reprocess_line(quantity_kg=200, pigment_percentage=2.5)
        self.assertEqual(values["pigment_kg"], 5.0)
        self.assertEqual(values["resin_kg"], 195.0)
