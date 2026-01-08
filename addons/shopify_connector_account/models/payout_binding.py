from odoo import fields, models


class ShopifyPayoutBinding(models.Model):
    _name = "shopify.payout.binding"
    _description = "Shopify Payout Binding"
    _inherit = ["shopify.binding.mixin"]

    odoo_id = fields.Many2one("account.move", required=True, ondelete="cascade")

    _sql_constraints = [
        (
            "shopify_payout_unique",
            "unique(backend_id, shopify_id)",
            "Shopify payout ID must be unique per backend.",
        ),
        (
            "shopify_payout_odoo_unique",
            "unique(backend_id, odoo_id)",
            "Odoo payout must be linked once per backend.",
        ),
    ]
