# -*- coding: utf-8 -*-

from odoo import fields, models


class StockPickingType(models.Model):
    _inherit = "stock.picking.type"

    barcode = fields.Char(string="Barcode")
    barcode_lot_policy = fields.Selection([
        ("optional", "Optional"),
        ("mandatory", "Mandatory"),
    ], default="optional", string="Lot/Serial Scan Policy")
    barcode_packaging_policy = fields.Selection([
        ("optional", "Optional"),
        ("mandatory", "Mandatory"),
    ], default="optional", string="Packaging Scan Policy")
    barcode_source_location_required = fields.Boolean(
        string="Require Source Location Scan",
        help="If enabled, the barcode app will request a source location scan before products.")
    barcode_dest_location_required = fields.Boolean(
        string="Require Destination Location Scan",
        help="If enabled, the barcode app will request a destination scan for internal transfers.")
