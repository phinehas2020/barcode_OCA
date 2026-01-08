/** @odoo-module **/

import { NavBar } from "@web/webclient/navbar/navbar";
import { patch } from "@web/core/utils/patch";

patch(NavBar.prototype, {
    openAppHome() {
        this.actionService.doAction("app_home_launcher.home", { clearBreadcrumbs: true });
        this._closeAppMenuSidebar();
    },
});
