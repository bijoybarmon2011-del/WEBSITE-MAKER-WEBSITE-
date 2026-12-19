import os, re, io, zipfile, secrets, sqlite3, socket, mimetypes
from pathlib import Path
from datetime import datetime, timezone
from functools import wraps
from flask import Flask, request, render_template, redirect, url_for, flash, session, abort, send_file, make_response
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

BASE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DATA_DIR", BASE / "data"))
SITES = DATA / "sites"
DB = DATA / "builder.db"
DATA.mkdir(parents=True, exist_ok=True)
SITES.mkdir(parents=True, exist_ok=True)
MAX_BYTES = int(os.environ.get("MAX_TOTAL_BYTES", 15 * 1024 * 1024))
MAX_FILES = int(os.environ.get("MAX_FILES", 30))
EXTENSIONS = {".html", ".htm", ".css", ".js", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".txt", ".json", ".xml", ".webmanifest", ".woff", ".woff2", ".ttf", ".otf", ".eot", ".mp4", ".webm", ".mp3", ".wav", ".pdf"}
HTML_EXTENSIONS = {".html", ".htm"}
MAX_ZIP_FILES = int(os.environ.get("MAX_ZIP_FILES", "200"))
MAX_UNZIPPED_BYTES = int(os.environ.get("MAX_UNZIPPED_BYTES", str(50 * 1024 * 1024)))

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config["MAX_CONTENT_LENGTH"] = MAX_BYTES + 1024 * 1024

def connect():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c

