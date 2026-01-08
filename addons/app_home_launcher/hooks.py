def post_init_hook(env):
    action = env.ref("app_home_launcher.action_app_home", raise_if_not_found=False)
    if not action:
        return
    users = env["res.users"].with_context(active_test=False).search([("share", "=", False)])
    users.write({"action_id": action.id})
    env["ir.default"].set("res.users", "action_id", action.id, user_id=False, company_id=False)
