import base64
import logging

import requests

from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.tools import html2plaintext

_logger = logging.getLogger(__name__)


class ShopifyBackend(models.Model):
    _inherit = "shopify.backend"

    def _webhook_products_create(self, event):
        if self.product_sync_direction not in {"shopify_to_odoo", "bidirectional"}:
            return
        self._import_product_from_payload(event.raw_body)

    def _webhook_products_update(self, event):
        if self.product_sync_direction not in {"shopify_to_odoo", "bidirectional"}:
            return
        self._import_product_from_payload(event.raw_body)

    def _webhook_products_delete(self, event):
        if self.product_sync_direction not in {"shopify_to_odoo", "bidirectional"}:
            return
        payload = event.raw_body or {}
        shopify_id = payload.get("id")
        shopify_gid = payload.get("admin_graphql_api_id")
        binding = self.env["shopify.product.template.binding"].get_binding(
            self, shopify_id=shopify_id, shopify_gid=shopify_gid
        )
        if binding and self.archive_deleted_products:
            binding.odoo_id.with_context(shopify_sync_skip=True).write({"active": False})
            self._log_integration(
                "product",
                "import",
                _("Archived product %s from Shopify delete webhook") % binding.odoo_id.display_name,
                external_id=shopify_id,
            )

    def _export_product_binding(self, binding):
        self.ensure_one()
        template = binding.odoo_id
        if self.product_sync_direction not in {"odoo_to_shopify", "bidirectional"}:
            return
        input_data = {
            "title": template.name,
            "bodyHtml": template.description_sale or "",
            "vendor": template.shopify_vendor or "",
            "productType": template.shopify_product_type or "",
            "tags": [tag.strip() for tag in (template.shopify_tags or "").split(",") if tag.strip()],
        }
        status = (template.shopify_status or "active").upper()
        input_data["status"] = status

        if not binding.shopify_gid:
            if self.pricing_sync_direction in {"odoo_to_shopify", "bidirectional"}:
                variants_input = self._export_variant_inputs(template)
                if variants_input:
                    input_data["variants"] = variants_input
            mutation = """
            mutation productCreate($input: ProductInput!) {
              productCreate(input: $input) {
                product { id legacyResourceId }
                userErrors { field message }
              }
            }
            """
            data = self.graphql(mutation, variables={"input": input_data})
            payload = (data.get("data") or {}).get("productCreate") or {}
            errors = payload.get("userErrors") or []
            if errors:
                raise UserError(_("Product create error: %s") % errors)
            product = payload.get("product") or {}
            binding.write(
                {
                    "shopify_gid": product.get("id"),
                    "shopify_id": product.get("legacyResourceId"),
                    "state": "exported",
                }
            )
            self._import_product_by_id(shopify_gid=product.get("id"))
            return

        input_data["id"] = binding.shopify_gid
        mutation = """
        mutation productUpdate($input: ProductInput!) {
          productUpdate(input: $input) {
            product { id }
            userErrors { field message }
          }
        }
        """
        data = self.graphql(mutation, variables={"input": input_data})
        payload = (data.get("data") or {}).get("productUpdate") or {}
        errors = payload.get("userErrors") or []
        if errors:
            raise UserError(_("Product update error: %s") % errors)
        self._export_variants(template)

    def _webhook_topics(self):
        topics = super()._webhook_topics()
        topics.update({"products/create", "products/update", "products/delete"})
        return topics

    def _handle_bulk_operation_group(self, operation, parent, children):
        if operation.operation_type != "products":
            return super()._handle_bulk_operation_group(operation, parent, children)
        variants = []
        images = []
        for child in children:
            if child.get("__typename") in {"ProductVariant"} or child.get("sku"):
                variants.append(child)
            elif child.get("__typename") in {"MediaImage", "ProductImage"} or child.get("url"):
                images.append(child)
        self._import_product_data(parent, variants, images)

    def _import_product_from_payload(self, payload):
        if not payload:
            return
        shopify_id = payload.get("id")
        if not shopify_id:
            return
        tags = payload.get("tags")
        tag_list = []
        if tags:
            tag_list = [tag.strip() for tag in tags.split(",") if tag.strip()]
        product_data = {
            "id": payload.get("admin_graphql_api_id"),
            "legacyResourceId": shopify_id,
            "title": payload.get("title"),
            "bodyHtml": payload.get("body_html"),
            "vendor": payload.get("vendor"),
            "productType": payload.get("product_type"),
            "tags": tag_list,
            "status": payload.get("status"),
            "options": payload.get("options") or [],
        }
        variants = []
        options = payload.get("options") or []
        option_names = [opt.get("name") for opt in options if opt.get("name")]
        for variant in payload.get("variants") or []:
            selected_options = []
            for idx, name in enumerate(option_names, start=1):
                value = variant.get(f"option{idx}")
                if name and value:
                    selected_options.append({"name": name, "value": value})
            inventory_gid = None
            inventory_legacy = variant.get("inventory_item_id")
            if inventory_legacy:
                inventory_gid = f"gid://shopify/InventoryItem/{inventory_legacy}"
            variants.append(
                {
                    "id": variant.get("admin_graphql_api_id"),
                    "legacyResourceId": variant.get("id"),
                    "sku": variant.get("sku"),
                    "barcode": variant.get("barcode"),
                    "weight": variant.get("weight"),
                    "weightUnit": (variant.get("weight_unit") or "").upper(),
                    "price": variant.get("price"),
                    "compareAtPrice": variant.get("compare_at_price"),
                    "inventoryItem": {
                        "id": inventory_gid,
                        "legacyResourceId": inventory_legacy,
                    },
                    "selectedOptions": selected_options,
                }
            )
        images = []
        for image in payload.get("images") or []:
            images.append(
                {
                    "id": image.get("admin_graphql_api_id"),
                    "url": image.get("src"),
                    "altText": image.get("alt"),
                }
            )
        self._import_product_data(product_data, variants, images)

    def _import_product_by_id(self, shopify_id=None, shopify_gid=None):
        gid = shopify_gid or (f"gid://shopify/Product/{shopify_id}" if shopify_id else None)
        if not gid:
            return
        data = self.graphql(
            """
            query ($id: ID!) {
              product(id: $id) {
                id
                legacyResourceId
                title
                bodyHtml
                vendor
                productType
                tags
                status
                updatedAt
                options { name values }
                variants(first: 100) {
                  edges {
                    node {
                      id
                      legacyResourceId
                      sku
                      barcode
                      weight
                      weightUnit
                      price
                      compareAtPrice
                      inventoryItem { id legacyResourceId }
                      selectedOptions { name value }
                    }
                  }
                }
                images(first: 20) {
                  edges {
                    node { id url altText }
                  }
                }
              }
            }
            """,
            variables={"id": gid},
        )
        product = (data.get("data") or {}).get("product")
        if not product:
            return
        variants = [edge["node"] for edge in product.get("variants", {}).get("edges", [])]
        images = [edge["node"] for edge in product.get("images", {}).get("edges", [])]
        self._import_product_data(product, variants, images)

    def _import_product_data(self, product_data, variants, images):
        shopify_id = product_data.get("legacyResourceId") or product_data.get("id")
        shopify_gid = product_data.get("id")
        binding_model = self.env["shopify.product.template.binding"]
        binding = binding_model.get_binding(self, shopify_id=shopify_id, shopify_gid=shopify_gid)

        template_vals = {
            "name": product_data.get("title") or "Shopify Product",
            "description_sale": html2plaintext(product_data.get("bodyHtml") or ""),
            "shopify_vendor": product_data.get("vendor"),
            "shopify_product_type": product_data.get("productType"),
            "shopify_tags": ", ".join(product_data.get("tags") or []),
            "shopify_status": product_data.get("status"),
        }

        if binding:
            template = binding.odoo_id.with_context(shopify_sync_skip=True)
            template.write(template_vals)
        else:
            if not self.auto_create_products:
                return
            template_vals.update({"detailed_type": "product"})
            template = self.env["product.template"].with_context(shopify_sync_skip=True).create(
                template_vals
            )
            binding = binding_model.create_or_update_binding(
                self, template, shopify_id=shopify_id, shopify_gid=shopify_gid
            )

        self._apply_product_status(template, product_data.get("status"))
        self._sync_product_options(template, product_data.get("options") or [])
        variant_records = self._sync_variants(template, variants)
        self._sync_images(template, images)
        self._sync_product_tags(template, product_data.get("tags") or [])

        template.write({"shopify_status": product_data.get("status")})
        binding.write({"last_sync_at": fields.Datetime.now(), "state": "imported"})

        self._sync_template_price(template, variant_records)
        self._log_integration(
            "product",
            "import",
            _("Imported product %s") % template.display_name,
            external_id=shopify_id,
        )

    def _apply_product_status(self, template, status):
        if not status:
            return
        if status == "archived" and self.archive_deleted_products:
            template.with_context(shopify_sync_skip=True).write({"active": False})
        elif status == "active" and not template.active:
            template.with_context(shopify_sync_skip=True).write({"active": True})

    def _sync_product_options(self, template, options):
        if not options:
            return
        attribute_lines = []
        for option in options:
            name = option.get("name")
            values = option.get("values") or []
            if not name or not values:
                continue
            attribute = self.env["product.attribute"].search([("name", "=", name)], limit=1)
            if not attribute:
                attribute = self.env["product.attribute"].create({"name": name})
            value_ids = []
            for value in values:
                attr_value = self.env["product.attribute.value"].search(
                    [("name", "=", value), ("attribute_id", "=", attribute.id)], limit=1
                )
                if not attr_value:
                    attr_value = self.env["product.attribute.value"].create(
                        {"name": value, "attribute_id": attribute.id}
                    )
                value_ids.append(attr_value.id)
            attribute_lines.append(
                (0, 0, {"attribute_id": attribute.id, "value_ids": [(6, 0, value_ids)]})
            )
        if attribute_lines:
            template.with_context(shopify_sync_skip=True).write(
                {"attribute_line_ids": [(5, 0, 0)] + attribute_lines}
            )

    def _sync_variants(self, template, variants):
        variant_records = []
        for variant_data in variants:
            variant = self._find_variant(template, variant_data)
            if not variant:
                variant = template.product_variant_id
            variant_vals = {}
            if variant_data.get("sku"):
                variant_vals["default_code"] = variant_data.get("sku")
            if variant_data.get("barcode"):
                variant_vals["barcode"] = variant_data.get("barcode")
            weight = self._convert_weight(variant_data.get("weight"), variant_data.get("weightUnit"))
            if weight is not None:
                variant_vals["weight"] = weight
            price = self._safe_float(variant_data.get("price"))
            compare = self._safe_float(variant_data.get("compareAtPrice"))
            if price is not None:
                variant_vals["shopify_price"] = price
            if compare is not None:
                variant_vals["shopify_compare_at_price"] = compare
            if variant_vals:
                variant.with_context(shopify_sync_skip=True).write(variant_vals)

            binding_model = self.env["shopify.product.variant.binding"]
            binding_model.create_or_update_binding(
                self,
                variant,
                shopify_id=variant_data.get("legacyResourceId"),
                shopify_gid=variant_data.get("id"),
            )
            inventory_item = variant_data.get("inventoryItem") or {}
            if inventory_item.get("legacyResourceId") and "shopify.inventoryitem.binding" in self.env:
                self.env["shopify.inventoryitem.binding"].create_or_update_binding(
                    self,
                    variant,
                    shopify_id=inventory_item.get("legacyResourceId"),
                    shopify_gid=inventory_item.get("id"),
                )
            variant_records.append(variant)
        return variant_records

    def _sync_template_price(self, template, variants):
        if not variants:
            return
        prices = [v.shopify_price for v in variants if v.shopify_price]
        if not prices:
            return
        if len(variants) == 1:
            template.with_context(shopify_sync_skip=True).write({"list_price": prices[0]})
        else:
            template.with_context(shopify_sync_skip=True).write({"list_price": min(prices)})

    def _sync_images(self, template, images):
        if not images:
            return
        first_image = images[0]
        image_data = self._fetch_image(first_image.get("url"))
        if image_data:
            template.with_context(shopify_sync_skip=True).write({"image_1920": image_data})
        extra_images = images[1:]
        image_model = self.env["product.image"]
        for image in extra_images:
            data = self._fetch_image(image.get("url"))
            if not data:
                continue
            image_model.create(
                {
                    "name": image.get("altText") or template.name,
                    "product_tmpl_id": template.id,
                    "image_1920": data,
                }
            )

    def _sync_product_tags(self, template, tags):
        if not tags:
            return
        tag_ids = []
        for tag in tags:
            tag_record = self.env["product.tag"].search([("name", "=", tag)], limit=1)
            if not tag_record:
                tag_record = self.env["product.tag"].create({"name": tag})
            tag_ids.append(tag_record.id)
        template.with_context(shopify_sync_skip=True).write({"product_tag_ids": [(6, 0, tag_ids)]})

    def _fetch_image(self, url):
        if not url:
            return None
        try:
            response = requests.get(url, timeout=15)
            response.raise_for_status()
        except requests.RequestException:
            _logger.warning("Failed to download Shopify image %s", url)
            return None
        return base64.b64encode(response.content)

    def _find_variant(self, template, variant_data):
        sku = variant_data.get("sku")
        if sku:
            variant = self.env["product.product"].search(
                [("product_tmpl_id", "=", template.id), ("default_code", "=", sku)],
                limit=1,
            )
            if variant:
                return variant
        selected = variant_data.get("selectedOptions") or []
        if not selected:
            return template.product_variant_id
        value_ids = []
        for option in selected:
            attr = self.env["product.attribute"].search(
                [("name", "=", option.get("name"))], limit=1
            )
            if not attr:
                continue
            value = self.env["product.attribute.value"].search(
                [("attribute_id", "=", attr.id), ("name", "=", option.get("value"))],
                limit=1,
            )
            if value:
                value_ids.append(value.id)
        if not value_ids:
            return template.product_variant_id
        for variant in template.product_variant_ids:
            if set(variant.product_template_attribute_value_ids.attribute_value_id.ids) == set(
                value_ids
            ):
                return variant
        return template.product_variant_id

    def _safe_float(self, value):
        if value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def _convert_weight(self, weight, unit):
        if weight is None:
            return None
        try:
            weight = float(weight)
        except (TypeError, ValueError):
            return None
        unit = (unit or "").upper()
        if unit == "GRAMS":
            return weight / 1000.0
        if unit == "KILOGRAMS":
            return weight
        if unit == "OUNCES":
            return weight * 0.0283495
        if unit == "POUNDS":
            return weight * 0.453592
        return weight

    def _export_variant_inputs(self, template):
        inputs = []
        for variant in template.product_variant_ids:
            inputs.append(self._variant_input_payload(variant))
        return inputs

    def _export_variants(self, template):
        if self.pricing_sync_direction not in {"odoo_to_shopify", "bidirectional"}:
            return
        for variant in template.product_variant_ids:
            binding = self.env["shopify.product.variant.binding"].search(
                [("odoo_id", "=", variant.id), ("backend_id", "=", self.id)],
                limit=1,
            )
            if not binding or not binding.shopify_gid:
                continue
            mutation = """
            mutation productVariantUpdate($input: ProductVariantInput!) {
              productVariantUpdate(input: $input) {
                productVariant { id }
                userErrors { field message }
              }
            }
            """
            data = self.graphql(
                mutation,
                variables={"input": self._variant_input_payload(variant, binding.shopify_gid)},
            )
            payload = (data.get("data") or {}).get("productVariantUpdate") or {}
            errors = payload.get("userErrors") or []
            if errors:
                raise UserError(_("Variant update error: %s") % errors)

    def _variant_input_payload(self, variant, gid=None):
        price = variant.shopify_price or variant.lst_price
        payload = {
            "sku": variant.default_code or "",
            "barcode": variant.barcode or "",
            "price": str(price),
            "weight": variant.weight or 0.0,
            "weightUnit": "KILOGRAMS",
        }
        if gid:
            payload["id"] = gid
        return payload


