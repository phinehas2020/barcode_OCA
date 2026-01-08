# -*- coding: utf-8 -*-

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools.float_utils import float_compare


class StockBarcodeApp(models.AbstractModel):
    _name = "stock.barcode.app"
    _description = "Stock Barcode App Service"


    @api.model
    def get_home_data(self):
        return {
            "operation_types": self._get_operation_types(),
            "commands": self._get_commands(),
            "settings": self._get_settings(),
        }


    def _get_settings(self):
        icp = self.env["ir.config_parameter"].sudo()
        return {
            "count_entire_locations": icp.get_param("stock_barcode.count_entire_locations") == "True",
            "show_expected_qty": icp.get_param("stock_barcode.show_expected_qty", "True") == "True",
            "lookup_provider": icp.get_param("stock_barcode.lookup_provider", "none"),
            "nomenclature_id": self.env.company.nomenclature_id.id,
        }

    def _get_operation_types(self):
        picking_types = self.env["stock.picking.type"].search([
            ("code", "in", ["incoming", "outgoing", "internal"]),
            ("active", "=", True),
        ])
        ready_counts = self._get_ready_counts(picking_types)
        return [
            {
                "id": picking_type.id,
                "name": picking_type.display_name,
                "barcode": picking_type.barcode,
                "code": picking_type.code,
                "ready_count": ready_counts.get(picking_type.id, 0),
            }
            for picking_type in picking_types
        ]


    def _get_ready_counts(self, picking_types):
        if not picking_types:
            return {}
        data = self.env["stock.picking"]._read_group(
            [("picking_type_id", "in", picking_types.ids), ("state", "=", "assigned")],
            ["picking_type_id"],
            ["__count"],
        )
        return {picking_type.id: count for picking_type, count in data}


    def _get_commands(self):
        commands = self.env["stock.barcode.command"].search([("active", "=", True)])
        return [
            {
                "id": command.id,
                "name": command.name,
                "barcode": command.barcode,
                "action": command.action,
            }
            for command in commands
        ]

    @api.model
    def get_picking_data(self, picking_id):
        picking = self.env["stock.picking"].browse(picking_id).exists()
        if not picking:
            return {}
        return self._serialize_picking(picking)

    def _serialize_picking(self, picking):
        picking.ensure_one()
        lines = []
        for line in picking.move_line_ids:
            lines.append({
                "id": line.id,
                "product_id": line.product_id.id,
                "product_name": line.product_id.display_name,
                "quantity": line.quantity,
                "uom": line.product_uom_id.name,
                "lot_name": line.lot_id.name or line.lot_name or "",
                "package_name": line.result_package_id.name or "",
                "location_name": line.location_id.display_name,
                "location_dest_name": line.location_dest_id.display_name,
            })
        return {
            "id": picking.id,
            "name": picking.name,
            "state": picking.state,
            "picking_type_id": picking.picking_type_id.id,
            "picking_type_name": picking.picking_type_id.display_name,
            "lines": lines,
        }

    @api.model
    def get_inventory_location_data(self, location_id):
        location = self.env["stock.location"].browse(location_id).exists()
        if not location:
            return {}
        return self._serialize_inventory(location)

    def _serialize_inventory(self, location):
        location.ensure_one()
        quants = self.env["stock.quant"].with_context(inventory_mode=True).search([
            ("location_id", "=", location.id),
        ])
        lines = []
        for quant in quants:
            lines.append({
                "id": quant.id,
                "product_id": quant.product_id.id,
                "product_name": quant.product_id.display_name,
                "expected_qty": quant.quantity,
                "counted_qty": quant.inventory_quantity,
                "uom": quant.product_uom_id.name,
                "lot_name": quant.lot_id.name or "",
            })
        return {
            "location_id": location.id,
            "location_name": location.display_name,
            "lines": lines,
        }

    @api.model
    def scan_barcode(self, barcode, state=None):
        state = dict(state or {})
        barcode = (barcode or "").strip()
        if not barcode:
            return self._response_error(_("Empty barcode."), state)

        if state.get("expecting_qty"):
            qty = self._parse_qty(barcode)
            if qty <= 0:
                return self._response_error(_("Invalid quantity."), state)
            state["pending_qty"] = qty
            state["expecting_qty"] = False
            return self._response_ok(_("Quantity set: %s") % qty, state)
        gs1_payload = self._parse_gs1_barcode(barcode)
        if gs1_payload:
            return self._handle_gs1_payload(gs1_payload, state)

        resolved = self._resolve_barcode(barcode, state)
        if resolved["type"] == "command":
            return self._handle_command(resolved["record"], state)

        mode = state.get("mode") or "home"
        if mode == "inventory":
            return self._handle_inventory_scan(resolved, barcode, state)
        return self._handle_picking_scan(resolved, barcode, state)

    def _parse_qty(self, barcode):
        try:
            return float(barcode)
        except (TypeError, ValueError):
            return 0.0


    def _parse_gs1_barcode(self, barcode):
        nomenclature = self.env.company.nomenclature_id
        if not nomenclature or not nomenclature.is_gs1_nomenclature:
            return None
        try:
            parsed = nomenclature.parse_barcode(barcode)
        except (ValidationError, ValueError):
            return None
        if not isinstance(parsed, list):
            return None
        payload = {"product_barcode": None, "qty": None, "lot_name": None}
        for item in parsed:
            if item.get("type") == "product":
                payload["product_barcode"] = str(item.get("value"))
            elif item.get("type") == "quantity":
                payload["qty"] = item.get("value")
            elif item.get("type") == "lot":
                payload["lot_name"] = item.get("value")
        if not payload["product_barcode"]:
            return None
        return payload

    def _handle_gs1_payload(self, payload, state):
        product = self._search_product_by_barcode(payload["product_barcode"])
        if not product:
            return self._response_error(_("No product found for GS1 barcode."), state)
        lot = False
        if payload.get("lot_name"):
            lot = self._find_or_create_lot(product, payload["lot_name"])
        resolved = {
            "type": "product",
            "record": product,
            "qty": payload.get("qty"),
            "lot": lot,
            "lot_name": payload.get("lot_name"),
        }
        mode = state.get("mode") or "home"
        if mode == "inventory":
            return self._handle_inventory_scan(resolved, payload["product_barcode"], state)
        return self._handle_picking_scan(resolved, payload["product_barcode"], state)

    def _resolve_barcode(self, barcode, state):
        command = self.env["stock.barcode.command"].search([
            ("barcode", "=", barcode),
            ("active", "=", True),
        ], limit=1)
        if command:
            return {"type": "command", "record": command}

        picking_type = self._search_picking_type(barcode)
        if picking_type:
            return {"type": "picking_type", "record": picking_type}

        picking = self._search_picking(barcode)
        if picking:
            return {"type": "picking", "record": picking}

        location = self._search_location(barcode)
        if location:
            return {"type": "location", "record": location}

        package_type = self._search_package_type(barcode)
        if package_type:
            return {"type": "package_type", "record": package_type}

        package = self._search_package(barcode)
        if package:
            return {"type": "package", "record": package}

        lot = self._search_lot(barcode, state.get("pending_product_id"))
        if lot:
            return {"type": "lot", "record": lot}

        product = self._search_product_by_barcode(barcode)
        if product:
            return {"type": "product", "record": product}

        lookup_product = self._lookup_product(barcode)
        if lookup_product:
            return {"type": "product", "record": lookup_product}

        return {"type": "unknown"}

    def _search_picking_type(self, barcode):
        return self.env["stock.picking.type"].search([
            ("barcode", "=", barcode),
            ("active", "=", True),
        ], limit=1)


    def _search_picking(self, barcode):
        picking_model = self.env["stock.picking"]
        if "barcode" in picking_model._fields:
            domain = ["|", ("barcode", "=", barcode), ("name", "=", barcode)]
        else:
            domain = [("name", "=", barcode)]
        return picking_model.search(domain, limit=1)


    def _search_location(self, barcode):
        return self.env["stock.location"].search([
            ("barcode", "=", barcode),
        ], limit=1)

    def _search_package_type(self, barcode):
        return self.env["stock.package.type"].search([
            ("barcode", "=", barcode),
        ], limit=1)


    def _search_package(self, barcode):
        return self.env["stock.quant.package"].search([
            ("name", "=", barcode),
        ], limit=1)


    def _search_lot(self, barcode, product_id=None):
        domain = [("name", "=", barcode)]
        if product_id:
            domain.append(("product_id", "=", product_id))
        return self.env["stock.lot"].search(domain, limit=1)


    def _search_product_by_barcode(self, barcode):
        if not barcode:
            return self.env["product.product"]
        normalized = barcode.lstrip("0") or barcode
        return self.env["product.product"].search([
            "|",
            ("barcode", "=", barcode),
            ("barcode", "=", normalized),
        ], limit=1)

    def _lookup_product(self, barcode):
        provider = self._get_settings().get("lookup_provider")
        if provider != "stub":
            return False
        return False

    def _find_or_create_lot(self, product, lot_name):
        if not lot_name or not product or product.tracking == "none":
            return False
        lot = self.env["stock.lot"].search([
            ("product_id", "=", product.id),
            ("name", "=", lot_name),
        ], limit=1)
        if lot:
            return lot
        return self.env["stock.lot"].create({
            "name": lot_name,
            "product_id": product.id,
            "company_id": self.env.company.id,
        })

    def _handle_command(self, command, state):
        action = command.action
        if action == "qty":
            state["expecting_qty"] = True
            return self._response_ok(_("Enter quantity and scan."), state)
        if action in ("next", "previous"):
            return self._response_ok(_("Command: %s") % action, state, action=action)

        if action == "inventory_apply":
            return self._apply_inventory_command(state)

        picking = self.env["stock.picking"].browse(state.get("picking_id")).exists()
        if not picking:
            return self._response_error(_("Scan a transfer first."), state)

        if action == "validate":
            picking.action_barcode_validate()
            return self._response_ok(_("Transfer validated."), state, data=self._serialize_picking(picking))
        if action == "cancel":
            picking.action_cancel()
            return self._response_ok(_("Transfer cancelled."), state, data=self._serialize_picking(picking))
        if action == "put_in_pack":
            package_type_id = state.get("package_type_id")
            picking.action_barcode_put_in_pack(package_type_id=package_type_id)
            return self._response_ok(_("Packed lines."), state, data=self._serialize_picking(picking))

        return self._response_error(_("Unsupported command."), state)

    def _get_ready_pickings(self, picking_type):
        pickings = self.env["stock.picking"].search([
            ("picking_type_id", "=", picking_type.id),
            ("state", "=", "assigned"),
        ], order="scheduled_date asc", limit=50)
        return [
            {
                "id": picking.id,
                "name": picking.name,
                "partner": picking.partner_id.display_name or "",
                "scheduled_date": fields.Datetime.to_string(picking.scheduled_date),
            }
            for picking in pickings
        ]

    def _open_picking_state(self, picking, state):
        state.update({
            "mode": "picking",
            "picking_id": picking.id,
            "picking_type_id": picking.picking_type_id.id,
            "pending_product_id": False,
            "expecting_qty": False,
            "location_id": False,
            "location_dest_id": False,
            "package_type_id": False,
        })
        return self._response_ok(
            _("Transfer ready: %s") % picking.name,
            state,
            data=self._serialize_picking(picking),
        )

    def _handle_picking_scan(self, resolved, barcode, state):
        if resolved["type"] == "picking_type":
            picking_type = resolved["record"]
            state.update({
                "mode": "picking_list",
                "picking_type_id": picking_type.id,
            })
            data = {
                "picking_type_id": picking_type.id,
                "pickings": self._get_ready_pickings(picking_type),
            }
            return self._response_ok(_("Operation type selected."), state, data=data)

        if resolved["type"] == "picking":
            return self._open_picking_state(resolved["record"], state)

        picking = self.env["stock.picking"].browse(state.get("picking_id")).exists()
        if not picking:
            return self._response_error(_("Scan a transfer or operation type."), state)

        if resolved["type"] == "location":
            return self._apply_picking_location(picking, resolved["record"], state)

        if resolved["type"] == "package_type":
            state["package_type_id"] = resolved["record"].id
            return self._response_ok(_("Package type selected."), state, data=self._serialize_picking(picking))
        if resolved["type"] == "lot" and state.get("pending_product_id"):
            product = self.env["product.product"].browse(state["pending_product_id"]).exists()
            if product:
                return self._apply_picking_product(picking, product, state, lot=resolved["record"])

        if resolved["type"] == "product":
            return self._apply_picking_product(
                picking,
                resolved["record"],
                state,
                lot=resolved.get("lot"),
                qty=resolved.get("qty"),
            )

        if resolved["type"] == "lot":
            lot = resolved["record"]
            if lot.product_id:
                return self._apply_picking_product(picking, lot.product_id, state, lot=lot)

        if resolved["type"] == "unknown" and state.get("pending_product_id"):
            product = self.env["product.product"].browse(state["pending_product_id"]).exists()
            if product:
                return self._apply_picking_product(picking, product, state, lot_name=barcode)

        return self._response_error(_("Barcode not recognized."), state)

    def _apply_picking_location(self, picking, location, state):
        picking_type = picking.picking_type_id
        message = _("Location set.")
        if not state.get("location_id") or picking_type.barcode_source_location_required:
            state["location_id"] = location.id
            message = _("Source location set.")
        elif (
            picking_type.code == "internal"
            and picking_type.barcode_dest_location_required
            and not state.get("location_dest_id")
        ):
            state["location_dest_id"] = location.id
            message = _("Destination location set.")
        else:
            state["location_id"] = location.id
            message = _("Source location updated.")
        return self._response_ok(message, state, data=self._serialize_picking(picking))

    def _find_move_for_product(self, picking, product):
        moves = picking.move_ids.filtered(
            lambda move: move.product_id == product and move.state not in ("done", "cancel")
        )
        return moves[:1]


    def _create_move_line(self, move, qty, location_id, location_dest_id, lot=False, lot_name=False):
        vals = {
            "picking_id": move.picking_id.id,
            "move_id": move.id,
            "product_id": move.product_id.id,
            "product_uom_id": move.product_uom.id,
            "quantity": qty,
            "location_id": location_id,
            "location_dest_id": location_dest_id,
        }
        if lot:
            vals["lot_id"] = lot.id
        elif lot_name:
            vals["lot_name"] = lot_name
        return self.env["stock.move.line"].create(vals)

    def _find_matching_line(self, picking, product, location_id, location_dest_id, lot=False, lot_name=False):

        def _match(line):
            if line.product_id != product:
                return False
            if line.location_id.id != location_id or line.location_dest_id.id != location_dest_id:
                return False
            if lot:
                return line.lot_id == lot
            if lot_name:
                return line.lot_name == lot_name or line.lot_id.name == lot_name
            return not line.lot_id and not line.lot_name

        lines = picking.move_line_ids.filtered(_match)
        return lines[:1]

    def _apply_picking_product(self, picking, product, state, lot=False, lot_name=False, qty=None):
        qty = qty if qty is not None else state.pop("pending_qty", None) or 1.0
        if product.tracking != "none" and not lot and not lot_name:
            state["pending_product_id"] = product.id
            state["pending_qty"] = qty
            return self._response_ok(_("Scan lot/serial."), state, data=self._serialize_picking(picking))

        if lot_name and not lot:
            if picking.picking_type_id.use_create_lots:
                lot = self._find_or_create_lot(product, lot_name)
            else:
                return self._response_error(_("Unknown lot/serial."), state)

        state["pending_product_id"] = False
        move = self._find_move_for_product(picking, product)
        if not move:
            return self._response_error(_("Product not in this transfer."), state)

        location_id = state.get("location_id") or move.location_id.id or picking.location_id.id
        location_dest_id = state.get("location_dest_id") or move.location_dest_id.id or picking.location_dest_id.id
        if product.tracking == "serial":
            if float_compare(qty, 1.0, precision_rounding=product.uom_id.rounding) != 0:
                return self._response_error(_("Serial products must be scanned one by one."), state)
            self._create_move_line(move, 1.0, location_id, location_dest_id, lot=lot, lot_name=lot_name)
            return self._response_ok(_("Serial scanned."), state, data=self._serialize_picking(picking))

        line = self._find_matching_line(
            picking,
            product,
            location_id,
            location_dest_id,
            lot=lot,
            lot_name=lot_name,
        )
        if line:
            line.quantity += qty
        else:
            self._create_move_line(move, qty, location_id, location_dest_id, lot=lot, lot_name=lot_name)
        return self._response_ok(_("Product scanned."), state, data=self._serialize_picking(picking))

    def _apply_inventory_command(self, state):
        location_id = state.get("inventory_location_id")
        if not location_id:
            return self._response_error(_("Scan a location first."), state)
        quants = self.env["stock.quant"].with_context(inventory_mode=True).search([
            ("location_id", "=", location_id),
            ("inventory_quantity_set", "=", True),
        ])
        if not quants:
            return self._response_error(_("Nothing to apply."), state)
        quants.action_apply_inventory()
        location = self.env["stock.location"].browse(location_id)
        return self._response_ok(
            _("Inventory applied."),
            state,
            data=self._serialize_inventory(location),
        )

    def _handle_inventory_scan(self, resolved, barcode, state):
        if resolved["type"] == "location":
            return self._initialize_inventory_location(resolved["record"], state)

        location = self.env["stock.location"].browse(state.get("inventory_location_id")).exists()
        if not location:
            return self._response_error(_("Scan a location first."), state)

        if resolved["type"] == "product":
            return self._apply_inventory_product(
                location,
                resolved["record"],
                state,
                lot=resolved.get("lot"),
                qty=resolved.get("qty"),
            )
        if resolved["type"] == "lot":
            lot = resolved["record"]
            if lot.product_id:
                return self._apply_inventory_product(location, lot.product_id, state, lot=lot)

        if resolved["type"] == "unknown" and state.get("pending_product_id"):
            product = self.env["product.product"].browse(state["pending_product_id"]).exists()
            if product:
                lot = self._find_or_create_lot(product, barcode)
                return self._apply_inventory_product(location, product, state, lot=lot)

        return self._response_error(_("Barcode not recognized."), state)

    def _initialize_inventory_location(self, location, state):
        state.update({
            "mode": "inventory",
            "inventory_location_id": location.id,
            "pending_product_id": False,
            "pending_qty": False,
        })
        settings = self._get_settings()
        if settings.get("count_entire_locations"):
            quants = self.env["stock.quant"].with_context(inventory_mode=True).search([
                ("location_id", "=", location.id),
            ])
            if quants:
                quants.inventory_quantity = 0
        return self._response_ok(
            _("Location selected."),
            state,
            data=self._serialize_inventory(location),
        )

    def _apply_inventory_product(self, location, product, state, lot=False, qty=None):
        qty = qty if qty is not None else state.pop("pending_qty", None) or 1.0
        if product.tracking != "none" and not lot:
            state["pending_product_id"] = product.id
            state["pending_qty"] = qty
            return self._response_ok(_("Scan lot/serial."), state, data=self._serialize_inventory(location))

        state["pending_product_id"] = False
        quants = self.env["stock.quant"].with_context(inventory_mode=True)
        domain = [
            ("product_id", "=", product.id),
            ("location_id", "=", location.id),
            ("lot_id", "=", lot.id if lot else False),
        ]
        quant = quants.search(domain, limit=1)
        if not quant:
            quant = quants.create({
                "product_id": product.id,
                "location_id": location.id,
                "lot_id": lot.id if lot else False,
                "inventory_quantity": 0,
            })
        current = quant.inventory_quantity if quant.inventory_quantity_set else 0.0
        quant.inventory_quantity = current + qty
        return self._response_ok(_("Counted."), state, data=self._serialize_inventory(location))

    def _response_ok(self, message, state, data=None, action=None):
        return {
            "status": "success",
            "message": message,
            "state": state,
            "data": data or {},
            "action": action,
        }


    def _response_error(self, message, state):
        return {
            "status": "error",
            "message": message,
            "state": state,
            "data": {},
        }

    @api.model
    def open_operation_type(self, picking_type_id, state=None):
        state = dict(state or {})
        picking_type = self.env["stock.picking.type"].browse(picking_type_id).exists()
        if not picking_type:
            return self._response_error(_("Operation type not found."), state)
        state.update({
            "mode": "picking_list",
            "picking_type_id": picking_type.id,
        })
        data = {
            "picking_type_id": picking_type.id,
            "pickings": self._get_ready_pickings(picking_type),
        }
        return self._response_ok(_("Operation type selected."), state, data=data)

    @api.model
    def open_picking(self, picking_id, state=None):
        state = dict(state or {})
        picking = self.env["stock.picking"].browse(picking_id).exists()
        if not picking:
            return self._response_error(_("Transfer not found."), state)
        return self._open_picking_state(picking, state)
