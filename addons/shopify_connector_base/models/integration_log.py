from odoo import fields, models


class ShopifyIntegrationLog(models.Model):
    _name = "shopify.integration.log"
    _description = "Shopify Integration Log"
    _order = "create_date desc"

    backend_id = fields.Many2one("shopify.backend", required=True, ondelete="cascade")
    entity_type = fields.Selection(
        [
            ("product", "Product"),
            ("order", "Order"),
            ("inventory", "Inventory"),
            ("customer", "Customer"),
            ("refund", "Refund"),
            ("fulfillment", "Fulfillment"),
            ("other", "Other"),
        ],
        default="other",
        required=True,
    )
    direction = fields.Selection(
        [("import", "Import"), ("export", "Export")], required=True
    )
    external_id = fields.Char()
    message = fields.Text(required=True)
    payload_snippet = fields.Text()
    severity = fields.Selection(
        [("info", "Info"), ("warning", "Warning"), ("error", "Error")],
        default="info",
        required=True,
    )
    job_uuid = fields.Char()
