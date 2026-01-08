import json
import logging

from odoo import api, fields, models, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class ShopifyWebhookEvent(models.Model):
    _name = "shopify.webhook.event"
    _description = "Shopify Webhook Event"
    _order = "triggered_at desc, id desc"

    backend_id = fields.Many2one("shopify.backend", required=True, ondelete="cascade")
    event_id = fields.Char(index=True)
    topic = fields.Char(index=True)
    triggered_at = fields.Datetime()
    webhook_id = fields.Char()
    raw_headers = fields.Json()
    raw_body = fields.Json()
    raw_body_text = fields.Text()
    status = fields.Selection(
        [
            ("received", "Received"),
            ("processing", "Processing"),
            ("processed", "Processed"),
            ("failed", "Failed"),
        ],
        default="received",
        required=True,
    )
    error_message = fields.Text()
    processed_job_uuid = fields.Char()

    _sql_constraints = [
        (
            "shopify_event_unique",
            "unique(backend_id, event_id)",
            "The Shopify event ID must be unique per backend.",
        )
    ]

    def enqueue_processing(self):
        self.ensure_one()
        delayable = self._get_delayable()
        if delayable:
            job = delayable.process_event()
            self.write(
                {
                    "status": "processing",
                    "processed_job_uuid": getattr(job, "uuid", False),
                }
            )
        else:
            _logger.warning("queue_job not available; webhook event left in received state.")

    def _get_delayable(self):
        if not hasattr(self, "with_delay"):
            return None
        channel = self.backend_id._job_channel_for_topic(self.topic)
        description = _("Shopify webhook %s") % (self.topic or "unknown")
        return self.with_delay(channel=channel, description=description)

    def process_event(self):
        for event in self:
            try:
                event.backend_id._handle_webhook_event(event)
                event.write({"status": "processed", "error_message": False})
            except Exception as exc:
                event.write({"status": "failed", "error_message": str(exc)})
                raise

    def action_reprocess(self):
        for event in self:
            if event.status == "processing":
                raise UserError(_("Event is already processing."))
            event.enqueue_processing()
        return True

    @api.model
    def normalize_body(self, raw_body):
        try:
            decoded = raw_body.decode("utf-8")
        except UnicodeDecodeError:
            decoded = raw_body.decode("utf-8", errors="replace")

        try:
            payload = json.loads(decoded)
        except ValueError:
            payload = None

        return payload, decoded
