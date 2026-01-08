# Stock Barcode (Community)

## Setup
1) Inventory > Settings > Barcode: enable "Barcode Scanner" (installs this module).
2) Select a Barcode Nomenclature (Default or Default GS1 Nomenclature).
3) Optional: configure barcode lookup provider (stub by default).
4) Configure operation types in Inventory > Configuration > Operation Types > Barcode App.
5) Print barcode command sheets from Inventory > Settings > Barcode Sheets.

## Scanner assumptions
- HID keyboard wedge scanners that send an Enter or Tab suffix.
- The barcode screen keeps a hidden input focused to capture scans.

## Supported workflows
- Transfers (Receipts/Deliveries/Internal):
  - Scan operation type or picking barcode to open a transfer.
  - Scan source location if required by operation type.
  - Scan product to increment done quantity.
  - Scan lot/serial for tracked products; mandatory when configured.
  - Scan destination location for internal transfers (optional by type).
  - Scan Validate command to complete the transfer.
- Inventory Count:
  - Select Inventory Count mode and scan a location.
  - Scan products to increment counted quantity.
  - Scan Apply Inventory command to post adjustments.
- Put in Pack:
  - Scan a package type (optional), then scan Put in Pack command.

## GS1 support
- Uses the Default GS1 Nomenclature from `barcodes_gs1_nomenclature`.
- AIs supported in the barcode app: GTIN (01), Quantity (30), Lot/Serial (10/21).

## Notes
- All stock changes use standard picking validation and inventory adjustment flows.
- Repeated scans increment quantities; commands are idempotent when possible.
