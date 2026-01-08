# -*- coding: utf-8 -*-

from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    barcode_nomenclature_id = fields.Many2one(
        related="company_id.nomenclature_id",
        readonly=False,
    )
    barcode_count_entire_locations = fields.Boolean(
        string="Count Entire Locations",
        config_parameter="stock_barcode.count_entire_locations",
        help="When enabled, scanning a location will set all its products to zero before counting.",
    )
    barcode_show_expected_qty = fields.Boolean(
        string="Show Quantity to Count",
        config_parameter="stock_barcode.show_expected_qty",
        default=True,
        help="Display the expected quantity during barcode inventory counts.",
    )
    barcode_lookup_provider = fields.Selection(
        [
            ("none", "None"),
            ("stub", "Stub Provider"),
        ],
        string="Barcode Lookup Provider",
        config_parameter="stock_barcode.lookup_provider",
        default="none",
    )
    barcode_lookup_api_key = fields.Char(
        string="Barcode Lookup API Key",
        config_parameter="stock_barcode.lookup_api_key",
    )

    def action_print_barcode_sheets(self):
        self.ensure_one()
        return self.env.ref(
            "stock_barcode.action_report_stock_barcode_commands"
        ).report_action(self.company_id)
