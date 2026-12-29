# Deploying the Activity Voice Assistant on a server

This guide sets up one Linux server that runs everything:
- speech-to-text (Whisper)
- understanding (Ollama)
- speech output (Piper)
- the web app, with the Activity form and the separate Meeting notes recorder

Users open it in a browser on phone or laptop. Their devices only send microphone audio and play replies, so they need no installation and no special hardware.

```
Phone / laptop browser ──HTTPS + WebSocket──► Caddy (443) ──► FastAPI backend (127.0.0.1:8000)
                                                │                 ├─ Whisper large-v3-turbo (GPU)
                                                │                 ├─ Piper voice (CPU)
                                                │                 └─► Ollama qwen3:8b (127.0.0.1:11434, GPU)
                                                └─ built frontend (static files)
```

Only Caddy is reachable from the internet. Ollama and the backend listen on 127.0.0.1 only.

The configuration files referred to below are in [`deploy/`](../deploy).

**Quicker route:** the deployment package (`python deploy/package/make_package.py`, then its `START-HERE.txt`) contains [`deploy/install-linux.sh`](../deploy/install-linux.sh). That script runs steps 2 and 4–11 for you, with the screen pre-built, so the server needs no Node. For a Windows server, use [`deploy/windows/install.ps1`](../deploy/windows/install.ps1). The API for other applications is described in [`deploy/package/API.txt`](../deploy/package/API.txt).

---

## 1. Choose the server

| | Recommended | Minimum (small team) |
|---|---|---|
| Example | Hetzner GEX44 (~€184–205/month) | Hetzner CCX33 (~€138/month) |
| GPU | NVIDIA with 12 GB+ VRAM (GEX44: RTX 4000 SFF Ada, 20 GB) | none |
| CPU / RAM | 8+ cores / 32 GB+ (GEX44: i5-13500, 64 GB) | 8 vCPU / 32 GB |
| Disk | 100 GB SSD | 60 GB SSD |
| OS | Ubuntu 24.04 LTS | Ubuntu 24.04 LTS |
| Speed per spoken sentence | ~1–2 s (estimate) | ~6–10 s |
| Models | `qwen3:8b` + Whisper `large-v3-turbo` | `qwen2.5:3b` + Whisper `small` (int8, CPU) |

On the GPU server, GPU memory use is about 9–10 GB:
- `qwen3:8b`: about 6 GB, plus about 0.6 GB per parallel conversation slot
- Whisper `large-v3-turbo` in float16: about 2.5 GB
- Piper runs on the CPU

You also need:
- **a domain name**, such as `assistant.yourcompany.com`, with a DNS **A record** pointing to the server's IP address
- **HTTPS**, which phones require before they allow the microphone; Caddy sets it up automatically and for free

## 2. Base system

Log in as root (or a sudo user) and run:

```bash
apt update && apt -y upgrade
apt -y install git curl sqlite3 ufw python3-venv python3-pip build-essential
timedatectl set-timezone Asia/Kolkata        # your users' timezone (dates like "yesterday")

# Firewall: SSH + web only
ufw allow OpenSSH && ufw allow 80/tcp && ufw allow 443/tcp && ufw --force enable

# Service account (its home is the data folder) and folders
useradd --system --create-home --home-dir /var/lib/activity-assistant --shell /usr/sbin/nologin activity
mkdir -p /var/lib/activity-assistant/uploads /etc/activity-assistant
chown -R activity:activity /var/lib/activity-assistant
```

## 3. NVIDIA driver (GPU servers only)

```bash
apt -y install ubuntu-drivers-common
ubuntu-drivers install          # picks the recommended driver
reboot
# after the reboot:
nvidia-smi                      # must list the GPU, e.g. "RTX 4000 SFF Ada"
```

## 4. Ollama

```bash
curl -fsSL https://ollama.com/install.sh | sh      # installs the 'ollama' systemd service
mkdir -p /etc/systemd/system/ollama.service.d    # tuning file is copied here in step 9

ollama pull qwen3:8b            # 5.2 GB; on a CPU-only server: ollama pull qwen2.5:3b
ollama run qwen3:8b "Say ok" --think=false   # quick check; Ctrl+D to exit
```

