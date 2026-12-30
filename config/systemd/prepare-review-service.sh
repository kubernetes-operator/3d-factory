#!/bin/bash
# Prepare access for the dedicated service identity on the Ubuntu factory host.
set -euo pipefail
cd /ai/3d-factory
service_user=factory-review
[[ $EUID -eq 0 ]]
command -v setfacl >/dev/null
if ! id "$service_user" >/dev/null 2>&1; then
    useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$service_user"
fi
[[ $(id -u "$service_user") != 0 && $(id -gn "$service_user") == "$service_user" ]]
[[ -f var/review/accounts.json && ! -L var/review/accounts.json && ! -L var/review ]]
[[ $(stat -c %a var/review/accounts.json) == 600 && $(stat -c %a var/review) == 700 ]]

# Parent traversal and asset reads. Exclude temporary slicer payloads and secret stores.
setfacl -m "u:$service_user:rx" var/design var/design/inbox var/slicing var/profiles var/render var/production
find var/design/registry var/profiles var/render var/production -type d -exec setfacl -m "u:$service_user:rx" {} +
find var/design/registry var/profiles var/render var/production -type f -exec setfacl -m "u:$service_user:r" {} +
find var/profiles -mindepth 2 -maxdepth 2 -type f -name .lock -exec setfacl -m "u:$service_user:rw" {} +
find var/slicing -type d \( -name preflight -o -name attempts -o -name tmp -o -name appimage_extracted_\* \) -prune -o \
    -type d -exec setfacl -m "u:$service_user:rx" {} +
find var/slicing -type d \( -name preflight -o -name attempts -o -name tmp -o -name appimage_extracted_\* \) -prune -o \
    -type f -path '*/completed/*' -exec setfacl -m "u:$service_user:r" {} +

# Web CAD writes new entries without replacing other owners' designs or inbox files.
chmod +t var/design/registry var/design/inbox
setfacl -m "u:$service_user:rwx" var/design/registry var/design/inbox var/design/scratch

# Mutable review records and their locks. Review photos have a dedicated inbox.
mkdir -p -m 0700 var/design/inbox/review-photos
for workspace in var/design/requests var/design/locks var/design/inbox/review-photos var/releases var/trials; do
    find "$workspace" -type d -exec setfacl -m "u:$service_user:rwx" {} +
    find "$workspace" -type f -name '*.lock' -exec setfacl -m "u:$service_user:rw" {} +
    find "$workspace" -type f ! -name '*.lock' -exec setfacl -m "u:$service_user:r" {} +
done

# SQLite needs directory and WAL/SHM access even for trial list transactions.
setfacl -m "u:$service_user:rwx" var/queue
for database_file in var/queue/factory.sqlite3{,-wal,-shm}; do
    if [[ -f "$database_file" && ! -L "$database_file" ]]; then
        chown "$service_user:$service_user" "$database_file"
    fi
done

# Account storage enforces owner-only mode and the process UID.
find var/review -maxdepth 1 -type f -exec chown "$service_user:$service_user" {} +
chown "$service_user:$service_user" var/review
