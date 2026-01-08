{
    "name": "Shopify Connector Base",
    "version": "18.0.1.0.0",
    "category": "Connector",
    "summary": "Core models and webhook handling for Shopify",
    "depends": ["base", "queue_job"],
    "data": [
        "security/ir.model.access.csv",
        "views/backend_views.xml",
        "views/webhook_event_views.xml",
        "views/bulk_operation_views.xml",
        "views/integration_log_views.xml",
        "views/menus.xml",
        "data/ir_cron.xml",
    ],
    "application": False,
    "license": "LGPL-3",
}