`OLLAMA_NUM_PARALLEL=4` lets four users' sentences be processed at the same time. On a 20 GB GPU you can raise it to 8 if many people use it at once.

## 5. Get the code and install the backend

```bash
# Private repository: use a deploy key or a GitHub access token
git clone https://github.com/<your-org>/<your-repo>.git /opt/activity-assistant
chown -R activity:activity /opt/activity-assistant

cd /opt/activity-assistant/backend
sudo -u activity python3 -m venv .venv
sudo -u activity .venv/bin/pip install --upgrade pip
sudo -u activity .venv/bin/pip install -r requirements.txt
```

**GPU only:** faster-whisper needs the CUDA 12 cuBLAS and cuDNN 9 libraries. Install them into the venv and record where they are:

```bash
sudo -u activity .venv/bin/pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"
LIBS=$(sudo -u activity .venv/bin/python -c 'import os, nvidia.cublas.lib, nvidia.cudnn.lib; print(os.path.dirname(nvidia.cublas.lib.__file__) + ":" + os.path.dirname(nvidia.cudnn.lib.__file__))')
echo "LD_LIBRARY_PATH=$LIBS" > /etc/activity-assistant/cuda.env
```

## 6. Download the speech models (one time)

```bash
cd /opt/activity-assistant/backend
sudo -u activity HF_HOME=$PWD/models/.hf .venv/bin/python -m app.download_models large-v3-turbo
#   CPU-only server:  ... -m app.download_models small
```

This downloads Whisper `large-v3-turbo` (1.6 GB) and the Piper voice `en_US-lessac-medium` (63 MB) into `backend/models/`. After this the server needs no internet for AI; the service runs with `HF_HUB_OFFLINE=1`.

## 7. Configure

```bash
cd /opt/activity-assistant
sudo -u activity cp deploy/env.production.example backend/.env
sudo -u activity nano backend/.env
```

Set at least:
- `ALLOWED_ORIGINS=https://assistant.yourcompany.com` (your real domain, with `https://`)
- **CPU-only server:** `WHISPER_MODEL=small`, `WHISPER_DEVICE=cpu`, `WHISPER_COMPUTE_TYPE=int8`, `OLLAMA_MODEL=qwen2.5:3b`, `MAX_VOICE_SESSIONS=10`

`STRICT_VALIDATION=false` (no input restrictions) is already set. Every option is explained in `backend/.env.example`.

## 8. Build the frontend

Vite 8 needs Node 20.19 or newer, so install Node 22 from NodeSource (Ubuntu's own `nodejs` package is too old):

```bash
curl -fsSL https://deb.nodesource.com/setup_22.x | bash -
apt -y install nodejs
cd /opt/activity-assistant/frontend
sudo -u activity npm ci
sudo -u activity npm run build          # output: frontend/dist
```

## 9. Start the backend as a service

```bash
cp /opt/activity-assistant/deploy/activity-assistant.service /etc/systemd/system/
cp /opt/activity-assistant/deploy/ollama-override.conf /etc/systemd/system/ollama.service.d/override.conf
systemctl daemon-reload
systemctl restart ollama
systemctl enable --now activity-assistant

journalctl -u activity-assistant -f          # watch it start; Ctrl+C to stop watching
curl -s http://127.0.0.1:8000/api/providers/health
```

The health check must show `"ready": true`. It also shows:
- `"device": "cuda"` for Whisper (GPU servers)
- `"model": "qwen3:8b"` for Ollama
- `"provider": "piper"` for the voice

## 10. HTTPS and access control (Caddy)

```bash
apt -y install debian-keyring debian-archive-keyring apt-transport-https
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
apt update && apt -y install caddy

cp /opt/activity-assistant/deploy/Caddyfile /etc/caddy/Caddyfile
sed -i 's/assistant.example.com/assistant.yourcompany.com/' /etc/caddy/Caddyfile
systemctl reload caddy
```

Caddy obtains and renews the HTTPS certificate by itself. The DNS record from step 1 must already point to the server.

**Access control.** The app does not have its own login yet, so anyone with the address could use it. Until a login is added, protect the site with one shared password:

```bash
caddy hash-password          # type a password, copy the $2a$... hash
nano /etc/caddy/Caddyfile    # uncomment the @people / basic_auth block, paste the hash
systemctl reload caddy
```

The password leaves out `/api/v1/`: that part is for other applications, which use their own API keys (`API_KEYS` in `backend/.env`; see `deploy/package/API.txt`, section 7).

Test this on an iPhone: some Safari versions do not send the password with the voice connection. If the voice panel can't connect there, use an IP allowlist or a VPN such as Tailscale until a proper login (for example your company's SSO) is added.