class ShopifyProductTemplateBinding(models.Model):
    _inherit = "shopify.product.template.binding"

    def queue_export(self):
        for binding in self:
            backend = binding.backend_id
            if backend.product_sync_direction not in {"odoo_to_shopify", "bidirectional"}:
                continue
            if not hasattr(binding, "with_delay"):
                continue
            binding.with_delay(
                channel=backend._job_channel("normal"),
                description=_("Export Shopify product %s") % binding.odoo_id.display_name,
            ).export_binding()

    def export_binding(self):
        for binding in self:
            binding.backend_id._export_product_binding(binding)


class ProductTemplate(models.Model):
    _inherit = "product.template"

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        if self.env.context.get("shopify_sync_skip"):
            return records
        records._queue_shopify_export()
        return records

    def write(self, vals):
        res = super().write(vals)
        if self.env.context.get("shopify_sync_skip"):
            return res
        self._queue_shopify_export()
        return res

    def _queue_shopify_export(self):
        binding_model = self.env["shopify.product.template.binding"].sudo()
        bindings = binding_model.search(
            [("odoo_id", "in", self.ids)]
        )
        for binding in bindings:
            binding.queue_export()

    def action_export_to_shopify(self):
        backends = self.env["shopify.backend"].sudo().search(
            [("product_sync_direction", "in", ("odoo_to_shopify", "bidirectional"))]
        )
        binding_model = self.env["shopify.product.template.binding"].sudo()
        for template in self:
            for backend in backends:
                binding = binding_model.create_or_update_binding(backend, template)
                binding.queue_export()
        return True


class ProductProduct(models.Model):
    _inherit = "product.product"

    def action_export_to_shopify(self):
        templates = self.mapped("product_tmpl_id")
        return templates.action_export_to_shopify()
