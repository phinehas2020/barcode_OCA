# Stock Barcode (Community) - Technical Design

## Goals
- Provide a barcode-driven UI for Inventory transfers and inventory counts.
- Support Default and GS1 barcode nomenclatures with GS1 AI parsing.
- Add operation-type barcode settings (lot/serial policy, location policies).
- Provide command and operation-type barcode sheets.
- Keep all stock changes through stock picking validation or inventory adjustment.

## Non-goals (v1)
- IoT box integrations, shipping label printing, wave/batch picking.

## Architecture Overview
- New module: `stock_barcode`.
- Backend service model: `stock.barcode.app` (RPC entrypoint).
- Supporting models:
  - `stock.barcode.command` for command barcodes.
  - `stock.picking.type` extension for barcode settings + barcode field.
  - `res.config.settings` for nomenclature selection and barcode options.
- Frontend: OWL client action `stock_barcode.barcode_app` using the `barcode` service.
- Reports: QWeb PDF for command + operation-type barcode sheets.

## Barcode Resolution Priority
Default nomenclature (single token):
1) Command (`stock.barcode.command`)
2) Operation type (`stock.picking.type` barcode)
3) Picking (`stock.picking` name or barcode)
4) Location (`stock.location` barcode)
5) Package (`stock.quant.package` name)
6) Lot/Serial (`stock.lot` name)
7) Product (`product.product` barcode)

GS1 nomenclature:
- Use `barcode.nomenclature.parse_barcode()`.
- Accept AIs: GTIN (01), quantity (30), lot/serial (10/21).
- Map parsed content to `product_id`, `qty`, `lot_name` in a single scan.
- If no product is resolved, fall back to default priority.

## Workflow State Machines

### App Mode
- `home`: choose Transfers or Inventory Count.
- `picking_list`: show ready pickings by operation type.
- `picking_active`: scan-driven processing of a picking.
- `inventory_active`: scan-driven counting for a location.

### Picking Workflow
States:
- `await_picking`: scan picking or operation type.
- `await_source_location`: if required by picking type.
- `await_product`: scan product.
- `await_lot`: when product tracking requires lot/serial.
- `await_dest_location`: if required by picking type (internal transfers).
- `ready_to_validate`: when required fields satisfied.

Transitions (high level):
- Scan operation type -> `picking_list` (ready pickings).
- Scan picking -> `picking_active`.
- Scan source location -> set `location_id` and advance.
- Scan product -> create/update move line; if tracked, go to `await_lot`.
- Scan lot/serial -> update move line lot and quantity.
- Scan dest location -> set `location_dest_id` for next lines.
- Scan Validate command -> attempt `button_validate()`.

### Inventory Count Workflow
States:
- `await_location`: scan location barcode.
- `counting`: scan products to increment counted quantities.
- `ready_to_apply`: apply inventory adjustment.

Transitions:
- Scan location -> load expected quants (if show expected) and enter counting.
- Scan product -> update `inventory_quantity` on matching quant (or create).
- Scan Apply/Validate command -> `stock.quant.action_apply_inventory()`.

### Put in Pack
- Command `PUT_IN_PACK` triggers packing of current done move lines.
- If a package type barcode was scanned, apply it to the created package.
- Result: package created, move lines assigned to `result_package_id`.

## Scan Event Effects (Data Writes)

Picking scans:
- Product scan (non-tracked):
  - Find matching `stock.move` on picking.
  - Create or update `stock.move.line` with `quantity += scanned_qty`.
- Product scan (tracked):
  - Create pending line; wait for lot/serial.
  - On lot scan, set `lot_id`/`lot_name`, `quantity += scanned_qty`.
- Destination scan:
  - Set `location_dest_id` in context for subsequent move lines.
- Validate command:
  - If mandatory lot/serial policy fails, block with error.
  - Call `stock.picking.button_validate()`.

Inventory scans:
- Location scan: load quants for location (optional display).
- Product scan:
  - Read or create quant in inventory mode.
  - Set or increment `inventory_quantity`.
- Apply command:
  - Call `stock.quant.action_apply_inventory()` on affected quants.

Pack scans:
- Put in Pack command:
  - Create `stock.quant.package` (with optional `package_type_id`).
  - Assign move lines to `result_package_id`.
  - Create `stock.package_level` for the picking.

## Idempotence Rules
- Product scans increment `quantity`; repeated scans increase done qty.
- Lot scans only bind to pending product; repeated lot scans create new lines for serials.
- Validate command is safe to repeat (no-op after done).
- Inventory scan updates are additive unless explicit quantity mode is used.