## 11. Backups

```bash
cp /opt/activity-assistant/deploy/backup.sh /usr/local/bin/activity-backup
chmod +x /usr/local/bin/activity-backup
echo "30 2 * * * root /usr/local/bin/activity-backup" > /etc/cron.d/activity-backup
/usr/local/bin/activity-backup && ls -la /var/backups/activity-assistant
```

This keeps 14 days of the activity and meeting databases and the uploads in `/var/backups/activity-assistant`. Meeting audio is mirrored to `meeting-audio/` instead of being copied every night, because it is large. Copy that folder off the server regularly, for example with Hetzner Storage Box or rsync to another machine.

## 12. Check it end to end

1. On a laptop, open `https://assistant.yourcompany.com`, then click **Fill by voice** and allow the microphone. The panel should show:
   - "Private: everything runs on this computer"
   - "Hearing: Whisper large-v3-turbo · Understanding: Ollama qwen3:8b · Voice: Piper"
2. Say: "I had a call with Rahul Sharma yesterday at 3 PM about the enterprise software deal." It should ask which Rahul Sharma. Answer "The one from Mumbai", then "That's all", then "Yes, save it".
3. On a phone, repeat steps 1 and 2, on both Android Chrome and iPhone Safari. **Tap the screen once before the first reply** if no sound plays: iPhones only allow audio after a tap.
4. Talk while the assistant is speaking. It should stop and listen. Keep talking while it says "Filling the form… (mic paused)": that talk must not start another turn.
5. **Meeting notes:** open the tab, start a recording and talk for two minutes, with a few names, one decision and one task ("Anita, can you send the report by Friday?"). End it. The summary should appear within a minute on a GPU server.
6. **Reminders:** set `MEETING_REMINDER_MINUTES=1` in `backend/.env`, restart, and record again. At 1:00 you should hear the beep and see "1 minute has passed. Would you like to continue recording?". Do nothing: recording carries on, and the next reminder comes at 2:00. Set the value back to 15 and restart.

## 13. Updating

```bash
cd /opt/activity-assistant
sudo -u activity git pull
sudo -u activity backend/.venv/bin/pip install -r backend/requirements.txt
(cd frontend && sudo -u activity npm ci && sudo -u activity npm run build)
curl -s http://127.0.0.1:8000/api/health    # wait until "meetings_recording": 0
systemctl restart activity-assistant
```

**Restarting the backend ends any meeting that is being recorded.** Its transcript up to that moment is kept, marked "Interrupted", and can be summarised with **Summarise**. However, the people in that meeting have to start a new recording. So restart when `meetings_recording` is 0, outside meeting hours. Reloading Caddy is safe: open recordings are kept for 5 minutes (`stream_close_delay`), and they reconnect by themselves if cut.

To change models: edit `backend/.env`, run `ollama pull <model>` and/or `python -m app.download_models <whisper-size>`, then restart the service.

## 14. Monitoring

