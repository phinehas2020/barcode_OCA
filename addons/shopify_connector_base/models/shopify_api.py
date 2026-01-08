import logging
import time

import requests

from odoo import _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class ShopifyAPIClient:
    def __init__(self, backend):
        self.backend = backend
        self.shop_domain = backend.shop_domain
        self.api_version = backend.api_version
        self.access_token = backend.access_token

    def graphql(self, query, variables=None, retries=3, timeout=30):
        if not self.shop_domain or not self.access_token:
            raise UserError(_("Shopify domain and access token are required."))

        url = f"https://{self.shop_domain}/admin/api/{self.api_version}/graphql.json"
        headers = {
            "X-Shopify-Access-Token": self.access_token,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        payload = {"query": query, "variables": variables or {}}

        last_error = None
        for attempt in range(retries):
            try:
                response = requests.post(url, headers=headers, json=payload, timeout=timeout)
            except requests.RequestException as exc:
                last_error = exc
                self._sleep_backoff(attempt)
                continue

            if response.status_code == 429 or response.status_code >= 500:
                last_error = UserError(
                    _("Shopify API error %s: %s") % (response.status_code, response.text)
                )
                self._sleep_backoff(attempt)
                continue
            if response.status_code >= 400:
                raise UserError(
                    _("Shopify API error %s: %s") % (response.status_code, response.text)
                )

            try:
                data = response.json()
            except ValueError:
                raise UserError(_("Invalid JSON response from Shopify."))

            self._log_throttle(data)

            if data.get("errors"):
                raise UserError(_("Shopify GraphQL error: %s") % data["errors"])

            return data

        raise UserError(_("Shopify GraphQL request failed: %s") % last_error)

    def _sleep_backoff(self, attempt):
        time.sleep(min(2 ** attempt, 10))

    def _log_throttle(self, data):
        extensions = data.get("extensions") or {}
        cost = extensions.get("cost") or {}
        throttle = cost.get("throttleStatus") or {}
        if throttle:
            _logger.debug(
                "Shopify throttle status: available=%s restore_rate=%s requested=%s",
                throttle.get("currentlyAvailable"),
                throttle.get("restoreRate"),
                cost.get("requestedQueryCost"),
            )
