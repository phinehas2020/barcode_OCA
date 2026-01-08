import logging
from datetime import timedelta

import pytz
from dateutil import parser

from odoo import api, fields, models, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class ShopifyBackend(models.Model):
    _inherit = "shopify.backend"

    def _webhook_orders_create(self, event):
        if self.order_sync_direction not in {"shopify_to_odoo", "bidirectional"}:
            return
        self._import_order_from_payload(event.raw_body)

    def _webhook_orders_updated(self, event):
        if self.order_sync_direction not in {"shopify_to_odoo", "bidirectional"}:
            return
        self._import_order_from_payload(event.raw_body)

    def _webhook_orders_cancelled(self, event):
        if self.order_sync_direction not in {"shopify_to_odoo", "bidirectional"}:
            return
        payload = event.raw_body or {}
        shopify_id = payload.get("id")
        binding = self.env["shopify.order.binding"].get_binding(self, shopify_id=shopify_id)
        if binding and binding.odoo_id:
            try:
                binding.odoo_id.action_cancel()
            except Exception:
                _logger.warning("Failed to cancel Odoo order for Shopify %s", shopify_id)

    def _webhook_refunds_create(self, event):
        if self.order_sync_direction not in {"shopify_to_odoo", "bidirectional"}:
            return
        self._import_refund_from_payload(event.raw_body)

    def _webhook_fulfillments_create(self, event):
        self._import_fulfillment_from_payload(event.raw_body)

    def _webhook_fulfillments_update(self, event):
        self._import_fulfillment_from_payload(event.raw_body)

    def _webhook_topics(self):
        topics = super()._webhook_topics()
        topics.update(
            {
                "orders/create",
                "orders/updated",
                "orders/cancelled",
                "fulfillments/create",
                "fulfillments/update",
                "refunds/create",
            }
        )
        return topics

    def _handle_bulk_operation_group(self, operation, parent, children):
        if operation.operation_type == "orders":
            order_data = self._normalize_order_graphql(parent, children)
            self._import_order_data(order_data)
            return
        if operation.operation_type == "customers":
            self._import_customer_data(parent)
            return
        return super()._handle_bulk_operation_group(operation, parent, children)

    def _import_order_from_payload(self, payload):
        if not payload:
            return
        order_data = self._normalize_order_payload(payload)
        if not order_data:
            return
        binding = self.env["shopify.order.binding"].get_binding(
            self, shopify_id=order_data.get("id"), shopify_gid=order_data.get("gid")
        )
        if not binding and payload.get("id"):
            self._import_order_by_id(payload.get("id"))
            return
        self._import_order_data(order_data)

    def _import_order_by_id(self, shopify_id=None, shopify_gid=None):
        gid = shopify_gid or (f"gid://shopify/Order/{shopify_id}" if shopify_id else None)
        if not gid:
            return
        data = self.graphql(
            """
            query ($id: ID!) {
              order(id: $id) {
                id
                legacyResourceId
                name
                createdAt
                updatedAt
                processedAt
                displayFinancialStatus
                displayFulfillmentStatus
                currencyCode
                totalPriceSet { shopMoney { amount currencyCode } }
                totalDiscountsSet { shopMoney { amount currencyCode } }
                totalShippingPriceSet { shopMoney { amount currencyCode } }
                totalTaxSet { shopMoney { amount currencyCode } }
                customer {
                  id
                  legacyResourceId
                  email
                  phone
                  firstName
                  lastName
                  displayName
                }
                shippingAddress {
                  address1
                  address2
                  city
                  province
                  country
                  zip
                  phone
                  name
                }
                billingAddress {
                  address1
                  address2
                  city
                  province
                  country
                  zip
                  phone
                  name
                }
                lineItems(first: 100) {
                  edges {
                    node {
                      id
                      sku
                      title
                      quantity
                      originalUnitPriceSet { shopMoney { amount currencyCode } }
                      discountedUnitPriceSet { shopMoney { amount currencyCode } }
                      variant { id legacyResourceId }
                      taxLines { title rate priceSet { shopMoney { amount currencyCode } } }
                    }
                  }
                }
                shippingLines(first: 10) {
                  edges {
                    node {
                      title
                      priceSet { shopMoney { amount currencyCode } }
                      taxLines { title rate priceSet { shopMoney { amount currencyCode } } }
                    }
                  }
                }
              }
            }
            """,
            variables={"id": gid},
        )
        order = (data.get("data") or {}).get("order")
        if not order:
            return
        children = []
        for edge in order.get("lineItems", {}).get("edges", []):
            children.append(edge.get("node"))
        for edge in order.get("shippingLines", {}).get("edges", []):
            children.append({"__typename": "ShippingLine", **edge.get("node", {})})
        order_data = self._normalize_order_graphql(order, children)
        self._import_order_data(order_data)

    def _import_order_data(self, order_data):
        if not order_data:
            return
        binding_model = self.env["shopify.order.binding"]
        binding = binding_model.get_binding(
            self, shopify_id=order_data.get("id"), shopify_gid=order_data.get("gid")
        )

        partner = self._get_or_create_customer(order_data.get("customer"))
        invoice_partner = self._get_or_create_address(partner, order_data.get("billing_address"), "invoice")
        shipping_partner = self._get_or_create_address(partner, order_data.get("shipping_address"), "delivery")

        currency = self._get_currency(order_data.get("currency"))
        order_vals = {
            "partner_id": partner.id,
            "partner_invoice_id": invoice_partner.id,
            "partner_shipping_id": shipping_partner.id,
            "pricelist_id": self.pricelist_id.id if self.pricelist_id else False,
            "company_id": self.company_id.id,
            "currency_id": currency.id,
            "shopify_order_name": order_data.get("name"),
            "shopify_financial_status": order_data.get("financial_status"),
            "shopify_fulfillment_status": order_data.get("fulfillment_status"),
            "shopify_backend_id": self.id,
        }
        if "warehouse_id" in self.env["sale.order"]._fields:
            order_vals["warehouse_id"] = self.default_warehouse_id.id if self.default_warehouse_id else False

        if binding:
            order = binding.odoo_id.with_context(shopify_sync_skip=True)
            order.write(order_vals)
        else:
            order_vals["date_order"] = order_data.get("processed_at") or fields.Datetime.now()
            order = self.env["sale.order"].with_context(shopify_sync_skip=True).create(order_vals)
            binding = binding_model.create_or_update_binding(
                self, order, shopify_id=order_data.get("id"), shopify_gid=order_data.get("gid")
            )

        self._sync_order_lines(order, order_data)
        self._apply_order_discounts(order, order_data)
        self._apply_shipping_lines(order, order_data)

        if order_data.get("financial_status") in {"paid", "authorized"} and self.auto_confirm_orders:
            if order.state in {"draft", "sent"}:
                order.action_confirm()

        self._log_integration(
            "order",
            "import",
            _("Imported order %s") % order.name,
            external_id=order_data.get("id"),
        )
        self.last_order_sync = fields.Datetime.now()

    def _normalize_order_payload(self, payload):
        if not payload:
            return None
        line_items = []
        for line in payload.get("line_items") or []:
            line_items.append(
                {
                    "id": line.get("id"),
                    "title": line.get("title"),
                    "sku": line.get("sku"),
                    "quantity": line.get("quantity"),
                    "price": line.get("price"),
                    "variant_id": line.get("variant_id"),
                    "tax_lines": line.get("tax_lines") or [],
                }
            )
        shipping_lines = []
        for line in payload.get("shipping_lines") or []:
            shipping_lines.append(
                {
                    "id": line.get("id"),
                    "title": line.get("title"),
                    "price": line.get("price"),
                    "tax_lines": line.get("tax_lines") or [],
                }
            )
        customer = payload.get("customer") or {}
        full_name = " ".join(
            part for part in [customer.get("first_name"), customer.get("last_name")] if part
        )
        return {
            "id": payload.get("id"),
            "gid": payload.get("admin_graphql_api_id"),
            "name": payload.get("name"),
            "processed_at": self._parse_dt(payload.get("processed_at")),
            "financial_status": payload.get("financial_status"),
            "fulfillment_status": payload.get("fulfillment_status"),
            "currency": payload.get("currency"),
            "customer": {
                "id": customer.get("id"),
                "gid": customer.get("admin_graphql_api_id"),
                "email": customer.get("email"),
                "phone": customer.get("phone"),
                "first_name": customer.get("first_name"),
                "last_name": customer.get("last_name"),
                "name": full_name or customer.get("email"),
            }
            if customer
            else None,
            "shipping_address": payload.get("shipping_address"),
            "billing_address": payload.get("billing_address"),
            "line_items": line_items,
            "shipping_lines": shipping_lines,
            "discount_total": self._safe_float(payload.get("total_discounts")),
        }

    def _normalize_order_graphql(self, parent, children):
        line_items = []
        shipping_lines = []
        for child in children:
            if child.get("__typename") == "ShippingLine" or "priceSet" in child:
                shipping_lines.append(
                    {
                        "id": child.get("id"),
                        "title": child.get("title"),
                        "price": (child.get("priceSet") or {}).get("shopMoney", {}).get("amount"),
                        "tax_lines": child.get("taxLines") or [],
                    }
                )
            else:
                line_items.append(
                    {
                        "id": child.get("id"),
                        "title": child.get("title"),
                        "sku": child.get("sku"),
                        "quantity": child.get("quantity"),
                        "price": (child.get("discountedUnitPriceSet") or {}).get("shopMoney", {}).get("amount"),
                        "variant_id": (child.get("variant") or {}).get("legacyResourceId"),
                        "variant_gid": (child.get("variant") or {}).get("id"),
                        "tax_lines": child.get("taxLines") or [],
                    }
                )
        customer = parent.get("customer") or {}
        discount_total = (parent.get("totalDiscountsSet") or {}).get("shopMoney", {}).get("amount")
        return {
            "id": parent.get("legacyResourceId"),
            "gid": parent.get("id"),
            "name": parent.get("name"),
            "processed_at": self._parse_dt(parent.get("processedAt") or parent.get("createdAt")),
            "financial_status": (parent.get("displayFinancialStatus") or "").lower(),
            "fulfillment_status": (parent.get("displayFulfillmentStatus") or "").lower(),
            "currency": parent.get("currencyCode"),
            "customer": {
                "id": customer.get("legacyResourceId"),
                "gid": customer.get("id"),
                "email": customer.get("email"),
                "phone": customer.get("phone"),
                "first_name": customer.get("firstName"),
                "last_name": customer.get("lastName"),
                "name": customer.get("displayName"),
            }
            if customer
            else None,
            "shipping_address": parent.get("shippingAddress"),
            "billing_address": parent.get("billingAddress"),
            "line_items": line_items,
            "shipping_lines": shipping_lines,
            "discount_total": self._safe_float(discount_total),
        }

    def _sync_order_lines(self, order, order_data):
        line_model = self.env["sale.order.line"].with_context(shopify_sync_skip=True)
        for line in order_data.get("line_items") or []:
            line_id = line.get("id")
            existing = order.order_line.filtered(lambda l: l.shopify_line_id == str(line_id))
            product = self._find_product_for_line(line)
            vals = {
                "order_id": order.id,
                "product_id": product.id,
                "name": line.get("title") or product.display_name,
                "product_uom_qty": float(line.get("quantity") or 1.0),
                "price_unit": self._safe_float(line.get("price")) or 0.0,
                "shopify_line_id": str(line_id) if line_id else False,
            }
            tax_ids = self._map_tax_lines(line.get("tax_lines") or [])
            if tax_ids:
                vals["tax_id"] = [(6, 0, tax_ids)]
            if existing:
                existing.write(vals)
            else:
                line_model.create(vals)

    def _apply_shipping_lines(self, order, order_data):
        shipping_product = self.get_shipping_product()
        for line in order_data.get("shipping_lines") or []:
            line_id = line.get("id") or f"shipping-{line.get('title')}"
            existing = order.order_line.filtered(lambda l: l.shopify_line_id == str(line_id))
            vals = {
                "order_id": order.id,
                "product_id": shipping_product.id,
                "name": line.get("title") or shipping_product.display_name,
                "product_uom_qty": 1.0,
                "price_unit": self._safe_float(line.get("price")) or 0.0,
                "shopify_line_id": str(line_id),
            }
            tax_ids = self._map_tax_lines(line.get("tax_lines") or [])
            if tax_ids:
                vals["tax_id"] = [(6, 0, tax_ids)]
            if existing:
                existing.write(vals)
            else:
                self.env["sale.order.line"].with_context(shopify_sync_skip=True).create(vals)

    def _apply_order_discounts(self, order, order_data):
        discount_total = order_data.get("discount_total") or 0.0
        discount_product = self.get_discount_product()
        line_id = "discount"
        existing = order.order_line.filtered(lambda l: l.shopify_line_id == line_id)
        if discount_total and discount_total > 0:
            vals = {
                "order_id": order.id,
                "product_id": discount_product.id,
                "name": discount_product.display_name,
                "product_uom_qty": 1.0,
                "price_unit": -abs(discount_total),
                "shopify_line_id": line_id,
            }
            if existing:
                existing.write(vals)
            else:
                self.env["sale.order.line"].with_context(shopify_sync_skip=True).create(vals)
        elif existing:
            if order.state in {"draft", "sent"}:
                existing.unlink()
            else:
                existing.write({"price_unit": 0.0})

    def _find_product_for_line(self, line):
        variant_id = line.get("variant_id")
        variant_gid = line.get("variant_gid")
        if variant_id or variant_gid:
            binding = self.env["shopify.product.variant.binding"].get_binding(
                self, shopify_id=variant_id, shopify_gid=variant_gid
            )
            if binding:
                return binding.odoo_id
        sku = line.get("sku")
        if sku:
            product = self.env["product.product"].search([("default_code", "=", sku)], limit=1)
            if product:
                return product
        return self._get_placeholder_product()

    def _get_placeholder_product(self):
        product = self.env["product.product"].search(
            [("default_code", "=", "SHOPIFY_ITEM")], limit=1
        )
        if product:
            return product
        return self.env["product.product"].create(
            {
                "name": "Shopify Item",
                "default_code": "SHOPIFY_ITEM",
                "detailed_type": "service",
                "company_id": self.company_id.id,
            }
        )

    def _map_tax_lines(self, tax_lines):
        tax_ids = []
        for line in tax_lines:
            name = line.get("title") or "Shopify Tax"
            rate = self._safe_float(line.get("rate"))
            if rate is None:
                continue
            tax = self._get_or_create_tax(name, rate * 100)
            tax_ids.append(tax.id)
        return tax_ids

    def _get_or_create_customer(self, customer_data):
        if not customer_data:
            return self.env["res.partner"].create({"name": "Shopify Guest"})
        binding_model = self.env["shopify.customer.binding"]
        binding = binding_model.get_binding(
            self, shopify_id=customer_data.get("id"), shopify_gid=customer_data.get("gid")
        )
        if binding:
            return binding.odoo_id
        partner = None
        email = customer_data.get("email")
        if email:
            partner = self.env["res.partner"].search([("email", "=", email)], limit=1)
        if not partner:
            if not self.auto_create_customers:
                partner = self.env["res.partner"].create({"name": "Shopify Guest"})
            else:
                name = customer_data.get("name") or "Shopify Customer"
                partner = self.env["res.partner"].create(
                    {
                        "name": name,
                        "email": email,
                        "phone": customer_data.get("phone"),
                    }
                )
        binding_model.create_or_update_binding(
            self, partner, shopify_id=customer_data.get("id"), shopify_gid=customer_data.get("gid")
        )
        return partner

    def _import_customer_data(self, data):
        customer = {
            "id": data.get("legacyResourceId"),
            "gid": data.get("id"),
            "email": data.get("email"),
            "phone": data.get("phone"),
            "first_name": data.get("firstName"),
            "last_name": data.get("lastName"),
            "name": data.get("displayName"),
        }
        self._get_or_create_customer(customer)

    def _get_or_create_address(self, partner, address_data, addr_type):
        if not address_data:
            return partner
        values = self._address_vals(address_data)
        values["type"] = addr_type
        existing = partner.child_ids.filtered(
            lambda a: a.type == addr_type
            and a.street == values.get("street")
            and a.zip == values.get("zip")
        )
        if existing:
            existing.write(values)
            return existing[0]
        return self.env["res.partner"].create({**values, "parent_id": partner.id})

    def _address_vals(self, data):
        country = self.env["res.country"].search([("name", "=", data.get("country"))], limit=1)
        state = None
        if country and data.get("province"):
            state = self.env["res.country.state"].search(
                [("name", "=", data.get("province")), ("country_id", "=", country.id)],
                limit=1,
            )
        return {
            "name": data.get("name") or "Shopify Address",
            "street": data.get("address1"),
            "street2": data.get("address2"),
            "city": data.get("city"),
            "zip": data.get("zip"),
            "phone": data.get("phone"),
            "country_id": country.id if country else False,
            "state_id": state.id if state else False,
        }

    def _get_currency(self, code):
        if not code:
            return self.company_id.currency_id
        currency = self.env["res.currency"].search([("name", "=", code)], limit=1)
        return currency or self.company_id.currency_id

    def _parse_dt(self, value):
        if not value:
            return False
        try:
            parsed = parser.isoparse(value)
        except (TypeError, ValueError):
            return False
        if parsed.tzinfo:
            parsed = parsed.astimezone(pytz.UTC).replace(tzinfo=None)
        return fields.Datetime.to_string(parsed)

    def _safe_float(self, value):
        if value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def _catch_up_orders(self):
        if self.order_sync_direction not in {"shopify_to_odoo", "bidirectional"}:
            return
        since = self.last_order_sync or (fields.Datetime.now() - timedelta(days=self.import_orders_days or 1))
        since_iso = fields.Datetime.to_string(since).replace(" ", "T") + "Z"
        cursor = None
        while True:
            data = self.graphql(self._order_catch_up_query(), variables={"since": since_iso, "cursor": cursor})
            orders = (data.get("data") or {}).get("orders") or {}
            edges = orders.get("edges", [])
            for edge in edges:
                node = edge.get("node") or {}
                children = []
                for child in node.get("lineItems", {}).get("edges", []):
                    children.append(child.get("node"))
                for child in node.get("shippingLines", {}).get("edges", []):
                    children.append({"__typename": "ShippingLine", **child.get("node", {})})
                self._import_order_data(self._normalize_order_graphql(node, children))
            page = orders.get("pageInfo") or {}
            if not page.get("hasNextPage"):
                break
            cursor = page.get("endCursor")
        self.last_order_sync = fields.Datetime.now()

    def _order_catch_up_query(self):
        return """
        query ($since: String!, $cursor: String) {
          orders(first: 50, after: $cursor, query: "updated_at:>=$since") {
            pageInfo { hasNextPage endCursor }
            edges {
              node {
                id
                legacyResourceId
                name
                createdAt
                updatedAt
                processedAt
                displayFinancialStatus
                displayFulfillmentStatus
                currencyCode
                totalPriceSet { shopMoney { amount currencyCode } }
                totalDiscountsSet { shopMoney { amount currencyCode } }
                totalShippingPriceSet { shopMoney { amount currencyCode } }
                totalTaxSet { shopMoney { amount currencyCode } }
                customer {
                  id
                  legacyResourceId
                  email
                  phone
                  firstName
                  lastName
                  displayName
                }
                shippingAddress { address1 address2 city province country zip phone name }
                billingAddress { address1 address2 city province country zip phone name }
                lineItems(first: 100) {
                  edges {
                    node {
                      id
                      sku
                      title
                      quantity
                      originalUnitPriceSet { shopMoney { amount currencyCode } }
                      discountedUnitPriceSet { shopMoney { amount currencyCode } }
                      variant { id legacyResourceId }
                      taxLines { title rate priceSet { shopMoney { amount currencyCode } } }
                    }
                  }
                }
                shippingLines(first: 10) {
                  edges {
                    node {
                      title
                      priceSet { shopMoney { amount currencyCode } }
                      taxLines { title rate priceSet { shopMoney { amount currencyCode } } }
                    }
                  }
                }
              }
            }
          }
        }
        """

    def _import_fulfillment_from_payload(self, payload):
        if not payload:
            return
        order_id = payload.get("order_id")
        if not order_id:
            return
        binding = self.env["shopify.order.binding"].get_binding(self, shopify_id=order_id)
        if not binding or not binding.odoo_id:
            return
        tracking = payload.get("tracking_number") or payload.get("tracking_numbers")
        if isinstance(tracking, list):
            tracking = tracking[0] if tracking else None
        if tracking:
            for picking in binding.odoo_id.picking_ids:
                picking.with_context(shopify_sync_skip=True).write(
                    {"carrier_tracking_ref": tracking}
                )

    def _export_fulfillment_from_picking(self, picking):
        self.ensure_one()
        if self.fulfillment_sync_direction not in {"odoo_to_shopify", "bidirectional"}:
            return
        if not picking.sale_id:
            return
        binding = self.env["shopify.order.binding"].search(
            [("odoo_id", "=", picking.sale_id.id), ("backend_id", "=", self.id)],
            limit=1,
        )
        if not binding or not binding.shopify_gid:
            return
        fulfillment_orders = self._fetch_fulfillment_orders(binding.shopify_gid)
        if not fulfillment_orders:
            return
        line_qty = self._picking_line_quantities(picking)
        line_items_by_fulfillment = []
        for order in fulfillment_orders:
            items = []
            for line in order.get("lineItems", []):
                line_item_id = (line.get("lineItem") or {}).get("id")
                sale_line = self.env["sale.order.line"].search(
                    [("shopify_line_id", "=", line_item_id)], limit=1
                )
                qty = line_qty.get(sale_line.id) if sale_line else None
                if qty:
                    items.append({"id": line.get("id"), "quantity": int(qty)})
            if items:
                line_items_by_fulfillment.append(
                    {"fulfillmentOrderId": order.get("id"), "fulfillmentOrderLineItems": items}
                )
        if not line_items_by_fulfillment:
            return
        tracking_info = None
        if picking.carrier_tracking_ref:
            tracking_info = {
                "number": picking.carrier_tracking_ref,
                "company": picking.carrier_id.name if picking.carrier_id else None,
            }
        mutation = """
        mutation fulfillmentCreateV2($fulfillment: FulfillmentV2Input!) {
          fulfillmentCreateV2(fulfillment: $fulfillment) {
            fulfillment { id status }
            userErrors { field message }
          }
        }
        """
        payload = {
            "lineItemsByFulfillmentOrder": line_items_by_fulfillment,
            "notifyCustomer": True,
        }
        if tracking_info:
            payload["trackingInfo"] = tracking_info
        data = self.graphql(mutation, variables={"fulfillment": payload})
        result = (data.get("data") or {}).get("fulfillmentCreateV2") or {}
        errors = result.get("userErrors") or []
        if errors:
            raise UserError(_("Fulfillment export error: %s") % errors)
        fulfillment = result.get("fulfillment") or {}
        if fulfillment.get("id"):
            picking.with_context(shopify_sync_skip=True).write(
                {"shopify_fulfillment_id": fulfillment.get("id")}
            )

    def _fetch_fulfillment_orders(self, order_gid):
        data = self.graphql(
            """
            query ($id: ID!) {
              order(id: $id) {
                fulfillmentOrders(first: 10) {
                  edges {
                    node {
                      id
                      lineItems(first: 50) {
                        edges {
                          node {
                            id
                            lineItem { id }
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
            """,
            variables={"id": order_gid},
        )
        orders = (data.get("data") or {}).get("order", {}).get("fulfillmentOrders", {}).get(
            "edges", []
        )
        result = []
        for edge in orders:
            node = edge.get("node") or {}
            line_items = [li.get("node") for li in node.get("lineItems", {}).get("edges", [])]
            result.append({"id": node.get("id"), "lineItems": line_items})
        return result

    def _picking_line_quantities(self, picking):
        quantities = {}
        for move_line in picking.move_line_ids:
            sale_line = move_line.move_id.sale_line_id
            if not sale_line:
                continue
            quantities.setdefault(sale_line.id, 0.0)
            quantities[sale_line.id] += move_line.qty_done
        return quantities

    def _import_refund_from_payload(self, payload):
        if not payload:
            return
        order_id = payload.get("order_id")
        if not order_id:
            return
        binding = self.env["shopify.order.binding"].get_binding(self, shopify_id=order_id)
        if not binding or not binding.odoo_id:
            return
        refund_lines = []
        for line in payload.get("refund_line_items") or []:
            refund_lines.append(
                {
                    "line_item_id": line.get("line_item_id"),
                    "quantity": line.get("quantity"),
                }
            )
        self._create_return_picking(binding.odoo_id, refund_lines)
        self._create_credit_note(binding.odoo_id, refund_lines)

    def _create_return_picking(self, order, refund_lines):
        pickings = order.picking_ids.filtered(lambda p: p.state == "done")
        if not pickings:
            return
        picking = pickings[0]
        wizard = self.env["stock.return.picking"].with_context(active_id=picking.id).create({})
        line_map = {str(line["line_item_id"]): line["quantity"] for line in refund_lines}
        for return_line in wizard.product_return_moves:
            sale_line = return_line.move_id.sale_line_id
            if not sale_line:
                continue
            qty = line_map.get(sale_line.shopify_line_id)
            if qty:
                return_line.quantity = qty
                return_line.to_refund = True
        wizard.action_create_returns()

    def _create_credit_note(self, order, refund_lines):
        if not refund_lines:
            return
        line_map = {str(line["line_item_id"]): line["quantity"] for line in refund_lines}
        lines = []
        for line in order.order_line:
            if line.shopify_line_id not in line_map:
                continue
            qty = line_map.get(line.shopify_line_id) or 0
            if qty <= 0:
                continue
            lines.append(
                (
                    0,
                    0,
                    {
                        "product_id": line.product_id.id,
                        "name": line.name,
                        "quantity": qty,
                        "price_unit": line.price_unit,
                        "tax_ids": [(6, 0, line.tax_id.ids)],
                    },
                )
            )
        if not lines:
            return
        journal = self.env["account.journal"].search(
            [("type", "=", "sale"), ("company_id", "=", order.company_id.id)], limit=1
        )
        refund = self.env["account.move"].create(
            {
                "move_type": "out_refund",
                "partner_id": order.partner_id.id,
                "invoice_origin": order.name,
                "currency_id": order.currency_id.id,
                "company_id": order.company_id.id,
                "journal_id": journal.id if journal else False,
                "invoice_line_ids": lines,
            }
        )
        if self.auto_post_refunds:
            refund.action_post()


class SaleOrder(models.Model):
    _inherit = "sale.order"

    shopify_order_name = fields.Char()
    shopify_financial_status = fields.Char()
    shopify_fulfillment_status = fields.Char()
    shopify_backend_id = fields.Many2one("shopify.backend")


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    shopify_line_id = fields.Char(index=True)


class StockPicking(models.Model):
    _inherit = "stock.picking"

    shopify_fulfillment_id = fields.Char()

    def button_validate(self):
        res = super().button_validate()
        if self.env.context.get("shopify_sync_skip"):
            return res
        for picking in self:
            if not picking.sale_id:
                continue
            bindings = self.env["shopify.order.binding"].sudo().search(
                [("odoo_id", "=", picking.sale_id.id)]
            )
            for binding in bindings:
                backend = binding.backend_id
                if not hasattr(backend, "with_delay"):
                    continue
                backend.with_delay(
                    channel=backend._job_channel("high"),
                    description=_("Export Shopify fulfillment %s") % picking.name,
                )._export_fulfillment_from_picking(picking)
        return res