| What | Command |
|---|---|
| Backend logs (no audio or transcripts are logged) | `journalctl -u activity-assistant -f` |
| Model and GPU status | `curl -s 127.0.0.1:8000/api/providers/health`, `nvidia-smi`, `ollama ps` |
| Is the site up? | Point an uptime monitor (e.g. UptimeRobot, free) at `https://assistant.yourcompany.com/api/health` |
| Disk space | `df -h`. The models use about 8 GB; uploads grow over time; meeting audio uses about 115 MB per recorded hour (`MEETING_KEEP_AUDIO=false` keeps text only). |

## 15. Capacity and scaling

- **One GPU server** (GEX44, `qwen3:8b`): about 300 activities an hour at a comfortable load, or about 2,400 in an 8-hour day. This is an estimate; measure on your server with `python scripts/eval_llm.py qwen3:8b`.
- **Users wait longer at peak:** sentences queue in Ollama. Raise `OLLAMA_NUM_PARALLEL` (GPU) or `MAX_VOICE_SESSIONS` (backend) if the GPU still has spare capacity in `nvidia-smi`.
- **Meetings load the server for their whole length,** because Whisper transcribes continuously while they run. Each running meeting uses roughly what 5–10 people filling forms do (estimate). `MAX_MEETING_SESSIONS` (10) caps how many record at once. Most of the summary is written while the meeting runs, so after a one-hour meeting the summary needs about 1½ minutes with `qwen2.5:1.5b` and about 3 minutes with `qwen2.5:3b` on a 4-core laptop CPU (measured). On a GPU it should take seconds (estimate, not measured). Meetings share the Ollama queue with the form: while a meeting's summary is being written, form requests wait their turn.
- **To grow:** add a second identical server behind a load balancer with sticky sessions. Each voice session stays on one server. Move the SQLite database to PostgreSQL first so both servers share the data.

## 16. Troubleshooting

| Symptom | Fix |
|---|---|
| Phone says the microphone is blocked, or there is no mic prompt | The site must be on `https://`. Check the certificate, then allow the microphone in the browser's site settings. |
| Voice panel: "Connection to the backend was lost" | `systemctl status activity-assistant`. Check that `ALLOWED_ORIGINS` equals the exact site address, including `https://`. |
| Health shows Whisper on `cpu` on a GPU server | `/etc/activity-assistant/cuda.env` is missing or wrong (step 5), or `nvidia-smi` fails (step 3). |
| `libcudnn... not found` in the logs | Repeat the GPU part of step 5, then `systemctl restart activity-assistant`. |
| "Ollama is not running" | `systemctl status ollama`, `ollama list` (the model must be pulled). |
| Replies are slow (more than 5 s on a GPU) | `ollama ps` should show `100% GPU`. If it shows CPU, the GPU memory is full: lower `OLLAMA_NUM_PARALLEL` or use `qwen2.5:7b`. |
| No spoken reply on iPhone | Tap the page once. iOS blocks audio until the user interacts. |
| "Too many voice sessions" | Raise `MAX_VOICE_SESSIONS` in `backend/.env` and restart. |
| Meeting recording stops when the phone screen locks or another app is opened | Phones stop the microphone of a browser in the background. Keep the meeting tab in front; the page keeps the screen on while recording. For long meetings, use a laptop. |
| Meeting stuck on "Writing summary" for a long time | On a CPU-only server, a long meeting can take a few minutes, more if several meetings end together. On a GPU server, check `ollama ps`. |
| Meeting summary failed | `systemctl status ollama`. Then open the meeting and press **Summarise**; the transcript is saved. |
| Panel says "Voice: Browser (on-device)" | The Piper voice is missing: repeat step 6, then restart. |

## 17. What is not covered yet

- **User login.** Add proper login, such as company SSO, before giving the app to many users. Basic auth (step 10) is a stopgap. Without login, **everyone with access sees every meeting** in the Meeting notes list.
- **Speaker names.** Meeting transcripts don't tell speakers apart.
- **Mobile data use.** About 6–7 MB per activity, and about 115 MB per hour of meeting, because the microphone is streamed uncompressed. This can be reduced about 5×, if needed.
- **This guide has not been run on a live server.** The configuration files and commands follow each tool's documented setup, but go through step 12 on your server before giving it to users.
