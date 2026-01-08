from odoo import api, fields, models


class ShopifyBindingMixin(models.AbstractModel):
    _name = "shopify.binding.mixin"
    _description = "Shopify Binding Mixin"
    _abstract = True

    backend_id = fields.Many2one("shopify.backend", required=True, ondelete="cascade")
    shopify_id = fields.Char(index=True)
    shopify_gid = fields.Char(index=True)
    last_sync_at = fields.Datetime()
    checksum = fields.Char()
    state = fields.Selection(
        [
            ("to_export", "To Export"),
            ("exported", "Exported"),
            ("to_import", "To Import"),
            ("imported", "Imported"),
            ("error", "Error"),
        ],
        default="to_import",
        required=True,
    )

    @api.model
    def get_binding(self, backend, shopify_id=None, shopify_gid=None):
        if not backend:
            return self.browse()
        domain = [("backend_id", "=", backend.id)]
        if shopify_id:
            domain.append(("shopify_id", "=", str(shopify_id)))
        if shopify_gid:
            domain.append(("shopify_gid", "=", shopify_gid))
        return self.search(domain, limit=1)

    @api.model
    def create_or_update_binding(self, backend, odoo_record, shopify_id=None, shopify_gid=None):
        binding = self.get_binding(backend, shopify_id=shopify_id, shopify_gid=shopify_gid)
        vals = {
            "backend_id": backend.id,
            "shopify_id": str(shopify_id) if shopify_id else False,
            "shopify_gid": shopify_gid,
            "odoo_id": odoo_record.id,
            "state": "imported",
        }
        if binding:
            binding.write(vals)
            return binding
        return self.create(vals)
