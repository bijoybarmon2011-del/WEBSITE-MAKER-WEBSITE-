# BIJOY WEBSITE PUBLISHER PRO

A Railway-ready Flask website publishing platform with separate project folders, user accounts, owner controls and custom-domain request/verification workflow.

## Upload modes
- **Single HTML:** upload any `.html` or `.htm` file. The app automatically publishes it as `index.html`.
- **ZIP project:** upload a `.zip` containing `index.html` (or `index.htm`) and related static assets. ZIPs with one enclosing project folder are handled.
- **Multiple files:** upload HTML/CSS/JS and supported static assets together.
- Each publish operation receives its own unique project ID and its own folder at `data/sites/<project-id>/`. Projects do not overwrite one another.

Supported static assets in ZIP: HTML, HTM, CSS, JS, PNG, JPG/JPEG, GIF, WEBP, SVG, ICO, TXT, JSON, XML, Web Manifest, WOFF/WOFF2, TTF/OTF/EOT, MP4/WEBM/MP3/WAV and PDF. Server-side scripts (PHP, Python, etc.) are not executed.

## Local setup
```bash
python -m venv venv
# Linux/macOS/Termux:
source venv/bin/activate
# Windows:
# venv\Scripts\activate
pip install -r requirements.txt
```
Set environment variables before first run:
```bash
export SECRET_KEY='use-a-long-random-secret'
export OWNER_USERNAME='owner'
export OWNER_PASSWORD='use-a-strong-unique-password'
export OWNER_EMAIL='your-email@example.com'
export DATA_DIR='./data'
python app.py
```
Open `http://127.0.0.1:5000`. Owner login is at `/login`; owner panel is `/owner`.

If `OWNER_PASSWORD` is not set on the first startup, no owner account is created. Set it in Railway Variables before the first deployment. Never use a public/example password.

## Railway deployment
1. Upload this project to a GitHub repository.
2. In Railway, create a project and deploy from that GitHub repository.
3. Railway should detect `railway.toml` / Nixpacks. If needed set:
   - Build command: `pip install -r requirements.txt`
   - Start command: `gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --timeout 60`
4. Add Railway Variables:
   - `SECRET_KEY` = long random secret
   - `OWNER_USERNAME` = owner login name
   - `OWNER_PASSWORD` = strong unique password
   - `OWNER_EMAIL` = owner email
   - `DATA_DIR` = `/app/data`
5. Add a Railway Volume and mount it at `/app/data`. This volume must contain both `builder.db` and `sites/`. Without persistent storage, uploaded websites and user accounts can be lost on redeploy/restart.
6. Deploy and check `/health`.

Railway billing, usage limits and volume availability depend on the current Railway plan. Do not assume this is permanently free.

## Custom domains
Users must register and own their domains themselves. Domain hostnames cannot contain underscores. For example:
- Invalid: `www.khelo_tournament.com`
- Valid: `www.khelotournament.com`
- Valid: `www.khelo-tournament.com`

Workflow:
1. User publishes a site and requests a domain in the Domains page.
2. The app displays a DNS TXT ownership verification record.
3. User adds the TXT record and points the hostname to the Railway-provided public domain using the DNS configuration Railway currently instructs.
4. User clicks Verify DNS.
5. Owner approves the verified domain in the Owner Panel.

The app routes approved custom hostnames to the selected project. Configure the custom domain in Railway and ensure TLS/HTTPS is provisioned there. DNS verification/approval in this app alone cannot provision a certificate or register a domain. Railway custom-domain support and limits depend on the plan.

## Owner panel
- View all registered users and account status.
- Activate/deactivate user accounts.
- View all projects and activate/deactivate websites.
- Inspect uploaded project file inventory and download individual files.
- View custom-domain requests and approve/reject/disable them.
- Download project ZIPs.

## Important production notes
This is a working starter application, not a fully hardened mass-hosting platform. Before public commercial use, add CSRF protection, rate limits, email verification, password reset, abuse reporting, malware/content moderation, audit logs, quotas, backups and stronger tenant isolation. Serve untrusted customer sites on a separate domain from the admin app where possible. Do not upload secrets. Uploaded server-side code is not run.
