from flask import Flask, render_template, request, jsonify
import subprocess, threading, uuid, os, pty, select, re, json, time, glob, shutil

app = Flask(__name__)
APMYX_BIN = "/app/apmyx"
CONFIG_PATH = "/app/apmyx-config.yaml"
LOGIN_REQ = "/app/.login-request"
LOGIN_STATUS = "/app/.login-status"
TWO_FA_FILE = "/app/rootfs/data/2fa.txt"
TOKEN_REQ = "/app/.token-input"
jobs = {}

MP3_BITRATE = "320k"

ANSI_RE = re.compile(r'\x1B(?:[@-Z-_]|\[[0-?]*[ -/]*[@-~])')
PROGRESS_RE = re.compile(r'AMDL_PROGRESS::(\{.*\})')

def strip_ansi(s):
    return ANSI_RE.sub('', s)

def update_quality(quality):
    """Imposta alac-max: 192000 (hires) o 48000 (lossless).
    Il codec è sempre ALAC (default di apmyx); preferred-quality nel config è ignorato dal backend."""
    value = "192000" if quality == "hires" else "48000"
    if not os.path.isfile(CONFIG_PATH):
        return
    with open(CONFIG_PATH, "r") as f:
        lines = f.readlines()
    out, found = [], False
    for line in lines:
        if line.strip().startswith("alac-max:"):
            out.append(f"alac-max: {value}\n")
            found = True
        else:
            out.append(line)
    if not found:
        out.append(f"alac-max: {value}\n")
    with open(CONFIG_PATH, "w") as f:
        f.writelines(out)

def parse_progress(line, job):
    m = PROGRESS_RE.search(line)
    if not m:
        return
    try:
        data = json.loads(m.group(1))
    except json.JSONDecodeError:
        return
    t = data.get("type", "")
    if t == "trackstream":
        job["current_track_name"] = data.get("name", "")
        job["total_tracks"] = data.get("totaltracks", 0)
    elif t == "track_start":
        job["track_num"] = data.get("track_num", 0)
        job["total_tracks"] = data.get("total_tracks", job.get("total_tracks", 0))
        job["current_track_name"] = data.get("name", "")
    elif t == "track_complete":
        completed = data.get("track_num", 0)
        total = data.get("total_tracks", job.get("total_tracks", 1))
        job["track_num"] = completed
        if total:
            job["percent"] = int(100 * completed / total)

def reader(job_id, master_fd, proc):
    job = jobs[job_id]
    buf = ""
    try:
        while proc.poll() is None:
            r, _, _ = select.select([master_fd], [], [], 0.2)
            if master_fd in r:
                try:
                    data = os.read(master_fd, 4096)
                    if not data: break
                    text = strip_ansi(data.decode(errors="replace"))
                    job["log"] += text
                    buf += text
                    for ln in buf.split("\n")[:-1]:
                        parse_progress(ln, job)
                    buf = buf.split("\n")[-1]
                except OSError:
                    break
    finally:
        job["status"] = "done"
        job["percent"] = 100

