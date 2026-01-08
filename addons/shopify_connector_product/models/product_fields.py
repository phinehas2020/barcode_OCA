from odoo import fields, models


class ProductTemplate(models.Model):
    _inherit = "product.template"

    shopify_vendor = fields.Char()
    shopify_product_type = fields.Char()
    shopify_tags = fields.Char()
    shopify_status = fields.Selection(
        [("active", "Active"), ("draft", "Draft"), ("archived", "Archived")]
    )


class ProductVariant(models.Model):
    _inherit = "product.product"

    shopify_price = fields.Float()
    shopify_compare_at_price = fields.Float()
