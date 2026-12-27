# Offline Sync

Lets people keep working in Frappe and ERPNext without internet. Each user installs a Windows
program from the **Offline** workspace. It holds a full copy of the site, custom apps included, and
syncs with the main site by itself.

Works with Frappe 15 and 16.

## Install on the main site

    bench get-app https://github.com/Zero056/zero-offline
    bench restart
    bench --site <site> backup
    bench --site <site> install-app offline_sync
    bench --site <site> execute offline_sync.install.enable_main
    bench --site <site> execute offline_sync.install.publish_desktop --kwargs "{'path': '<installer.exe>', 'version': '0.2.2'}"

`enable_main` adds small triggers to the site's tables, so that every change is noticed, direct
database writes included. Uninstalling the app removes them.

Give the role **Offline User** to everyone who may take the company's data to a PC.

## How it behaves

- **Offline:** an orange strip on every page says so and counts the work waiting to be sent.
- **Numbers:** documents made on a PC carry the PC's number, `ACC-SINV-2026-D3-00001`, and keep it.
- **Reconnecting:** every action is repeated on the main site in order, once, as the same user, with
  the main site's validations and permissions. Only a few PCs are served at a time
  (`offline_sync_slots` in the site config, 3 by default); the rest wait for their turn.
- **Two people changed the same record:** different fields are merged. The same field goes to
  **Sync Activity** for a decision. Nothing is dropped silently.
- **Refused by the main site** (for example, the stock was sold in the meantime): the document stays
  on the PC with the reason, and is sent again after it is corrected.
- **Emails, notifications and webhooks** are sent once, by the main site.
- **Lost PC:** disable it in **Offline Device**. It can no longer sync.

## Good to know

- The first setup needs internet. Later the program opens without it.
- The PC holds real company data. Use disk encryption (BitLocker) on laptops.
- When an app is updated on the main site, the desktop program must be rebuilt and published too.
  Until a PC has the new version it keeps working, and its work waits.
- The same goes for an app that is added to the main site. Rebuild the program with it, publish it, and
  let users install it over the old one: each PC then fetches the new app's tables and records by
  itself and sends the work that waited. An app that is removed from the main site needs no new program.
- Give the program an address that does not change. A server's temporary IP address stops working after
  a restart.
- Two-factor login is not available in the desktop program.
- Stored passwords and API keys never leave the main site, so services that need them only work there.

## Build the desktop program

In `desktop/`, on Windows with Git Bash and WSL. You also need the portable Windows builds of MariaDB
and Redis in `build/stage/mariadb` and `build/stage/redis`, and Inno Setup in `build/inno`:

    bash prepare.sh build15 <bench path> <python build> <sha256> frappe erpnext <other apps>
    build15/stage/python/python.exe -m pip install -r build15/requirements.txt -c build15/freeze.txt.constraints
    build15/stage/python/python.exe build.py build15 0.2.2 v15
    build/inno/ISCC.exe build15/installer.iss

## Tests

`tests/` runs a main site and a PC site against each other on throwaway databases: a day offline, cut
connections, conflicts, permissions, saving during a sync, apps that come and go (`tests/new_app` is a
small app for that), and 25 PCs reconnecting at once. Never run them on a real site.
