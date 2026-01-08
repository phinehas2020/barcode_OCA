/** @odoo-module **/

import { _t } from "@web/core/l10n/translation";
import { scanBarcode } from "@web/core/barcode/barcode_dialog";
import { isBarcodeScannerSupported } from "@web/core/barcode/barcode_video_scanner";
import { isMobileOS } from "@web/core/browser/feature_detection";
import { Component, onMounted, onWillStart, useRef, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useBus, useService } from "@web/core/utils/hooks";
import { url } from "@web/core/utils/urls";

export class StockBarcodeApp extends Component {
    static template = "stock_barcode.BarcodeApp";

    setup() {
        this.orm = useService("orm");
        this.notification = useService("notification");
        this.barcode = useService("barcode");
        this.state = useState({
            app: { mode: "home" },
            home: { operation_types: [], commands: [], settings: {} },
            picking: null,
            pickingList: [],
            inventory: null,
            message: "",
            status: "idle",
        });
        this.canScanCamera = isBarcodeScannerSupported();
        this.barcodeInputRef = useRef("barcodeInput");

        useBus(this.barcode.bus, "barcode_scanned", (ev) => this.onBarcodeScanned(ev.detail.barcode));

        onWillStart(async () => {
            const home = await this.orm.call("stock.barcode.app", "get_home_data", []);
            this.state.home = home;
            this._loadSounds();
            this._setMessage(_t("Ready to scan."));
        });

        onMounted(() => this.focusInput());
    }
    _loadSounds() {
        const ext = new Audio().canPlayType("audio/ogg") ? "ogg" : "mp3";
        this.sounds = {
            success: new Audio(url(`/mail/static/src/audio/ting.${ext}`)),
            error: new Audio(url(`/barcodes/static/src/audio/error.${ext}`)),
        };
        this.sounds.success.load();
        this.sounds.error.load();
    }

    _setMessage(message) {
        this.state.message = message;
    }

    focusInput() {
        const input = this.barcodeInputRef.el;
        if (input) {
            input.focus();
        }
    }

    playSound(type) {
        const sound = this.sounds && this.sounds[type];
        if (sound) {
            sound.currentTime = 0;
            sound.play();
        }
    }
    async onBarcodeScanned(barcode) {
        if (!barcode) {
            return;
        }
        const result = await this.orm.call(
            "stock.barcode.app",
            "scan_barcode",
            [],
            { barcode: barcode, state: this.state.app }
        );
        this._applyResult(result);
    }

    async onCameraScanClick() {
        let barcode = null;
        try {
            const facingMode = isMobileOS() ? "environment" : "user";
            barcode = await scanBarcode(this.env, facingMode);
        } catch (err) {
            const message = err?.message || _t("Unable to access camera.");
            if (message.toLowerCase().includes("constraint") || message.toLowerCase().includes("facingmode")) {
                try {
                    barcode = await scanBarcode(this.env, "user");
                } catch (fallbackErr) {
                    this.notification.add(fallbackErr?.message || message, { type: "warning" });
                    return;
                }
            } else {
                this.notification.add(message, { type: "warning" });
                return;
            }
        }
        if (barcode) {
            await this.onBarcodeScanned(barcode);
            if ("vibrate" in window.navigator) {
                window.navigator.vibrate(100);
            }
        }
    }

    _applyResult(result) {
        if (!result) {
            return;
        }
        this.state.status = result.status || "idle";
        this.state.app = result.state || this.state.app;
        if (result.data) {
            if (result.data.pickings) {
                this.state.pickingList = result.data.pickings;
            }
            if (result.data.id && result.data.lines) {
                this.state.picking = result.data;
                this.state.inventory = null;
                this.state.pickingList = [];
            }
            if (result.data.location_id) {
                this.state.inventory = result.data;
                this.state.picking = null;
                this.state.pickingList = [];
            }
        }
        if (result.message) {
            this._setMessage(result.message);
        }
        if (result.status === "error") {
            this.notification.add(result.message || _t("Scan error"), { type: "danger" });
            this.playSound("error");
        } else if (result.status === "success") {
            this.playSound("success");
        }
        this.focusInput();
    }
    async onSelectOperationType(pickingType) {
        const result = await this.orm.call(
            "stock.barcode.app",
            "open_operation_type",
            [pickingType.id],
            { state: this.state.app }
        );
        this._applyResult(result);
    }

    async onSelectPicking(picking) {
        const result = await this.orm.call(
            "stock.barcode.app",
            "open_picking",
            [picking.id],
            { state: this.state.app }
        );
        this._applyResult(result);
    }

    setMode(mode) {
        this.state.app.mode = mode;
        if (mode === "inventory") {
            this.state.picking = null;
            this.state.inventory = null;
            this.state.pickingList = [];
            this._setMessage(_t("Scan a location."));
        } else {
            if (mode === "home") {
                this.state.picking = null;
                this.state.inventory = null;
                this.state.pickingList = [];
            }
            this._setMessage(_t("Ready to scan."));
        }
        this.focusInput();
    }

    onFocusClick() {
        this.focusInput();
    }
}

registry.category("actions").add("stock_barcode.barcode_app", StockBarcodeApp);
