import json
import logging

import requests

from odoo import api, _, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class ShopifyBulkOperation(models.Model):
    _name = "shopify.bulk.operation"
    _description = "Shopify Bulk Operation"
    _order = "create_date desc"

    backend_id = fields.Many2one("shopify.backend", required=True, ondelete="cascade")
    operation_id = fields.Char(index=True)
    operation_type = fields.Selection(
        [
            ("products", "Products"),
            ("customers", "Customers"),
            ("orders", "Orders"),
            ("locations", "Locations"),
            ("inventory", "Inventory"),
        ],
        required=True,
    )
    status = fields.Selection(
        [
            ("created", "Created"),
            ("running", "Running"),
            ("completed", "Completed"),
            ("failed", "Failed"),
            ("cancelled", "Cancelled"),
        ],
        default="created",
        required=True,
    )
    query = fields.Text()
    result_url = fields.Char()
    object_count = fields.Integer()
    error_code = fields.Char()
    error_message = fields.Text()
    requested_at = fields.Datetime(default=fields.Datetime.now)
    completed_at = fields.Datetime()
    processed_at = fields.Datetime()

    _sql_constraints = [
        (
            "shopify_bulk_operation_unique",
            "unique(backend_id, operation_id)",
            "Bulk operation ID must be unique per backend.",
        )
    ]

    def action_poll(self):
        for operation in self:
            operation._poll_status()
        return True

    def _poll_status(self):
        self.ensure_one()
        data = self.backend_id.graphql(
            """
            query {
              currentBulkOperation {
                id
                status
                errorCode
                objectCount
                url
              }
            }
            """
        )
        info = (data.get("data") or {}).get("currentBulkOperation") or {}
        if not info or not info.get("id"):
            return
        if self.operation_id and info.get("id") != self.operation_id:
            return

        status = (info.get("status") or "").lower()
        status_map = {
            "created": "created",
            "running": "running",
            "completed": "completed",
            "failed": "failed",
            "cancelled": "cancelled",
        }
        vals = {
            "status": status_map.get(status, "running"),
            "result_url": info.get("url"),
            "object_count": int(info.get("objectCount") or 0),
            "error_code": info.get("errorCode"),
        }
        if vals["status"] in {"completed", "failed", "cancelled"}:
            vals["completed_at"] = fields.Datetime.now()
        self.write(vals)

        if vals["status"] == "completed":
            self._queue_process_result()
        elif vals["status"] == "failed":
            self.error_message = _("Bulk operation failed: %s") % (vals["error_code"] or "")

    def _queue_process_result(self):
        if not hasattr(self, "with_delay"):
            _logger.warning("queue_job not available; bulk operation not processed.")
            return
        self.with_delay(
            channel=self.backend_id._job_channel("low"),
            description=_("Process Shopify bulk operation %s") % (self.operation_id or ""),
        ).process_result()

    def process_result(self):
        for operation in self:
            if operation.processed_at:
                continue
            if not operation.result_url:
                raise UserError(_("Bulk operation result URL not available."))
            operation.backend_id._process_bulk_operation_result(operation)
            operation.write({"processed_at": fields.Datetime.now()})

    def _stream_result_lines(self):
        self.ensure_one()
        response = requests.get(self.result_url, stream=True, timeout=60)
        response.raise_for_status()
        for line in response.iter_lines():
            if not line:
                continue
            try:
                yield json.loads(line)
            except ValueError:
                _logger.warning("Invalid JSONL line in bulk operation %s", self.operation_id)
                continue

    @api.model
    def cron_poll_bulk_operations(self):
        operations = self.search([("status", "in", ("created", "running"))])
        for operation in operations:
            operation._poll_status()
