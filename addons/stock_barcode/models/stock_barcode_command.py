# -*- coding: utf-8 -*-

from odoo import fields, models


class StockBarcodeCommand(models.Model):
    _name = "stock.barcode.command"
    _description = "Stock Barcode Command"
    _order = "sequence, id"

    name = fields.Char(required=True)
    barcode = fields.Char(required=True)
    action = fields.Selection([
        ("validate", "Validate"),
        ("cancel", "Cancel"),
        ("put_in_pack", "Put in Pack"),
        ("qty", "Enter Quantity"),
        ("next", "Next"),
        ("previous", "Previous"),
        ("inventory_apply", "Apply Inventory"),
    ], required=True, default="validate")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)

    _sql_constraints = [
        ("barcode_unique", "unique(barcode)", "Each barcode command must be unique."),
    ]
