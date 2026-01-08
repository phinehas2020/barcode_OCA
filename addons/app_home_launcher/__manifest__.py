{
    "name": "App Home Launcher",
    "version": "18.0.1.0.0",
    "summary": "Full-page app launcher home screen",
    "license": "LGPL-3",
    "depends": ["web"],
    "data": ["views/app_home_launcher.xml"],
    "assets": {
        "web.assets_backend": [
            "app_home_launcher/static/src/app_home/app_home.js",
            "app_home_launcher/static/src/app_home/app_home.xml",
            "app_home_launcher/static/src/app_home/app_home.scss",
            "app_home_launcher/static/src/navbar_patch/navbar_patch.js",
            "app_home_launcher/static/src/navbar_patch/navbar_patch.xml",
        ],
    },
    "post_init_hook": "post_init_hook",
    "application": False,
    "installable": True,
}
