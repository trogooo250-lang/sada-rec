# -*- coding: utf-8 -*-
"""صدى ستوديو — البرنامج المحلي.
سيرفر صغير على جهازك (127.0.0.1) من غير أي مكتبات إضافية.
بيكلّم تكلّم مباشرة، وبيكلّم كيجل من خلال أداة kaggle الرسمية (بتتسطّب لوحدها أول مرة).
"""
import os, re, sys, csv, json, time, uuid, wave, shutil, threading, subprocess, webbrowser, mimetypes
import urllib.request, urllib.error
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, unquote

APP_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECTS = os.path.join(APP_DIR, "projects")
SETTINGS = os.path.join(APP_DIR, "settings.json")
NOTEBOOK = os.path.join(APP_DIR, "sada_episode_lipsync.ipynb")
ANALYZE_NB = os.path.join(APP_DIR, "sada_analyze.ipynb")
IMPORT_NB = os.path.join(APP_DIR, "sada_import.ipynb")
PORT = int(os.environ.get("SADA_PORT", "8765"))
TAKALAM = os.environ.get("SADA_TAKALAM_BASE", "https://api.takalam.net/v1")
LIBRARY = os.path.join(APP_DIR, "library")
os.makedirs(PROJECTS, exist_ok=True)
os.makedirs(LIBRARY, exist_ok=True)

CHARACTERS = {
    "khalti": {"names": ["خالتي", "خالتي فادية", "فادية", "خالتى"], "voice": "voice_58", "label": "خالتي فادية"},
    "salma":  {"names": ["سلمى", "سلمي"], "voice": "voice_54", "label": "سلمى"},
    "saber":  {"names": ["الحاج صابر", "صابر", "الحاج"], "voice": "voice_52", "label": "الحاج صابر"},
    "tarek":  {"names": ["طارق", "الموظف", "طارق الموظف"], "voice": "voice_49", "label": "طارق"},
}
CHANNELS = {"KH": "خالتي اللتاتة", "HS": "قهوة الحاج صابر", "MW": "يوميات الموظف المطحون"}
SHOT_RE = re.compile(r"^([A-Za-z]+_[A-Za-z]*\d+_S\d+)", re.I)
AUDIO_EXT = (".wav", ".mp3", ".m4a", ".ogg")
VIDEO_EXT = (".mp4", ".mov", ".webm")


# ---------------- الإعدادات ----------------
def load_settings():
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def save_settings(s):
    with open(SETTINGS, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)


# ---------------- الشغلانات اللي بتاخد وقت ----------------
JOBS = {}
JLOCK = threading.Lock()

LAST_AUTO = {}   # آخر تحليل لكل قناة — علشان كل قناة يبقى ليها صندوقها

def start_job(kind, fn, *args):
    jid = uuid.uuid4().hex[:10]
    job = {"id": jid, "kind": kind, "log": [], "done": False, "error": None, "result": None, "started": time.time()}
    with JLOCK:
        JOBS[jid] = job
    def log(msg):
        job["log"].append(time.strftime("%H:%M:%S ") + msg)
    def run():
        try:
            job["result"] = fn(log, *args)
        except Exception as e:
            job["error"] = str(e)
            log("❌ " + str(e))
        finally:
            job["done"] = True
    threading.Thread(target=run, daemon=True).start()
    return jid


