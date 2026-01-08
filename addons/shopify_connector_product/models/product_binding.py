from odoo import fields, models


class ShopifyProductTemplateBinding(models.Model):
    _name = "shopify.product.template.binding"
    _description = "Shopify Product Template Binding"
    _inherit = ["shopify.binding.mixin"]

    odoo_id = fields.Many2one("product.template", required=True, ondelete="cascade")

    _sql_constraints = [
        (
            "shopify_product_template_unique",
            "unique(backend_id, shopify_id)",
            "Shopify product template ID must be unique per backend.",
        ),
        (
            "shopify_product_template_odoo_unique",
            "unique(backend_id, odoo_id)",
            "Odoo product template must be linked once per backend.",
        ),
    ]


class ShopifyProductVariantBinding(models.Model):
    _name = "shopify.product.variant.binding"
    _description = "Shopify Product Variant Binding"
    _inherit = ["shopify.binding.mixin"]

    odoo_id = fields.Many2one("product.product", required=True, ondelete="cascade")

    _sql_constraints = [
        (
            "shopify_product_variant_unique",
            "unique(backend_id, shopify_id)",
            "Shopify variant ID must be unique per backend.",
        ),
        (
            "shopify_product_variant_odoo_unique",
            "unique(backend_id, odoo_id)",
            "Odoo variant must be linked once per backend.",
        ),
    ]
