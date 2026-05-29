# Telegram Caller — Alert Call System

Trigger Telegram alert calls to your phone or a group by hitting a URL.
Built for urgent notifications — your monitoring tool, cron job, or any script can call the endpoint and your Telegram rings.

---

## Quick Start (Armbian / Linux)

```bash
# 1. Install Python 3 if needed
sudo apt update && sudo apt install -y python3 python3-pip python3-venv

# 2. Enter the folder
cd telegram-caller

# 3. Create virtual environment
python3 -m venv venv

# 4. Activate it
source venv/bin/activate

# 5. Install dependencies
pip install -r requirements.txt

# 6. Configure
cp .env.example .env
nano .env          # set API_ID, API_HASH, SECRET_KEY

# 7. Run
python app.py
```

Open `http://your-server-ip:8090`, log in with your Telegram phone number, done.

---

## Every-time Commands (venv)

```bash
cd telegram-caller
source venv/bin/activate
python app.py
```

## Run in Background (stays alive after SSH closes)

```bash
cd telegram-caller
source venv/bin/activate
nohup python app.py > caller.log 2>&1 &
echo "PID: $!"

# Stop it
pkill -f "python app.py"

# Watch logs
tail -f caller.log
```

## Systemd Service (auto-start on boot)

Create `/etc/systemd/system/telegram-caller.service`:

```ini
[Unit]
Description=Telegram Caller Alert System
After=network.target

[Service]
Type=simple
User=your-username
WorkingDirectory=/path/to/telegram-caller
ExecStart=/path/to/telegram-caller/venv/bin/python app.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable telegram-caller
sudo systemctl start telegram-caller
sudo systemctl status telegram-caller
```

---

## Getting Telegram API Credentials

1. Go to [my.telegram.org](https://my.telegram.org) and log in
2. Click **API Development Tools**
3. Create an app (any name, e.g. "Alerter")
4. Copy `api_id` and `api_hash` → paste into `.env`

---

## Endpoints

### Single call (phone rings ~10s → missed call)
```
GET /call?=+8801234567890
GET /call?phone=+8801234567890
```

### Group voice chat alert (all members notified)
```
GET /callgroup?=@mygroupusername
GET /callgroup?=@mygroup&duration=30    # keep open 30s (default 15)
```

### Call ALL saved targets one by one
```
POST /callall                           # uses saved targets, 60s each
POST /callall?duration=60              # set ring duration per target
GET  /callall/status                   # check running job progress
POST /callall/stop                     # stop after current call finishes
```

### Manage targets via API
```
GET    /api/targets                    # list all targets
POST   /api/targets                    # add a target (JSON body)
DELETE /api/targets/<index>            # remove target by index
```

### Utility
```
GET /status       # check auth + cooldown status
GET /download     # download this project as a zip
```

---

## Dashboard Features

| Tab | What it does |
|-----|-------------|
| **Alert Targets** | Add/remove phone numbers and group usernames. Saved to `targets.json`. |
| **Call All** | Trigger all targets sequentially. Live progress log shows results. |
| **Single Call** | Test a quick call or group alert from the browser. |
| **API Endpoints** | Reference for all URLs with curl examples. |

---

## Shell / Script Examples

```bash
# Alert yourself
curl "http://localhost:8090/call?=+8801234567890"

# Alert a group for 30 seconds
curl "http://localhost:8090/callgroup?=@myalertgroup&duration=30"

# Call all configured targets (60s each)
curl -X POST "http://localhost:8090/callall?duration=60"

# Check if callall is running
curl "http://localhost:8090/callall/status"

# Add a target via API
curl -X POST http://localhost:8090/api/targets \
  -H "Content-Type: application/json" \
  -d '{"type":"phone","value":"+8801234567890","label":"My phone"}'
```

---

## .env Options

| Variable | Default | Description |
|----------|---------|-------------|
| `API_ID` | — | From my.telegram.org (required) |
| `API_HASH` | — | From my.telegram.org (required) |
| `SECRET_KEY` | change-me | Flask session secret |
| `PORT` | 8090 | Web server port |
| `CALL_COOLDOWN` | 60 | Seconds between /call and /callgroup requests |
| `CALLALL_DURATION` | 60 | Default ring seconds per target in /callall |
| `ALLOWED_IPS` | (any) | Comma-separated IPs allowed to hit call endpoints |

---

## Files

```
telegram-caller/
├── app.py                  # Main Flask application
├── requirements.txt        # Python dependencies
├── start.sh                # One-command startup (creates venv)
├── .env.example            # Config template
├── .env                    # Your config (create from .env.example)
├── targets.json            # Saved alert targets (created by UI)
├── templates/
│   ├── setup.html          # First-time setup page
│   ├── login.html          # Telegram login flow
│   └── dashboard.html      # Main dashboard
├── session_data.session    # Telegram session (created after login)
└── flask_sessions/         # Web sessions (created on first run)
```

---

## Notes

- The target phone/group must have a Telegram account
- For groups: you must be a member (admin recommended to start voice chats)
- `/callall` bypasses the per-call cooldown — targets are called back-to-back with a 3–6s pause between each
- The Telegram session stays logged in permanently via `session_data.session` — keep this file safe
