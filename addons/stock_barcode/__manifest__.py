# -*- coding: utf-8 -*-
{
    "name": "Stock Barcode (Community)",
    "version": "18.0.1.0.0",
    "category": "Inventory/Inventory",
    "summary": "Barcode-driven inventory operations for Community",
    "depends": [
        "stock",
        "barcodes",
        "barcodes_gs1_nomenclature",
        "web",
    ],
    "data": [
        "security/ir.model.access.csv",
        "views/stock_barcode_menus.xml",
        "views/stock_barcode_command_views.xml",
        "views/stock_picking_type_views.xml",
        "views/res_config_settings_views.xml",
        "report/stock_barcode_reports.xml",
        "report/stock_barcode_templates.xml",
        "data/stock_barcode_command_data.xml",
    ],
    "demo": [
        "data/stock_barcode_demo.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "stock_barcode/static/src/**/*",
        ],
    },
    "license": "LGPL-3",
    "installable": True,
}
