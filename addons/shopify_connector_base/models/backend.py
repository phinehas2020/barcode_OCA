import logging
import uuid
from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import UserError

from .shopify_api import ShopifyAPIClient

_logger = logging.getLogger(__name__)

SYNC_DIRECTION = [
    ("shopify_to_odoo", "Shopify -> Odoo"),
    ("odoo_to_shopify", "Odoo -> Shopify"),
    ("bidirectional", "Bidirectional"),
    ("disabled", "Disabled"),
]


class ShopifyBackend(models.Model):
    _name = "shopify.backend"
    _description = "Shopify Backend"

    name = fields.Char(required=True)
    shop_domain = fields.Char(required=True)
    api_version = fields.Char(default="2025-01", required=True)
    access_token = fields.Char(required=True, groups="base.group_system")
    shared_secret = fields.Char(groups="base.group_system")
    backend_uuid = fields.Char(default=lambda self: str(uuid.uuid4()), copy=False, index=True)
    default_warehouse_id = fields.Many2one("stock.warehouse")
    pricelist_id = fields.Many2one("product.pricelist")
    company_id = fields.Many2one("res.company", default=lambda self: self.env.company)
    status = fields.Selection(
        [("connected", "Connected"), ("disconnected", "Disconnected")],
        default="disconnected",
        required=True,
    )
    last_health_check = fields.Datetime()
    last_webhook_received = fields.Datetime()
    webhook_url = fields.Char(compute="_compute_webhook_url")

    product_sync_direction = fields.Selection(SYNC_DIRECTION, default="shopify_to_odoo")
    inventory_sync_direction = fields.Selection(SYNC_DIRECTION, default="odoo_to_shopify")
    order_sync_direction = fields.Selection(SYNC_DIRECTION, default="shopify_to_odoo")
    fulfillment_sync_direction = fields.Selection(SYNC_DIRECTION, default="odoo_to_shopify")
    pricing_sync_direction = fields.Selection(SYNC_DIRECTION, default="shopify_to_odoo")
    customer_sync_direction = fields.Selection(SYNC_DIRECTION, default="shopify_to_odoo")

    inventory_sync_mode = fields.Selection(
        [("realtime", "Real-time"), ("batch", "Batch")],
        default="realtime",
    )
    auto_confirm_orders = fields.Boolean(default=True)
    auto_post_refunds = fields.Boolean(default=True)
    auto_create_products = fields.Boolean(default=True)
    auto_create_customers = fields.Boolean(default=True)
    archive_deleted_products = fields.Boolean(default=True)
    import_orders_days = fields.Integer(default=30)

    last_product_sync = fields.Datetime()
    last_order_sync = fields.Datetime()
    last_inventory_sync = fields.Datetime()

    shipping_product_id = fields.Many2one(
        "product.product",
        string="Shipping Product",
        domain=[("detailed_type", "=", "service")],
    )
    discount_product_id = fields.Many2one(
        "product.product",
        string="Discount Product",
        domain=[("detailed_type", "=", "service")],
    )
    refund_product_id = fields.Many2one(
        "product.product",
        string="Refund Product",
        domain=[("detailed_type", "=", "service")],
    )

    @api.depends("backend_uuid")
    def _compute_webhook_url(self):
        base_url = self.env["ir.config_parameter"].sudo().get_param("web.base.url")
        for backend in self:
            if base_url and backend.backend_uuid:
                backend.webhook_url = f"{base_url}/shopify/webhook/{backend.backend_uuid}"
            else:
                backend.webhook_url = False

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._ensure_job_channels()
        return records

    def write(self, vals):
        res = super().write(vals)
        self._ensure_job_channels()
        return res

    def _ensure_job_channels(self):
        if "queue.job.channel" not in self.env:
            return
        channel_model = self.env["queue.job.channel"].sudo()
        for backend in self:
            for suffix in ("high", "normal", "low"):
                name = backend._job_channel(suffix)
                if not channel_model.search([("name", "=", name)], limit=1):
                    channel_model.create({"name": name})

    def _job_channel(self, priority):
        self.ensure_one()
        return f"shopify.{self.id}.{priority}"

    def _job_channel_for_topic(self, topic):
        self.ensure_one()
        if not topic:
            return self._job_channel("normal")
        topic_lower = topic.lower()
        if "order" in topic_lower or "refund" in topic_lower:
            return self._job_channel("high")
        if "product" in topic_lower or "inventory" in topic_lower:
            return self._job_channel("normal")
        return self._job_channel("low")

    def _get_graphql_client(self):
        self.ensure_one()
        return ShopifyAPIClient(self)

    def graphql(self, query, variables=None):
        self.ensure_one()
        return self._get_graphql_client().graphql(query, variables=variables)

    def action_test_connection(self):
        self.ensure_one()
        data = self.graphql("query { shop { name myshopifyDomain } }")
        shop = (data.get("data") or {}).get("shop") or {}
        shop_name = shop.get("name") or self.shop_domain
        self.write({"status": "connected", "last_health_check": fields.Datetime.now()})
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Shopify Connected"),
                "message": _("Connected to %s") % shop_name,
                "type": "success",
                "sticky": False,
            },
        }

    def _log_integration(self, entity_type, direction, message, **kwargs):
        self.ensure_one()
        self.env["shopify.integration.log"].sudo().create(
            {
                "backend_id": self.id,
                "entity_type": entity_type,
                "direction": direction,
                "message": message,
                "external_id": kwargs.get("external_id"),
                "payload_snippet": kwargs.get("payload_snippet"),
                "severity": kwargs.get("severity", "info"),
                "job_uuid": kwargs.get("job_uuid"),
            }
        )

    def _handle_webhook_event(self, event):
        self.ensure_one()
        topic = (event.topic or "").replace("-", "_")
        handler_name = f"_webhook_{topic.replace('/', '_')}"
        handler = getattr(self, handler_name, None)
        if handler:
            return handler(event)
        _logger.info("Unhandled Shopify webhook topic %s", event.topic)

    def _webhook_topics(self):
        self.ensure_one()
        return set()

    def _webhook_topic_enum(self, topic):
        return topic.replace("/", "_").replace("-", "_").upper()

    def action_sync_webhooks(self):
        self.ensure_one()
        if not self.webhook_url:
            raise UserError(_("Webhook URL is not configured."))
        topics = sorted(self._webhook_topics())
        if not topics:
            raise UserError(_("No webhook topics configured."))
        existing = self._fetch_webhook_subscriptions()
        created = 0
        for topic in topics:
            topic_enum = self._webhook_topic_enum(topic)
            if (topic_enum, self.webhook_url) in existing:
                continue
            self._create_webhook_subscription(topic_enum)
            created += 1
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Shopify Webhooks"),
                "message": _("Created %s webhook subscriptions") % created,
                "type": "success",
                "sticky": False,
            },
        }

    def _fetch_webhook_subscriptions(self):
        data = self.graphql(
            """
            query {
              webhookSubscriptions(first: 100) {
                edges {
                  node {
                    id
                    topic
                    endpoint {
                      __typename
                      ... on WebhookHttpEndpoint {
                        callbackUrl
                      }
                    }
                  }
                }
              }
            }
            """
        )
        subs = set()
        for edge in (data.get("data") or {}).get("webhookSubscriptions", {}).get("edges", []):
            node = edge.get("node") or {}
            endpoint = node.get("endpoint") or {}
            callback = endpoint.get("callbackUrl")
            if node.get("topic") and callback:
                subs.add((node.get("topic"), callback))
        return subs

    def _create_webhook_subscription(self, topic_enum):
        variables = {"topic": topic_enum, "callbackUrl": self.webhook_url}
        data = self.graphql(
            """
            mutation webhookSubscriptionCreate($topic: WebhookSubscriptionTopic!, $callbackUrl: URL!) {
              webhookSubscriptionCreate(
                topic: $topic
                webhookSubscription: {callbackUrl: $callbackUrl, format: JSON}
              ) {
                webhookSubscription { id }
                userErrors { field message }
              }
            }
            """,
            variables=variables,
        )
        payload = (data.get("data") or {}).get("webhookSubscriptionCreate") or {}
        errors = payload.get("userErrors") or []
        if errors:
            raise UserError(_("Webhook subscription error: %s") % errors)
        return payload.get("webhookSubscription")

    def action_start_initial_import(self):
        self.ensure_one()
        operations = []
        if self.product_sync_direction in {"shopify_to_odoo", "bidirectional"}:
            operations.append(self._queue_bulk_operation("products", self._bulk_query_products()))
        if self.customer_sync_direction in {"shopify_to_odoo", "bidirectional"}:
            operations.append(self._queue_bulk_operation("customers", self._bulk_query_customers()))
        if self.order_sync_direction in {"shopify_to_odoo", "bidirectional"}:
            operations.append(self._queue_bulk_operation("orders", self._bulk_query_orders()))
        operations.append(self._queue_bulk_operation("locations", self._bulk_query_locations()))
        operations.append(self._queue_bulk_operation("inventory", self._bulk_query_inventory()))
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Shopify Bulk Import"),
                "message": _("Queued %s bulk operations") % len(operations),
                "type": "success",
                "sticky": False,
            },
        }

    def _bulk_query_products(self):
        return """
        {
          products(first: 250) {
            edges {
              node {
                id
                legacyResourceId
                title
                bodyHtml
                vendor
                productType
                tags
                status
                updatedAt
                options {
                  name
                  values
                }
                variants(first: 100) {
                  edges {
                    node {
                      id
                      legacyResourceId
                      sku
                      barcode
                      weight
                      weightUnit
                      price
                      compareAtPrice
                      inventoryItem {
                        id
                        legacyResourceId
                      }
                      selectedOptions {
                        name
                        value
                      }
                    }
                  }
                }
                images(first: 20) {
                  edges {
                    node {
                      id
                      url
                      altText
                    }
                  }
                }
              }
            }
          }
        }
        """

    def _bulk_query_customers(self):
        return """
        {
          customers(first: 250) {
            edges {
              node {
                id
                legacyResourceId
                email
                phone
                firstName
                lastName
                displayName
                createdAt
                updatedAt
                defaultAddress {
                  address1
                  address2
                  city
                  province
                  country
                  zip
                  phone
                }
              }
            }
          }
        }
        """

    def _bulk_query_orders(self):
        since = fields.Datetime.now() - timedelta(days=self.import_orders_days or 30)
        since_iso = fields.Datetime.to_string(since).replace(" ", "T") + "Z"
        query = """
        {{
          orders(first: 250, query: \"created_at:>={since}\") {{
            edges {{
              node {{
                id
                legacyResourceId
                name
                processedAt
                createdAt
                updatedAt
                displayFinancialStatus
                displayFulfillmentStatus
                currencyCode
                totalPriceSet {{ shopMoney {{ amount currencyCode }} }}
                subtotalPriceSet {{ shopMoney {{ amount currencyCode }} }}
                totalDiscountsSet {{ shopMoney {{ amount currencyCode }} }}
                totalShippingPriceSet {{ shopMoney {{ amount currencyCode }} }}
                totalTaxSet {{ shopMoney {{ amount currencyCode }} }}
                customer {{
                  id
                  legacyResourceId
                  email
                  phone
                  firstName
                  lastName
                  displayName
                }}
                shippingAddress {{
                  address1
                  address2
                  city
                  province
                  country
                  zip
                  phone
                  name
                }}
                billingAddress {{
                  address1
                  address2
                  city
                  province
                  country
                  zip
                  phone
                  name
                }}
                lineItems(first: 100) {{
                  edges {{
                    node {{
                      id
                      sku
                      title
                      quantity
                      originalUnitPriceSet {{ shopMoney {{ amount currencyCode }} }}
                      discountedUnitPriceSet {{ shopMoney {{ amount currencyCode }} }}
                      variant {{
                        id
                        legacyResourceId
                      }}
                      taxLines {{
                        title
                        rate
                        priceSet {{ shopMoney {{ amount currencyCode }} }}
                      }}
                    }}
                  }}
                }}
                shippingLines(first: 10) {{
                  edges {{
                    node {{
                      title
                      priceSet {{ shopMoney {{ amount currencyCode }} }}
                      taxLines {{
                        title
                        rate
                        priceSet {{ shopMoney {{ amount currencyCode }} }}
                      }}
                    }}
                  }}
                }}
                discountApplications(first: 10) {{
                  edges {{
                    node {{
                      __typename
                      ... on DiscountCodeApplication {{
                        code
                        value {{
                          __typename
                          ... on MoneyV2 {{ amount currencyCode }}
                          ... on PricingPercentageValue {{ percentage }}
                        }}
                      }}
                    }}
                  }}
                }}
              }}
            }}
          }}
        }}
        """
        return query.format(since=since_iso)

    def _bulk_query_locations(self):
        return """
        {
          locations(first: 250) {
            edges {
              node {
                id
                legacyResourceId
                name
                address {
                  address1
                  address2
                  city
                  province
                  country
                  zip
                  phone
                }
                isActive
              }
            }
          }
        }
        """

    def _bulk_query_inventory(self):
        return """
        {
          inventoryItems(first: 250) {
            edges {
              node {
                id
                legacyResourceId
                sku
                tracked
                variant {
                  id
                  legacyResourceId
                }
                inventoryLevels(first: 50) {
                  edges {
                    node {
                      id
                      available
                      location {
                        id
                        legacyResourceId
                        name
                      }
                    }
                  }
                }
              }
            }
          }
        }
        """

    def _bulk_operation_limit(self):
        self.ensure_one()
        version = (self.api_version or "").split("-")
        if len(version) >= 2:
            try:
                year = int(version[0])
                month = int(version[1])
            except ValueError:
                return 1
            if (year, month) >= (2026, 1):
                return 5
        return 1

    def _queue_bulk_operation(self, operation_type, query):
        operation = self.env["shopify.bulk.operation"].create(
            {
                "backend_id": self.id,
                "operation_type": operation_type,
                "query": query,
            }
        )
        if self._bulk_operation_slots_available():
            self._start_bulk_operation(operation)
        return operation

    def _bulk_operation_slots_available(self):
        running = self.env["shopify.bulk.operation"].search_count(
            [("backend_id", "=", self.id), ("status", "=", "running")]
        )
        return running < self._bulk_operation_limit()

    def _start_bulk_operation(self, operation):
        self.ensure_one()
        if operation.operation_id:
            return operation
        mutation = """
        mutation bulkOperationRunQuery($query: String!) {
          bulkOperationRunQuery(query: $query) {
            bulkOperation { id status }
            userErrors { field message }
          }
        }
        """
        data = self.graphql(mutation, variables={"query": operation.query})
        payload = (data.get("data") or {}).get("bulkOperationRunQuery") or {}
        errors = payload.get("userErrors") or []
        if errors:
            raise UserError(_("Bulk operation error: %s") % errors)
        bulk = payload.get("bulkOperation") or {}
        operation.write(
            {
                "operation_id": bulk.get("id"),
                "status": "running",
            }
        )
        return operation

    @api.model
    def cron_start_bulk_operations(self):
        backends = self.search([("status", "=", "connected")])
        for backend in backends:
            backend._start_pending_bulk_operations()

    def _start_pending_bulk_operations(self):
        self.ensure_one()
        pending = self.env["shopify.bulk.operation"].search(
            [
                ("backend_id", "=", self.id),
                ("status", "=", "created"),
                ("operation_id", "=", False),
            ],
            order="create_date",
        )
        for operation in pending:
            if not self._bulk_operation_slots_available():
                break
            self._start_bulk_operation(operation)

    def _process_bulk_operation_result(self, operation):
        self.ensure_one()
        if operation.operation_type in {"products", "orders", "customers", "inventory", "locations"}:
            self._process_bulk_grouped(operation)
        else:
            for line in operation._stream_result_lines():
                self._handle_bulk_operation_line(operation, line)

    def _process_bulk_grouped(self, operation):
        current_parent = None
        children = []
        for line in operation._stream_result_lines():
            if "__parentId" in line:
                children.append(line)
                continue
            if current_parent:
                self._handle_bulk_operation_group(operation, current_parent, children)
            current_parent = line
            children = []
        if current_parent:
            self._handle_bulk_operation_group(operation, current_parent, children)

    def _handle_bulk_operation_group(self, operation, parent, children):
        self._handle_bulk_operation_line(operation, parent)

    def _handle_bulk_operation_line(self, operation, line):
        _logger.info("Unhandled bulk operation line type %s", operation.operation_type)

    @api.model
    def cron_catch_up(self):
        backends = self.search([("status", "=", "connected")])
        for backend in backends:
            backend._schedule_catch_up()

    def _schedule_catch_up(self):
        self.ensure_one()
        if hasattr(self, "with_delay"):
            self.with_delay(
                channel=self._job_channel("low"),
                description=_("Shopify catch-up for %s") % self.name,
            ).run_catch_up()
        else:
            _logger.warning("queue_job not available; catch-up job skipped.")

    def run_catch_up(self):
        self.ensure_one()
        if hasattr(self, "_catch_up_orders"):
            self._catch_up_orders()
        if hasattr(self, "_catch_up_inventory"):
            self._catch_up_inventory()

    @api.model
    def _run_inventory_reconciliation(self):
        backends = self.search([("status", "=", "connected")])
        for backend in backends:
            if hasattr(backend, "_reconcile_inventory"):
                backend._reconcile_inventory()

    @api.model
    def _run_product_reconciliation(self):
        backends = self.search([("status", "=", "connected")])
        for backend in backends:
            if hasattr(backend, "_reconcile_products"):
                backend._reconcile_products()

    def _get_or_create_special_product(self, field_name, default_name, default_code):
        self.ensure_one()
        product = getattr(self, field_name)
        if product:
            return product
        product = self.env["product.product"].create(
            {
                "name": default_name,
                "default_code": default_code,
                "detailed_type": "service",
                "company_id": self.company_id.id,
            }
        )
        self.write({field_name: product.id})
        return product

    def get_shipping_product(self):
        return self._get_or_create_special_product(
            "shipping_product_id", "Shopify Shipping", "SHOPIFY_SHIPPING"
        )

    def get_discount_product(self):
        return self._get_or_create_special_product(
            "discount_product_id", "Shopify Discount", "SHOPIFY_DISCOUNT"
        )

    def get_refund_product(self):
        return self._get_or_create_special_product(
            "refund_product_id", "Shopify Refund", "SHOPIFY_REFUND"
        )

    def _get_or_create_tax(self, name, rate):
        self.ensure_one()
        tax = self.env["account.tax"].search(
            [
                ("name", "=", name),
                ("amount", "=", rate),
                ("amount_type", "=", "percent"),
                ("type_tax_use", "=", "sale"),
                ("company_id", "=", self.company_id.id),
            ],
            limit=1,
        )
        if tax:
            return tax
        return self.env["account.tax"].create(
            {
                "name": name,
                "amount": rate,
                "amount_type": "percent",
                "type_tax_use": "sale",
                "company_id": self.company_id.id,
            }
        )

    def _export_fulfillment_from_picking(self, picking):
        self.ensure_one()
        _logger.info("Fulfillment export not implemented for backend %s", self.name)
