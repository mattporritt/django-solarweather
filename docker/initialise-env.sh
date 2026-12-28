#!/bin/sh
# Run from the repository root. Never replace an existing configuration.
set -euC
umask 077
destination=${1:-.env}
django_key=$(openssl rand -hex 48)
db_password=$(openssl rand -hex 32)
admin_password=$(openssl rand -hex 32)
sed -e "s/^DJANGO_SECRET_KEY=$/DJANGO_SECRET_KEY=$django_key/" \
    -e "s/^POSTGRES_PASSWORD=$/POSTGRES_PASSWORD=$db_password/" \
    -e "s/^POSTGRES_ADMIN_PASSWORD=$/POSTGRES_ADMIN_PASSWORD=$admin_password/" \
    .env.example > "$destination"