# ---------------- المشاريع (حلقة = فولدر) ----------------
def safe_ep(ep):
    ep = (ep or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{1,6}_[A-Z]*\d{1,4}", ep):
        raise ValueError("اسم الحلقة لازم يكون شكله KH_E01")
    return ep

def ep_dir(ep, sub=""):
    p = os.path.join(PROJECTS, safe_ep(ep), sub)
    os.makedirs(p, exist_ok=True)
    return p

def shot_id(stem):
    m = SHOT_RE.match(stem)
    return m.group(1).upper() if m else stem.upper()

def audio_duration(path):
    if path.lower().endswith(".wav"):
        try:
            with wave.open(path) as w:
                return round(w.getnframes() / float(w.getframerate()), 2)
        except Exception:
            return None
    return None

def project_info(ep):
    ep = safe_ep(ep)
    vdir, cdir, odir = ep_dir(ep, "voices"), ep_dir(ep, "clips"), ep_dir(ep, "output")
    texts = {}
    csvp = os.path.join(vdir, "shots.csv")
    if os.path.exists(csvp):
        with open(csvp, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                texts[r.get("file", "")] = r
    voices = sorted(f for f in os.listdir(vdir) if f.lower().endswith(AUDIO_EXT))
    clips = sorted(f for f in os.listdir(cdir) if f.lower().endswith(VIDEO_EXT))
    clip_by = {shot_id(os.path.splitext(c)[0]): c for c in clips}
    shots = []
    for v in voices:
        sid = shot_id(os.path.splitext(v)[0])
        r = texts.get(v, {})
        shots.append({"shot": sid, "voice": v, "clip": clip_by.pop(sid, None),
                      "character": r.get("character", ""), "text": r.get("text", ""),
                      "duration": r.get("duration_sec") or audio_duration(os.path.join(vdir, v))})
    for sid, c in sorted(clip_by.items()):
        shots.append({"shot": sid, "voice": None, "clip": c, "character": "", "text": "", "duration": None})
    outputs = []
    for root, _, files in os.walk(odir):
        for f in files:
            if f.lower().endswith((".mp4", ".zip", ".csv")):
                outputs.append(os.path.relpath(os.path.join(root, f), odir).replace("\\", "/"))
    meta = load_meta(ep)
    return {"ep": ep, "shots": shots, "outputs": sorted(outputs), "meta": meta,
            "folder": os.path.join(PROJECTS, ep)}

def load_meta(ep):
    p = os.path.join(ep_dir(ep), "meta.json")
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def save_meta(ep, **kw):
    m = load_meta(ep); m.update(kw)
    with open(os.path.join(ep_dir(ep), "meta.json"), "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=1)
    return m

def list_projects():
    out = []
    for d in sorted(os.listdir(PROJECTS)):
        if os.path.isdir(os.path.join(PROJECTS, d)) and re.fullmatch(r"[A-Z]{1,6}_[A-Z]*\d{1,4}", d):
            out.append(d)
    return out


# ---------------- تكلّم ----------------
NUM_RE = re.compile(r"^\s*[\(\[]?[0-9٠-٩]+\s*[\.\-\)\]:،,]\s*")
QUOTES = "«»\"“”'‘’"

def split_speakers(s):
    """«فادية: «...» / سلمى: «...»» ← سطرين"""
    parts = re.split(r"\s+[/|]\s+(?=[^:：«»/]{1,25}[:：])", s)
    return [p.strip() for p in parts if p.strip()]

def parse_script(text):
    lines, errors = [], []
    raw_lines = []
    for i, raw in enumerate(text.splitlines(), 1):
        s = NUM_RE.sub("", raw.strip(), count=1).strip()
        for part in split_speakers(s):
            raw_lines.append((i, part))
    for i, s in raw_lines:
        if not s or s.startswith("#"):
            continue
        m = re.match(r"^([^:：]{1,25})[:：]\s*(.+)$", s)
        if not m:
            errors.append(f"سطر {i}: مفيهوش اسم شخصية وبعدها نقطتين ← {s[:40]}")
            continue
        name = m.group(1).strip()
        name = re.sub(r"\s*\(.*?\)\s*", "", name).strip()   # «سلمى (مصدومة)» ← سلمى
        slug = next((k for k, c in CHARACTERS.items() if name in c["names"]), None)
        if not slug:
            errors.append(f"سطر {i}: الشخصية «{name}» مش متعرّفة")
            continue
        t = m.group(2).strip().strip(QUOTES).strip()
        if t:
            lines.append({"character": slug, "text": t})
    return lines, errors

def http_json(method, url, key, body=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "SadaStudio/1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise RuntimeError("مفتاح تكلّم غلط أو مش شغال — راجعه في الإعدادات.")
        if e.code == 402:
            raise RuntimeError("رصيد تكلّم خلص أو وصل للحد الشهري للمفتاح.")
        raise RuntimeError(f"تكلّم رجّعت خطأ {e.code}: {e.read()[:200].decode('utf-8', 'ignore')}")

def tts(key, text, voice, log):
    for attempt in range(3):
        try:
            gen = http_json("POST", f"{TAKALAM}/speech", key, {"text": text, "voice": voice, "dialect": "egyptian"})
            t0 = time.time()
            while gen.get("status") == "processing":
                if time.time() - t0 > 300:
                    raise RuntimeError("تكلّم أخدت وقت طويل في الجملة دي.")
                time.sleep(4)
                gen = http_json("GET", f"{TAKALAM}/speech/{gen['generation_id']}", key)
            if not gen.get("audio_url"):
                raise RuntimeError(f"تكلّم رجّعت حالة {gen.get('status')}")
            return gen["audio_url"]
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            log(f"   ⚠️ مشكلة اتصال ({e}) — محاولة تانية {attempt + 1}/3")
            time.sleep(5 * (attempt + 1))
    raise RuntimeError("مقدرتش أوصل لتكلّم بعد 3 محاولات — اتأكد من النت.")

def download(url, path):
    req = urllib.request.Request(url, headers={"User-Agent": "SadaStudio/1"})
    with urllib.request.urlopen(req, timeout=180) as r, open(path + ".part", "wb") as f:
        shutil.copyfileobj(r, f)
    os.replace(path + ".part", path)

def job_voices(log, ep, script, redo):
    key = load_settings().get("takalam_key")
    if not key:
        raise RuntimeError("حط مفتاح تكلّم في الإعدادات الأول.")
    lines, errors = parse_script(script)
    if errors:
        raise RuntimeError(" | ".join(errors))
    if not lines:
        raise RuntimeError("السكريبت فاضي.")
    ep = safe_ep(ep)
    vdir = ep_dir(ep, "voices")
    with open(os.path.join(ep_dir(ep), "script.txt"), "w", encoding="utf-8") as f:
        f.write(script)
    # النص القديم لكل جملة — علشان أي جملة اتعدّلت تتعمل من جديد لوحدها
    old_text = {}
    csvp = os.path.join(vdir, "shots.csv")
    if os.path.exists(csvp):
        try:
            with open(csvp, encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    old_text[(r.get("file") or "").rsplit(".", 1)[0]] = r.get("text") or ""
        except Exception:
            old_text = {}
    plan = []
    for i, l in enumerate(lines, 1):
        name = f"{ep}_S{i:02d}_{l['character']}"
        existing = [f for f in os.listdir(vdir) if os.path.splitext(f)[0] == name]
        changed = name in old_text and old_text[name] != l["text"]
        plan.append((i, l, name, existing, redo or not existing or changed, changed))
    new_chars = sum(len(l["text"]) for _, l, _, _, make, _ in plan if make)
    log(f"📝 {len(lines)} جملة — هيتعمل {sum(1 for p in plan if p[4])} صوت (حوالي {new_chars} حرف من رصيدك).")
    rows = []
    for i, l, name, existing, make, changed in plan:
        if not make:
            path = os.path.join(vdir, existing[0])
            log(f"⏭️ {name} زي ما هو (مش هيتصرف رصيد عليه)")
        else:
            if changed and not redo:
                log(f"✏️ {name} اتعدّل — هيتعمل من جديد")
            for f in existing:
                os.remove(os.path.join(vdir, f))
            log(f"🎙️ {name}: {l['text'][:45]}…")
            url = tts(key, l["text"], CHARACTERS[l["character"]]["voice"], log)
            ext = os.path.splitext(urlparse(url).path)[1].lower() or ".mp3"
            if ext not in AUDIO_EXT:
                ext = ".mp3"
            path = os.path.join(vdir, name + ext)
            download(url, path)
        rows.append({"shot": f"S{i:02d}", "character": l["character"], "text": l["text"],
                     "file": os.path.basename(path), "duration_sec": audio_duration(path) or ""})
    # الأصوات القديمة اللي مبقتش في الاسكريبت تتشال
    keep = {r["file"] for r in rows}
    for f in os.listdir(vdir):
        if f.lower().endswith(AUDIO_EXT) and f not in keep:
            os.remove(os.path.join(vdir, f))
    with open(os.path.join(vdir, "shots.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader(); w.writerows(rows)
    log(f"✅ خلص: {len(rows)} صوت.")
    return {"count": len(rows)}


# ---------------- كيجل ----------------
def kaggle_env():
    s = load_settings()
    if not s.get("kaggle_user") or not s.get("kaggle_key"):
        raise RuntimeError("حط اسم المستخدم ومفتاح كيجل في الإعدادات الأول.")
    user, key = s["kaggle_user"].strip(), s["kaggle_key"].strip()
    env = dict(os.environ, KAGGLE_USERNAME=user, PYTHONIOENCODING="utf-8")
    env.pop("KAGGLE_KEY", None); env.pop("KAGGLE_API_TOKEN", None)
    if key.startswith("KGAT_"):
        env["KAGGLE_API_TOKEN"] = key      # التوكن الجديد (Generate New Token)
    else:
        env["KAGGLE_KEY"] = key            # المفتاح القديم (Legacy API Key)
    return env, user

def kaggle_cmd():
    override = os.environ.get("SADA_KAGGLE_CMD")
    if override:
        return json.loads(override)
    return [sys.executable, "-c", "from kaggle.cli import main; main()"]

def ensure_kaggle(log):
    if os.environ.get("SADA_KAGGLE_CMD"):
        return
    ok = subprocess.run([sys.executable, "-c", "import importlib.metadata as m,sys; v=m.version('kaggle').split('.'); sys.exit(0 if (int(v[0]),int(v[1]))>=(1,8) else 1)"],
                        capture_output=True).returncode == 0
    if ok:
        return
    log("📦 بسطّب أداة كيجل (مرة واحدة بس)…")
    r = subprocess.run([sys.executable, "-m", "pip", "install", "--user", "--quiet", "--upgrade", "kaggle>=1.8"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError("مقدرتش أسطّب أداة كيجل: " + (r.stderr or r.stdout)[-300:])
    log("✅ أداة كيجل اتسطّبت.")

def kg(args, env, log=None, check=True, timeout=1800):
    r = subprocess.run(kaggle_cmd() + args, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    out = (r.stdout or "") + (r.stderr or "")
    if log and out.strip():
        for line in out.strip().splitlines()[-6:]:
            log("   " + line[:200])
    if check and r.returncode != 0:
        if "401" in out or "Unauthorized" in out:
            raise RuntimeError("كيجل رفض المفتاح — راجع اسم المستخدم والمفتاح في الإعدادات.")
        raise RuntimeError("أمر كيجل فشل: " + out.strip()[-300:])
    return r.returncode, out

def slugs(ep, user):
    base = "sada-" + ep.lower().replace("_", "-")
    return f"{user}/{base}-inputs", f"{user}/{base}-lipsync", base

def kaggle_dataset(stage, ds_id, env, log):
    code, out = kg(["datasets", "version", "-p", stage, "-m", time.strftime("%Y-%m-%d %H:%M")], env, log, check=False)
    if code != 0 or "error" in out.lower() and "not found" in out.lower():
        log("   (أول مرة — بعمل داتا جديدة)")
        kg(["datasets", "create", "-p", stage], env, log)
    log("⏳ مستني كيجل يجهّز الداتا…")
    for _ in range(90):
        _, st = kg(["datasets", "status", ds_id], env, check=False)
        if "ready" in st.lower():
            break
        if "error" in st.lower():
            raise RuntimeError("كيجل مقدرش يجهّز الداتا: " + st.strip()[-200:])
        time.sleep(10)
    else:
        raise RuntimeError("الداتا أخدت أكتر من 15 دقيقة تتجهّز — جرّب تاني.")
    log("✅ الداتا جاهزة.")

def job_kaggle_start(log, ep):
    ep = safe_ep(ep)
    env, user = kaggle_env()
    ensure_kaggle(log)
    info = project_info(ep)
    pairs = [s for s in info["shots"] if s["voice"] and s["clip"]]
    missing = [s["shot"] for s in info["shots"] if s["voice"] and not s["clip"]]
    if not pairs:
        raise RuntimeError("مفيش ولا لقطة ليها فيديو وصوت مع بعض.")
    if missing:
        log(f"⚠️ لقطات من غير فيديو (هتتشال من الحلقة): {', '.join(missing)}")
    ds_id, k_id, base = slugs(ep, user)

    # 1) الداتا: الفيديوهات + الأصوات + shots.csv
    stage = os.path.join(PROJECTS, ep, "_kaggle_dataset")
    shutil.rmtree(stage, ignore_errors=True); os.makedirs(stage)
    for s in pairs:
        shutil.copy(os.path.join(PROJECTS, ep, "clips", s["clip"]), stage)
        shutil.copy(os.path.join(PROJECTS, ep, "voices", s["voice"]), stage)
    csvp = os.path.join(PROJECTS, ep, "voices", "shots.csv")
    if os.path.exists(csvp):
        shutil.copy(csvp, stage)
    with open(os.path.join(stage, "dataset-metadata.json"), "w", encoding="utf-8") as f:
        json.dump({"title": f"sada {ep.lower().replace('_', ' ')} inputs", "id": ds_id,
                   "licenses": [{"name": "CC0-1.0"}]}, f)
    log(f"⬆️ برفع {len(pairs)} لقطة + أصواتها لكيجل…")
    kaggle_dataset(stage, ds_id, env, log)

    # 2) الـ notebook
    kdir = os.path.join(PROJECTS, ep, "_kaggle_kernel")
    shutil.rmtree(kdir, ignore_errors=True); os.makedirs(kdir)
    shutil.copy(NOTEBOOK, os.path.join(kdir, "notebook.ipynb"))
    meta = {"id": k_id, "title": f"{base}-lipsync", "code_file": "notebook.ipynb", "language": "python",
            "kernel_type": "notebook", "is_private": True, "enable_gpu": True, "enable_internet": True,
            "dataset_sources": [ds_id], "competition_sources": [], "kernel_sources": [],
            "machine_shape": "NvidiaTeslaT4"}
    def write_meta(m):
        with open(os.path.join(kdir, "kernel-metadata.json"), "w", encoding="utf-8") as f:
            json.dump(m, f)
    write_meta(meta)
    log("🚀 بشغّل تظبيط الشفايف على كيجل (كارتين T4)…")
    code, out = kg(["kernels", "push", "-p", kdir], env, log, check=False)
    if code != 0 or "error" in out.lower():
        log("   بجرّب من غير تحديد نوع الكارت…")
        meta.pop("machine_shape", None); write_meta(meta)
        kg(["kernels", "push", "-p", kdir], env, log)
    save_meta(ep, kernel=k_id, dataset=ds_id, started=time.time(), status="queued")
    log("✅ اتبعتت! كيجل هيشغّلها لما ييجي دورها. تقدر تقفل البرنامج والجهاز عادي.")
    return {"kernel": k_id}

def kaggle_status(ep):
    ep = safe_ep(ep)
    m = load_meta(ep)
    if not m.get("kernel"):
        return {"status": "none", "text": "لسه مبعتّش الحلقة دي لكيجل."}
    env, _ = kaggle_env()
    code, out = kg(["kernels", "status", m["kernel"]], env, check=False, timeout=120)
    low = out.lower()
    for key, word in (("complete", "complete"), ("error", "error"), ("cancel", "cancel"),
                      ("running", "running"), ("queued", "queued")):
        if word in low:
            save_meta(ep, status=key, checked=time.time())
            return {"status": key, "text": out.strip()[-200:]}
    return {"status": "unknown", "text": out.strip()[-300:]}

def job_kaggle_download(log, ep):
    ep = safe_ep(ep)
    m = load_meta(ep)
    env, _ = kaggle_env()
    ensure_kaggle(log)
    odir = ep_dir(ep, "output")
    log("⬇️ بنزّل النتيجة من كيجل…")
    kg(["kernels", "output", m["kernel"], "-p", odir, "-o"], env, log)
    vids = []
    for root, _, files in os.walk(odir):
        vids += [f for f in files if f.endswith(".mp4")]
    log(f"✅ نزل {len(vids)} فيديو.")
    return {"videos": len(vids)}


# ---------------- مكتبة الشخصيات ----------------
# library/<القناة>/  فيها اللقطات + library.json (العلامات بتاعة كل لقطة)
LIB_FIELDS = ("who", "speaker", "action", "mood", "note")

def safe_ch(ch):
    ch = (ch or "").strip().upper()
    if ch not in CHANNELS:
        raise ValueError("قناة مش معروفة")
    return ch

def lib_dir(ch):
    p = os.path.join(LIBRARY, safe_ch(ch))
    os.makedirs(p, exist_ok=True)
    return p

def lib_load(ch):
    d = lib_dir(ch)
    try:
        with open(os.path.join(d, "library.json"), encoding="utf-8") as f:
            items = json.load(f)
    except Exception:
        items = []
    files = {f for f in os.listdir(d) if f.lower().endswith(VIDEO_EXT)}
    known = {i["file"] for i in items}
    items = [i for i in items if i.get("file") in files]          # اللي اتمسح من الفولدر يتشال
    for f in sorted(files - known):                                 # اللي اتحط في الفولدر بالإيد يظهر
        items.append({"id": os.path.splitext(f)[0], "file": f, **{k: "" for k in LIB_FIELDS}, "added": time.time()})
    return items

def lib_save(ch, items):
    path = os.path.join(lib_dir(ch), "library.json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)

def lib_clean_name(name):
    stem, ext = os.path.splitext(os.path.basename(name or "clip.mp4"))
    ext = ext.lower()
    if ext not in VIDEO_EXT:
        raise ValueError("الملف لازم يكون فيديو mp4 أو mov")
    stem = re.sub(r"[^\w\-]+", "_", stem, flags=re.UNICODE).strip("_") or "clip"
    return stem[:60], ext


def lib_move(ch, to, ids):
    ch, to = safe_ch(ch), safe_ch(to)
    if ch == to:
        raise ValueError("اختار قناة تانية")
    for c in (ch, to):
        j = JOBS.get(LAST_AUTO.get(c, ""))
        if j and not j["done"]:
            raise ValueError("فيه تحليل أو فكّ فيديو شغال — استنى لما يخلص")
    src, dst = lib_dir(ch), lib_dir(to)
    items, other, moved = lib_load(ch), lib_load(to), []
    for it in [i for i in items if i["id"] in ids]:
        stem, ext = os.path.splitext(it["file"])
        taken = {i["id"] for i in other} | {os.path.splitext(f)[0] for f in os.listdir(dst)}
        new, n = it["id"], 2
        while new in taken:
            new, n = f"{it['id']}_{n}", n + 1
        frames = frame_files(ch, it["id"])
        shutil.move(os.path.join(src, it["file"]), os.path.join(dst, new + ext))
        for f in frames:
            shutil.move(os.path.join(frames_dir(ch), f), os.path.join(frames_dir(to), new + f[len(it["id"]):]))
        moved.append(it["id"])
        for k in it.pop("bot_fields", []):      # اللي البرنامج كتبه بشخصيات القناة القديمة يتمسح
            it[k] = ""
        it.pop("auto", None)
        it.update(id=new, file=new + ext, analyzed=False)
        other.append(it)
        lib_save(to, other)                      # نحفظ بعد كل لقطة علشان مفيش بيانات تضيع
        lib_save(ch, [i for i in items if i["id"] not in moved])
    return len(moved)


# ---------------- التحليل الأوتوماتيك + الاختيار الأوتوماتيك ----------------
MOODS = {"neutral": "عادي", "happy": "مبسوط", "laughing": "بيضحك", "excited": "متحمس", "proud": "فخور",
         "shocked": "مصدوم", "puzzled": "مستغرب", "scared": "خايف", "annoyed": "متضايق", "angry": "غضبان",
         "desperate": "يائس", "tired": "مرهق", "daydreaming": "سرحان", "sarcastic": "بيتريق"}
MOOD_AR = {v: k for k, v in MOODS.items()}
MOOD_AR.update({"ضحكة صفرا": "sarcastic", "مستسلم": "desperate", "مخنوق": "annoyed", "بيتكلم عادي": "neutral"})
MOOD_NEAR = [{"shocked", "puzzled", "scared"}, {"annoyed", "angry"}, {"desperate", "tired", "annoyed"},
             {"happy", "laughing", "proud", "excited"}, {"sarcastic", "happy"}, {"neutral", "daydreaming"}]
GESTURES = ["talking", "pointing", "pointing_up", "shrugging", "arms_crossed", "thumbs_up", "ok_sign",
            "hands_on_head", "leaning_on_something", "sitting_at_desk", "walking_in", "thinking_bubble",
            "celebrating", "listening", "holding_cup"]
GESTURE_AR = {"talking": "بيتكلم", "pointing": "بيشاور بإيده", "pointing_up": "بيشاور لفوق", "shrugging": "فاتح إيديه «وأنا مالي»",
              "arms_crossed": "مربّع إيديه", "thumbs_up": "رافع صباعه (لايك)", "ok_sign": "بيعمل علامة OK",
              "hands_on_head": "حاطط إيده على راسه", "leaning_on_something": "سانده على حاجة", "sitting_at_desk": "قاعد على المكتب",
              "walking_in": "داخل ماشي", "thinking_bubble": "سرحان وفوقه فقاعة", "celebrating": "بيحتفل", "listening": "بيسمع",
              "holding_cup": "ماسك كوباية"}
GESTURE_AR_F = {"talking": "بتتكلم", "pointing": "بتشاور بإيدها", "pointing_up": "بتشاور لفوق", "shrugging": "فاتحة إيديها «وأنا مالي»",
                "arms_crossed": "مربّعة إيديها", "thumbs_up": "رافعة صباعها (لايك)", "ok_sign": "بتعمل علامة OK",
                "hands_on_head": "حاطّة إيدها على راسها", "leaning_on_something": "سانداها على حاجة", "sitting_at_desk": "قاعدة على المكتب",
                "walking_in": "داخلة ماشية", "thinking_bubble": "سرحانة وفوقها فقاعة", "celebrating": "بتحتفل", "listening": "بتسمع",
                "holding_cup": "ماسكة كوباية"}
FEMALE = {"خالتي فادية", "فادية", "خالتي", "سلمى"}
SHOT_AR = {"wide": "لقطة واسعة", "medium": "لقطة متوسطة", "closeup": "لقطة قريبة"}
DEFAULT_CHARS = {
    "MW": {"طارق": "tall thin man, messy spiky black hair, big nose, white shirt, red tie, black trousers",
           "المدير": "short chubby bald man with a mustache, white shirt, red tie",
           "الزميل": "young man with neat black hair, light blue shirt, jeans, white sneakers"},
    "KH": {"خالتي فادية": "plump middle-aged woman, patterned headscarf, round glasses, orange floral dress, often holds a tea glass",
           "سلمى": "young woman, olive green hijab, beige cardigan over a teal top"},
    "HS": {},
}

def chars_load(ch):
    p = os.path.join(lib_dir(ch), "characters.json")
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return dict(DEFAULT_CHARS.get(safe_ch(ch), {}))

def chars_save(ch, d):
    with open(os.path.join(lib_dir(ch), "characters.json"), "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)

def frames_dir(ch):
    p = os.path.join(lib_dir(ch), "_frames"); os.makedirs(p, exist_ok=True); return p

def frame_files(ch, cid):
    d = frames_dir(ch)
    return sorted(f for f in os.listdir(d) if f.startswith(cid + "__") and f.endswith(".jpg"))

def split_names(txt):
    return [w.strip() for w in re.split(r"[،,]|\s+و\s*", txt or "") if w.strip()]

def char_label(key):
    return CHARACTERS.get(key, {}).get("label", key or "")

def ana_state_path(ch):
    return os.path.join(lib_dir(ch), "_analyze.json")

def ana_state(ch):
    try:
        with open(ana_state_path(ch), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def ana_state_save(ch, st):
    with open(ana_state_path(ch), "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)

def lines_todo(ep):
    tags = load_meta(ep).get("line_tags", {})
    out = []
    for s in project_info(ep)["shots"]:
        if s["voice"] and s["text"] and tags.get(s["shot"], {}).get("text") != s["text"]:
            out.append({"shot": s["shot"], "speaker": char_label(s["character"]), "text": s["text"]})
    return out

def ana_push(log, ch, ep, clips, lines, env, user):
    chars = chars_load(ch)
    cl = [{"id": f"C{i}", "name": n, "desc": d} for i, (n, d) in enumerate(chars.items(), 1)]
    stage = os.path.join(lib_dir(ch), "_kaggle_dataset")
    shutil.rmtree(stage, ignore_errors=True); os.makedirs(stage)
    cmap, todo_clips = {}, []
    for n, it in enumerate(clips, 1):
        key = f"f{n:03d}"; cmap[key] = it["id"]
        for k, f in enumerate(frame_files(ch, it["id"]), 1):
            shutil.copy(os.path.join(frames_dir(ch), f), os.path.join(stage, f"{key}_{k}.jpg"))
        todo_clips.append({"key": key, "id": it["id"]})
    with open(os.path.join(stage, "todo.json"), "w", encoding="utf-8") as f:
        json.dump({"chars": cl, "clips": todo_clips, "lines": lines, "moods": list(MOODS), "gestures": GESTURES},
                  f, ensure_ascii=False, indent=1)
    base = f"sada-analyze-{ch.lower()}"
    ds_id, k_id = f"{user}/{base}-inputs", f"{user}/{base}"
    with open(os.path.join(stage, "dataset-metadata.json"), "w", encoding="utf-8") as f:
        json.dump({"title": f"sada analyze {ch.lower()} inputs", "id": ds_id, "licenses": [{"name": "CC0-1.0"}]}, f)
    log(f"⬆️ برفع صور {len(clips)} لقطة و {len(lines)} جملة لكيجل…")
    kaggle_dataset(stage, ds_id, env, log)
    kdir = os.path.join(lib_dir(ch), "_kaggle_kernel")
    shutil.rmtree(kdir, ignore_errors=True); os.makedirs(kdir)
    shutil.copy(ANALYZE_NB, os.path.join(kdir, "notebook.ipynb"))
    with open(os.path.join(kdir, "kernel-metadata.json"), "w", encoding="utf-8") as f:
        json.dump({"id": k_id, "title": base, "code_file": "notebook.ipynb", "language": "python",
                   "kernel_type": "notebook", "is_private": True, "enable_gpu": False, "enable_internet": True,
                   "dataset_sources": [ds_id], "competition_sources": [], "kernel_sources": []}, f)
    log("🚀 بشغّل التحليل على كيجل (CPU — مش بيقف في طابور)…")
    kg(["kernels", "push", "-p", kdir], env, log)
    st = {"kernel": k_id, "dataset": ds_id, "map": cmap, "chars": {c["id"]: c["name"] for c in cl},
          "ep": ep, "started": time.time(), "done": False}
    ana_state_save(ch, st)
    return st

def ana_merge(log, ch, st, res):
    items = lib_load(ch)
    byid = {i["id"]: i for i in items}
    names = st.get("chars", {})
    n = 0
    for key, r in (res.get("clips") or {}).items():
        it = byid.get(st["map"].get(key))
        if not it:
            continue
        who = [names[c] for c in r.get("who", []) if c in names]
        main = names.get(r.get("main"))
        auto = {"who": who, "main": main, "faces": r.get("faces"), "shot": r.get("shot"),
                "gesture": r.get("gesture"), "mood": r.get("mood"), "action_en": r.get("action_en", "")}
        # الخانات اللي البرنامج كتبها قبل كده تتكتب من جديد — واللي انت كتبته بإيدك ميتلمسش
        bot = set(it.get("bot_fields", []))
        if "bot_fields" not in it and it.get("auto"):
            bot = {k for k in ("who", "speaker", "action", "mood") if it.get(k)}   # نسخة قديمة من البرنامج
        who1 = main or (who[0] if len(who) == 1 else "")
        gest = (GESTURE_AR_F if who1 in FEMALE else GESTURE_AR).get(r.get("gesture"), "")
        new = {"who": "، ".join(who),
               "speaker": main or (who[0] if len(who) == 1 else ""),
               "action": " — ".join(x for x in (f"{main or (who[0] if len(who) == 1 else '')} {gest}".strip(), SHOT_AR.get(r.get("shot"), "")) if x),
               "mood": MOODS.get(r.get("mood"), "")}
        for k, v in new.items():
            if v and (not it.get(k) or k in bot):
                it[k] = v; bot.add(k)
        it["bot_fields"] = sorted(bot)
        it["auto"] = auto; it["analyzed"] = True; n += 1
        if not who:
            log(f"   ⚠️ {it['id']}: الموديل ما عرفش مين في اللقطة — اكتبها بإيدك أو راجع «شكل الشخصيات».")
    lib_save(ch, items)
    log(f"🤖 اتحللت {n} لقطة واتكتب عليها.")
    ep = st.get("ep")
    lres = res.get("lines") or {}
    if ep and lres:
        try:
            m = load_meta(ep); tags = m.get("line_tags", {}); tags.update(lres)
            save_meta(ep, line_tags=tags)
            log(f"🤖 اتحللت {len(lres)} جملة من {ep}.")
        except Exception as e:
            log("⚠️ مقدرتش أحفظ تحليل الجمل: " + str(e))
    for e in (res.get("errors") or [])[:5]:
        log("⚠️ " + str(e)[:200])

def lib_enrich(ch, items):
    """اللقطات اللي جاية من حلقة: نعرف الجملة اللي اتعملت عشانها وإحساسها — من غير ما حد يكتب حاجة."""
    cache, changed = {}, False
    for it in items:
        m = re.fullmatch(r"([A-Z]+_[A-Z]*\d+)_S\d+", it["id"])
        if not m:
            continue
        ep = m.group(1)
        if ep not in cache:
            if not os.path.isdir(os.path.join(PROJECTS, ep)):
                cache[ep] = None
            else:
                try:
                    cache[ep] = ({s["shot"]: s for s in project_info(ep)["shots"]}, load_meta(ep).get("line_tags", {}))
                except Exception:
                    cache[ep] = None
        if not cache[ep]:
            continue
        shots, tags = cache[ep]
        sh = shots.get(it["id"])
        if sh and sh.get("text") and it.get("source_line") != sh["text"]:
            it["source_line"] = sh["text"]; it["source_speaker"] = char_label(sh["character"]); changed = True
        lm = (tags.get(it["id"]) or {}).get("mood")
        if lm and it.get("line_mood") != lm:
            it["line_mood"] = lm; changed = True
    if changed:
        lib_save(ch, items)
    return items

def ar_words(t):
    t = re.sub(r"[ًٌٍَُِّْـ]", "", t or "").replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ة", "ه").replace("ى", "ي")
    return {w for w in re.findall(r"[\u0621-\u064A]{3,}", t)}

def mood_score(a, b):
    if not a or not b:
        return 0
    if a == b:
        return 3
    return 1.5 if any(a in g and b in g for g in MOOD_NEAR) else 0

def clip_score(it, line, tag, prev_id, used):
    spk = char_label(line["character"])
    auto = it.get("auto") or {}
    who = split_names(it.get("who")) or auto.get("who") or []
    main = it.get("speaker") or auto.get("main")
    s, why = 0.0, []
    if spk and spk in who:
        s += 5
        if main == spk: s += 3; why.append(f"{spk} باين أوضح")
        else: why.append(f"{spk} موجود")
        if len(who) == 1: s += 1
    elif who:
        return -99, ["الشخصية مش في اللقطة"]
    else:
        s -= 1; why.append("لقطة لسه متحللتش")
    cm = MOOD_AR.get(it.get("mood", ""), auto.get("mood"))
    if cm in (None, "neutral") and it.get("line_mood"):
        cm = it["line_mood"]          # إحساس الجملة اللي اللقطة اتعملت عشانها
    ms = mood_score(cm, tag.get("mood"))
    if ms: s += ms; why.append(f"الإحساس {MOODS.get(tag.get('mood'), '')}")
    if tag.get("gesture") and tag.get("gesture") == auto.get("gesture"):
        s += 2; why.append("نفس الحركة")
    lw = set(re.findall(r"[a-z]{4,}", (tag.get("action_en") or "").lower()))
    cw = set(re.findall(r"[a-z]{4,}", (auto.get("action_en") or "").lower()))
    s += min(1.5, 0.5 * len(lw & cw))
    common = ar_words(line.get("text")) & ar_words(it.get("source_line"))
    if common:
        s += min(2, 0.7 * len(common)); why.append("كلام قريب من جملتها الأصلية")
    try:
        d, ld = float(it.get("duration") or 0), float(line.get("duration") or 0)
    except (TypeError, ValueError):
        d = ld = 0
    if d and ld:
        if ld > 3 * d: s -= 3
        elif ld > 2 * d: s -= 1.5
    if it.get("has_text"): s -= 3; why.append("عليها كتابة")
    if it["id"] == prev_id: s -= 4
    s -= 2 * used.count(it["id"])
    return s, why

def auto_assign(log, ep):
    ep = safe_ep(ep); ch = safe_ch(ep.split("_")[0])
    items = lib_enrich(ch, lib_load(ch))
    info = project_info(ep); m = load_meta(ep)
    tags = m.get("line_tags", {}); src = m.get("clip_source", {}); auto_set = set(m.get("auto_assigned", []))
    reasons = m.get("auto_reason", {})
    cdir = ep_dir(ep, "clips")
    used, prev, need_flow, done = [], None, [], 0
    for s in info["shots"]:
        if not s["voice"]:
            continue
        mine = s["clip"] and s["shot"] not in auto_set
        if mine:
            prev = src.get(s["shot"]); used.append(prev); continue
        best, bs, bw = None, -99, []
        for it in items:
            sc, why = clip_score(it, s, tags.get(s["shot"], {}), prev, used)
            if sc > bs:
                best, bs, bw = it, sc, why
        short = s["shot"].split("_")[-1]
        if not best or bs <= -50:
            need_flow.append(short)
            log(f"🎥 {short}: مفيش لقطة لـ {char_label(s['character'])} في المكتبة — محتاجة Flow")
            continue
        for f in os.listdir(cdir):
            if shot_id(os.path.splitext(f)[0]) == s["shot"]:
                os.remove(os.path.join(cdir, f))
        shutil.copy(os.path.join(lib_dir(ch), best["file"]), os.path.join(cdir, s["shot"] + os.path.splitext(best["file"])[1].lower()))
        src[s["shot"]] = best["id"]; auto_set.add(s["shot"]); reasons[s["shot"]] = "، ".join(bw)
        used.append(best["id"]); prev = best["id"]; done += 1
        log(f"✅ {short} ← {best['id']}" + (f" ({'، '.join(bw)})" if bw else ""))
    save_meta(ep, clip_source=src, auto_assigned=sorted(auto_set), auto_reason=reasons)
    log(f"🎉 اخترت {done} لقطة." + (f" محتاج Flow لـ: {', '.join(need_flow)}" if need_flow else ""))
    return {"assigned": done, "need_flow": need_flow}

def kaggle_wait(log, kernel, env, max_min=150):
    last, t0 = "", time.time()
    while True:
        _, out = kg(["kernels", "status", kernel], env, check=False, timeout=120)
        low = out.lower()
        state = next((w for w in ("complete", "error", "cancel", "running", "queued") if w in low), "unknown")
        if state != last:
            log({"queued": "⏳ في الطابور…", "running": "⚙️ شغّال…", "complete": "✅ خلص!", "error": "❌ وقف بخطأ",
                 "cancel": "⏹️ اتكنسل", "unknown": "؟ " + out.strip()[-120:]}[state]); last = state
        if state == "complete":
            return True
        if state in ("error", "cancel"):
            return False
        if time.time() - t0 > max_min * 60:
            raise RuntimeError("كيجل طوّل أوي — دوس الزرار تاني بعد شوية وهيكمّل من مكانه.")
        time.sleep(60)

# ---------------- فكّ فيديو كامل ----------------
def imp_state_path(ch):
    return os.path.join(lib_dir(ch), "_import.json")

def imp_state(ch):
    try:
        with open(imp_state_path(ch), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def imp_state_save(ch, st):
    with open(imp_state_path(ch), "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)

def imports_dir(ch):
    p = os.path.join(lib_dir(ch), "_imports"); os.makedirs(p, exist_ok=True); return p

def job_import(log, ch, name):
    ch = safe_ch(ch)
    env, user = kaggle_env(); ensure_kaggle(log)
    st = imp_state(ch)
    if st.get("kernel") and not st.get("done"):
        log(f"⏳ فيه فيديو اتبعت قبل كده ومخلصش ({st.get('name')}) — هكمّل عليه.")
    else:
        if not name:
            raise RuntimeError("اختار فيديو الأول.")
        vpath = os.path.join(imports_dir(ch), name)
        if not os.path.exists(vpath):
            raise RuntimeError("الفيديو مش موجود — ارفعه تاني.")
        chars = chars_load(ch)
        if not chars:
            log("⚠️ مكتبتش شكل الشخصيات للقناة دي — البرنامج مش هيعرف مين مين. اكتبه في «👥 شكل الشخصيات».")
        cl = [{"id": f"C{i}", "name": n, "desc": d} for i, (n, d) in enumerate(chars.items(), 1)]
        stage = os.path.join(lib_dir(ch), "_kaggle_import")
        shutil.rmtree(stage, ignore_errors=True); os.makedirs(stage)
        ext = os.path.splitext(name)[1].lower()
        shutil.copy(vpath, os.path.join(stage, "video" + ext))
        with open(os.path.join(stage, "import_job.json"), "w", encoding="utf-8") as f:
            json.dump({"chars": cl, "moods": list(MOODS), "gestures": GESTURES}, f, ensure_ascii=False)
        base = f"sada-import-{ch.lower()}"
        ds_id, k_id = f"{user}/{base}-inputs", f"{user}/{base}"
        with open(os.path.join(stage, "dataset-metadata.json"), "w", encoding="utf-8") as f:
            json.dump({"title": f"sada import {ch.lower()} inputs", "id": ds_id, "licenses": [{"name": "CC0-1.0"}]}, f)
        mb = os.path.getsize(vpath) / 1e6
        log(f"⬆️ برفع الفيديو لكيجل ({mb:.0f} ميجا)…")
        kaggle_dataset(stage, ds_id, env, log)
        kdir = os.path.join(lib_dir(ch), "_kaggle_import_kernel")
        shutil.rmtree(kdir, ignore_errors=True); os.makedirs(kdir)
        shutil.copy(IMPORT_NB, os.path.join(kdir, "notebook.ipynb"))
        with open(os.path.join(kdir, "kernel-metadata.json"), "w", encoding="utf-8") as f:
            json.dump({"id": k_id, "title": base, "code_file": "notebook.ipynb", "language": "python",
                       "kernel_type": "notebook", "is_private": True, "enable_gpu": False, "enable_internet": True,
                       "dataset_sources": [ds_id], "competition_sources": [], "kernel_sources": []}, f)
        log("🚀 بشغّل الفك على كيجل (CPU — مش بيقف في طابور)…")
        kg(["kernels", "push", "-p", kdir], env, log)
        st = {"kernel": k_id, "name": name, "chars": {c["id"]: c["name"] for c in cl}, "started": time.time(), "done": False}
        imp_state_save(ch, st)
        shutil.rmtree(stage, ignore_errors=True)
    log("⏳ الفك بياخد حوالي دقيقتين لكل لقطة + 10 دقايق تجهيز. سيب البرنامج مفتوح — ولو قفلته، دوس الزرار تاني وهيكمّل.")
    if not kaggle_wait(log, st["kernel"], env, max_min=300):
        st["done"] = True; imp_state_save(ch, st)
        raise RuntimeError("الفك على كيجل مكملش — افتح sada-import على كيجل وشوف الـ Logs.")
    odir = os.path.join(lib_dir(ch), "_import_out"); shutil.rmtree(odir, ignore_errors=True); os.makedirs(odir)
    kg(["kernels", "output", st["kernel"], "-p", odir, "-o"], env, log)
    zips = [os.path.join(r, f) for r, _, fs in os.walk(odir) for f in fs if f == "import_result.zip"]
    if not zips:
        raise RuntimeError("النتيجة نزلت من غير import_result.zip")
    ex = os.path.join(odir, "x"); shutil.unpack_archive(zips[0], ex)
    with open(os.path.join(ex, "result.json"), encoding="utf-8") as f:
        result = json.load(f)
    analysis = {}
    if os.path.exists(os.path.join(ex, "analysis.json")):
        with open(os.path.join(ex, "analysis.json"), encoding="utf-8") as f:
            analysis = json.load(f)
    else:
        log("⚠️ تحليل الشخصيات مكملش — اللقطات هتتحفظ من غير علامات، ودوس «🤖 حلّل اللقطات» بعدين.")
    stem, _ = lib_clean_name(os.path.splitext(st["name"])[0] + ".mp4")
    d = lib_dir(ch)
    have = {i["id"] for i in lib_load(ch)}
    n = 1
    idmap = {}
    for s in result.get("shots", []):
        while f"{stem}_{n:02d}" in have:
            n += 1
        cid = f"{stem}_{n:02d}"; have.add(cid); n += 1
        src = os.path.join(ex, "clips", s["key"] + ".mp4")
        if not os.path.exists(src):
            continue
        shutil.copy(src, os.path.join(d, cid + ".mp4"))
        for k in (1, 2, 3):
            fp = os.path.join(ex, "frames", f"{s['key']}_{k}.jpg")
            if os.path.exists(fp):
                shutil.copy(fp, os.path.join(frames_dir(ch), f"{cid}__{k}.jpg"))
        idmap[s["key"]] = (cid, s)
    items = lib_load(ch)
    byid = {i["id"]: i for i in items}
    for key, (cid, s) in idmap.items():
        it = byid.get(cid)
        if not it:
            continue
        it["duration"] = round(s["end"] - s["start"], 2)
        it["source_video"] = st["name"]
        if s.get("text"):
            it["source_line"] = s["text"]
        if not analysis.get("clips", {}).get(key):
            it["analyzed"] = False
    lib_save(ch, items)
    if analysis.get("clips"):
        ana_merge(log, ch, {"map": {k: v[0] for k, v in idmap.items()}, "chars": st.get("chars", {})}, analysis)
    items = lib_load(ch)
    byid = {i["id"]: i for i in items}
    flagged = 0
    for key, (cid, s) in idmap.items():
        it = byid.get(cid); r = (analysis.get("clips") or {}).get(key) or {}
        if not it:
            continue
        if it.get("source_line") and not it.get("source_speaker") and it.get("speaker"):
            it["source_speaker"] = it["speaker"]
        if r.get("has_text"):
            it["has_text"] = True; flagged += 1
    lib_save(ch, items)
    # الصوت + الكلام = داتا تدريب للموديل بتاعنا بعدين
    ds = os.path.join(d, "_dataset"); os.makedirs(ds, exist_ok=True)
    rows = 0
    with open(os.path.join(ds, "metadata.csv"), "a", encoding="utf-8") as f:
        for key, (cid, s) in idmap.items():
            wv = os.path.join(ex, "voice", key + ".wav")
            if os.path.exists(wv) and s.get("text"):
                shutil.copy(wv, os.path.join(ds, cid + ".wav"))
                spk = (byid.get(cid) or {}).get("speaker", "")
                f.write(f"{cid}.wav|{spk}|{s['text']}\n"); rows += 1
    st["done"] = True; imp_state_save(ch, st)
    shutil.rmtree(odir, ignore_errors=True)
    log(f"🎉 اتضاف {len(idmap)} لقطة للمكتبة" + (f"، و {rows} جملة صوت للداتا" if rows else "") + ".")
    if flagged:
        log(f"📝 {flagged} لقطة عليها كتابة محروقة — متعلّمة 📝 في المكتبة، والاختيار الأوتوماتيك بيتجنّبها.")
    return {"added": len(idmap)}

def job_auto(log, ch, ep):
    ch = safe_ch(ch)
    if ep:
        ep = safe_ep(ep)
    items = lib_load(ch)
    if not items:
        raise RuntimeError("المكتبة فاضية — ضيف لقطات الأول.")
    st = ana_state(ch)
    if st.get("kernel") and not st.get("done"):
        log("⏳ فيه تحليل اتبعت قبل كده ومخلصش — هكمّل عليه.")
        env, user = kaggle_env(); ensure_kaggle(log)
    else:
        clips = [i for i in items if not i.get("analyzed")]
        noframes = [i["id"] for i in clips if not frame_files(ch, i["id"])]
        if noframes:
            log("⚠️ لقطات لسه ملهاش صور (افتح المكتبة مرة علشان تتعمل): " + "، ".join(noframes[:8]))
            clips = [i for i in clips if i["id"] not in noframes]
        lines = lines_todo(ep) if ep else []
        if not chars_load(ch):
            log("⚠️ مكتبتش شكل الشخصيات للقناة دي — البرنامج مش هيعرف مين مين. اكتبه في المكتبة ← «👥 شكل الشخصيات».")
        if clips or lines:
            env, user = kaggle_env(); ensure_kaggle(log)
            st = ana_push(log, ch, ep, clips, lines, env, user)
        else:
            log("✅ كل اللقطات والجمل متحللة قبل كده.")
            st = {}
    if st.get("kernel") and not st.get("done"):
        log("⏳ التحليل بياخد عادةً 15–30 دقيقة. سيب البرنامج مفتوح — ولو قفلته، دوس الزرار تاني وهيكمّل.")
        if not kaggle_wait(log, st["kernel"], env):
            st["done"] = True; ana_state_save(ch, st)
            raise RuntimeError("التحليل على كيجل مكملش — افتح sada-analyze على كيجل وشوف الـ Logs.")
        odir = os.path.join(lib_dir(ch), "_analyze_out"); shutil.rmtree(odir, ignore_errors=True); os.makedirs(odir)
        kg(["kernels", "output", st["kernel"], "-p", odir, "-o"], env, log)
        found = [os.path.join(r, f) for r, _, fs in os.walk(odir) for f in fs if f == "analysis.json"]
        if not found:
            raise RuntimeError("النتيجة نزلت من غير analysis.json")
        with open(found[0], encoding="utf-8") as f:
            res = json.load(f)
        ana_merge(log, ch, st, res)
        st["done"] = True; ana_state_save(ch, st)
        if ep and st.get("ep") and st["ep"] != ep:
            more = lines_todo(ep)
            if more:
                log(f"ℹ️ التحليل ده كان لحلقة {st['ep']} — دوس الزرار تاني علشان يحلل جمل {ep}.")
    if ep:
        return auto_assign(log, ep)
    return {"ok": True}


# ---------------- السيرفر ----------------
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send_json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)

    def body_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8") or "{}") if n else {}

    def do_GET(self):
        u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path in ("/", "/index.html"):
                return self.send_file(os.path.join(APP_DIR, "index.html"))
            if u.path == "/api/state":
                s = load_settings()
                return self.send_json({"has_takalam": bool(s.get("takalam_key")), "kaggle_user": s.get("kaggle_user", ""),
                                       "has_kaggle_key": bool(s.get("kaggle_key")), "projects": list_projects(),
                                       "characters": {k: v["label"] for k, v in CHARACTERS.items()},
                                       "channels": CHANNELS})
            if u.path == "/api/project":
                info = project_info(q["ep"])
                sp = os.path.join(PROJECTS, info["ep"], "script.txt")
                info["script"] = open(sp, encoding="utf-8").read() if os.path.exists(sp) else ""
                return self.send_json(info)
            if u.path == "/api/job":
                j = JOBS.get(q.get("id"))
                return self.send_json(j or {"error": "مش موجودة", "done": True})
            if u.path == "/api/kaggle/status":
                return self.send_json(kaggle_status(q["ep"]))
            if u.path == "/api/library":
                ch = safe_ch(q.get("ch"))
                items = lib_enrich(ch, lib_load(ch))
                for it in items:
                    it["frames"] = len(frame_files(ch, it["id"]))
                st = ana_state(ch)
                j = JOBS.get(LAST_AUTO.get(ch, ""))
                ist = imp_state(ch)
                return self.send_json({"ch": ch, "items": items, "chars": chars_load(ch),
                                       "import_pending": ist.get("name") if ist.get("kernel") and not ist.get("done") else None,
                                       "pending": bool(st.get("kernel") and not st.get("done")),
                                       "job": j["id"] if j else None, "job_running": bool(j and not j["done"])})
            if u.path.startswith("/lib/"):
                parts = [unquote(p) for p in u.path.split("/")[2:]]
                d = os.path.realpath(lib_dir(parts[0]))
                path = os.path.realpath(os.path.join(d, *parts[1:]))
                if not path.startswith(d + os.sep):
                    return self.send_json({"error": "ممنوع"}, 403)
                return self.send_file(path)
            if u.path.startswith("/files/"):
                parts = [unquote(p) for p in u.path.split("/")[2:]]
                ep = safe_ep(parts[0])
                path = os.path.realpath(os.path.join(PROJECTS, ep, *parts[1:]))
                if not path.startswith(os.path.realpath(os.path.join(PROJECTS, ep))):
                    return self.send_json({"error": "ممنوع"}, 403)
                return self.send_file(path)
            self.send_json({"error": "مش موجود"}, 404)
        except Exception as e:
            self.send_json({"error": str(e)}, 400)

    def do_POST(self):
        u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/api/settings":
                b = self.body_json(); s = load_settings()
                for k in ("takalam_key", "kaggle_user", "kaggle_key"):
                    if (b.get(k) or "").strip():
                        s[k] = b[k].strip()
                save_settings(s)
                return self.send_json({"ok": True})
            if u.path == "/api/voices":
                b = self.body_json()
                ep = safe_ep(f"{b.get('channel', '')}_{b.get('episode', '')}")
                return self.send_json({"job": start_job("voices", job_voices, ep, b.get("script", ""), bool(b.get("redo")))})
            if u.path == "/api/upload":
                ep = safe_ep(q["ep"]); shot = q["shot"].upper()
                if not re.fullmatch(r"[A-Z]+_[A-Z]*\d+_S\d+", shot):
                    raise ValueError("رقم لقطة غلط")
                ext = os.path.splitext(q.get("name", ""))[1].lower()
                if ext not in VIDEO_EXT:
                    raise ValueError("الملف لازم يكون فيديو mp4 أو mov")
                cdir = ep_dir(ep, "clips")
                for f in os.listdir(cdir):
                    if shot_id(os.path.splitext(f)[0]) == shot:
                        os.remove(os.path.join(cdir, f))
                n = int(self.headers.get("Content-Length") or 0)
                dst = os.path.join(cdir, shot + ext)
                with open(dst + ".part", "wb") as f:
                    left = n
                    while left > 0:
                        chunk = self.rfile.read(min(1 << 20, left))
                        if not chunk:
                            break
                        f.write(chunk); left -= len(chunk)
                os.replace(dst + ".part", dst)
                m = load_meta(ep); src = m.get("clip_source", {})
                if src.pop(shot, None) is not None:
                    save_meta(ep, clip_source=src)
                return self.send_json({"ok": True, "file": os.path.basename(dst)})
            if u.path == "/api/library/upload":
                ch = safe_ch(q.get("ch")); d = lib_dir(ch)
                stem, ext = lib_clean_name(q.get("name"))
                name, n_ = stem + ext, 2
                while os.path.exists(os.path.join(d, name)):
                    name = f"{stem}_{n_}{ext}"; n_ += 1
                n = int(self.headers.get("Content-Length") or 0)
                dst = os.path.join(d, name)
                with open(dst + ".part", "wb") as f:
                    left = n
                    while left > 0:
                        chunk = self.rfile.read(min(1 << 20, left))
                        if not chunk:
                            break
                        f.write(chunk); left -= len(chunk)
                os.replace(dst + ".part", dst)
                items = lib_load(ch); lib_save(ch, items)
                return self.send_json({"ok": True, "file": name})
            if u.path == "/api/library/save":
                b = self.body_json(); ch = safe_ch(b.get("ch"))
                items = lib_load(ch)
                it = next((i for i in items if i["id"] == b.get("id")), None)
                if not it:
                    raise ValueError("اللقطة مش موجودة في المكتبة")
                for k in LIB_FIELDS:
                    if k in b:
                        it[k] = str(b[k])[:200]
                        it["bot_fields"] = [f for f in it.get("bot_fields", []) if f != k]   # انت عدّلتها بإيدك
                lib_save(ch, items)
                return self.send_json({"ok": True})
            if u.path == "/api/library/move":
                b = self.body_json()
                return self.send_json({"ok": True, "moved": lib_move(b.get("ch"), b.get("to"), set(b.get("ids") or []))})
            if u.path == "/api/voice_import":
                import io, zipfile
                n = int(self.headers.get("Content-Length") or 0)
                if not 0 < n < 500_000_000:
                    raise ValueError("الملف كبير أو فاضي")
                out = os.path.join(lib_dir("HS"), "_voices"); os.makedirs(out, exist_ok=True)
                done = 0
                with zipfile.ZipFile(io.BytesIO(self.rfile.read(n))) as z:
                    for f in z.namelist():
                        name = os.path.basename(f)
                        if re.fullmatch(r"[\w\-]+\.(wav|json|csv)", name):
                            if name in ("speaker.json", "metadata.csv"):
                                name = f"{int(time.time())}_{name}"
                            with open(os.path.join(out, name), "wb") as o:
                                o.write(z.read(f))
                            done += name.endswith(".wav")
                return self.send_json({"ok": True, "count": done})
            if u.path == "/api/library/remove":
                b = self.body_json(); ch = safe_ch(b.get("ch")); d = lib_dir(ch)
                items = lib_load(ch)
                it = next((i for i in items if i["id"] == b.get("id")), None)
                if not it:
                    raise ValueError("اللقطة مش موجودة في المكتبة")
                trash = os.path.join(d, "_المحذوفات"); os.makedirs(trash, exist_ok=True)
                shutil.move(os.path.join(d, it["file"]), os.path.join(trash, it["file"]))
                lib_save(ch, [i for i in items if i is not it])
                return self.send_json({"ok": True})
            if u.path == "/api/library/use":
                b = self.body_json(); ep = safe_ep(b.get("ep")); shot = (b.get("shot") or "").upper()
                if not re.fullmatch(r"[A-Z]+_[A-Z]*\d+_S\d+", shot):
                    raise ValueError("رقم لقطة غلط")
                ch = safe_ch(ep.split("_")[0])
                it = next((i for i in lib_load(ch) if i["id"] == b.get("id")), None)
                if not it:
                    raise ValueError("اللقطة مش موجودة في المكتبة")
                cdir = ep_dir(ep, "clips")
                for f in os.listdir(cdir):
                    if shot_id(os.path.splitext(f)[0]) == shot:
                        os.remove(os.path.join(cdir, f))
                ext = os.path.splitext(it["file"])[1].lower()
                shutil.copy(os.path.join(lib_dir(ch), it["file"]), os.path.join(cdir, shot + ext))
                m = load_meta(ep); src = m.get("clip_source", {}); src[shot] = it["id"]
                save_meta(ep, clip_source=src)
                return self.send_json({"ok": True})
            if u.path == "/api/library/frame":
                ch = safe_ch(q.get("ch")); cid = q.get("id", ""); i = int(q.get("i", "1"))
                if not any(it["id"] == cid for it in lib_load(ch)) or not 1 <= i <= 6:
                    raise ValueError("لقطة مش موجودة")
                n = int(self.headers.get("Content-Length") or 0)
                data = self.rfile.read(n) if 0 < n < 5_000_000 else b""
                if not data.startswith(b"\xff\xd8"):
                    raise ValueError("الصورة مش jpg")
                with open(os.path.join(frames_dir(ch), f"{cid}__{i}.jpg"), "wb") as f:
                    f.write(data)
                if q.get("dur"):
                    items = lib_load(ch)
                    for it in items:
                        if it["id"] == cid:
                            it["duration"] = round(float(q["dur"]), 2)
                    lib_save(ch, items)
                return self.send_json({"ok": True})
            if u.path == "/api/library/chars":
                b = self.body_json(); ch = safe_ch(b.get("ch"))
                d = {str(k).strip(): str(v).strip()[:300] for k, v in (b.get("chars") or {}).items() if str(k).strip()}
                chars_save(ch, d)
                return self.send_json({"ok": True, "chars": d})
            if u.path == "/api/library/reanalyze":
                b = self.body_json(); ch = safe_ch(b.get("ch")); items = lib_load(ch)
                for it in items:
                    if not b.get("id") or it["id"] == b.get("id"):
                        it["analyzed"] = False
                lib_save(ch, items)
                return self.send_json({"ok": True})
            if u.path == "/api/library/from_ep":
                ep = safe_ep(self.body_json().get("ep")); ch = safe_ch(ep.split("_")[0]); d = lib_dir(ch)
                have = {i["id"] for i in lib_load(ch)}
                src = load_meta(ep).get("clip_source", {})
                cdir = ep_dir(ep, "clips"); added = 0
                for f in sorted(os.listdir(cdir)):
                    stem, ext = os.path.splitext(f)
                    if ext.lower() not in VIDEO_EXT or shot_id(stem) in src or stem in have:
                        continue
                    shutil.copy(os.path.join(cdir, f), os.path.join(d, stem + ext.lower())); added += 1
                lib_save(ch, lib_load(ch))
                return self.send_json({"ok": True, "added": added})
            if u.path == "/api/library/import_upload":
                ch = safe_ch(q.get("ch")); stem, ext = lib_clean_name(q.get("name"))
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > 2_000_000_000:
                    raise ValueError("حجم الفيديو غلط")
                dst = os.path.join(imports_dir(ch), stem + ext)
                with open(dst + ".part", "wb") as f:
                    left = n
                    while left > 0:
                        chunk = self.rfile.read(min(1 << 20, left))
                        if not chunk:
                            break
                        f.write(chunk); left -= len(chunk)
                os.replace(dst + ".part", dst)
                return self.send_json({"ok": True, "name": stem + ext})
            if u.path == "/api/library/import":
                b = self.body_json(); ch = safe_ch(b.get("ch"))
                old = JOBS.get(LAST_AUTO.get(ch, ""))
                if old and not old["done"]:
                    return self.send_json({"job": old["id"], "already": True})
                jid = start_job("import", job_import, ch, b.get("name"))
                LAST_AUTO[ch] = jid
                return self.send_json({"job": jid})
            if u.path == "/api/auto":
                b = self.body_json()
                ep = safe_ep(b["ep"]) if b.get("ep") else None
                ch = safe_ch(ep.split("_")[0] if ep else b.get("ch"))
                old = JOBS.get(LAST_AUTO.get(ch, ""))
                if old and not old["done"]:
                    return self.send_json({"job": old["id"], "already": True})
                jid = start_job("auto", job_auto, ch, ep)
                LAST_AUTO[ch] = jid
                return self.send_json({"job": jid})
            if u.path == "/api/library/open":
                folder = lib_dir(self.body_json().get("ch"))
                if hasattr(os, "startfile"):
                    os.startfile(folder)
                return self.send_json({"ok": True, "folder": folder})
            if u.path == "/api/kaggle/start":
                return self.send_json({"job": start_job("kaggle", job_kaggle_start, self.body_json()["ep"])})
            if u.path == "/api/kaggle/download":
                return self.send_json({"job": start_job("download", job_kaggle_download, self.body_json()["ep"])})
            if u.path == "/api/open":
                folder = os.path.join(PROJECTS, safe_ep(self.body_json()["ep"]))
                if hasattr(os, "startfile"):
                    os.startfile(folder)
                return self.send_json({"ok": True, "folder": folder})
            self.send_json({"error": "مش موجود"}, 404)
        except Exception as e:
            self.send_json({"error": str(e)}, 400)

    def send_file(self, path):
        if not os.path.isfile(path):
            return self.send_json({"error": "الملف مش موجود"}, 404)
        size = os.path.getsize(path)
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if path.endswith(".html"):
            ctype = "text/html; charset=utf-8"
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            start = int(a) if a else max(0, size - int(b))
            end = int(b) if (a and b) else size - 1
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(start); left = end - start + 1
            while left > 0:
                chunk = f.read(min(1 << 20, left))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    return
                left -= len(chunk)


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    url = f"http://127.0.0.1:{PORT}/"
    print("صدى ستوديو شغّال على", url)
    print("سيب الشباك ده مفتوح طول ما إنت شغّال. اقفله لما تخلص.")
    if not os.environ.get("SADA_NO_BROWSER"):
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass

if __name__ == "__main__":
    main()
