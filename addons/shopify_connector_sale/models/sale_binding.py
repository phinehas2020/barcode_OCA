from odoo import fields, models


class ShopifyCustomerBinding(models.Model):
    _name = "shopify.customer.binding"
    _description = "Shopify Customer Binding"
    _inherit = ["shopify.binding.mixin"]

    odoo_id = fields.Many2one("res.partner", required=True, ondelete="cascade")

    _sql_constraints = [
        (
            "shopify_customer_unique",
            "unique(backend_id, shopify_id)",
            "Shopify customer ID must be unique per backend.",
        ),
        (
            "shopify_customer_odoo_unique",
            "unique(backend_id, odoo_id)",
            "Odoo customer must be linked once per backend.",
        ),
    ]


class ShopifyOrderBinding(models.Model):
    _name = "shopify.order.binding"
    _description = "Shopify Order Binding"
    _inherit = ["shopify.binding.mixin"]

    odoo_id = fields.Many2one("sale.order", required=True, ondelete="cascade")

    _sql_constraints = [
        (
            "shopify_order_unique",
            "unique(backend_id, shopify_id)",
            "Shopify order ID must be unique per backend.",
        ),
        (
            "shopify_order_odoo_unique",
            "unique(backend_id, odoo_id)",
            "Odoo order must be linked once per backend.",
        ),
    ]
