app_name = "lab_visits"
app_title = "Lab Visits"
app_publisher = "lab"
app_description = "A small app the tests install on a main site that already has PCs"
app_email = "lab@lab.test"
app_license = "mit"

after_install = "lab_visits.setup.after_install"
doc_events = {"Customer": {"validate": "lab_visits.setup.count"}}
