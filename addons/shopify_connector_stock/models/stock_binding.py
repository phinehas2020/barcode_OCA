from odoo import fields, models


class ShopifyLocationBinding(models.Model):
    _name = "shopify.location.binding"
    _description = "Shopify Location Binding"
    _inherit = ["shopify.binding.mixin"]

    odoo_id = fields.Many2one("stock.location", required=True, ondelete="cascade")

    _sql_constraints = [
        (
            "shopify_location_unique",
            "unique(backend_id, shopify_id)",
            "Shopify location ID must be unique per backend.",
        ),
        (
            "shopify_location_odoo_unique",
            "unique(backend_id, odoo_id)",
            "Odoo location must be linked once per backend.",
        ),
    ]


class ShopifyInventoryItemBinding(models.Model):
    _name = "shopify.inventoryitem.binding"
    _description = "Shopify Inventory Item Binding"
    _inherit = ["shopify.binding.mixin"]

    odoo_id = fields.Many2one("product.product", required=True, ondelete="cascade")

    _sql_constraints = [
        (
            "shopify_inventory_item_unique",
            "unique(backend_id, shopify_id)",
            "Shopify inventory item ID must be unique per backend.",
        ),
        (
            "shopify_inventory_item_odoo_unique",
            "unique(backend_id, odoo_id)",
            "Odoo variant must be linked once per backend.",
        ),
    ]
