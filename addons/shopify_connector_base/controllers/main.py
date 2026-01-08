import base64
import hashlib
import hmac
import logging

from dateutil import parser
import pytz

from odoo import fields, http
from odoo.http import request

_logger = logging.getLogger(__name__)


class ShopifyWebhookController(http.Controller):
    @http.route(
        "/shopify/webhook/<string:backend_uuid>",
        type="http",
        auth="public",
        methods=["POST"],
        csrf=False,
    )
    def shopify_webhook(self, backend_uuid, **kwargs):
        backend = (
            request.env["shopify.backend"]
            .sudo()
            .search([("backend_uuid", "=", backend_uuid)], limit=1)
        )
        if not backend:
            return request.make_response("Unknown backend", status=404)

        raw_body = request.httprequest.get_data()
        headers = self._normalize_headers(request.httprequest.headers)
        hmac_header = headers.get("x-shopify-hmac-sha256")
        if not self._verify_hmac(backend, raw_body, hmac_header):
            _logger.warning("Invalid Shopify webhook HMAC for %s", backend.shop_domain)
            return request.make_response("Invalid HMAC", status=401)

        event_id = headers.get("x-shopify-event-id")
        event_model = request.env["shopify.webhook.event"].sudo()
        if event_id:
            existing = event_model.search(
                [("backend_id", "=", backend.id), ("event_id", "=", event_id)],
                limit=1,
            )
            if existing:
                return request.make_response("Duplicate", status=200)

        payload, body_text = event_model.normalize_body(raw_body)
        triggered_at = self._parse_triggered_at(headers.get("x-shopify-triggered-at"))

        event = event_model.create(
            {
                "backend_id": backend.id,
                "event_id": event_id,
                "topic": headers.get("x-shopify-topic"),
                "triggered_at": triggered_at,
                "webhook_id": headers.get("x-shopify-webhook-id"),
                "raw_headers": headers,
                "raw_body": payload,
                "raw_body_text": body_text,
            }
        )

        backend.sudo().write({"last_webhook_received": fields.Datetime.now()})
        event.enqueue_processing()

        return request.make_response("OK", status=200)

    def _normalize_headers(self, headers):
        return {key.lower(): value for key, value in headers.items()}

    def _verify_hmac(self, backend, raw_body, hmac_header):
        if not backend.shared_secret:
            return False
        if not hmac_header:
            return False
        digest = hmac.new(
            backend.shared_secret.encode("utf-8"), raw_body, hashlib.sha256
        ).digest()
        computed = base64.b64encode(digest).decode("utf-8")
        return hmac.compare_digest(computed, hmac_header)

    def _parse_triggered_at(self, triggered_at):
        if not triggered_at:
            return False
        try:
            parsed = parser.isoparse(triggered_at)
        except (TypeError, ValueError):
            return False
        if parsed.tzinfo:
            parsed = parsed.astimezone(pytz.UTC).replace(tzinfo=None)
        return fields.Datetime.to_string(parsed)
