#!/usr/bin/env bash
# Installs, or updates, the Activity Voice Assistant server on Ubuntu 24.04 from the extracted
# package: Whisper + Ollama + Piper (the Python backend) and the web screen (ASP.NET Core) behind
# https (Caddy), at https://<domain>. It automates docs/DEPLOYMENT.md steps 2 and 4-11.
#
#   sudo bash deploy/install-linux.sh --domain assistant.yourcompany.com
#
# Options:
#   --domain NAME            the server's name; a DNS record must point here (first install)
#   --cert FILE --key FILE   your company's certificate (PEM) for an internal server that the
#                            internet cannot reach; otherwise Caddy gets a free Let's Encrypt one
#   --extra-origins LIST     other web sites whose pages call the API from the browser,
#                            comma-separated (https://crm.yourcompany.com)
#   --gpu | --cpu            default: GPU if nvidia-smi works
#   --whisper-model NAME     default: large-v3-turbo (GPU) / small.en (CPU)
#   --ollama-model NAME      default: qwen3:8b (GPU) / qwen2.5:3b (CPU)
#   --skip-models            do not download the speech models
#   --force                  restart even if meetings are being recorded (that ends them)
#   --yes                    do not ask before installing Ollama and Caddy
#
# Running it again from a newer package updates the install; settings (backend/.env), data,
# models and the options above are kept. The NVIDIA driver is not installed by this script
# (docs/DEPLOYMENT.md step 3).
set -euo pipefail

APP=/opt/activity-assistant
DATA=/var/lib/activity-assistant
ETC=/etc/activity-assistant
SVC=activity-assistant
WEB_SVC=activity-assistant-web
USER_NAME=activity
PORT=8000
WEB_PORT=5080

DOMAIN="" CERT="" KEY="" EXTRA="" HW="" WHISPER="" OLLAMA_MODEL=""
SKIP_MODELS=0 FORCE=0 YES=0 SET_ORIGINS=0

die() { echo "ERROR: $*" >&2; exit 1; }
step() { printf '\n==> %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }
ask() {  # ask "question" -> 0 if yes
  [ "$YES" = 1 ] && return 0
  read -r -p "    $1 [y/N] " a; [ "$a" = y ] || [ "$a" = Y ]
}
set_env() {  # set_env FILE KEY VALUE: replace the KEY= line (or a commented one), else append
  local file=$1 key=$2 value=$3
  if grep -qE "^[#[:space:]]*${key}=" "$file"; then
    sed -i -E "0,/^[#[:space:]]*${key}=.*/s||${key}=${value//|/\\|}|" "$file"
  else
    echo "${key}=${value}" >> "$file"
  fi
}
get_env() { grep -E "^${2}=" "$1" | tail -n 1 | cut -d= -f2- || true; }

while [ $# -gt 0 ]; do
  case "$1" in
    --domain) DOMAIN=$2; SET_ORIGINS=1; shift 2 ;;
    --cert) CERT=$2; shift 2 ;;
    --key) KEY=$2; shift 2 ;;
    --extra-origins) EXTRA=$2; SET_ORIGINS=1; shift 2 ;;
    --gpu) HW=gpu; shift ;;
    --cpu) HW=cpu; shift ;;
    --whisper-model) WHISPER=$2; shift 2 ;;
    --ollama-model) OLLAMA_MODEL=$2; shift 2 ;;
    --skip-models) SKIP_MODELS=1; shift ;;
    --force) FORCE=1; shift ;;
    --yes|-y) YES=1; shift ;;
    -h|--help) sed -n '2,26p' "$0"; exit 0 ;;
    *) die "unknown option: $1 (see --help)" ;;
  esac
done

[ "$(id -u)" = 0 ] || die "run with sudo"
PKG=$(cd "$(dirname "$0")/.." && pwd)
[ -f "$PKG/backend/app/main.py" ] || die "run from the extracted package (backend/app/main.py not found in $PKG)"
[ -f "$PKG/frontend/site/ActivityAssistant.Web.dll" ] || die "the web screen is missing from the package (frontend/site/ActivityAssistant.Web.dll)"

# Options of the first install are remembered, so an update keeps the same address and hardware.
SAVED="$ETC/install.conf"
if [ -f "$SAVED" ]; then
  while IFS='=' read -r k v; do
    case "$k" in
      DOMAIN) [ -n "$DOMAIN" ] || DOMAIN=$v ;;
      CERT) [ -n "$CERT" ] || CERT=$v ;;
      KEY) [ -n "$KEY" ] || KEY=$v ;;
      HW) [ -n "$HW" ] || HW=$v ;;
    esac
  done < "$SAVED"
