app_name = "offline_sync"
app_title = "Offline Sync"
app_publisher = "hazem"
app_description = "Offline-first sync between a Frappe site and desktop installations"
app_email = "hazemsharaf56@gmail.com"
app_license = "mit"
required_apps = ["frappe"]

before_request = ["offline_sync.patching.apply"]
before_job = ["offline_sync.patching.apply"]
after_install = "offline_sync.install.setup"
after_app_install = "offline_sync.install.after_app_install"
after_migrate = "offline_sync.install.setup"
before_uninstall = "offline_sync.install.teardown"

doc_events = {
	"DocType": {"on_update": "offline_sync.changes.on_doctype_update"},
}
app_include_js = "/assets/offline_sync/js/offline_sync.js"
