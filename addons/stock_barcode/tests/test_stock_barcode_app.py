# -*- coding: utf-8 -*-

from odoo.exceptions import UserError
from odoo.tests import SavepointCase
from odoo.tools.barcode import get_barcode_check_digit


class TestStockBarcodeApp(SavepointCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.app = cls.env["stock.barcode.app"]
        cls.picking_type = cls.env.ref("stock.picking_type_internal")
        cls.location_src = cls.picking_type.default_location_src_id
        cls.location_dest = cls.picking_type.default_location_dest_id
        cls.product = cls.env["product.product"].create({
            "name": "Barcode Test Product",
            "type": "product",
            "barcode": "BCODE-TEST-1",
        })

    def _create_picking(self, product=None, qty=5):
        product = product or self.product
        picking = self.env["stock.picking"].create({
            "picking_type_id": self.picking_type.id,
            "location_id": self.location_src.id,
            "location_dest_id": self.location_dest.id,
        })
        self.env["stock.move"].create({
            "name": product.display_name,
            "product_id": product.id,
            "product_uom_qty": qty,
            "product_uom": product.uom_id.id,
            "picking_id": picking.id,
            "location_id": self.location_src.id,
            "location_dest_id": self.location_dest.id,
        })
        picking.action_confirm()
        return picking
    def test_scan_product_creates_move_line(self):
        picking = self._create_picking()
        state = {"mode": "picking", "picking_id": picking.id}
        self.app.scan_barcode(self.product.barcode, state)
        done_qty = sum(picking.move_line_ids.mapped("quantity"))
        self.assertEqual(done_qty, 1)
    def test_gs1_scan_sets_qty_and_lot(self):
        gs1 = self.env.ref("barcodes_gs1_nomenclature.default_gs1_nomenclature")
        self.env.company.nomenclature_id = gs1
        base = "1234567890123"
        gtin14 = base + str(get_barcode_check_digit(base + "0"))
        product = self.env["product.product"].create({
            "name": "GS1 Product",
            "type": "product",
            "barcode": gtin14,
            "tracking": "lot",
        })
        picking = self._create_picking(product=product, qty=10)
        lot_name = "LOT-GS1"
        barcode = f"01{gtin14}30{5}\x1D10{lot_name}"
        state = {"mode": "picking", "picking_id": picking.id}
        self.app.scan_barcode(barcode, state)
        line = picking.move_line_ids[:1]
        self.assertEqual(line.quantity, 5)
        self.assertEqual(line.lot_id.name, lot_name)
    def test_inventory_scan_sets_quantity(self):
        location = self.env["stock.location"].create({
            "name": "Inventory Barcode Location",
            "location_id": self.location_src.id,
            "usage": "internal",
            "barcode": "LOC-INV",
        })
        state = {"mode": "inventory"}
        result = self.app.scan_barcode(location.barcode, state)
        state = result["state"]
        self.app.scan_barcode(self.product.barcode, state)
        quant = self.env["stock.quant"].with_context(inventory_mode=True).search([
            ("product_id", "=", self.product.id),
            ("location_id", "=", location.id),
        ], limit=1)
        self.assertEqual(quant.inventory_quantity, 1)
    def test_validate_requires_lot(self):
        product = self.env["product.product"].create({
            "name": "Lot Product",
            "type": "product",
            "tracking": "lot",
        })
        picking = self._create_picking(product=product, qty=1)
        self.picking_type.barcode_lot_policy = "mandatory"
        move = picking.move_ids[:1]
        self.env["stock.move.line"].create({
            "picking_id": picking.id,
            "move_id": move.id,
            "product_id": product.id,
            "product_uom_id": product.uom_id.id,
            "quantity": 1,
            "location_id": self.location_src.id,
            "location_dest_id": self.location_dest.id,
        })
        with self.assertRaises(UserError):
            picking.action_barcode_validate()
