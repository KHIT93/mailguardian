#!/usr/bin/env bash
#
# MailGuardian bare-metal installer — the flagship deployment path.
#
# Targets Debian 12, Ubuntu 24.04 LTS and AlmaLinux 9 ( AlmaLinux is
# expected to work; report issues). Postfix is always installed on the
# host itself — it is never containerized in real deployments.
#
# Root required. Run:  sudo bash installer/install.sh
#
set -euo pipefail

fail() { echo "ERROR: $*" >&2; exit 1; }
log() { echo "==> $*"; }

[[ $EUID -eq 0 ]] || fail "run as root"

# --- configuration -----------------------------------------------------------
MG_DB_PASSWORD="$(head -c24 /dev/urandom | base64 | tr -dc 'a-zA-Z0-9')"
MG_RSPAMD_PASSWORD="$(head -c24 /dev/urandom | base64 | tr -dc 'a-zA-Z0-9')"
MG_BOOTSTRAP_TOKEN="$(head -c24 /dev/urandom | base64 | tr -dc 'a-zA-Z0-9')"
MG_FQDN="$(hostname -f 2>/dev/null || hostname)"
MG_HOME="/opt/mailguardian"
MG_STATE="/var/lib/mailguardian"
MG_MESSAGES="${MG_STATE}/messages"
MG_WEB="${MG_STATE}/web"
MG_ENV_FILE="/etc/mailguardian/backend.env"

. /etc/os-release
OS_ID="${ID}"
OS_FAMILY="debian"
[[ "${OS_ID}" =~ (almalinux|rocky|rhel|fedora|centos) ]] && OS_FAMILY="redhat"

# --- packages ----------------------------------------------------------------
log "installing packages for ${PRETTY_NAME:-$OS_ID}"
if [[ "$OS_FAMILY" == "debian" ]]; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    apt-get install -y -qq postfix postfix-pcre postgresql redis-server \
        rspamd redis clamav clamav-daemon curl git ca-certificates nginx
else
    dnf install -y postfix postfix-pcre postgresql-server redis rspamd \
        clamav clamav-update curl git nginx || fail "package install failed; AlmaLinux support is new"
    postgresql-setup --initdb || true
fi

# --- uv ----------------------------------------------------------------------
if ! command -v uv >/dev/null; then
    log "installing uv (Python package manager)"
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$PATH:/root/.local/bin:/usr/local/bin"
fi
# uv must be on the systemd units' PATH, not just root's.
install -m 0755 "$(command -v uv)" /usr/local/bin/uv

# --- system user and directories ---------------------------------------------
getent group mailguardian >/dev/null || groupadd --system mailguardian
getent passwd mailguardian >/dev/null || useradd --system --gid mailguardian \
    --home-dir "$MG_HOME" --shell /usr/sbin/nologin mailguardian

log "creating state directories under ${MG_STATE}"
install -d -o mailguardian -g mailguardian -m 0750 \
    "$MG_STATE" "$MG_MESSAGES" /etc/mailguardian

# --- database ----------------------------------------------------------------
log "creating the mailguardian PostgreSQL role and database"
sudo -u postgres psql -tc "SELECT 1 FROM pg_roles WHERE rolname='mailguardian'" \
    | grep -q 1 || sudo -u postgres psql -qc \
    "CREATE ROLE mailguardian LOGIN PASSWORD '${MG_DB_PASSWORD}';"
sudo -u postgres psql -tc "SELECT 1 FROM pg_database WHERE datname='mailguardian'" \
    | grep -q 1 || sudo -u postgres createdb -O mailguardian mailguardian

# --- application --------------------------------------------------------------
log "installing the application into ${MG_HOME}"
if [[ ! -d "${MG_HOME}/backend" ]]; then
    if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        REPO_ROOT="$(git rev-parse --show-toplevel)"
        cp -r "${REPO_ROOT}/backend" "${REPO_ROOT}/installer" "${MG_HOME}/"
    else
        fail "run from a clone of the mailguardian repository (or copy backend/ + installer/ to ${MG_HOME} first)"
    fi
fi
chown -R mailguardian:mailguardian "$MG_HOME"

log "installing Python dependencies"
sudo -u mailguardian env HOME="$MG_HOME" \
    "$(command -v uv)" sync --frozen --directory "${MG_HOME}/backend"

