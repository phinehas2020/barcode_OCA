/** @odoo-module **/

import { Component, onMounted, useRef, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { fuzzyLookup } from "@web/core/utils/search";
import { _t } from "@web/core/l10n/translation";

class AppHome extends Component {
    static template = "app_home_launcher.AppHome";
    static props = ["*"];

    setup() {
        this.menuService = useService("menu");
        this.searchInput = useRef("searchInput");
        this.state = useState({ query: "" });

        onMounted(() => {
            if (this.searchInput.el) {
                this.searchInput.el.focus();
            }
        });
    }

    get title() {
        return _t("Apps");
    }

    get searchPlaceholder() {
        return _t("Search apps...");
    }

    get emptyStateText() {
        return _t("No apps match your search.");
    }

    get apps() {
        return this.menuService.getApps();
    }

    get filteredApps() {
        const apps = this.apps;
        const query = this.state.query.trim();
        if (!query) {
            return apps;
        }
        const normalized = query.toLowerCase();
        return fuzzyLookup(normalized, apps, (app) => app.name.toLowerCase());
    }

    getAppHref(app) {
        return `/odoo/${app.actionPath || "action-" + app.actionID}`;
    }

    openApp(app) {
        this.menuService.selectMenu(app);
    }

    clearSearch() {
        this.state.query = "";
        if (this.searchInput.el) {
            this.searchInput.el.focus();
        }
    }
}

registry.category("actions").add("app_home_launcher.home", AppHome);
