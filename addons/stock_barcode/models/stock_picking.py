# -*- coding: utf-8 -*-

from odoo import _, fields, models
from odoo.exceptions import UserError
from odoo.tools.float_utils import float_compare


class StockPicking(models.Model):
    _inherit = "stock.picking"

    barcode = fields.Char(copy=False)

    def _barcode_check_mandatory_lots(self):
        self.ensure_one()
        if self.picking_type_id.barcode_lot_policy != "mandatory":
            return
        move_lines = self.move_line_ids.filtered(
            lambda ml:
                ml.product_id.tracking != "none" and
                float_compare(ml.quantity, 0.0, precision_rounding=ml.product_uom_id.rounding) > 0 and
                not (ml.lot_id or ml.lot_name)
        )
        if move_lines:
            raise UserError(_("Lot/Serial numbers must be scanned before validation."))

    def _barcode_check_mandatory_packaging(self):
        self.ensure_one()
        if self.picking_type_id.barcode_packaging_policy != "mandatory":
            return
        move_lines = self.move_line_ids.filtered(
            lambda ml:
                float_compare(ml.quantity, 0.0, precision_rounding=ml.product_uom_id.rounding) > 0 and
                not ml.result_package_id
        )
        if move_lines:
            raise UserError(_("All done lines must be packed before validation."))

    def action_barcode_validate(self):
        self.ensure_one()
        self._barcode_check_mandatory_lots()
        self._barcode_check_mandatory_packaging()
        return self.button_validate()

    def action_barcode_put_in_pack(self, package_type_id=False, move_line_ids=False):
        self.ensure_one()
        if move_line_ids and not isinstance(move_line_ids, models.BaseModel):
            move_line_ids = self.env["stock.move.line"].browse(move_line_ids)

        move_line_ids = self._package_move_lines(move_lines_to_pack=move_line_ids)
        if not move_line_ids:
            raise UserError(_("There is nothing eligible to put in a pack."))
        if len(move_line_ids.mapped("location_dest_id")) > 1:
            raise UserError(_("Packed lines must share the same destination location."))

        package_vals = {}
        if package_type_id:
            package_vals["package_type_id"] = package_type_id
        else:
            package_type = move_line_ids.move_id.product_packaging_id.package_type_id
            if len(package_type) == 1:
                package_vals["package_type_id"] = package_type.id
        package = self.env["stock.quant.package"].create(package_vals)

        if len(move_line_ids) == 1:
            default_dest_location = move_line_ids._get_default_dest_location()
            move_line_ids.location_dest_id = default_dest_location._get_putaway_strategy(
                product=move_line_ids.product_id,
                quantity=move_line_ids.quantity,
                package=package,
            )
        move_line_ids.write({
            "result_package_id": package.id,
        })

        self.env["stock.package_level"].with_context(from_put_in_pack=True).create({
            "package_id": package.id,
            "picking_id": self.id,
            "location_id": False,
            "location_dest_id": move_line_ids.location_dest_id.id,
            "move_line_ids": [(6, 0, move_line_ids.ids)],
            "company_id": self.company_id.id,
        })
        return package