log "writing backend configuration to ${MG_ENV_FILE}"
cat > "$MG_ENV_FILE" <<EOF
MG_ENVIRONMENT=production
MG_DEBUG=false
MG_DATABASE_SERVER=localhost
MG_DATABASE_PORT=5432
MG_DATABASE_USER=mailguardian
MG_DATABASE_PASSWORD=${MG_DB_PASSWORD}
MG_DATABASE_NAME=mailguardian
MG_RSPAMD_URL=http://127.0.0.1:11333
MG_RSPAMD_CONTROLLER_URL=http://127.0.0.1:11334
MG_RSPAMD_PASSWORD=${MG_RSPAMD_PASSWORD}
MG_REDIS_URL=redis://localhost:6379/0
MG_MESSAGE_STORE_DIR=${MG_MESSAGES}
MG_STORE_MESSAGES=true
MG_SENDMAIL_PATH=/usr/sbin/sendmail
MG_MILTER_HOST=127.0.0.1
MG_MILTER_PORT=9000
MG_AUTH_MAX_FAILED_ATTEMPTS=10
MG_AUTH_LOCKOUT_MINUTES=15
MG_BOOTSTRAP_TOKEN=${MG_BOOTSTRAP_TOKEN}
MG_POSTFIX_LOG_PATH=/var/log/mail.log
MG_RP_ID=${MG_FQDN}
MG_RP_ORIGIN=https://${MG_FQDN}
MG_CORS_ORIGINS=["https://${MG_FQDN}"]
EOF
chown mailguardian:mailguardian "$MG_ENV_FILE"
chmod 0640 "$MG_ENV_FILE"

log "applying database migrations"
sudo -u mailguardian env HOME="$MG_HOME" \
    /usr/local/bin/uv run --directory "${MG_HOME}/backend" mgctl upgrade

# --- frontend ----------------------------------------------------------------
log "building the frontend"
if command -v node >/dev/null && command -v npm >/dev/null; then
    if [[ ! -d "${MG_HOME}/frontend" ]]; then
        REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || true)"
        [[ -n "$REPO_ROOT" && -d "${REPO_ROOT}/frontend" ]] \
            && cp -r "${REPO_ROOT}/frontend" "${MG_HOME}/" \
            || log "SKIP: no frontend/ found; console will not be deployed"
    fi
    if [[ -d "${MG_HOME}/frontend" ]]; then
        sudo -u mailguardian env HOME="$MG_HOME" NUXT_PUBLIC_API_BASE="https://${MG_FQDN}" \
            npm ci --prefix "${MG_HOME}/frontend"
        sudo -u mailguardian env HOME="$MG_HOME" NUXT_PUBLIC_API_BASE="https://${MG_FQDN}" \
            npm run build --prefix "${MG_HOME}/frontend"
        install -d -o mailguardian -g mailguardian "$MG_WEB"
        rm -rf "${MG_WEB:?}/"*
        tar -C "${MG_HOME}/frontend/.output/public" -cf - . | tar -C "$MG_WEB" -xf -
    fi
else
    log "SKIP: node/npm not found; install Node 22+ and rerun to deploy the console"
fi

# --- Rspamd configuration -----------------------------------------------------
log "installing the maintained /etc/rspamd/local.d set"
cp -r "${MG_HOME}/installer/rspamd/local.d/." /etc/rspamd/local.d/
cp "${MG_HOME}/installer/rspamd/rspamd.conf.override" /etc/rspamd/rspamd.conf.override
sed -i "s/__RSPAMD_PASSWORD__/${MG_RSPAMD_PASSWORD}/" /etc/rspamd/local.d/worker-controller.inc
log "enabling and starting Rspamd, Redis and ClamAV"
systemctl enable --now redis rspamd clamav-daemon 2>/dev/null || systemctl enable --now redis rspamd clamd 2>/dev/null || true

# --- Postfix → milter ---------------------------------------------------------
log "configuring Postfix to hand mail to the MailGuardian milter"
postconf -e "smtpd_milters = inet:127.0.0.1:9000"
postconf -e "milter_default_action = tempfail"
# sendmail(1) injections (release/resend) deliberately bypass the milter.
postconf -e "non_smtpd_milters ="
systemctl enable --now postfix

# --- systemd units ------------------------------------------------------------
log "installing systemd services"
cp "${MG_HOME}/installer/systemd/mailguardian-api.service" \
   "${MG_HOME}/installer/systemd/mailguardian-milter.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now mailguardian-api mailguardian-milter

# --- nginx --------------------------------------------------------------------
log "configuring nginx for the console"
cat > /etc/nginx/sites-available/mailguardian <<'EOF'
server {
    listen 80;
    server_name _;
    location / { root /var/lib/mailguardian/web; try_files $uri /index.html; }
    location /api/ { proxy_pass http://127.0.0.1:8000; proxy_set_header Host $host; }
}
EOF
ln -sf /etc/nginx/sites-available/mailguardian /etc/nginx/sites-enabled/mailguardian 2>/dev/null || \
    cp /etc/nginx/sites-available/mailguardian /etc/nginx/conf.d/mailguardian.conf
nginx -t && systemctl reload nginx

log "installation complete"
echo
echo "  Console:        https://${MG_FQDN}  (HTTP until you add TLS)"
echo "  Setup wizard:   open the console and follow first-run setup; the one-time token is"
echo "                  MG_BOOTSTRAP_TOKEN in ${MG_ENV_FILE}"
echo "  Headless admin: sudo -u mailguardian env HOME=${MG_HOME} $(command -v uv) run --directory ${MG_HOME}/backend mgctl create-admin --email you@example.org"
echo
echo "  Database password and Rspamd controller password are in ${MG_ENV_FILE}"
echo "  Follow-up: add TLS to the nginx vhost (certbot) before real use"
