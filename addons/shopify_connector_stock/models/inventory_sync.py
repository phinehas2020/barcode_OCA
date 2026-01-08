import logging

from odoo import api, fields, models, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class ShopifyBackend(models.Model):
    _inherit = "shopify.backend"

    def _webhook_inventory_levels_update(self, event):
        if self.inventory_sync_direction not in {"shopify_to_odoo", "bidirectional"}:
            return
        payload = event.raw_body or {}
        self._import_inventory_level(payload)

    def _webhook_locations_create(self, event):
        self._import_location(event.raw_body or {})

    def _webhook_locations_update(self, event):
        self._import_location(event.raw_body or {})

    def _webhook_topics(self):
        topics = super()._webhook_topics()
        topics.update({"inventory_levels/update", "locations/create", "locations/update"})
        return topics

    def _handle_bulk_operation_group(self, operation, parent, children):
        if operation.operation_type == "locations":
            self._import_location(parent)
            return
        if operation.operation_type == "inventory":
            self._import_inventory_item(parent, children)
            return
        return super()._handle_bulk_operation_group(operation, parent, children)

    def _import_location(self, data):
        shopify_id = data.get("legacyResourceId") or data.get("id") or data.get("location_id")
        shopify_gid = data.get("id") if str(data.get("id", "")).startswith("gid://") else None
        if not shopify_gid and shopify_id:
            shopify_gid = f"gid://shopify/Location/{shopify_id}"
        if not shopify_id:
            return
        binding_model = self.env["shopify.location.binding"]
        binding = binding_model.get_binding(self, shopify_id=shopify_id, shopify_gid=shopify_gid)
        warehouse = self.default_warehouse_id or self.env["stock.warehouse"].search([], limit=1)
        if not warehouse:
            raise UserError(_("No warehouse configured for Shopify backend."))
        parent_location = warehouse.lot_stock_id
        location_vals = {
            "name": data.get("name") or f"Shopify {shopify_id}",
            "usage": "internal",
            "location_id": parent_location.id,
            "active": data.get("isActive", True),
        }
        if binding:
            location = binding.odoo_id
            location.with_context(shopify_sync_skip=True).write(location_vals)
        else:
            location = self.env["stock.location"].with_context(shopify_sync_skip=True).create(
                location_vals
            )
            binding_model.create_or_update_binding(
                self, location, shopify_id=shopify_id, shopify_gid=shopify_gid
            )
        self._log_integration(
            "inventory",
            "import",
            _("Imported Shopify location %s") % location.display_name,
            external_id=shopify_id,
        )

    def _import_inventory_item(self, parent, children):
        inventory_id = parent.get("legacyResourceId") or parent.get("id")
        if not inventory_id:
            return
        product = self._find_product_for_inventory(parent)
        if not product:
            return
        self.env["shopify.inventoryitem.binding"].create_or_update_binding(
            self,
            product,
            shopify_id=parent.get("legacyResourceId"),
            shopify_gid=parent.get("id"),
        )
        for child in children:
            location = child.get("location") or {}
            location_id = location.get("legacyResourceId") or location.get("id")
            if not location_id:
                continue
            available = child.get("available")
            self._apply_inventory_level(product, location_id, available)
        self.last_inventory_sync = fields.Datetime.now()

    def _find_product_for_inventory(self, parent):
        variant = parent.get("variant") or {}
        variant_id = variant.get("legacyResourceId") or variant.get("id")
        if variant_id:
            binding = self.env["shopify.product.variant.binding"].get_binding(
                self, shopify_id=variant_id, shopify_gid=variant.get("id")
            )
            if binding:
                return binding.odoo_id
        sku = parent.get("sku")
        if sku:
            product = self.env["product.product"].search([("default_code", "=", sku)], limit=1)
            return product
        return None

    def _import_inventory_level(self, payload):
        inventory_item_id = payload.get("inventory_item_id")
        location_id = payload.get("location_id")
        available = payload.get("available")
        if inventory_item_id is None or location_id is None:
            return
        binding = self.env["shopify.inventoryitem.binding"].get_binding(
            self, shopify_id=inventory_item_id
        )
        if not binding:
            if self.inventory_sync_direction in {"shopify_to_odoo", "bidirectional"}:
                self._import_inventory_item_by_id(inventory_item_id)
            return
        self._apply_inventory_level(binding.odoo_id, location_id, available)
        self.last_inventory_sync = fields.Datetime.now()

    def _import_inventory_item_by_id(self, inventory_item_id):
        gid = f"gid://shopify/InventoryItem/{inventory_item_id}"
        data = self.graphql(
            """
            query ($id: ID!) {
              inventoryItem(id: $id) {
                id
                legacyResourceId
                sku
                variant { id legacyResourceId }
                inventoryLevels(first: 50) {
                  edges {
                    node {
                      available
                      location { id legacyResourceId name }
                    }
                  }
                }
              }
            }
            """,
            variables={"id": gid},
        )
        item = (data.get("data") or {}).get("inventoryItem") or {}
        if not item:
            return
        children = [edge["node"] for edge in item.get("inventoryLevels", {}).get("edges", [])]
        self._import_inventory_item(item, children)

    def _apply_inventory_level(self, product, shopify_location_id, available):
        if product is None:
            return
        location_binding = self.env["shopify.location.binding"].get_binding(
            self, shopify_id=shopify_location_id
        )
        if not location_binding:
            if self.inventory_sync_direction in {"shopify_to_odoo", "bidirectional"}:
                self._import_location_by_id(shopify_location_id)
                location_binding = self.env["shopify.location.binding"].get_binding(
                    self, shopify_id=shopify_location_id
                )
            if not location_binding:
                return
        location = location_binding.odoo_id
        quantity = float(available or 0.0)
        current = self.env["stock.quant"]._get_available_quantity(product, location)
        delta = quantity - current
        if abs(delta) < 0.0001:
            return
        self.env["stock.quant"]._update_available_quantity(product, location, delta)

    def _import_location_by_id(self, shopify_location_id):
        gid = f"gid://shopify/Location/{shopify_location_id}"
        data = self.graphql(
            """
            query ($id: ID!) {
              location(id: $id) {
                id
                legacyResourceId
                name
                isActive
                address {
                  address1
                  address2
                  city
                  province
                  country
                  zip
                  phone
                }
              }
            }
            """,
            variables={"id": gid},
        )
        location = (data.get("data") or {}).get("location")
        if location:
            self._import_location(location)

    def _catch_up_inventory(self):
        if self.inventory_sync_direction not in {"shopify_to_odoo", "bidirectional"}:
            return
        self._queue_bulk_operation("inventory", self._bulk_query_inventory())

    def _reconcile_inventory(self):
        if self.inventory_sync_direction not in {"shopify_to_odoo", "bidirectional"}:
            return
        self._queue_bulk_operation("inventory", self._bulk_query_inventory())

    def export_inventory_levels(self, product, location):
        if self.inventory_sync_direction not in {"odoo_to_shopify", "bidirectional"}:
            return
        location_binding = self.env["shopify.location.binding"].search(
            [("backend_id", "=", self.id), ("odoo_id", "=", location.id)], limit=1
        )
        if not location_binding or not (location_binding.shopify_gid or location_binding.shopify_id):
            return
        inventory_binding = self.env["shopify.inventoryitem.binding"].search(
            [
                ("backend_id", "=", self.id),
                ("odoo_id", "=", product.id),
            ],
            limit=1,
        )
        if not inventory_binding or not (inventory_binding.shopify_gid or inventory_binding.shopify_id):
            return
        quantity = self.env["stock.quant"]._get_available_quantity(product, location)
        inventory_gid = inventory_binding.shopify_gid or f"gid://shopify/InventoryItem/{inventory_binding.shopify_id}"
        location_gid = location_binding.shopify_gid or f"gid://shopify/Location/{location_binding.shopify_id}"
        self._set_shopify_inventory(inventory_gid, location_gid, quantity)

    def _set_shopify_inventory(self, inventory_gid, location_gid, quantity):
        mutation = """
        mutation inventorySetQuantities($input: InventorySetQuantitiesInput!) {
          inventorySetQuantities(input: $input) {
            userErrors { field message }
          }
        }
        """
        payload = {
            "name": "available",
            "ignoreCompareQuantity": True,
            "quantities": [
                {
                    "inventoryItemId": inventory_gid,
                    "locationId": location_gid,
                    "quantity": int(round(quantity)),
                }
            ],
        }
        data = self.graphql(mutation, variables={"input": payload})
        errors = (data.get("data") or {}).get("inventorySetQuantities", {}).get("userErrors") or []
        if errors:
            raise UserError(_("Inventory update error: %s") % errors)


class StockMove(models.Model):
    _inherit = "stock.move"

    def _action_done(self):
        res = super()._action_done()
        if self.env.context.get("shopify_sync_skip"):
            return res
        self._queue_shopify_inventory_export()
        return res

    def _queue_shopify_inventory_export(self):
        moves = self.filtered(lambda m: m.product_id and m.location_dest_id.usage == "internal")
        if not moves:
            return
        combos = set()
        for move in moves:
            combos.add((move.product_id.id, move.location_dest_id.id))
        for product_id, location_id in combos:
            product = self.env["product.product"].browse(product_id)
            location = self.env["stock.location"].browse(location_id)
            bindings = self.env["shopify.location.binding"].sudo().search(
                [("odoo_id", "=", location.id)]
            )
            for binding in bindings:
                backend = binding.backend_id
                if backend.inventory_sync_mode != "realtime":
                    continue
                if not hasattr(backend, "with_delay"):
                    continue
                backend.with_delay(
                    channel=backend._job_channel("low"),
                    description=_("Export Shopify inventory for %s") % product.display_name,
                ).export_inventory_levels(product, location)