def convert_audio(job_id, files, fmt):
    """Converte i .m4a in /downloads/ALAC in FLAC o MP3 (44.1 kHz).
    Preserva struttura, tag e copertina. Elimina sorgenti e cartella ALAC solo se 0 errori."""
    job = jobs[job_id]
    label = fmt.upper()
    src_root = "/downloads/ALAC"
    dst_root = f"/downloads/{label}"
    if not files:
        job["log"] += f"[{label}] Nessun file da convertire.\n"
        return
    total = len(files)
    job["total_tracks"] = total
    job["log"] += f"\n[{label}] {total} file da convertire.\n"
    errors = 0
    for idx, src in enumerate(files, 1):
        rel = os.path.relpath(src, src_root)
        dst = os.path.join(dst_root, os.path.splitext(rel)[0] + "." + fmt)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        cmd = ["ffmpeg", "-y", "-i", src, "-map", "0:a", "-map", "0:v?"]
        if fmt == "flac":
            cmd += ["-c:a", "flac", "-compression_level", "8"]
        else:  # mp3
            cmd += ["-c:a", "libmp3lame", "-b:a", MP3_BITRATE, "-ar", "44100", "-id3v2_version", "3"]
        cmd += ["-c:v", "mjpeg", "-q:v", "3",
                "-vf", "scale=1400:1400:force_original_aspect_ratio=decrease",
                "-disposition:v", "attached_pic",
                "-map_metadata", "0", dst]
        job["track_num"] = idx
        job["current_track_name"] = os.path.basename(rel)
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
            if result.returncode != 0:
                errors += 1
                job["log"] += f"[{label}] [{idx}/{total}] errore su {rel}: {result.stderr[-200:]}\n"
            else:
                job["log"] += f"[{label}] [{idx}/{total}] {rel} -> {label}\n"
                os.remove(src)
        except Exception as e:
            errors += 1
            job["log"] += f"[{label}] [{idx}/{total}] eccezione su {rel}: {e}\n"
        job["percent"] = int(100 * idx / total)
    if errors:
        job["log"] += f"[{label}] {errors} errori: cartella ALAC NON rimossa, sorgenti preservati.\n"
        return
    for root, dirs, files_ in os.walk(src_root, topdown=False):
        if root == src_root:
            continue
        try:
            if not os.listdir(root):
                os.rmdir(root)
        except OSError:
            pass
    try:
        if os.path.isdir(src_root):
            shutil.rmtree(src_root)
            job["log"] += f"[{label}] Cartella ALAC rimossa.\n"
    except OSError as e:
        job["log"] += f"[{label}] Impossibile rimuovere ALAC: {e}\n"
    job["log"] += f"[{label}] Conversione completata.\n"

def run_apmyx(job_id, urls, quality):
    jobs[job_id] = {
        "status": "running", "log": "", "master_fd": None, "proc": None,
        "percent": 0, "track_num": 0, "total_tracks": 0,
        "current_track_name": "", "current_index": 0, "total_urls": len(urls),
    }
    try:
        update_quality(quality)
        jobs[job_id]["log"] += f"[config] quality={quality} (ALAC), {len(urls)} URL(s)\n\n"
        for i, url in enumerate(urls):
            jobs[job_id]["status"] = "running"
            jobs[job_id]["current_index"] = i + 1
            jobs[job_id]["log"] += f"\n=== [{i+1}/{len(urls)}] {url} ===\n"
            args = [APMYX_BIN]
            if "/song/" in url:
                args.append("-song")
            args.append(url)
            master_fd, slave_fd = pty.openpty()
            env = {**os.environ, "TERM": "dumb", "NO_COLOR": "1",
                   "COLUMNS": "160", "LINES": "60"}
            proc = subprocess.Popen(args, stdin=slave_fd, stdout=slave_fd,
                                    stderr=slave_fd, close_fds=True, env=env, cwd="/app")
            os.close(slave_fd)
            jobs[job_id]["master_fd"] = master_fd
            jobs[job_id]["proc"] = proc
            reader(job_id, master_fd, proc)
        jobs[job_id]["status"] = "done"
        jobs[job_id]["percent"] = 100
    except Exception as e:
        jobs[job_id]["log"] += f"\n[ERRORE] {e}"
        jobs[job_id]["status"] = "error"

def run_convert(job_id, files, fmt):
    jobs[job_id] = {
        "status": "running", "log": "", "master_fd": None, "proc": None,
        "percent": 0, "track_num": 0, "total_tracks": len(files),
        "current_track_name": "", "current_index": 1, "total_urls": 1,
    }
    try:
        convert_audio(job_id, files, fmt)
        jobs[job_id]["status"] = "done"
        jobs[job_id]["percent"] = 100
    except Exception as e:
        jobs[job_id]["log"] += f"\n[ERRORE] {e}"
        jobs[job_id]["status"] = "error"

# ---------------------------------------------------------------------------
# Setup wizard endpoints
# ---------------------------------------------------------------------------
@app.route("/setup/status")
def setup_status():
    status = "waiting"
    if os.path.isfile(LOGIN_STATUS):
        with open(LOGIN_STATUS) as f:
            status = f.read().strip()
    return jsonify({"status": status})