fi
HW=${HW:-auto}
[ -n "$DOMAIN" ] || die "give --domain, the name users and other apps will use (e.g. --domain assistant.yourcompany.com)"
DOMAIN=${DOMAIN,,}
[[ "$DOMAIN" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]] || die "--domain must be a host name such as assistant.yourcompany.com (no https://): $DOMAIN"
{ [ -z "$CERT" ] && [ -z "$KEY" ]; } || { [ -f "$CERT" ] && [ -f "$KEY" ]; } || die "--cert and --key must both be given and exist"
ORIGINS="https://$DOMAIN"
for o in ${EXTRA//,/ }; do
  o=${o%/}
  [[ "$o" =~ ^https?://[^/[:space:]]+$ ]] || die "--extra-origins entries must look like https://crm.yourcompany.com (no path): $o"
  ORIGINS="$ORIGINS,$o"
done
[ -f "$PKG/VERSION.txt" ] && note "Version: $(head -n 1 "$PKG/VERSION.txt")"
note "Address: https://$DOMAIN"
FIRST=1; [ -f "$APP/backend/.env" ] && FIRST=0

step "Hardware"
if [ "$HW" = auto ]; then
  if command -v nvidia-smi >/dev/null && nvidia-smi -L >/dev/null 2>&1; then HW=gpu; else HW=cpu; fi
fi
if [ "$HW" = gpu ] && ! nvidia-smi -L >/dev/null 2>&1; then
  die "--gpu given but nvidia-smi fails: install the NVIDIA driver first (docs/DEPLOYMENT.md step 3)"
fi
note "Using: $HW"
if [ -z "$WHISPER" ]; then if [ "$HW" = gpu ]; then WHISPER=large-v3-turbo; else WHISPER=small.en; fi; fi
if [ -z "$OLLAMA_MODEL" ]; then if [ "$HW" = gpu ]; then OLLAMA_MODEL=qwen3:8b; else OLLAMA_MODEL=qwen2.5:3b; fi; fi

step "System packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q git curl sqlite3 ufw rsync python3-venv python3-pip build-essential

step "ASP.NET Core runtime (for the web screen)"
has_aspnet() {  # a runtime of version 8 or newer: the web screen runs on any of them
  command -v dotnet >/dev/null && dotnet --list-runtimes 2>/dev/null | grep -qE '^Microsoft\.AspNetCore\.App (8|9|[1-9][0-9])\.'
}
if ! has_aspnet; then
  # .NET 10 (long-term support). Ubuntu ships it in its own archive on newer releases; on
  # 24.04 it may come from Ubuntu's .NET backports archive.
  if ! apt-get install -y -q aspnetcore-runtime-10.0; then
    ask "aspnetcore-runtime-10.0 is not in this system's archives. Add Ubuntu's .NET backports archive (ppa:dotnet/backports)?" \
      || die "install the ASP.NET Core runtime 8 or newer, then run this again (docs/DEPLOYMENT.md)"
    apt-get install -y -q software-properties-common
    add-apt-repository -y ppa:dotnet/backports
    apt-get update -q
    apt-get install -y -q aspnetcore-runtime-10.0
  fi
fi
has_aspnet || die "no ASP.NET Core runtime 8 or newer found after installing; see docs/DEPLOYMENT.md"
DOTNET=$(command -v dotnet)
note "$(dotnet --list-runtimes | grep -E '^Microsoft\.AspNetCore\.App' | tail -n 1)"

step "Service account and folders"
id "$USER_NAME" >/dev/null 2>&1 || useradd --system --create-home --home-dir "$DATA" --shell /usr/sbin/nologin "$USER_NAME"
mkdir -p "$DATA/uploads" "$ETC" "$APP"
chown -R "$USER_NAME:$USER_NAME" "$DATA"

if systemctl is-active --quiet "$SVC"; then
  step "Stopping the running service for the update"
  rec=$(curl -fsS -m 5 "http://127.0.0.1:$PORT/api/health" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("meetings_recording", 0))' 2>/dev/null || echo 0)
  if [ "$rec" != 0 ] && [ "$FORCE" = 0 ]; then
    die "$rec meeting(s) are being recorded; a restart would end them. Try later, or add --force."
  fi
  systemctl stop "$SVC"
fi
systemctl is-active --quiet "$WEB_SVC" && systemctl stop "$WEB_SVC"

step "Copying the application to $APP"
if [ "$PKG" != "$APP" ]; then
  rsync -a --delete \
    --exclude 'backend/.env' --exclude 'backend/.venv/' --exclude 'backend/models/' --exclude 'backend/data/' \
    --exclude '__pycache__/' --exclude '.pytest_cache/' \
    "$PKG/" "$APP/"
fi
chown -R "$USER_NAME:$USER_NAME" "$APP"

step "Python libraries (a few minutes the first time)"
cd "$APP/backend"
[ -x .venv/bin/python ] || sudo -u "$USER_NAME" python3 -m venv .venv
sudo -u "$USER_NAME" .venv/bin/pip install -q --disable-pip-version-check --upgrade pip
sudo -u "$USER_NAME" .venv/bin/pip install -q --disable-pip-version-check -r requirements.txt
if [ "$HW" = gpu ]; then
  sudo -u "$USER_NAME" .venv/bin/pip install -q --disable-pip-version-check nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"
  LIBS=$(sudo -u "$USER_NAME" .venv/bin/python -c 'import os, nvidia.cublas.lib, nvidia.cudnn.lib; print(os.path.dirname(nvidia.cublas.lib.__file__) + ":" + os.path.dirname(nvidia.cudnn.lib.__file__))')
  echo "LD_LIBRARY_PATH=$LIBS" > "$ETC/cuda.env"
fi

step "Settings (backend/.env)"
ENVF="$APP/backend/.env"
if [ "$FIRST" = 1 ]; then
  sudo -u "$USER_NAME" cp "$APP/deploy/env.production.example" "$ENVF"
  set_env "$ENVF" WHISPER_MODEL "$WHISPER"
  set_env "$ENVF" OLLAMA_MODEL "$OLLAMA_MODEL"
  if [ "$HW" = cpu ]; then
    set_env "$ENVF" WHISPER_DEVICE cpu
    set_env "$ENVF" WHISPER_COMPUTE_TYPE int8
    set_env "$ENVF" MAX_VOICE_SESSIONS 10
  fi
  set_env "$ENVF" ALLOWED_ORIGINS "$ORIGINS"
  note "Written. Every option is explained in backend/.env.example."
else
  if [ "$SET_ORIGINS" = 1 ]; then set_env "$ENVF" ALLOWED_ORIGINS "$ORIGINS"; note "ALLOWED_ORIGINS updated."; fi
  note "Kept your existing settings."
  WHISPER=$(get_env "$ENVF" WHISPER_MODEL); OLLAMA_MODEL=$(get_env "$ENVF" OLLAMA_MODEL)
fi
chmod 640 "$ENVF"; chown "$USER_NAME:$USER_NAME" "$ENVF"
note "Whisper: $WHISPER   Ollama: $OLLAMA_MODEL"
note "Allowed origins: $(get_env "$ENVF" ALLOWED_ORIGINS)"

if [ "$SKIP_MODELS" = 0 ]; then
  step "Speech models (one time: Whisper $WHISPER, the Kokoro voice and the Piper voice)"
  sudo -u "$USER_NAME" HF_HOME="$APP/backend/models/.hf" .venv/bin/python -m app.download_models
fi

step "Ollama"
if ! command -v ollama >/dev/null; then
  ask "Ollama is not installed. Install it now from ollama.com?" || die "install Ollama, then run this again"
  curl -fsSL https://ollama.com/install.sh | sh
fi
mkdir -p /etc/systemd/system/ollama.service.d
cp "$APP/deploy/ollama-override.conf" /etc/systemd/system/ollama.service.d/override.conf
[ "$HW" = gpu ] || sed -i 's/OLLAMA_NUM_PARALLEL=4/OLLAMA_NUM_PARALLEL=2/' /etc/systemd/system/ollama.service.d/override.conf
systemctl daemon-reload
systemctl enable --now ollama
systemctl restart ollama
for _ in $(seq 1 30); do curl -fsS -m 2 http://127.0.0.1:11434/api/version >/dev/null 2>&1 && break; sleep 2; done
note "Pulling $OLLAMA_MODEL (several GB the first time)..."
ollama pull "$OLLAMA_MODEL"

step "Backend service (127.0.0.1:$PORT, not reachable from other machines)"
cp "$APP/deploy/activity-assistant.service" "/etc/systemd/system/$SVC.service"
systemctl daemon-reload
systemctl enable "$SVC" >/dev/null
systemctl start "$SVC"

step "Web screen service (127.0.0.1:$WEB_PORT, not reachable from other machines)"
sed -e "s|/usr/bin/dotnet|$DOTNET|" -e "s|127.0.0.1:5080|127.0.0.1:$WEB_PORT|" -e "s|127.0.0.1:8000|127.0.0.1:$PORT|" \
  "$APP/deploy/activity-assistant-web.service" > "/etc/systemd/system/$WEB_SVC.service"
systemctl daemon-reload
systemctl enable "$WEB_SVC" >/dev/null
systemctl start "$WEB_SVC"

step "https for $DOMAIN (Caddy)"
if ! command -v caddy >/dev/null; then
  ask "Install Caddy (web server with automatic https)?" || die "Caddy is needed for https"
  apt-get install -y -q debian-keyring debian-archive-keyring apt-transport-https gnupg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --batch --yes --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -q && apt-get install -y -q caddy
fi
CF=/etc/caddy/Caddyfile
OLD_SCREEN=0; [ -f "$CF" ] && grep -q "frontend/dist" "$CF" && OLD_SCREEN=1
if [ "$FIRST" = 1 ] || [ "$SET_ORIGINS" = 1 ] || [ -n "$CERT" ] || [ ! -f "$CF" ] || [ "$OLD_SCREEN" = 1 ] || grep -qE "assistant\.example\.com|^:80" "$CF"; then
  [ -f "$CF" ] && cp "$CF" "$CF.previous"
  if [ "$OLD_SCREEN" = 1 ]; then
    note "The web screen is now its own service: $CF is rewritten for it."
    note "Changes you made to it (for example basic_auth) are in $CF.previous: copy them back, then: systemctl reload caddy"
  fi
  sed "s/assistant.example.com/$DOMAIN/" "$APP/deploy/Caddyfile" > "$CF"
  if [ -n "$CERT" ]; then
    mkdir -p /etc/caddy/certs
    install -m 644 "$CERT" /etc/caddy/certs/site.crt
    install -m 640 -g caddy "$KEY" /etc/caddy/certs/site.key
    sed -i "s|^$DOMAIN {|$DOMAIN {\n\ttls /etc/caddy/certs/site.crt /etc/caddy/certs/site.key|" "$CF"
  fi
  note "Written: $CF"
else
  note "Kept your existing $CF"
fi
caddy validate --config "$CF" --adapter caddyfile >/dev/null
systemctl enable caddy >/dev/null
systemctl reload caddy 2>/dev/null || systemctl restart caddy

step "Firewall (SSH, 80, 443)"
ufw allow OpenSSH >/dev/null
ufw allow 80/tcp >/dev/null
ufw allow 443/tcp >/dev/null
ufw --force enable >/dev/null

step "Nightly backup (02:30, 14 days kept, in /var/backups/activity-assistant)"
install -m 755 "$APP/deploy/backup.sh" /usr/local/bin/activity-backup
echo "30 2 * * * root /usr/local/bin/activity-backup" > /etc/cron.d/activity-backup

printf 'DOMAIN=%s\nCERT=%s\nKEY=%s\nHW=%s\n' "$DOMAIN" "$CERT" "$KEY" "$HW" > "$SAVED"

step "Waiting for the backend (loading the models takes up to a few minutes)"
for _ in $(seq 1 150); do curl -fsS -m 2 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1 && break; sleep 2; done
curl -fsS -m 5 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1 || die "the backend did not start: journalctl -u $SVC -n 50"
for _ in $(seq 1 30); do curl -fsS -m 2 "http://127.0.0.1:$WEB_PORT/frontend/health" >/dev/null 2>&1 && break; sleep 1; done
curl -fsS -m 5 "http://127.0.0.1:$WEB_PORT/frontend/health" >/dev/null 2>&1 || die "the web screen did not start: journalctl -u $WEB_SVC -n 50"
note "Web screen answers and reaches the backend."
echo
curl -fsS -m 30 "http://127.0.0.1:$PORT/api/providers/health"; echo
echo
echo "Installed and running: https://$DOMAIN"
note "Next: protect access (START-HERE.txt, step L4)."