def init_db():
    with connect() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users (
          id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL,
          email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
          role TEXT NOT NULL DEFAULT 'user', active INTEGER NOT NULL DEFAULT 1,
          created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sites (
          id INTEGER PRIMARY KEY AUTOINCREMENT, slug TEXT UNIQUE NOT NULL,
          user_id INTEGER NOT NULL, title TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
          created_at TEXT NOT NULL, file_count INTEGER NOT NULL,
          FOREIGN KEY(user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS domains (
          id INTEGER PRIMARY KEY AUTOINCREMENT, site_id INTEGER NOT NULL,
          domain TEXT UNIQUE NOT NULL, token TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL,
          FOREIGN KEY(site_id) REFERENCES sites(id)
        );
        """)
        owner_name = os.environ.get("OWNER_USERNAME", "owner")
        owner_pass = os.environ.get("OWNER_PASSWORD")
        owner_email = os.environ.get("OWNER_EMAIL", "owner@localhost")
        if owner_pass and not c.execute("SELECT id FROM users WHERE role='owner'").fetchone():
            c.execute("INSERT INTO users(username,email,password_hash,role,active,created_at) VALUES(?,?,?,?,1,?)",
                      (owner_name, owner_email, generate_password_hash(owner_pass), "owner", now()))

def now():
    return datetime.now(timezone.utc).isoformat()

def current_user():
    uid = session.get("uid")
    if not uid: return None
    with connect() as c:
        u = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not u or not u["active"]:
        session.clear()
        return None
    return u

def login_required(fn):
    @wraps(fn)
    def wrapped(*a, **kw):
        if not current_user():
            flash("Please sign in first.", "error")
            return redirect(url_for("login"))
        return fn(*a, **kw)
    return wrapped

def owner_required(fn):
    @wraps(fn)
    def wrapped(*a, **kw):
        u = current_user()
        if not u or u["role"] != "owner":
            abort(403)
        return fn(*a, **kw)
    return wrapped

def site_row(slug):
    with connect() as c:
        return c.execute("SELECT * FROM sites WHERE slug=?", (slug,)).fetchone()

def slug_new():
    return secrets.token_urlsafe(7).replace("-", "").replace("_", "").lower()[:11]

def safe_rel(name):
    name = (name or "").replace("\\\\", "/").strip()
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." or p.startswith(".") for p in parts):
        raise ValueError("Invalid or hidden file path.")
    clean = [secure_filename(p) for p in parts]
    if any(not p for p in clean):
        raise ValueError("Invalid filename.")
    rel = Path(*clean)
    if rel.suffix.lower() not in EXTENSIONS:
        raise ValueError(f"Unsupported file type: {rel.suffix or 'no extension'}.")
    return rel

def collect_project_files(upload_list):
    """Accept a single HTML file, a group of static files, or ZIP website projects."""
    prepared = []
    total = 0
    for item in upload_list:
        original = (item.filename or "").replace("\\\\", "/")
        if not original:
            continue
        if Path(original).suffix.lower() == ".zip":
            raw = item.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ValueError("A ZIP upload exceeds the compressed upload limit.")
            try:
                archive = zipfile.ZipFile(io.BytesIO(raw))
            except zipfile.BadZipFile:
                raise ValueError("The uploaded ZIP file is invalid.")
            with archive:
                entries = [entry for entry in archive.infolist() if not entry.is_dir()]
                if len(entries) > MAX_ZIP_FILES:
                    raise ValueError(f"ZIP contains too many files (maximum {MAX_ZIP_FILES}).")
                for entry in entries:
                    mode = (entry.external_attr >> 16) & 0o170000
                    if mode == 0o120000:
                        raise ValueError("ZIP symbolic links are not allowed.")
                    raw_parts = entry.filename.replace("\\\\", "/").split("/")
                    if "__MACOSX" in raw_parts or Path(entry.filename).name == ".DS_Store":
                        continue
                    rel = safe_rel(entry.filename)
                    if entry.file_size > MAX_UNZIPPED_BYTES or total + entry.file_size > MAX_UNZIPPED_BYTES:
                        raise ValueError("Extracted project exceeds the uncompressed size limit.")
                    with archive.open(entry) as stream:
                        data = stream.read(MAX_UNZIPPED_BYTES + 1)
                    if len(data) != entry.file_size:
                        raise ValueError("Invalid ZIP entry.")
                    total += len(data)
                    prepared.append((rel, data))
        else:
            rel = safe_rel(original)
            data = item.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError("An uploaded file exceeds the upload limit.")
            total += len(data)
            if total > MAX_UNZIPPED_BYTES:
                raise ValueError("Project exceeds the total uncompressed size limit.")
            prepared.append((rel, data))

    if not prepared:
        raise ValueError("No supported website files were found.")

    html_paths = [p for p, _ in prepared if p.suffix.lower() in HTML_EXTENSIONS]
    root_index = any(p.as_posix().lower() == "index.html" for p, _ in prepared)
    if len(prepared) == 1 and len(html_paths) == 1:
        prepared = [(Path("index.html"), prepared[0][1])]
    elif not root_index:
        index_paths = [p for p in html_paths if p.name.lower() in ("index.html", "index.htm")]
        if len(index_paths) == 1:
            parent = index_paths[0].parent
            if parent != Path(".") and all(parent == p.parent or parent in p.parents for p, _ in prepared):
                prepared = [(p.relative_to(parent), data) for p, data in prepared]
    index_file = next(((p, data) for p, data in prepared
                       if p.as_posix().lower() in ("index.html", "index.htm")), None)
    if not index_file:
        raise ValueError("ZIP or file set must contain index.html (or a single HTML file).")
    prepared = [(Path("index.html") if p == index_file[0] else p, data) for p, data in prepared]
    names = [p.as_posix().lower() for p, _ in prepared]
    if len(names) != len(set(names)):
        raise ValueError("Project contains duplicate filenames.")
    if len(prepared) > MAX_ZIP_FILES:
        raise ValueError(f"Project contains too many files (maximum {MAX_ZIP_FILES}).")
    return prepared

def valid_domain(domain):
    d = (domain or "").strip().lower().rstrip(".")
    if len(d) > 253 or "_" in d or "://" in d or "/" in d or ":" in d:
        return None
    labels = d.split(".")
    if len(labels) < 2: return None
    pattern = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
    if any(not pattern.match(x) for x in labels): return None
    return d

def domain_is_verified(domain, token):
    try:
        import dns.resolver
        answers = dns.resolver.resolve("_cybershr1k." + domain, "TXT", lifetime=4)
        return any(token in "".join(part.decode() if isinstance(part, bytes) else str(part)
                                    for part in r.strings) for r in answers)
    except Exception:
        return False

@app.after_request
def headers(resp):
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if request.path.startswith("/site/") or request.path.startswith("/custom/"):
        resp.headers["Content-Security-Policy"] = (
            "sandbox allow-scripts allow-forms; default-src 'self' data: blob:; "
            "img-src 'self' data: https:; style-src 'self' 'unsafe-inline' https:; "
            "script-src 'self' 'unsafe-inline' https:; connect-src 'none'; object-src 'none'; base-uri 'none'"
        )
    return resp

@app.errorhandler(413)
def too_big(_):
    flash("Upload too large. Maximum total upload is configured by the administrator.", "error")
    return redirect(url_for("dashboard"))

@app.route("/")
def index():
    return render_template("index.html", user=current_user())

@app.route("/register", methods=["GET","POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username","").strip()
        email = request.form.get("email","").strip().lower()
        password = request.form.get("password","")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{3,30}", username) or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(password) < 10:
            flash("Use a 3-30 character username, valid email and password of at least 10 characters.", "error")
            return redirect(url_for("register"))
        try:
            with connect() as c:
                c.execute("INSERT INTO users(username,email,password_hash,role,active,created_at) VALUES(?,?,?,'user',1,?)",
                          (username,email,generate_password_hash(password),now()))
            flash("Account created. Please sign in.", "success")
            return redirect(url_for("login"))
        except sqlite3.IntegrityError:
            flash("Username or email already exists.", "error")
    return render_template("auth.html", mode="register")

@app.route("/login", methods=["GET","POST"])
def login():
    if request.method == "POST":
        identity = request.form.get("identity","").strip()
        with connect() as c:
            u = c.execute("SELECT * FROM users WHERE username=? OR email=?", (identity,identity.lower())).fetchone()
        if u and u["active"] and check_password_hash(u["password_hash"], request.form.get("password","")):
            session.clear(); session["uid"] = u["id"]
            return redirect(url_for("owner_panel") if u["role"]=="owner" else url_for("dashboard"))
        flash("Invalid credentials or inactive account.", "error")
    return render_template("auth.html", mode="login")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))

@app.route("/dashboard")
@login_required
def dashboard():
    u = current_user()
    with connect() as c:
        sites = c.execute("SELECT * FROM sites WHERE user_id=? ORDER BY id DESC", (u["id"],)).fetchall()
    return render_template("dashboard.html", user=u, sites=sites)

@app.route("/publish", methods=["POST"])
@login_required
def publish():
    u = current_user()
    uploads = [f for f in request.files.getlist("files") if f and f.filename]
    if not uploads:
        flash("Choose a single HTML file or a ZIP website project.", "error")
        return redirect(url_for("dashboard"))
    try:
        prepared = collect_project_files(uploads)
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("dashboard"))
    slug = slug_new()
    while site_row(slug):
        slug = slug_new()
    folder = SITES / slug
    folder.mkdir(parents=True, exist_ok=False)
    try:
        for rel, data in prepared:
            dest = (folder / rel).resolve()
            if folder.resolve() not in dest.parents:
                raise ValueError("Invalid project path.")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        title = next((p.stem for p, _ in prepared if p.name.lower() == "index.html"), "Website")
        title = title.replace("_", " ").replace("-", " ").title()[:80] or "Website"
        with connect() as c:
            c.execute("INSERT INTO sites(slug,user_id,title,created_at,file_count) VALUES(?,?,?,?,?)",
                      (slug, u["id"], title, now(), len(prepared)))
    except Exception:
        import shutil
        shutil.rmtree(folder, ignore_errors=True)
        raise
    flash("Website project published successfully. It has its own separate project folder and URL.", "success")
    return redirect(url_for("dashboard"))

def can_view_site(site):
    u=current_user()
    return bool(site and site["active"] and u and (u["role"]=="owner" or site["user_id"]==u["id"]))

@app.route("/site/<slug>/")
def public_site(slug):
    site=site_row(slug)
    if not site or not site["active"]: abort(404)
    folder=(SITES/slug).resolve(); file=(folder/"index.html").resolve()
    if folder not in file.parents or not file.is_file(): abort(404)
    r=make_response(file.read_text(encoding="utf-8",errors="replace"))
    r.headers["Content-Type"]="text/html; charset=utf-8"
    return r

@app.route("/site/<slug>/<path:filename>")
def public_asset(slug,filename):
    site=site_row(slug)
    if not site or not site["active"]: abort(404)
    folder=(SITES/slug).resolve(); file=(folder/filename).resolve()
    if folder not in file.parents or not file.is_file() or file.suffix.lower() not in EXTENSIONS: abort(404)
    mime = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
    if file.suffix.lower() in (".html", ".htm"):
        mime = "text/html; charset=utf-8"
    elif file.suffix.lower() == ".css":
        mime = "text/css; charset=utf-8"
    elif file.suffix.lower() == ".js":
        mime = "text/javascript; charset=utf-8"
    return make_response(file.read_bytes(),200,{"Content-Type":mime, "X-Content-Type-Options":"nosniff"})

@app.route("/custom/<slug>/")
def custom_fallback(slug):
    return redirect(url_for("public_site",slug=slug))

@app.before_request
def custom_domain_router():
    host=(request.host or "").split(":")[0].lower()
    reserved={"localhost","127.0.0.1"}
    if host in reserved or host.endswith(".onrender.com") or host.endswith(".railway.app") or host.endswith(".localhost"):
        return None
    with connect() as c:
        d=c.execute("SELECT domains.domain,domains.status,sites.slug,sites.active FROM domains JOIN sites ON sites.id=domains.site_id WHERE domains.domain=?",(host,)).fetchone()
    if d and d["status"]=="approved" and d["active"]:
        if request.path=="/": return redirect(url_for("public_site",slug=d["slug"]))
        if request.path.startswith("/site/"): return None
        # Map arbitrary asset paths to the associated static site.
        return redirect("/site/"+d["slug"]+"/"+request.path.lstrip("/"))
    return None

@app.route("/domains", methods=["GET","POST"])
@login_required
def domains():
    u=current_user()
    with connect() as c:
        sites=c.execute("SELECT * FROM sites WHERE user_id=? AND active=1",(u["id"],)).fetchall()
    if request.method=="POST":
        domain=valid_domain(request.form.get("domain"))
        site_id=request.form.get("site_id",type=int)
        site=next((s for s in sites if s["id"]==site_id),None)
        if not domain or not site:
            flash("Enter a valid domain and choose one of your active websites. Underscores are not valid in domain names.","error")
        else:
            token=secrets.token_hex(16)
            try:
                with connect() as c:
                    c.execute("INSERT INTO domains(site_id,domain,token,status,created_at) VALUES(?,?,?,'pending',?)",(site_id,domain,token,now()))
                flash("Domain request saved. Add the DNS TXT record shown below, then request verification.","success")
            except sqlite3.IntegrityError:
                flash("This domain is already registered in the system.","error")
        return redirect(url_for("domains"))
    with connect() as c:
        rows=c.execute("SELECT domains.*,sites.title FROM domains JOIN sites ON sites.id=domains.site_id WHERE sites.user_id=? ORDER BY domains.id DESC",(u["id"],)).fetchall()
    return render_template("domains.html",user=u,sites=sites,domains=rows)

@app.route("/domains/<int:domain_id>/verify",methods=["POST"])
@login_required
def verify_domain(domain_id):
    u=current_user()
    with connect() as c:
        d=c.execute("SELECT domains.*,sites.user_id FROM domains JOIN sites ON sites.id=domains.site_id WHERE domains.id=?",(domain_id,)).fetchone()
    if not d or d["user_id"]!=u["id"]: abort(404)
    if domain_is_verified(d["domain"],d["token"]):
        with connect() as c: c.execute("UPDATE domains SET status='verification_requested' WHERE id=?",(domain_id,))
        flash("DNS ownership verified. Owner approval is now required.","success")
    else:
        flash("TXT record not found yet. DNS changes can take time to propagate.","error")
    return redirect(url_for("domains"))

@app.route("/owner")
@login_required
@owner_required
def owner_panel():
    with connect() as c:
        stats={
          "users":c.execute("SELECT COUNT(*) FROM users WHERE role='user'").fetchone()[0],
          "active_users":c.execute("SELECT COUNT(*) FROM users WHERE role='user' AND active=1").fetchone()[0],
          "sites":c.execute("SELECT COUNT(*) FROM sites").fetchone()[0],
          "active_sites":c.execute("SELECT COUNT(*) FROM sites WHERE active=1").fetchone()[0],
          "files":sum(r[0] for r in c.execute("SELECT file_count FROM sites").fetchall()),
          "domains":c.execute("SELECT COUNT(*) FROM domains").fetchone()[0]
        }
        users=c.execute("SELECT users.*,COUNT(sites.id) site_count FROM users LEFT JOIN sites ON users.id=sites.user_id WHERE users.role='user' GROUP BY users.id ORDER BY users.id DESC").fetchall()
        sites=c.execute("SELECT sites.*,users.username FROM sites JOIN users ON users.id=sites.user_id ORDER BY sites.id DESC").fetchall()
        domains=c.execute("SELECT domains.*,sites.slug,sites.title,users.username FROM domains JOIN sites ON sites.id=domains.site_id JOIN users ON users.id=sites.user_id ORDER BY domains.id DESC").fetchall()
    file_rows=[]
    for s in sites:
        folder=SITES/s["slug"]
        if folder.exists():
            for f in folder.rglob("*"):
                if f.is_file():
                    file_rows.append({"site":s["title"],"slug":s["slug"],"user":s["username"],"path":f.relative_to(folder).as_posix(),"size":f.stat().st_size})
    return render_template("owner.html",user=current_user(),stats=stats,users=users,sites=sites,domains=domains,files=file_rows)

@app.route("/owner/user/<int:user_id>/toggle",methods=["POST"])
@login_required
@owner_required
def toggle_user(user_id):
    with connect() as c:
        row=c.execute("SELECT active,role FROM users WHERE id=?",(user_id,)).fetchone()
        if not row or row["role"]=="owner": abort(404)
        c.execute("UPDATE users SET active=? WHERE id=?",(0 if row["active"] else 1,user_id))
    flash("User status updated.","success"); return redirect(url_for("owner_panel"))

@app.route("/owner/site/<int:site_id>/toggle",methods=["POST"])
@login_required
@owner_required
def toggle_site(site_id):
    with connect() as c:
        row=c.execute("SELECT active FROM sites WHERE id=?",(site_id,)).fetchone()
        if not row: abort(404)
        c.execute("UPDATE sites SET active=? WHERE id=?",(0 if row["active"] else 1,site_id))
    flash("Website status updated.","success"); return redirect(url_for("owner_panel"))

@app.route("/owner/domain/<int:domain_id>/<action>",methods=["POST"])
@login_required
@owner_required
def domain_action(domain_id,action):
    if action not in ("approve","reject","disable"): abort(404)
    status={"approve":"approved","reject":"rejected","disable":"disabled"}[action]
    with connect() as c:
        c.execute("UPDATE domains SET status=? WHERE id=?",(status,domain_id))
    flash("Domain status updated.","success"); return redirect(url_for("owner_panel"))

@app.route("/owner/file/<slug>/<path:filename>")
@login_required
@owner_required
def owner_file(slug,filename):
    s=site_row(slug)
    if not s: abort(404)
    folder=(SITES/slug).resolve(); file=(folder/filename).resolve()
    if folder not in file.parents or not file.is_file() or file.suffix.lower() not in EXTENSIONS: abort(404)
    return send_file(file,as_attachment=True,download_name=file.name)

@app.route("/download/<slug>.zip")
@login_required
def download_zip(slug):
    s=site_row(slug); u=current_user()
    if not s or (s["user_id"]!=u["id"] and u["role"]!="owner"): abort(404)
    folder=SITES/slug; mem=io.BytesIO()
    with zipfile.ZipFile(mem,"w",zipfile.ZIP_DEFLATED) as z:
        for f in folder.rglob("*"):
            if f.is_file(): z.write(f,f.relative_to(folder).as_posix())
    mem.seek(0)
    return send_file(mem,mimetype="application/zip",as_attachment=True,download_name=f"{slug}.zip")

@app.route("/health")
def health(): return {"status":"ok","service":"BIJOY WEBSITE PUBLISHER PRO"}

init_db()
if __name__=="__main__":
    app.run(host="0.0.0.0",port=int(os.environ.get("PORT","5000")),debug=False)