@app.route("/setup/login", methods=["POST"])
def setup_login():
    data = request.json
    email = data.get("email", "").strip()
    password = data.get("password", "")
    if not email or not password:
        return jsonify({"error": "Email e password obbligatorie"}), 400
    with open(LOGIN_REQ, "w") as f:
        f.write(f"{email}:{password}")
    os.chmod(LOGIN_REQ, 0o600)
    return jsonify({"ok": True})

@app.route("/setup/2fa", methods=["POST"])
def setup_2fa():
    data = request.json
    code = data.get("code", "").strip()
    if not code or not code.isdigit():
        return jsonify({"error": "Codice 2FA non valido"}), 400
    with open(TWO_FA_FILE, "w") as f:
        f.write(code)
    return jsonify({"ok": True})

@app.route("/setup/token", methods=["POST"])
def setup_token():
    data = request.json
    token = data.get("token", "").strip()
    if not token:
        return jsonify({"error": "Token obbligatorio"}), 400
    with open(TOKEN_REQ, "w") as f:
        f.write(token)
    os.chmod(TOKEN_REQ, 0o600)
    return jsonify({"ok": True})

# ---------------------------------------------------------------------------
# Application endpoints
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    return render_template("index.html")

@app.route("/resolve-artist", methods=["POST"])
def resolve_artist():
    data = request.json
    url = data.get("url", "").strip()
    if not url:
        return jsonify({"error": "URL mancante"}), 400
    try:
        result = subprocess.run(
            [APMYX_BIN, "--resolve-artist", url, "--json-output"],
            capture_output=True, text=True, timeout=60, cwd="/app"
        )
        out = result.stdout
        start = out.find("AMDL_JSON_START")
        end = out.find("AMDL_JSON_END")
        if start == -1 or end == -1:
            return jsonify({"error": "Risposta non valida dal backend"}), 500
        json_str = out[start + len("AMDL_JSON_START"):end].strip()
        albums_raw = json.loads(json_str)
        albums = []
        for a in albums_raw:
            attrs = a.get("attributes", {})
            albums.append({
                "id": a.get("id", ""),
                "name": attrs.get("name", ""),
                "url": attrs.get("url", ""),
                "release_date": attrs.get("releaseDate", ""),
                "track_count": attrs.get("trackCount", 0),
                "artwork": attrs.get("artwork", {}).get("url", "").replace("{w}x{h}", "300x300"),
            })
        return jsonify({"albums": albums})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/download", methods=["POST"])
def download():
    data = request.json
    urls = data.get("urls", [])
    if not urls:
        url = data.get("url", "").strip()
        if not url:
            return jsonify({"error": "URL mancante"}), 400
        urls = [url]
    quality = data.get("quality", "hires")
    jid = str(uuid.uuid4())
    threading.Thread(target=run_apmyx, args=(jid, urls, quality), daemon=True).start()
    return jsonify({"job_id": jid})

@app.route("/convert", methods=["POST"])
def convert():
    fmt = (request.json or {}).get("format", "")
    if fmt not in ("flac", "mp3"):
        return jsonify({"error": "Formato non valido (flac o mp3)"}), 400
    files = sorted(glob.glob(os.path.join("/downloads/ALAC", "**", "*.m4a"), recursive=True))
    if not files:
        return jsonify({"error": "Nessun file ALAC da convertire"}), 404
    jid = str(uuid.uuid4())
    threading.Thread(target=run_convert, args=(jid, files, fmt), daemon=True).start()
    return jsonify({"job_id": jid})

@app.route("/log/<jid>")
def log(jid):
    j = jobs.get(jid)
    if not j:
        return jsonify({"error": "job non trovato"}), 404
    return jsonify({
        "status": j["status"], "log": j["log"],
        "percent": j.get("percent", 0),
        "track_num": j.get("track_num", 0),
        "total_tracks": j.get("total_tracks", 0),
        "current_track_name": j.get("current_track_name", ""),
        "current_index": j.get("current_index", 0),
        "total_urls": j.get("total_urls", 1),
    })

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080, threaded=True)
