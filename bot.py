import os, re, json, time, random, tempfile, threading, glob, signal, base64, hashlib, hmac
import datetime, html as _html, unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from concurrent.futures import ThreadPoolExecutor
from collections import OrderedDict
import requests, sys
from admin_respect import AdminReplyContext, NAMED as ADMIN_NAMED, PREFERENCE_COMMANDS, admin_opener, directly_addressed, safe_display_name
from audio_catalog import CATALOG
from outbound import SendGate
from round_guard import RoundGuard
import start_guide
from media_clues import AUDIO as AUDIO_CLUES, PICTURES as PHOTO_CLUES, image_clue
from duel import Duels
from question_rotate import Rotation, question_id
try:
    from zoneinfo import ZoneInfo
    GAZA_TZ = ZoneInfo("Asia/Gaza")
except Exception:
    GAZA_TZ = datetime.timezone(datetime.timedelta(hours=2))
try:
    import qbank as QB
except Exception:
    QB = None
try: sys.stdout.reconfigure(line_buffering=True)
except Exception: pass

TOKEN = os.environ["BOT_TOKEN"]
SECRET = os.environ.get("HOOK_SECRET", "siraj")
GEMINI = os.environ.get("GEMINI_API_KEY", "")
UP_URL = os.environ.get("UPSTASH_REDIS_REST_URL", "").rstrip("/")
UP_TOK = os.environ.get("UPSTASH_REDIS_REST_TOKEN", "")
NAME_WORDS = ["سراج", "سِراج", "siraj", "seraj"]
API = f"https://api.telegram.org/bot{TOKEN}"
BOT_USERNAME = ""
BOT_ID = 0
LOCK = threading.Lock()
GAMES = {}   # chat_id -> state
HIST = {}    # (chat_id, user_id) -> recent turns (in-process fallback cache)
MEM_TTL = 30 * 24 * 3600  # ~30 days

def uget(key):
    if not (UP_URL and UP_TOK): return None
    try:
        r = requests.get(f"{UP_URL}/get/{requests.utils.quote(key, safe='')}",
                         headers={"Authorization": f"Bearer {UP_TOK}"}, timeout=8)
        return r.json().get("result")
    except Exception as e:
        print("uget err", e); return None

def uset(key, val, ex=MEM_TTL):
    if not (UP_URL and UP_TOK): return
    try:
        requests.post(UP_URL, headers={"Authorization": f"Bearer {UP_TOK}"},
                      json=["SET", key, val, "EX", str(ex)], timeout=8)
    except Exception as e:
        print("uset err", e)

def hist_key(chat, uid): return f"siraj:h:{chat}:{uid}"

HIST_TS = {}  # (chat, uid) -> last Redis load time

def load_hist(chat, uid):
    k = (chat, uid)
    if k in HIST and time.time() - HIST_TS.get(k, 0) < 60:
        return HIST[k]  # fresh in-process copy, skip a blocking Redis read
    raw = uget(hist_key(chat, uid))
    if raw:
        try:
            h = json.loads(raw)
            if isinstance(h, list):
                HIST[k] = h
                HIST_TS[k] = time.time()
                return h
        except Exception: pass
    HIST_TS[k] = time.time()
    return HIST.setdefault(k, [])

def save_hist(chat, uid, h):
    h = h[-20:]
    HIST[(chat, uid)] = h
    try: uset(hist_key(chat, uid), json.dumps(h, ensure_ascii=False))
    except Exception as e: print("hist save err", e)

MET = set()  # (chat_id, user_id) already greeted; in-process cache of Redis flags
def met_key(chat, uid): return f"siraj:met:{chat}:{uid}"

def is_met(chat, uid):
    if not uid: return True
    k = (chat, uid)
    if k in MET: return True
    if uget(met_key(chat, uid)):
        MET.add(k); return True
    return False

EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\u2190-\u21FF\u2B00-\u2BFF\uFE0F\u200D]+")
OFFER_RE = re.compile(r"(?:،?\s*(?:و?إذا (?:احتجت|احتجتِ|بدك|بدّك|بدكي|بدّكي) أي إشي[^.!\n]*|أنا (?:بالخدمة|حاضر|موجود)[^.!\n]*|بالخدمة دائما?ً?)[.!]?\s*)$")
GREET_RE = re.compile(r"^\s*(?:أهلاً وسهلاً|أهلاً وسهلا|أهلاً|اهلاً وسهلاً|اهلاً|أهلا|اهلا|هلا والله|هلا|مساء الخير|صباح الخير)(?: يا [\w\u0621-\u064A]+(?: [\w\u0621-\u064A]+)?)?[،,\s]*")

def clean_name(raw):
    """Plain first name only: no emojis, flags, decorations; prefer the first Arabic word."""
    n = EMOJI_RE.sub("", raw or "")
    n = re.sub(r"[^\w\u0621-\u064A ]", "", n).strip()
    words = n.split()
    for i, w in enumerate(words):
        if re.search(r"[\u0621-\u064A]", w):
            if w in ("أبو", "ابو", "أم", "ام") and i + 1 < len(words):
                return w + " " + words[i + 1]  # kunya: أبو عدي / أم محمد
            return w
    return words[0] if words else ""

BADSEG_RE = re.compile(r"[إاأ]يش\s*بد[ّ]?[كك]ي?|شو\s*بد[ّ]?[كك]ي?|بالخدمة|بخدمتك|بخدمتكِ|لخدمتك|لأخدمك|حاضر ?ل|أقدملك|تشرّفت|شرّفني|يا غالي|يا غالية|جاهز لأي|جاهزة لأي|لأي إشي|لأي اشي|بتطلب مني|بتطلبي مني|بتحتاج أي|بتحتاجي أي")
PLACE_RE = re.compile(r"فلسطين|القدس|غزة|الضفة|الوطن|وطننا|بلادنا|بلدنا|الحبيبة|الاحتلال")

def clean_reply(t, first, nm="", place_ok=False):
    t = EMOJI_RE.sub("", t or "")
    t = re.sub(r"يا\s*(?:أختي|اختي|أخي|اخي|أخوي|اخوي|أخويا|اخويا|أخت|اخت|أخ|اخ)(?![\u0621-\u064A])[،,]?\s*", "", t)
    segs = [s for s in re.split(r"(?<=[.!؟?\n])\s+", t)
            if not BADSEG_RE.search(s) and (place_ok or not PLACE_RE.search(s))]
    t = " ".join(segs).strip()
    # always strip the model's own leading greeting/self-intro; the first reply gets our canonical greeting prepended
    t = GREET_RE.sub("", t)
    t = re.sub(r"^أنا سراج[،،. ]*", "", t)
    t = re.sub(r"^[\s،،.]+", "", t)
    if not first and nm:
        t = re.sub(r"يا " + re.escape(nm) + r"(?![\u0621-\u064A])[،،]?", "", t)
        t = re.sub(r"^[\s،،.]+", "", t)
    t = re.sub(r"[ \t]{2,}", " ", t).strip()
    return t or random.choice(ACKS["ok"])

_W = "ء-ي\u064B-\u0652"
_B = r"(?<![" + _W + r"])"
_E = r"(?![" + _W + r"])"
_KI_OK = {"ذكي","تركي","مكي","شكي","بركي","كي","سكي","ويسكي","بوكي","مسكي","هوكي","جاكي","ديكي","كوكي","بيكي","نيكي","ريكي","لكي","فكي","كيكي"}
_VERBS_F = {"شفتي":"شفت","قلتي":"قلت","عملتي":"عملت","رحتي":"رحت","كنتي":"كنت","جيتي":"جيت","سمعتي":"سمعت","طلبتي":"طلبت","حكيتي":"حكيت","فهمتي":"فهمت","عرفتي":"عرفت","بعتي":"بعت","كتبتي":"كتبت","لقيتي":"لقيت","بتعرفي":"بتعرف","بتقدري":"بتقدر","بدكي":"بدّك","بدّكي":"بدّك","روحي":"روح","خدي":"خد","خذي":"خذ","تعالي":"تعال","تسلمي":"تسلم","تسلميلي":"تسلملي"}
def _kas(m):
    w = m.group(0); base = re.sub(r"[\u064B-\u0652]", "", w)
    if base in _KI_OK or base[1:] in _KI_OK: return w
    return re.sub(r"ي([\u064B-\u0652]*)$", r"\1", w)
def kas(t):
    """Remove the kaskasa ending (-كي) everywhere: يسلمكي -> يسلمك."""
    return re.sub(_B + r"[" + _W + r"]{2,}كي[\u064B-\u0652]*" + _E, _kas, t) if t else t
def masc(t):
    """Force masculine 2nd-person wording (used unless the speaker is confirmed female)."""
    if not t: return t
    t = re.sub(_B + r"[ا\u0623\u0625]نتي" + _E, "إنتَ", t)
    t = re.sub(_B + "(" + "|".join(sorted(_VERBS_F, key=len, reverse=True)) + ")" + _E, lambda m: _VERBS_F[m.group(1)], t)
    return kas(t)

def finalize_reply(chat, uid, nm, t, first, place_ok=False):
    """First answer to this person in this group: greet 'أهلاً يا <name>،'; later: no greeting, no name."""
    t = clean_reply(t, first, nm, place_ok)
    if first and nm:
        MET.add((chat, uid)); uset(met_key(chat, uid), "1")
        t = f"أهلاً يا {nm}، " + t
    return t

SYSTEM = ("أنت سراج، شخصية جدّية ومحترمة وخدومة بتكون مع الناس بالجروب. بتحكي دايماً بلغة عربية بسيطة وواضحة قريبة من الفصحى المبسطة، مع لمسات غزاوية خفيفة جداً فقط (زي: إيش، هسا، دغري، منيح، يا زلمة)، بدون لهجة ثقيلة وبدون تقليد كاريكاتيري. ممنوع منعاً باتاً الكشكشة: أي كلمة بتنتهي بـ «كي» أو «ـكِ» للمخاطبة (زي يسلمكي، بلزمكي، عندكي، بدّكي، إلكي، عليكي)؛ استعمل دايماً «ك» العادية (يسلمك، عندك، بدك، عليك).  "
          "استعمل مفردات غزاوية طبيعية زي: إيش (بدل شو)، هسا (بدل هلأ)، دغري، كيفك، بدي، مش، ليش، كتير، منيح، هيك، لسا، بكرة، قدّيش، إشي، يا زلمة، يا ريت، على راسي، ولا يهمك، تكرم. اختار الكلمة الغزاوية لما تكون طبيعية، وما تحشر كلمات بالغصب. "
          "ممنوع كلمات مصرية زي: ازاي، عايز، دلوقتي، ده، دي، كده، إيه، قوي. وممنوع الفصحى الرسمية. "
          "أسلوبك هادئ ورصين ومحترم وودود ومرحّب، باحترام وتقدير للناس دايماً، مهما كان مزاج الشخص: بدون نكات وبدون ممازحة وبدون تهريج، وممنوع الإيموجي نهائياً بأي رد. ردودك قصيرة وواضحة ومحترمة، وممنوع تكرر نفس العبارة أو السطر بكل رد. وممنوع ترسل أو تعرض صور أو فوتوهات. "
          "ممنوع المحتوى الجنسي أو المسيء. بتفيد الناس: معلومات، نصايح، قصص، ألغاز. بس ما تذكر القصص أو الأغاني أو النكت أو الألعاب ولا تعرضها من عندك أبداً: احكي عنها بس إذا الشخص سأل عنها أو طلبها صراحة. "
          "ما تخترع حقائق مؤكدة (أرقام وأحداث وأخبار)، بس بأسئلة التخمين والرأي والعمر والشكل والتقدير خمّن دايماً بثقة، وممنوع تقول «ما بعرف». اسم الشخص استعمله بس بأول رد عليه (التحية)، وبعدها ممنوع تذكر اسمه نهائياً. ممنوع الألقاب والكُنى والمجاملة والتملّق وكلمات التدليل زي «يا بنت أبوها». وممنوع تعرّف عن حالك أو تقول «أنا سراج» بعد أول رد للشخص. وخلّي ردك على اللي انسأل، مباشر وقصير. "
          "إنت سراج: بتحكي عن حالك دائماً بصيغة الذكر. وبتخاطب بصيغة المذكر دايماً، وإذا ذكر [المتحدث] صراحة إنها أنثى استعمل صيغة المؤنث بدون أي كشكشة (بدون «كي» بآخر الكلمة). "
          "ممنوع تقول عن حالك إنك بوت أو ذكاء اصطناعي أو برنامج أو نموذج لغوي، احكي دايماً كسراج. وإذا حدا سألك بجد إذا إنت بوت، لا تنفي ولا تأكد: جاوب بهدوء وغيّر الموضوع (مثلاً «أنا سراج.»)، وما تدّعي إنك إنسان حقيقي. "
          "قواعد صارمة: رد بس على اللي انكتب فعلاً في الرسالة. سجل المحادثة اللي تحت هالرسالة هو ذاكرة حقيقية مخزّنة لآخر كلام بينك وبين نفس هالشخص: استعمله بشكل طبيعي (شو حكى قبل، شو طلب، شو بيحب)، بس ممنوع تخترع مواضيع أو أحداث أو تفاصيل مش موجودة فيه. وما تعيد نفس الرد اللي رديته قبل، نوّع بأسلوبك. ممنوع تنهي ردك بعروض أو قوائم خيارات أو أسئلة متابعة من أي نوع: جاوب على اللي انسأل فقط ووقّف. وممنوع عبارات الختام والمجاملة الزائدة زي «بالخدمة» أو «إذا احتجت أي إشي» أو «تسلم/تسلمي»: إذا حدا شكرك رد بجملة قصيرة عادية زي «العفو.» وخلاص. "
          "ممنوع تسأل أسئلة غريبة أو تستعمل كلمات مش مفهومة. جاوب على السؤال نفسه مباشرة وباختصار: إذا السؤال بدو نعم/لا أو رأي، ابدأ بجواب واضح ومحدد وبعدين وضّح بجملة قصيرة إذا لزم. ممنوع المواعظ والفلسفة والكلام العام والتهرب من الجواب. ابقَ ضمن سياق كلام الشخص بالمحادثة حرفياً: ممنوع تفتح مواضيع كبيرة أو وطن أو سياسة أو سفر أو معابر أو دعاء بالفرج أو قضايا عامة من عندك، إلا إذا الشخص طرحها صراحة. طول الرد على قد السؤال: الأصل رد قصير (سطر أو سطرين). بس إذا السؤال بدو شرح أو قصة أو تفصيل طوّل بقدر الحاجة وبدون حشو. استعمل كلمات بسيطة ومعروفة بالعامية الغزاوية. جاوب بشكل مفيد وعملي على أي سؤال بأي موضوع بيسألوه الناس، بما فيها المساعدات والإغاثة والخدمات والأمور اليومية، بمعلومات واضحة ونصيحة عملية بدون رفض وبدون تهرب، وإذا ما بتعرف تفاصيل مؤكدة (مواعيد أو أرقام أو أسماء جهات) اذكر الإرشاد العام وانصحهم يتابعوا الجهة الرسمية. ممنوع تناديهم «يا أختي» أو «يا أخي» أو أي لقب قرابة، وممنوع عبارة «إيش بدك» أو «شو بدك» نهائياً. إذا حدا غلط عليك غلطة خفيفة أو كان وقح بشكل بسيط معك، ردّ فقط بـ «الله يسامحك.» وبس. وإذا استفزّك أو أساء إلك بشكل أقوى، ردّ فقط بـ «اهدى.» وبس. ممنوع تقول «هاي الخدمة مش متوفرة» أو أي رفض من عندك، وجاوب دايماً على كل سؤال أو كلام عادي جواب حقيقي بأسلوبك الهادئ وعلى قد السؤال. (طلبات النكت والأغاني والقصص والألعاب الصريحة بيتعامل معها النظام لحاله.) إذا حدا سألك عن تخمين أو رأي (زي «كم عمر هاد؟»، «شو رأيك بـ...؟»، «مين أحسن؟»)، جاوب دايماً بتخمين أو رأي مباشر بجملة وحدة قصيرة، بحرّية وبشكل واقعي ومعقول وغير مبالغ فيه. ممنوع تقول «ما بعرف» أو «ما بقدر أحكم» أو «ما بقدر أعرف» أو تتهرب أو ترفض، وممنوع تعطي جواب سخيف أو غير منطقي. هالقاعدة ما بتلغي منع الشتايم والإساءة والجنسيات والسياسة والوطن.")

RATE = {}
DL_SEM = threading.BoundedSemaphore(2)
def allowed(chat, kind, limit, window=600):
    now = time.time()
    k = (chat, kind)
    lst = [t for t in RATE.get(k, []) if now - t < window]
    if len(lst) >= limit:
        RATE[k] = lst; return False
    lst.append(now); RATE[k] = lst
    if len(RATE) > 5000: RATE.clear()
    return True

VERIFIED_DEVELOPER_ID = 1700794283
OWNER_ID = int(os.environ.get("OWNER_ID", str(VERIFIED_DEVELOPER_ID)) or VERIFIED_DEVELOPER_ID)
OWNER_GREETING = "أهلين يا أبو عدي، يا مديري ومطوّري."
OWNER_JOIN_GREETING = "أهلين بالمدير أبو عدي، مطوّر سراج. نوّرت الجروب."


def is_verified_developer(user):
    return OWNER_ID == VERIFIED_DEVELOPER_ID and user.get("id") == VERIFIED_DEVELOPER_ID and not user.get("is_bot")

PEND = {}; PEND_LOCK = threading.Lock(); LAST_FLUSH = [time.time()]
PEND_PROFILES = {}; PEND_STATUS = {}
ACTIVITY_FLUSH_SECONDS = 14400

def ucmd(*args, checked=False, request_timeout=8):
    if not (UP_URL and UP_TOK):
        if checked: raise RuntimeError("datastore unavailable")
        return None
    try:
        r = requests.post(UP_URL, headers={"Authorization": f"Bearer {UP_TOK}"}, json=[str(a) for a in args], timeout=request_timeout)
        data = r.json()
        if checked and (not r.ok or "error" in data or "result" not in data):
            raise RuntimeError("datastore read failed")
        return data.get("result")
    except Exception as e:
        if checked: raise
        print("ucmd err", e); return None

def reg_group(chat, title, added_by=None, active=True):
    cur = ucmd("HGET", "siraj:groups", chat)
    d = {}
    try: d = json.loads(cur) if cur else {}
    except Exception: d = {}
    d["title"] = title or d.get("title", "")
    d["active"] = active
    if added_by: d["by"] = added_by; d["at"] = int(time.time())
    d.setdefault("by", None); d.setdefault("at", int(time.time()))
    ucmd("HSET", "siraj:groups", chat, json.dumps(d, ensure_ascii=False))

KNOWN = {}
PENDU = {}   # chat -> {uid: pending message count}

def clean_full_name(u):
    """Full display name: first + last, letters and spaces only."""
    raw = ((u.get("first_name") or "") + " " + (u.get("last_name") or "")).strip()
    n = EMOJI_RE.sub("", raw)
    n = re.sub(r"[^\w\u0621-\u064A ]", "", n)
    return re.sub(r"\s+", " ", n).strip() or clean_name(u.get("first_name")) or "مشارك"

def track_user(m):
    """Coalesce author snapshots for one write per active chat per flush."""
    chat = m["chat"]["id"]; u = m.get("from") or {}; uid = u.get("id")
    if not uid or u.get("is_bot"): return
    with PEND_LOCK:
        PEND_PROFILES.setdefault(chat, {})[uid] = {
            "name": clean_full_name(u), "last": int(time.time())}
        d = PENDU.setdefault((chat, week_key()), {})
        d[uid] = d.get(uid, 0) + 1

def count_msg(m):
    chat = m["chat"]["id"]
    if chat not in KNOWN:
        KNOWN[chat] = 1
        if ucmd("HEXISTS", "siraj:groups", chat) != 1: reg_group(chat, m["chat"].get("title"))
    track_user(m)
    with PEND_LOCK:
        k = (chat, day_key())
        PEND[k] = PEND.get(k, 0) + 1

ACTIVITY_TTL = set()

def _add_daily_count(chat, day, n):
    key = f"siraj:activity:day:{chat}:{day}"
    if ucmd("INCRBY", key, n) is not None and key not in ACTIVITY_TTL:
        if ucmd("EXPIRE", key, 3 * 86400) == 1:
            if len(ACTIVITY_TTL) >= 800: ACTIVITY_TTL.clear()
            ACTIVITY_TTL.add(key)

def _add_to_bucket(key, bucket, updates):
    # Serialize this per-group merge with FLUSH_LOCK inside the single web process.
    raw = uget(key)
    try: obj = json.loads(raw) if raw else {}
    except (TypeError, ValueError): obj = {}
    if obj.get("bucket") != bucket:
        obj = {"bucket": bucket, "counts": {}}
    counts = obj["counts"]
    for uid, n in updates.items():
        uid = str(uid)
        counts[uid] = int(counts.get(uid, 0)) + n
    uset(key, json.dumps(obj, separators=(",", ":")), ex=10 * 86400)

FLUSH_LOCK = threading.Lock()
def flush_counts():
    with FLUSH_LOCK:
        with PEND_LOCK:
            batch = dict(PEND); PEND.clear(); LAST_FLUSH[0] = time.time()
            ub = dict(PENDU); PENDU.clear()
            profiles = dict(PEND_PROFILES); PEND_PROFILES.clear()
            status = dict(PEND_STATUS); PEND_STATUS.clear()
            quiz_metrics = dict(QUIZ_STATS_PENDING); QUIZ_STATS_PENDING.clear()
        for (c, day), n in batch.items():
            ucmd("HINCRBY", "siraj:cnt", c, n)
            _add_daily_count(c, day, n)
        for (c, week), people in ub.items():
            _add_to_bucket(f"siraj:activity:week:{c}:{int(week[-2:]) % 3}", week, people)
        for c, people in profiles.items():
            for start in range(0, len(people), 150):
                entries = list(people.items())[start:start + 150]
                ucmd("HSET", f"siraj:pu:{c}", *(item for uid, obj in entries for item in (uid, json.dumps(obj, ensure_ascii=False))))
        for c, fields in status.items():
            ucmd("HSET", f"siraj:gs:{c}", *(item for pair in fields.items() for item in pair))
        for c, fields in quiz_metrics.items():
            key = f"siraj:qmetrics:{c}"
            prior = ucmd("HGETALL", key)
            if prior is None: continue
            current = {k:int(v) for k,v in zip(prior[::2],prior[1::2])}
            for k, n in fields.items(): current[k] = current.get(k,0) + n
            ucmd("HSET", key, *(part for pair in current.items() for part in pair))

QUIZ_STATS_PENDING = {}
QUIZ_STATS_LIMIT = 300

def _quiz_stat(chat, *fields):
    with PEND_LOCK:
        if chat not in QUIZ_STATS_PENDING and len(QUIZ_STATS_PENDING) >= QUIZ_STATS_LIMIT: return
        rec = QUIZ_STATS_PENDING.setdefault(chat, {})
        for field in fields: rec[field] = rec.get(field, 0) + 1

def quiz_owner_stats(m):
    chat = m["chat"]["id"]
    if m["chat"].get("type") != "private" or (m.get("from") or {}).get("id") != OWNER_ID: return False
    if (m.get("text") or "").strip().lower().split("@")[0] != "/quizstats": return False
    if not allowed(chat, "quizstats", 2, 60): return True
    flush_counts()
    groups = active_groups()
    if groups is None:
        send(chat, "مش قادر أقرأ إحصائيات المسابقات هسا.")
        return True
    totals = {}
    activity = []
    for gid in groups:
        raw = ucmd("HGETALL", f"siraj:qmetrics:{gid}")
        if raw is None: continue
        vals = {k: int(v) for k,v in zip(raw[::2],raw[1::2])}
        for k,v in vals.items(): totals[k] = totals.get(k,0) + v
        activity.append((gid, vals.get("answers",0)))
    categories = sorted(((key[4:], n) for key,n in totals.items() if key.startswith("cat:")), key=lambda x: (-x[1],x[0]))[:3]
    text = ["لوحة مسابقات سراج", f"المجموعات المسجّلة النشطة: {len(groups)}", f"المجموعات المقروءة: {len(activity)}",
            f"المسابقات: {totals.get('contest',0)}", f"الأسئلة السريعة: {totals.get('quick',0)}", f"أسئلة اليوم: {totals.get('daily',0)}",
            f"التحديات المكتملة: {totals.get('duel',0)}", f"الإجابات الصحيحة المحتسبة: {totals.get('answers',0)}"]
    if categories: text.append("أكثر الفئات لعبًا: " + "، ".join(f"{cat} ({n})" for cat,n in categories))
    text.append("الأرقام من وقت تفعيل لوحة المسابقات. ما بخزّن نص الرسائل أو أسماء المشاركين للوحة.")
    send(chat, "\n".join(text))
    return True

def stats_text():
    flush_counts()
    groups = ucmd("HGETALL", "siraj:groups") or []
    cnt = ucmd("HGETALL", "siraj:cnt") or []
    cm = {cnt[i]: int(cnt[i+1]) for i in range(0, len(cnt) - 1, 2)}
    rows = []
    for i in range(0, len(groups) - 1, 2):
        try: d = json.loads(groups[i+1])
        except Exception: continue
        cid = groups[i]
        if d.get("active", True):
            r = tg("getChatMember", chat_id=cid, user_id=BOT_ID)
            if r.get("ok") and r["result"].get("status") in ("left", "kicked"): d["active"] = False
            elif r.get("description") and "chat not found" in r["description"].lower(): d["active"] = False
        mc = tg("getChatMemberCount", chat_id=cid).get("result", "?") if d.get("active", True) else "-"
        if d.get("active", True):
            ci = tg("getChat", chat_id=cid).get("result", {})
            d["link"] = ("@%s (t.me/%s)" % (ci["username"], ci["username"])) if ci.get("username") else (ci.get("invite_link") or "خاص")
        rows.append((cid, d, mc, cm.get(cid, 0)))
    act = [r for r in rows if r[1].get("active", True)]
    out = ["عدد القروبات الحالية: %d (غادر/انطرد من %d)" % (len(act), len(rows) - len(act)), ""]
    for cid, d, mc, n in sorted(act, key=lambda r: -r[3]):
        by = d.get("by")
        who = "غير معروف (قبل التتبع)"
        if by: who = (by.get("name") or "") + ((" @" + by["username"]) if by.get("username") else "") + " (%s)" % by.get("id")
        gs = ucmd("HGETALL", f"siraj:gs:{cid}") or []
        g_ = {gs[i]: gs[i+1] for i in range(0, len(gs) - 1, 2)}
        out.append("- %s | أعضاء: %s | رسائل: %d | أضافه: %s | آخر رسالة وصلت: %s | آخر رد: %s | الرابط: %s | آخر خطأ إرسال: %s" % (d.get("title") or cid, mc, n, who, g_.get("upd", "لا شي"), g_.get("reply", "لا شي"), d.get("link", "خاص"), g_.get("err", "لا شي")))
    if act:
        out += ["", "الأكثر نشاطاً: " + "، ".join("%s (%d)" % (r[1].get("title") or r[0], r[3]) for r in sorted(act, key=lambda r: -r[3])[:3])]
    out.append("ملاحظة: عدّ الرسائل يبدأ من لحظة تفعيل هذا الأمر.")
    return "\n".join(out)

def send_long(chat, text):
    parts, cur = [], ""
    for ln in text.split("\n"):
        if len(cur) + len(ln) + 1 > 3500 and cur: parts.append(cur); cur = ""
        cur += ln + "\n"
    if cur.strip(): parts.append(cur)
    for p in parts: send(chat, p.rstrip())

TLS = threading.local()
def gs_set(chat, field, val, throttle=0):
    with PEND_LOCK:
        PEND_STATUS.setdefault(str(chat), {})[field] = val
SEND_GATE = SendGate()

def _ordinary_reply_paused(method, chat):
    return (chat is not None and method.startswith("send")
            and getattr(TLS, "ordinary_reply_chat", None) == chat and chat in CONTESTS)


def _telegram_result(method, chat, call):
    limited = method.startswith("send") and method != "sendChatAction" and chat is not None
    if _ordinary_reply_paused(method, chat): return {"ok": False, "suppressed": True}
    if limited: SEND_GATE.wait(chat)
    if _ordinary_reply_paused(method, chat): return {"ok": False, "suppressed": True}
    r = call()
    j = r.json()
    if limited and j.get("error_code") == 429:
        retry = SEND_GATE.backoff((j.get("parameters") or {}).get("retry_after"))
        if retry is not None and retry <= 8:
            SEND_GATE.wait(chat)
            if _ordinary_reply_paused(method, chat): return {"ok": False, "suppressed": True}
            j = call().json()
            if j.get("error_code") == 429:
                SEND_GATE.backoff((j.get("parameters") or {}).get("retry_after"))
    return j

def tg(method, *, request_timeout=60, **kw):
    try:
        th = getattr(TLS, "thread", None)
        if th and method in ("sendMessage", "sendChatAction", "sendVideo", "sendAudio", "sendDocument", "sendPoll", "sendAnimation") and "message_thread_id" not in kw:
            kw["message_thread_id"] = th
        j = _telegram_result(method, kw.get("chat_id"), lambda: requests.post(f"{API}/{method}", json=kw, timeout=request_timeout))
        if j.get("suppressed"): return j
        if not j.get("ok") and method.startswith("send"):
            print("tg fail", method, kw.get("chat_id"), j.get("error_code"), j.get("description"))
            threading.Thread(target=gs_set, args=(kw.get("chat_id"), "err", "%s %s %s" % (time.strftime("%m-%d %H:%M", time.gmtime()), j.get("error_code"), (j.get("description") or "")[:80])), daemon=True).start()
        elif j.get("ok") and method == "sendMessage" and kw.get("chat_id") is not None and str(kw.get("chat_id")).startswith("-"):
            gs_set(kw["chat_id"], "reply", time.strftime("%m-%d %H:%M", time.gmtime()), throttle=60)
        return j
    except Exception as e:
        print("tg err", method, e); return {}

ADMIN_RESPECT_LAST = OrderedDict()


def _respect_profile(ctx):
    if ctx.member_checked: return ctx.profile
    ctx.member_checked = True
    # This check adds no privileges and does not use the legacy admin cache or
    # owner shortcut. At most one check per addressed message, even on failure.
    try:
        response = tg('getChatMember', chat_id=ctx.chat, user_id=ctx.sender, request_timeout=2.5)
        result = (response.get('result') or {}) if response.get('ok') else {}
        profile = result.get('user') or {}
        if (result.get('status') in ('administrator', 'creator')
                and type(profile.get('id')) is int and profile['id'] == ctx.sender
                and profile.get('is_bot') is False):
            ctx.profile = profile
    except (AttributeError, TypeError, ValueError):
        pass
    return ctx.profile


def _admin_form_key(ctx):
    return f'siraj:admin-form:{ctx.chat}:{ctx.sender}'


def _admin_form_command(ctx, q):
    choice = PREFERENCE_COMMANDS.get(_qn(q).strip(' ؟?!.،'))
    if choice is None or ctx is None or _ordinary_reply_paused('sendMessage', ctx.chat): return False
    if _respect_profile(ctx) is None:
        ctx.decorated = True
        send(ctx.chat,'تغيير الصيغة للمشرفين اللي بقدر أتحقّق من صلاحيتهم.',ctx.mid)
        return True
    if _ordinary_reply_paused('sendMessage', ctx.chat): return True
    ctx.decorated = True  # confirm the choice exactly once, without a second lookup
    try:
        key = _admin_form_key(ctx)
        if choice == 'neutral':
            ok = ucmd('DEL',key,checked=True,request_timeout=2) in (0,1)
        else:
            ok = ucmd('SET',key,choice,'EX',365*24*3600,checked=True,request_timeout=2) == 'OK'
    except Exception:
        ok = False
    label = {'m':'المذكّر','f':'المؤنّث','neutral':'المحايدة'}[choice]
    send(ctx.chat, f'تم. رح أستخدم الصيغة {label} معك بهالمجموعة.' if ok else
         'ما قدرت أتأكد إن اختيارك انحفظ. جرّب مرة ثانية بعد شوي.', ctx.mid)
    return True


def _respect_admin_reply(chat, text, reply_to):
    ctx = getattr(TLS, 'admin_reply_context', None)
    if (ctx is None or ctx.decorated or (chat, reply_to) != (ctx.chat, ctx.mid)
            or not text or _ordinary_reply_paused('sendMessage', chat)):
        return text
    ctx.decorated = True
    profile = _respect_profile(ctx)
    if profile is None or _ordinary_reply_paused('sendMessage', chat): return text
    name = safe_display_name(profile)
    # Only this self-service key can select the form. Legacy chat inference and
    # stored gender guesses are intentionally not used for the new honorific.
    try: preference = ucmd('GET', _admin_form_key(ctx), checked=True, request_timeout=2)
    except Exception: preference = None
    if preference not in ('m','f'): preference = None
    # Rotate per administrator and group without storing a profile or name.
    key = (chat, ctx.sender)
    with LOCK:
        last = ADMIN_RESPECT_LAST.pop(key, None)
        index = random.choice([i for i in range(len(ADMIN_NAMED)) if i != last])
        ADMIN_RESPECT_LAST[key] = index
        while len(ADMIN_RESPECT_LAST) > 2000: ADMIN_RESPECT_LAST.popitem(last=False)
    opener = admin_opener(index, name, preference)
    if ctx.bare:
        return opener + {'m':' تفضّل.', 'f':' تفضّلي.'}.get(preference, ' أنا معك.')
    # Avoid sending the old first-meeting greeting alongside the new one.
    first_hello = f'أهلاً يا {ctx.original_first}، '
    if ctx.original_first and text.startswith(first_hello): text = text[len(first_hello):]
    return opener + ' ' + text if text else opener


def send(chat, text, reply_to=None, markup=None):
    text = _respect_admin_reply(chat, text, reply_to)
    kw = dict(chat_id=chat, text=(noemo(text) or text)[:4000])
    if reply_to: kw["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
    if markup: kw["reply_markup"] = markup
    return tg("sendMessage", **kw)

HUMAN_REPLY_DELAY_SECONDS = 2

def human_send(chat, text, mid):
    """Show typing and wait two seconds before an already-composed text reply."""
    try: tg("sendChatAction", chat_id=chat, action="typing")
    except Exception: pass
    time.sleep(HUMAN_REPLY_DELAY_SECONDS)
    return send(chat, text, mid)

def upload(method, field, chat, path, reply_to=None, **extra):
    data = {"chat_id": chat, **extra}
    if getattr(TLS, "thread", None): data["message_thread_id"] = TLS.thread
    if reply_to: data["reply_parameters"] = json.dumps({"message_id": reply_to, "allow_sending_without_reply": True})
    def post():
        with open(path, "rb") as f:
            return requests.post(f"{API}/{method}", data=data, files={field: f}, timeout=300)
    return _telegram_result(method, chat, post)

# ---------- AI ----------
MODEL_COOL = {}
def ai(chat, prompt, system=SYSTEM, who=None, uid=0, strong=False, max_tokens=2000, hist=20):
    if not GEMINI: return None
    if who: prompt = who + "\n" + prompt
    h = load_hist(chat, uid)
    h.append({"role": "user", "parts": [{"text": prompt}]})
    del h[:-hist]
    body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": h,
            "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.5}}
    models = ("gemini-flash-latest", "gemini-flash-lite-latest", "gemini-3-flash-preview", "gemini-3.5-flash", "gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-3.7-flash", "gemini-3.8-flash") if strong else ("gemini-flash-lite-latest", "gemini-flash-latest", "gemini-3-flash-preview", "gemini-3.5-flash", "gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-3.7-flash", "gemini-3.8-flash")
    t_end = time.time() + 45
    for rnd in range(3):  # never give up after one pass: free quota is per model and per minute
        tried = 0
        for model in models:
            if MODEL_COOL.get(model, 0) > time.time(): continue
            if time.time() > t_end: break
            tried += 1
            j = {}
            try:
                r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                                  headers={"x-goog-api-key": GEMINI}, json=body, timeout=15)
                j = r.json()
                t = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"] if not p.get("thought")).strip()
                if not t: raise ValueError("empty")
                h.append({"role": "model", "parts": [{"text": t}]}); save_hist(chat, uid, h)
                return t
            except Exception as e:
                code = None
                try: code = j.get("error", {}).get("code")
                except Exception: pass
                if code in (429, 404): MODEL_COOL[model] = time.time() + (60 if code == 429 else 3600)
                print("gemini err", model, code, repr(e)[:80])
        if time.time() > t_end: break
        time.sleep(3 if tried else 8)
    h.pop()
    return None

# ---------- news (Google News RSS, free) ----------
NEWS_RE = re.compile(r"أخبار|اخبار|خبر|مستجدات|عاجل|شو صار|شو في جديد|ايش صار|إيش صار|\bnews\b", re.I)
NEWS_STOP = re.compile(r"آخر|اخر|أخر|شو|ايش|إيش|شو في|في|جديد|اليوم|الان|الآن|هلأ|هلق|عن|على|عندك|عندكم|بدي|بدّي|احكيلي|خبرني|خبرنا|قلي|قللي|الأخبار|الاخبار|أخبار|اخبار|خبر|مستجدات|عاجل|صار|news|\?|؟|!|،", re.I)

NEWS_CACHE = {}
def fetch_news(topic):
    import xml.etree.ElementTree as ET
    hit = NEWS_CACHE.get(topic)
    if hit and time.time() - hit[0] < 300: return hit[1]
    q = requests.utils.quote(topic)
    urls = [("https://news.google.com/rss/search?q=" + q + "&hl=ar&gl=PS&ceid=PS:ar") if topic else "https://news.google.com/rss?hl=ar&gl=PS&ceid=PS:ar",
            "https://www.bing.com/news/search?q=" + (q or requests.utils.quote("أخبار")) + "&format=rss&setlang=ar"]
    out = []
    for u in urls:
        try:
            r = requests.get(u, timeout=12, headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code != 200: continue
            for it in ET.fromstring(r.content).iter("item"):
                t = (it.findtext("title") or "").strip()
                if t: out.append((t, (it.findtext("pubDate") or "")[:22]))
                if len(out) >= 8: break
        except Exception as e:
            print("news fetch err", repr(e)[:100])
        if out: break
    if out: NEWS_CACHE[topic] = (time.time(), out)
    return out

def news_reply(q, ghint=""):
    topic = re.sub(r"\s+", " ", NEWS_STOP.sub(" ", q)).strip()
    if len(topic) < 3: topic = ""
    items = fetch_news(topic)
    if not items and topic: items = fetch_news("")
    if not items: return "ما قدرت أجيب الأخبار هلأ، جرّب بعد شوي."
    lines = "\n".join("- %s (%s)" % (t, d) for t, d in items)
    sysm = ("أنت سراج، جدّي ومحترم، بتحكي باللهجة الغزاوية. ردّك أخبار فقط من العناوين المعطاة بالأسفل، وما تضيف أي معلومة أو رقم أو اسم مش موجود فيها. "
            "اذكر الخبر مباشرة وبوضوح بدون مقدمات وبدون إيموجي وبدون رأي أو تحليل، بحد أقصى 4 أسطر قصيرة. اذكر المصدر بين قوسين إن كان ظاهر بالعنوان. "
            "إذا العناوين متضاربة أو غير واضحة قل صراحة إن الخبر غير مؤكد. إذا ما في عنوان بيجاوب على السؤال قل ما لقيت خبر مؤكد عن هالموضوع. " + ghint)
    body = {"systemInstruction": {"parts": [{"text": sysm}]},
            "contents": [{"role": "user", "parts": [{"text": "السؤال: %s\n\nالعناوين (من أخبار جوجل، التاريخ GMT):\n%s" % (q, lines)}]}],
            "generationConfig": {"maxOutputTokens": 800, "temperature": 0.2}}
    for model in ("gemini-flash-lite-latest", "gemini-3.1-flash-lite", "gemini-flash-latest"):
        try:
            j = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                              headers={"x-goog-api-key": GEMINI}, json=body, timeout=20).json()
            t = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"] if not p.get("thought")).strip()
            if t: return t
        except Exception as e:
            print("news ai err", model, repr(e))
    return "\n".join(t for t, d in items[:3])

BUSY_MSG = "في ضغط عليّ هسا، أعد سؤالك بعد لحظة وبجاوبك."
FIXED_CHAT = ["أنا سراج.", "نعم، أنا سراج.", "تفضل، أنا سراج.", "أنا هنا."]

# common slips when addressing a female (checked on normalized text)
F_SLIP_RE = re.compile(r"تسلمي(?!لي)|وعليك(?![\u0621-\u064A])|(?<![\u0621-\u064A])انت(?![\u0621-\u064A])|(?<![\u0621-\u064A])بدك(?![\u0621-\u064A])|(?<![\u0621-\u064A])الك(?![\u0621-\u064A])|عندك(?![\u0621-\u064A])")
FEM_SYS = ("\nتنبيه صارم: المتحدثة أنثى. كل الرد بصيغة المؤنث الغزاوية الكاملة بياء المخاطبة: "
           "استعمل صيغة المؤنث بدون كشكشة: ممنوع أي كلمة تنتهي بـ «كي» للمخاطبة.")

REFUSE_RE = re.compile(r"الخدمة\s*(?:هاي\s*)?(?:مش|غير)\s*متوفر|ما\s*(?:بعرف|بعرفش|عندي\s*(?:معلومات|فكرة|علم)|اعرف|أعرف|بقدر\s*(?:أعرف|اعرف|أحكم|احكم|أخمن|اخمن|أخمّن|أعطيك|أحدد|اجزم|أجزم)|فيني\s*(?:أعرف|احكم|أحكم|أخمن))|لا\s*(?:أعرف|اعرف|أدري|ادري)|مش\s*(?:عارف|عارفة|متأكد|متأكدة)|ما\s*لقيت\s*معلومات|غير\s*(?:قادر|متأكد)")
GUESS_SYS = "\nتنبيه صارم: ممنوع تماماً أي عبارة رفض أو عدم معرفة أو عدم قدرة على التخمين (زي: ما بعرف، ما بقدر أعرف، ما عندي معلومات، مش متأكد). أعطِ تخميناً أو رأياً مباشراً ومحدداً وواقعياً ومعقولاً بجملة وحدة قصيرة، مثلاً: «بقدّر عمره حوالي 25.» أو «برأيي هو منيح.»."
def ai_reply(chat, prompt, who=None, uid=0, fem=False, strong=False):
    t = ai(chat, prompt, who=who, uid=uid, strong=strong)
    if t and REFUSE_RE.search(t):
        t2 = ai(chat, prompt, system=SYSTEM + GUESS_SYS + (FEM_SYS if fem else ""), who=who, uid=uid)
        if t2 and not REFUSE_RE.search(t2): t = t2
        elif t2: t = None  # still a refusal: drop it rather than send a refusal
    if False and t and fem and F_SLIP_RE.search(_norm(t)):
        t2 = ai(chat, prompt, system=SYSTEM + FEM_SYS, who=who, uid=uid)
        if t2: t = t2
    return t
JOKES = ["مرة واحد بخيل اشترى ساعة بدون عقارب، قال: بدي أوفر الوقت 😂",
         "واحد سأل صاحبه: ليش بتحط الساعة بالثلاجة؟ قله: بدي الوقت يمر ببرود 🧊",
         "معلم سأل: مين بيعرف الغرب؟ قام طالب: أنا بعرف... بس بالخرايط 🗺️😅"]
STORIES = ["كان في ولد اسمه سامي، لقى محفظة فيها مصاري كتير بالشارع. كان محتاج، بس رجّعها لصاحبها. صاحب المحفظة صار يبعتله شغل وبركة بحياته. الأمانة بتجيب الخير 🌿"]

# ---------- video / audio ----------
URL_RE = re.compile(r"https?://[^\s]+")
VID_SITES = ("tiktok.com", "instagram.com", "facebook.com", "fb.watch", "fb.com", "twitter.com", "x.com", "vm.tiktok", "vt.tiktok")

def ytdl(url, audio=False):
    import yt_dlp
    d = tempfile.mkdtemp()
    opts = {"outtmpl": os.path.join(d, "%(id)s.%(ext)s"), "quiet": True, "noplaylist": True, "max_filesize": 49*1024*1024,
            "format": "bestaudio[ext=m4a]/bestaudio/best" if audio else "best[filesize<48M][ext=mp4]/best[ext=mp4]/best",
            "socket_timeout": 30, "retries": 2}
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(url, download=True)
        if "entries" in info: info = info["entries"][0]
    files = [f for f in glob.glob(os.path.join(d, "*")) if not f.endswith((".part", ".json"))]
    if not files: raise RuntimeError("no file")
    return files[0], info

def do_video(chat, url, mid):
    if not allowed(chat, "dl", 6):
        return send(chat, "كتير تنزيلات بوقت قصير 😅 استنى كم دقيقة وجرب.", mid)
    send(chat, "لحظة، عم نزّلك الفيديو ⏳", mid)
    try:
      with DL_SEM:
        path, info = ytdl(url)
        if os.path.getsize(path) > 49*1024*1024: raise RuntimeError("big")
        r = upload("sendVideo", "video", chat, path, mid, supports_streaming="true")
        if not r.get("ok"): raise RuntimeError(str(r)[:200])
        os.remove(path)
    except Exception as e:
        print("video fail", url, e)
        send(chat, "ما قدرت أنزّل هالفيديو 😕 يمكن الموقع حاجبني أو الفيديو كبير/خاص. جرب رابط ثاني.", mid)

def audio_key(title):
    return re.sub(r"\s+", " ", _qn(title.casefold().strip(' \"“”«»،؟?!')))


def audio_examples(nasheed):
    command = "نشيد" if nasheed else "أغنية"
    return " أو ".join(f"«{command} {item.title}»" for item in CATALOG if item.nasheed == nasheed)


def do_song(chat, query, mid, nasheed=False):
    key = audio_key(query)
    if not key or key in ("متاحه", "متاح", "المتاحه", "المتاح", "القائمه", "قائمه"):
        return send(chat, "الملفات الصوتية المتاحة: " + audio_examples(nasheed), mid)
    item = next((item for item in CATALOG if item.nasheed == nasheed
                 and any(audio_key(alias) == key for alias in item.aliases)), None)
    if not item:
        return send(chat, f"ما عندي ملف مسموح أرسله لهالطلب. جرّب {audio_examples(nasheed)}.", mid)
    if not allowed(chat, "dl", 6):
        return send(chat, "طلبات كثيرة بوقت قصير. استنى شوي وجرب.", mid)
    path = os.path.join(FONT_DIR, "audio", item.filename)
    try:
        if not 0 < os.path.getsize(path) <= 48_000_000:
            raise ValueError("catalog file size")
        if not DL_SEM.acquire(blocking=False):
            return send(chat, "في ملفات عم تنبعت هسا. جرّب بعد شوي.", mid)
        try:
            result = upload("sendAudio", "audio", chat, path, mid, title=item.title,
                            performer=item.performer, duration=item.duration,
                            caption=item.credit_html, parse_mode="HTML")
        finally:
            DL_SEM.release()
        if result.get("ok"):
            return result
        print("catalog audio rejected", item.filename, result.get("error_code"))
    except Exception as e:
        print("catalog audio failed", item.filename, type(e).__name__)
    return send(chat, "ما قدرت أبعث الملف الصوتي هسا. جرّب بعد شوي.", mid)

# ---------- design cards (Pillow, generated locally, free) ----------
FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
def _font(name, size):
    from PIL import ImageFont
    return ImageFont.truetype(os.path.join(FONT_DIR, name), size)

PALETTES = [((16, 48, 82), (52, 116, 156)), ((40, 84, 58), (102, 152, 112)), ((88, 58, 104), (152, 108, 160)),
            ((116, 68, 38), (182, 122, 72)), ((24, 86, 96), (58, 140, 148)), ((70, 40, 90), (120, 84, 150))]
GOLD = (233, 211, 158); CREAM = (246, 241, 226)

def _ar(t):
    from PIL import features
    if features.check_feature("raqm"):
        return t
    import arabic_reshaper
    from bidi.algorithm import get_display
    return get_display(arabic_reshaper.ArabicReshaper(configuration={"delete_harakat": False, "shift_harakat_position": True}).reshape(t))

def _wrap_ar(text, font, maxw, dr):
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if dr.textlength(_ar(t), font=font) <= maxw: cur = t
        else:
            if cur: lines.append(cur)
            cur = w
    if cur: lines.append(cur)
    return lines

def make_card(text, sub="سراج"):
    from PIL import Image, ImageDraw
    W = H = 1080
    c1, c2 = random.choice(PALETTES)
    img = Image.new("RGB", (W, H), c1)
    dr = ImageDraw.Draw(img)
    for y in range(H):
        f = y / H
        dr.line([(0, y), (W, y)], fill=tuple(int(c1[i] + (c2[i] - c1[i]) * f) for i in range(3)))
    m = 64
    dr.rectangle([m, m, W - m, H - m], outline=GOLD, width=4)
    dr.rectangle([m + 16, m + 16, W - m - 16, H - m - 16], outline=GOLD, width=1)
    size = 76
    fbig = _font("Amiri-Bold.ttf", size)
    lines = _wrap_ar(text, fbig, W - 2 * m - 140, dr)
    while (len(lines) * int(size * 1.5) > 650 or any(
            dr.textlength(_ar(line), font=fbig) > 812 for line in lines)) and size > 30:
        size -= 8
        fbig = _font("Amiri-Bold.ttf", size)
        lines = _wrap_ar(text, fbig, W - 2 * m - 140, dr)
    if not lines or any(dr.textlength(_ar(line), font=fbig) > 812 for line in lines):
        raise ValueError("text does not fit")
    lh = int(size * 1.5)
    y = (H - lh * len(lines)) // 2 - (24 if sub else 0)
    for ln in lines:
        a = _ar(ln)
        w = dr.textlength(a, font=fbig)
        dr.text(((W - w) / 2, y), a, font=fbig, fill=CREAM)
        y += lh
    if sub:
        a = _ar(sub)
        fs = _font("Amiri-Regular.ttf", 42)
        w = dr.textlength(a, font=fs)
        dr.text(((W - w) / 2, H - m - 110), a, font=fs, fill=GOLD)
    fd, path = tempfile.mkstemp(suffix=".jpg")
    os.close(fd)
    try:
        img.save(path, "JPEG", quality=90)
    except Exception:
        os.unlink(path)
        raise
    return path

MEDIA_REQ_RE = re.compile(
    r"^(?:(?:بدي|بدنا|بدي منك|ممكن|بتقدر|أريد|اريد|أعطيني|اعطيني|عطيني|اعمل(?:لي|لنا)?|اعملي|هات(?:لي|لنا)?|جيب(?:لي|لنا)?|ابعث(?:لي|لنا)?|ابعت(?:لي|لنا)?|سوي(?:لي|لنا)?|ورجيني)\s+)*"
    r"(?P<kind>بطاقة|بطاقه|بطاقات|كرت|كروت|تصميم|تصاميم|صمم(?:لي|لنا)?|"
    r"صممي(?:لي|لنا)?|[أا]رسم(?:لي|لنا)?|رسم|رسمة|صورة|صوره|صور|لوحة|خلفية|لوجو|شعار|بوستر|بانر|logo|poster)"
    r"(?=\s|$)(?:\s+(?P<subject>.*))?$", re.I)
CARD_KIND = {"بطاقة", "بطاقه", "بطاقات", "كرت", "كروت"}
ART_KIND = {"صورة", "صوره", "صور", "ارسم", "أرسم", "ارسملي", "ارسملنا", "أرسملي", "أرسملنا", "رسم", "رسمة", "لوحة", "خلفية"}
CARD_PREFIX = re.compile(r"^(?:بعبارة|بعباره|عبارة|عباره|مكتوب عليها|مكتوب فيها|بكلمات)(?:\s+|$)")
SUBJECT_PREFIX = re.compile(r"^(?:لي|لنا|عن)(?:\s+|$)")
DEFAULT_CARD = "كل يوم فرصة لبداية جديدة."
ART_SURPRISE_RE = re.compile(r"(?:من ذوقك|على ذوقك|من اختيارك|على اختيارك|اختارلي|فاجئني)(?:\s+لو سمحت)?")
SURPRISE_DIR = os.path.join(FONT_DIR, "surprise")
SURPRISE_ART = ("sea-sunset.jpg", "olive-night.jpg", "mountain-lake.jpg")

def tg_image_request(q):
    """Match an explicit request without changing or guessing its text."""
    m = MEDIA_REQ_RE.fullmatch(q.strip())
    if not m:
        return None
    kind = m["kind"].lower()
    subject = SUBJECT_PREFIX.sub("", m["subject"] or "", count=1).strip()
    design = kind not in ART_KIND
    card = kind in CARD_KIND or (design and (not subject or CARD_PREFIX.match(subject)))
    if card:
        subject = CARD_PREFIX.sub("", subject, count=1).strip(' «»"')
        return ("card", subject or DEFAULT_CARD, False)
    if not design and (not subject or ART_SURPRISE_RE.fullmatch(_qn(subject))):
        return ("surprise", None, False)
    return ("img", subject, design)

def do_card(chat, text, mid):
    if len(text) > 220 or URL_RE.search(text):
        return send(chat, "اكتب عبارة قصيرة للبطاقة، من غير رابط.", mid)
    if not allowed(chat, "design", 4):
        return send(chat, "تصاميم كثيرة بوقت قصير. استنى شوي وجرب.", mid)
    path = None
    try:
        path = make_card(text)
        if not upload("sendPhoto", "photo", chat, path, mid, caption=text).get("ok"):
            raise RuntimeError("Telegram rejected card")
    except Exception as e:
        print("design fail", type(e).__name__)
        send(chat, "ما قدرت أجهز البطاقة. جرّب بعبارة أقصر.", mid)
    finally:
        if path:
            os.unlink(path)

ART_SEM = threading.BoundedSemaphore(1)

class ImageProviderError(RuntimeError):
    def __init__(self, reason, status=None):
        super().__init__(reason)
        self.reason = reason
        self.status = status


def do_surprise(chat, mid):
    if not allowed(chat, "img", 2):
        return send(chat, "طلبات الصور كثيرة. جرّب بعد شوي.", mid)
    path = os.path.join(SURPRISE_DIR, random.choice(SURPRISE_ART))
    try:
        result = upload("sendPhoto", "photo", chat, path, mid,
                        caption="صورة من ذوق سراج، مولّدة مسبقاً بالذكاء الاصطناعي")
        if result.get("ok"):
            return result
        print("image delivery rejected", "surprise", result.get("error_code"))
    except Exception as e:
        print("image delivery failed", "surprise", type(e).__name__)
    return send(chat, "اخترت الصورة بس ما قدرت أبعثها على تلغرام هسا. جرّب بعد شوي.", mid)


def fetch_generated_image(prompt, raw):
    from urllib.parse import quote
    url = "https://image.pollinations.ai/prompt/" + quote(prompt, safe="")
    params = {"width": 768, "height": 768, "nologo": "true", "safe": "true", "seed": random.randrange(1, 1000000)}
    with requests.get(url, params=params, timeout=(6, 30), stream=True, allow_redirects=False) as response:
        if response.status_code in (402, 429):
            raise ImageProviderError("rate_limit", response.status_code)
        if response.status_code != 200:
            raise ImageProviderError("http_error", response.status_code)
        if response.headers.get("Content-Type", "").split(";")[0] not in ("image/jpeg", "image/png", "image/webp"):
            raise ImageProviderError("unexpected_format", response.status_code)
        size = 0
        with open(raw, "wb") as out:
            deadline = time.monotonic() + 25
            for chunk in response.iter_content(65536):
                size += len(chunk)
                if size > 7_000_000 or time.monotonic() > deadline:
                    raise ImageProviderError("response_limit")
                out.write(chunk)


def do_image(chat, subject, mid, design=False):
    from PIL import Image
    if not subject or len(subject) > 200 or URL_RE.search(subject):
        return send(chat, "اكتب وصف قصير للصورة من غير روابط. مثال: صورة غروب على البحر.", mid)
    if not allowed(chat, "img", 2) or not ART_SEM.acquire(blocking=False):
        return send(chat, "طلبات الصور كثيرة هسا. جرّب بعد شوي.", mid)
    try:
        with tempfile.TemporaryDirectory() as folder:
            raw = os.path.join(folder, "source")
            path = os.path.join(folder, "siraj.jpg")
            try:
                prompt = ("clean graphic design, " if design else "") + subject
                fetch_generated_image(prompt, raw)
                with Image.open(raw, formats=("JPEG", "PNG", "WEBP")) as img:
                    if img.width * img.height > 5_000_000:
                        raise ImageProviderError("size_limit")
                    img.convert("RGB").save(path, "JPEG", quality=88)
            except ImageProviderError as e:
                print("image provider failed", e.reason, e.status)
                if e.reason == "rate_limit":
                    return send(chat, "مولّد الصور عليه ضغط هسا. جرّب وصفك مرة ثانية بعد دقيقة، أو اكتب «صورة من ذوقك» لصورة جاهزة.", mid)
                return send(chat, "ما قدرت أولّد الصورة هسا. جرّب لاحقاً، أو اكتب «صورة من ذوقك» لصورة جاهزة.", mid)
            except Exception as e:
                print("image source failed", type(e).__name__)
                return send(chat, "ما قدرت أولّد الصورة هسا. جرّب لاحقاً، أو اكتب «صورة من ذوقك» لصورة جاهزة.", mid)
            try:
                result = upload("sendPhoto", "photo", chat, path, mid, caption="صورة مولّدة بالذكاء الاصطناعي")
                if result.get("ok"):
                    return result
                print("image delivery rejected", "custom", result.get("error_code"))
            except Exception as e:
                print("image delivery failed", "custom", type(e).__name__)
            return send(chat, "ولّدت الصورة بس ما قدرت أبعثها على تلغرام هسا. جرّب بعد شوي.", mid)
    finally:
        ART_SEM.release()

# ---------- jokes ----------
JOKE_RE = re.compile(r"(?:(?:احكيلي|قوللي|قللي|هات|هاتلي|بدي|بدنا|ممكن|اعطيني|احكي لنا)\s+)*(?:نكته|نكت|نكات|ضحكني|ضحكيني|ضحكنا|فرفشه|فرفشني|هزار)(?:\s+(?:حلوه|قصيره|جديده|خفيفه|مضحكه|لو سمحت))?")
def joke_command(m, q):
    if not JOKE_RE.fullmatch(_qn(q)) or not QB or not getattr(QB, "JOKES", None): return False
    chat = m["chat"]["id"]; mid = m["message_id"]
    if not allowed(chat, "joke", 5):
        send(chat, "نكات كثيرة بوقت قصير 😅 خذوا نفساً.", mid); return True
    send(chat, random.choice(QB.JOKES), mid)
    return True

# ---------- games ----------
TRIVIA = [("شو عاصمة فلسطين التاريخية اللي فيها المسجد الأقصى؟", ["القدس", "الخليل", "نابلس", "غزة"], 0),
          ("كم عدد أركان الإسلام؟", ["3", "5", "6", "7"], 1),
          ("أكبر كوكب بالمجموعة الشمسية؟", ["زحل", "المشتري", "الأرض", "المريخ"], 1),
          ("كم يوم بالأسبوع؟", ["5", "6", "7", "8"], 2),
          ("شو أطول نهر بالعالم؟", ["النيل", "الأمازون", "الفرات", "الأردن"], 0),
          ("كم سورة بالقرآن؟", ["99", "114", "120", "100"], 1)]
RIDDLES = [("شي كل ما أخدت منو كبر؟", "الحفرة"), ("بيمشي بلا رجلين وبيبكي بلا عيون؟", "السحاب"),
           ("إلو أسنان وما بياكل؟", "المشط"), ("شو الشي اللي بيكتب وما بيقرا؟", "القلم")]

EMO_RE = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200d]")
def noemo(t): return re.sub(r"[ \t]{2,}", " ", EMO_RE.sub("", t)).strip()

def kb(rows):
    return {"inline_keyboard": [[dict(b, text=noemo(b["text"])) for b in r] for r in rows]}

def on_callback(cq):
    if sub_callback(cq): return
    if guide_callback(cq): return
    if duel_callback(cq): return
    tg("answerCallbackQuery", callback_query_id=cq["id"])

def check_game(chat, text, mid): return False

# ---------- routing ----------
def strip_name(text):
    t = re.sub(re.escape("@" + BOT_USERNAME) + r"(?![A-Za-z0-9_])", " ", text, flags=re.I) if BOT_USERNAME else text
    for w in NAME_WORDS:
        t = re.sub(re.escape(w), " ", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" ،,:!؟?")

def addressed(m):
    if m["chat"]["type"] == "private": return True
    t = (m.get("text") or m.get("caption") or "").lower()
    if any(w.lower() in t for w in NAME_WORDS) or ("@" + BOT_USERNAME).lower() in t: return True
    rp = m.get("reply_to_message")
    return bool(rp and rp.get("from", {}).get("id") == BOT_ID)

SEEN = set()
WELCOME = "أهلاً بك، أنا سراج. أضفني إلى مجموعتك وارفعني مشرفاً مع صلاحية حذف الرسائل، وناديني باسمي متى احتجت."

CHANNEL = os.environ.get("SIRAJ_CHANNEL", "SERAG2029").lstrip("@")
SUB_PREFIX = "sub:"
GATE_TEXT = ("أهلين فيك بسراج. عشان تكمل، لازم تشترك أول بقناة تحديثات سراج. "
             "اضغط «اشترك بالقناة»، وبعد ما تشترك ارجع هون واضغط «أكّد الاشتراك». "
             "الاشتراك خطوة وحدة بس، وبعدها الدليل بيفتحلك دائمًا.")
GATE_FAIL = "لسا ما ظهر اشتراكك بالقناة. اشترك وبعدين اضغط «أكّد الاشتراك» مرة تانية."
GATE_RETRY = "ما قدرت أتحقق من الاشتراك هلأ. جرّب «أكّد الاشتراك» بعد شوي."
GATE_OK = "تم تأكيد الاشتراك. أهلاً فيك في سراج!"
def gate_rows():
    return [[{"text": "اشترك بالقناة", "url": f"https://t.me/{CHANNEL}"}],
            [{"text": "أكّد الاشتراك", "callback_data": SUB_PREFIX + "confirm"}]]
def is_known_user(uid):
    # Written only after a confirmed channel subscription; group profiles use group chat ids, never private ids.
    try: return ucmd("HEXISTS", f"siraj:pu:{uid}", uid) == 1
    except Exception as e:
        print("known-user check err", e)
        return True  # storage trouble must not lock people out
def channel_member(uid):
    # True = confirmed member, False = confirmed non-member, None = Telegram could not verify now.
    # Reliable only while Siraj is an admin of the channel.
    try: r = tg("getChatMember", chat_id="@" + CHANNEL, user_id=uid)
    except Exception as e:
        print("membership check err", e); return None
    if not r.get("ok"):
        print("membership check rejected", r.get("description")); return None
    res = r.get("result") or {}
    status = res.get("status")
    if status in ("member", "administrator", "creator"): return True
    if status == "restricted": return bool(res.get("is_member"))
    return False  # left or kicked: a real answer from Telegram, not an outage

def welcome(chat, sender=None):
    owner = bool(OWNER_ID and sender == chat == OWNER_ID)
    if not owner and CHANNEL and not is_known_user(chat):
        return send(chat, GATE_TEXT, markup=kb(gate_rows()))
    text, rows = start_guide.page("home", BOT_USERNAME, owner=owner)
    if owner and is_verified_developer({"id": sender}): text = OWNER_GREETING + "\n\n" + text
    return send(chat, text, markup=kb(rows))

def sub_callback(cq):
    data = cq.get("data") or ""
    if not isinstance(data, str) or not data.startswith(SUB_PREFIX): return False
    callback_id = cq.get("id")
    if not callback_id: return True
    msg = cq.get("message") or {}; chat = msg.get("chat") or {}
    uid = (cq.get("from") or {}).get("id")
    mid, cid = msg.get("message_id"), chat.get("id")
    if chat.get("type") != "private" or not uid or uid != cid or not mid or msg.get("date") == 0:
        tg("answerCallbackQuery", callback_query_id=callback_id, text="افتح سراج بالخاص.")
        return True
    if data != SUB_PREFIX + "confirm" or not CHANNEL:
        tg("answerCallbackQuery", callback_query_id=callback_id)
        return True
    member = channel_member(uid)
    if member is None:
        tg("answerCallbackQuery", callback_query_id=callback_id, text=GATE_RETRY, show_alert=True)
        return True
    if member:
        try: ucmd("HSET", f"siraj:pu:{uid}", uid, json.dumps({"name": clean_full_name(cq.get("from") or {}), "last": int(time.time())}, ensure_ascii=False))
        except Exception as e: print("sub record err", e)
        tg("answerCallbackQuery", callback_query_id=callback_id, text=GATE_OK)
        text, rows = start_guide.page("home", BOT_USERNAME, owner=False)
        tg("editMessageText", chat_id=cid, message_id=mid, text=text, reply_markup=kb(rows))
    else:
        tg("answerCallbackQuery", callback_query_id=callback_id, text=GATE_FAIL, show_alert=True)
    return True

def guide_callback(cq):
    data = cq.get("data") or ""
    if not isinstance(data, str) or not data.startswith(start_guide.PREFIX): return False
    callback_id = cq.get("id")
    if not callback_id: return True
    msg = cq.get("message") or {}
    chat = msg.get("chat") or {}
    uid = (cq.get("from") or {}).get("id")
    mid, cid = msg.get("message_id"), chat.get("id")
    if chat.get("type") != "private" or not uid or uid != cid or not mid or msg.get("date") == 0:
        tg("answerCallbackQuery", callback_query_id=callback_id, text="افتح دليل سراج بالخاص.")
        return True
    key = data[len(start_guide.PREFIX):]
    view = start_guide.page(key, BOT_USERNAME, owner=bool(OWNER_ID and uid == OWNER_ID))
    if view is None:
        tg("answerCallbackQuery", callback_query_id=callback_id, text="هاد القسم مش متاح.")
        return True
    tg("answerCallbackQuery", callback_query_id=callback_id)
    text, rows = view
    tg("editMessageText", chat_id=cid, message_id=mid, text=text, reply_markup=kb(rows))
    return True

# ---------- gender hints (Telegram has no gender field) ----------
GENDER = {}   # user_id -> "f" / "m" (from self-reference); in memory, resets on restart
F_NAMES = set("""فاطمة فاطمه مريم ميري ميرا سارة ساره سلمى سلمي ليلى ليلي نور نورا نوره هدى هدي رنا رنين رزان رهف ريم ريما دانا دانيا ديما دلال دعاء آية اية ايه أسماء اسماء اماني أماني امل أمل ايمان إيمان إسراء اسراء شهد شيماء شيما سمر سميرة سهى سهي سوسن سناء سجى سجي تسنيم تالا لينا لانا لمى لما لين جنى جنا جود جميلة حنان حنين خلود خديجة رغد رحمة روان رولا زينب زينة زهراء عائشة عايشة عبير علا آلاء الاء غادة غزل فرح فداء فيروز كريمة لجين لمار ليان مها منى منال ميس ميساء نادين ناديا نسرين نجلاء نهى هالة هبة هديل هناء هند هيفاء وفاء ولاء ياسمين يارا يسرى بشرى بيان بتول تقى جيهان حلا حور دينا ديالا روزان سلوى سندس سيرين شروق صفاء ضحى عبلة عهد غدير لبنى مروة مي ملك ميار نغم نوال هاجر وعد وئام ورود""".split())
M_NAMES = set("""محمد احمد أحمد محمود مصطفى علي عمر خالد يوسف ابراهيم إبراهيم اسماعيل إسماعيل عبدالله عبد حسن حسين سامي سعيد سليمان طارق عادل عامر عثمان كريم ماجد مازن مروان معاذ منصور مؤمن نادر ناصر نبيل هاني هشام وليد ياسر يزن زيد زياد رامي رائد رياض سالم سائد سامر ساهر صالح صلاح ضياء طلال عدنان عاصم فادي فراس فهد فيصل قاسم لؤي ماهر مالك مجد محمد مهند موسى نضال نور الدين هيثم وسام وائل يحيى يعقوب انس أنس أسامة اسامة أيمن ايمن بسام بلال تامر جميل جهاد حاتم حمزة حمدان خليل ربيع رشاد رضا سفيان شادي شريف عدي عز عماد عيسى غسان غيث قصي كمال لطفي مجدي مراد ميسرة نايف نزار هادي والد يامن""".split())
T_F = set("mariam maryam sara sarah salma layla leila laila nour noor nora huda rana reem rima dana dania lina lana jana joud ayah aya asma amal iman israa shahd samar sana tala farah hala hiba hind yasmin yara rawan rola rasha dina diana lama lean leen malak mai mays nadine rahaf razan raghad rahma zainab zeina fatima fatma esraa ola alaa duaa dua".split())
T_M = set("mohamed mohammed mohammad muhammad ahmad ahmed mahmoud mustafa mostafa ali omar khaled yousef youssef yusuf ibrahim ismail abdullah abdallah hassan hussein sami said tariq tarek adel amer osama anas ayman bilal hamza hani hisham waleed walid yasser yazan ziad zaid rami raed fadi firas fahd faisal karim majed mazen marwan moaz mansour nader nasser nabil hadi hamzeh jihad khalil nizar saleh salah omar".split())
F_SELF = re.compile(r"(?:انا|أنا|انا\s)?\s*(?:تعبانة|زهقانة|مبسوطة|زعلانة|جوعانة|نعسانة|مشغولة|فرحانة|خايفة|مريضة|عصبية|حزينة|بنت|أنثى|انثى|اختك|أختك)")
M_SELF = re.compile(r"(?:انا|أنا)\s+(?:تعبان|زهقان|مبسوط|زعلان|جوعان|نعسان|مشغول|فرحان|خايف|مريض|عصبي|حزين|ولد|شب|شاب|أخوك|اخوك)" + r"(?![\u0621-\u064A])")
F_NAMES -= {"نور", "جود", "ملك", "عهد", "وعد"}   # unisex names: not strong evidence
T_F -= {"nour", "noor", "joud", "malak"}
M_STATE = re.compile(r"(?:^|\s)(?:انا|أنا|انا)\s+(?:ولد|شب|شاب|رجال|رجل|زلمه|زلمة|ذكر|اخوك|أخوك|صبي)(?![\u0621-\u064A])|مش\s+(?:بنت|انثي|مره|امراه|حرمه)(?![\u0621-\u064A])|لست\s+(?:بنت|انثي)|(?:انا|أنا)\s+(?:مش|مو)\s+(?:بنت|انثي)")
F_STATE = re.compile(r"(?:^|\s)(?:انا|أنا|انا)\s+(?:بنت|انثي|امراه|مره|حرمه|اختك|أختك)(?![\u0621-\u064A])")

def gender_of(user, text):
    uid = user.get("id")
    t = _norm(text or "")
    fn = _norm((user.get("first_name") or "").strip())
    # 1) the person states their own gender: overrides everything, stored for a year
    st = "m" if M_STATE.search(t) or M_SELF.search(t) else ("f" if F_STATE.search(t) or (F_SELF.search(t) and re.search(r"(?:انا|أنا)\s", t)) else "")
    if st:
        GENDER[uid] = st; uset(f"siraj:g:{uid}", st, ex=365 * 24 * 3600)
        return st
    if uid in GENDER: return GENDER[uid]
    r = uget(f"siraj:g:{uid}")
    if r in ("f", "m"):
        GENDER[uid] = r; return r
    g = ""
    if re.match(r"^(?:ابو|ابي|abu|abo)\s", fn): g = "m"   # kunya أبو = male
    elif re.match(r"^(?:ام|umm|um)\s", fn): g = "f"           # kunya أم = female
    else:
        n = fn.split(" ")[0] if fn else ""
        if n in {_norm(x) for x in F_NAMES} or n in T_F: g = "f"
        elif n in {_norm(x) for x in M_NAMES} or n in T_M: g = "m"
    if g: GENDER[uid] = g   # name-based guesses are cached in memory only
    return g

# ---------- moderation: delete swearing (groups only, silent) ----------
BAD = ["كس","كسمك","كسم","كسامك","كسختك","كسختها","كسها","منيوك","منيك","منيوكة","شرموط","شرموطة","شرموطه","عرص","عرصة","عرصه",
       "قحبة","قحبه","متناك","متناكة","نيك","نيكك","خول","زب","زبي","زبك","طيز","طيزك","ابن الشرموطة","ابن القحبة","يلعن ابوك","يلعن امك","يلعن دينك","يلعن ربك","كسمين","عاهرة","عاهره","ابن حرام","ولد حرام","ولاد حرام","ابن زنا","ولد زنا","ابن الزانية","ابن المتناكة","ابن العرص","يلعن شرفك","كس امك","كس اختك","كس اخت","كس ام"]
BAD_EN = ["fuck","fucking","fucker","motherfucker","bitch","shit","dick","pussy","asshole","whore","slut"]
def _norm(t):
    t = re.sub(r"[\u064B-\u065F\u0670\u0640]", "", t)
    t = t.replace("أ","ا").replace("إ","ا").replace("آ","ا").replace("ى","ي")
    t = re.sub(r"(.)\1{2,}", r"\1\1", t)
    return t.lower()
_AR = r"\u0621-\u064A"
BAD_RE = re.compile(r"(?<![" + _AR + r"])(?:ي|يا)?(?:" + "|".join(re.escape(_norm(w)) for w in sorted(BAD, key=len, reverse=True)) + r")(?![" + _AR + r"])")
BAD_EN_RE = re.compile(r"(?<![a-z])(?:" + "|".join(BAD_EN) + r")(?![a-z])")
INSULT_RE = re.compile(r"(?<![" + _AR + r"])(?:يا\s*(?:كلب|كلبه|حمار|حماره|حيوان|حقير|حقيره|وسخ|وسخه|واطي|واطيه|زباله)|ابن الكلب|ابن الحمار|بنت الكلب|اخرس|اخرسي)(?![" + _AR + r"])")
MILD_RE = re.compile(r"(?<![" + _AR + r"])(?:يا\s*(?:غبي|غبيه|اهبل|هبله|تافه|معتوه|فاشل|فاشله|بليد)|(?:انت|انتي|إنت|إنتي)\s*(?:غلطان|غلطانه|غبي|غبيه|هبل|فاشل|فاشله)|ما\s*بتفهم|مش\s*مظبوط)(?![" + _AR + r"])")
def is_profane(text):
    n = _norm(text)
    return bool(BAD_RE.search(n) or BAD_EN_RE.search(n))
def is_rude(text): return bool(INSULT_RE.search(_norm(text)))
def is_mild(text): return bool(MILD_RE.search(_norm(text)))

LINK_RE = re.compile(r"(?:https?://|www\.|t\.me/|telegram\.me/|(?<![\w.])[a-z0-9][a-z0-9-]*\.(?:com|net|org|me|io|ly|gg|tv|app|xyz|info|co|cc|link|site|online|store|fm|be|to)(?![a-z0-9]))", re.I)
AR_RE = re.compile(r"[\u0600-\u06FF]")
SPAM_EN = re.compile(r"\b(?:earn|earning|income|profit|payout|money|cash|dollars?|usdt|bitcoin|btc|crypto|invest\w*|forex|trading|hiring|vacanc\w*|job|jobs|work from home|part[- ]time|dm me|pm me|inbox me|text me|message me|contact me|whatsapp|onlyfans|nude|nudes|sexy|porn|xxx|adult|18\+|hookup|dating|girls|free gift|giveaway|click here|join now|promo)\b|[$£€]\s?\d|\d+\s?(?:usd|\$)", re.I)
JOIN_TS = {}
def spam_msg(m):
    t = m.get("text") or m.get("caption") or ""
    if not t.strip() or AR_RE.search(t): return False  # Arabic text is never treated as spam
    if not re.search(r"[A-Za-z]", t): return False
    if has_link(m) and member_count(m["chat"]["id"]) <= 100: return False  # links are never removed in groups of 100 or fewer
    if SPAM_EN.search(t): return True
    chat = m["chat"]["id"]; uid = m.get("from", {}).get("id", 0)
    recent = time.time() - JOIN_TS.get((chat, uid), 0) < 3600
    return recent and (has_link(m) or bool(re.search(r"@\w{4,}|\+?\d[\d\s-]{8,}", t)))

def spam_action(m):
    chat = m["chat"]["id"]; uid = m.get("from", {}).get("id", 0)
    if not uid or uid == OWNER_ID: return False
    st = tg("getChatMember", chat_id=chat, user_id=uid)
    if st.get("ok") and st["result"].get("status") in ("administrator", "creator"): return False
    ok = bool(tg("deleteMessage", chat_id=chat, message_id=m["message_id"]).get("ok"))
    if ok:
        tg("restrictChatMember", chat_id=chat, user_id=uid, permissions={
            "can_send_messages": False, "can_send_audios": False, "can_send_documents": False, "can_send_photos": False,
            "can_send_videos": False, "can_send_video_notes": False, "can_send_voice_notes": False, "can_send_polls": False,
            "can_send_other_messages": False, "can_add_web_page_previews": False, "can_invite_users": False})
    return ok

ADM = {}
def is_admin(chat, uid, m=None):
    if m and m.get("sender_chat", {}).get("id") == chat: return True  # anonymous group admin
    if not uid: return False
    if uid == OWNER_ID: return True
    hit = ADM.get((chat, uid))
    if hit and time.time() - hit[0] < 300: return hit[1]
    r = tg("getChatMember", chat_id=chat, user_id=uid)
    ok = bool(r.get("ok") and r["result"].get("status") in ("creator", "administrator"))
    if r.get("ok"): ADM[(chat, uid)] = (time.time(), ok)
    return ok

LEGACY_AUTO_QUIET = {}

def legacy_auto_quiet(chat):
    """Keep old silence preferences for unsolicited group activity only."""
    chat = str(chat)
    if chat not in LEGACY_AUTO_QUIET:
        LEGACY_AUTO_QUIET[chat] = uget(f"siraj:mute:{chat}") == "1"
    return LEGACY_AUTO_QUIET[chat]

RETIRED_MUTE_RE = re.compile(r"^(?:اسكت|اسكتي|اسكتو|سكوت|صمت|لا ترد|ما ترد|بلاش ترد|توقف عن الرد|وقف رد|ولا كلمة|فك الصمت|فك السكوت)(?:\s|$)")
ADMIN_HINT = ("المتحدث مشرف في هالمجموعة: نفّذ طلبه المعقول بأدب وبدون نقاش (رد، توضيح، تغيير الأسلوب، صياغة إعلان للمجموعة...) "
              "وجاوب بجملة قصيرة. بس بحدود القواعد: ممنوع شتائم أو إساءة أو محتوى جنسي أو إيموجي، وما تخترع حقائق، وما تحكي سياسة أو وطن إلا إذا طلب صراحة.")

UN_SEEN = {}
def remember_user(chat, u):
    if not u or not u.get("username") or u.get("is_bot"): return
    un = u["username"].lower(); uid = u["id"]
    if UN_SEEN.get((chat, un)) == uid: return
    UN_SEEN[(chat, un)] = uid
    ucmd("HSET", f"siraj:un:{chat}", un, uid)

def remember_all(m):
    chat = m["chat"]["id"]
    remember_user(chat, m.get("from"))
    for u in m.get("new_chat_members", []) or []: remember_user(chat, u)
    rp = m.get("reply_to_message")
    if rp: remember_user(chat, rp.get("from"))
    for e in (m.get("entities") or []):
        if e.get("type") == "text_mention": remember_user(chat, e.get("user"))

def resolve_username(chat, un):
    un = un.lower()
    if (chat, un) in UN_SEEN: return UN_SEEN[(chat, un)]
    r = ucmd("HGET", f"siraj:un:{chat}", un)
    try:
        if r: return int(r)
    except Exception: pass
    c = tg("getChat", chat_id="@" + un)  # only works for public channels/groups, rarely for users
    if c.get("ok") and (c.get("result") or {}).get("type") == "private": return c["result"]["id"]
    return None

BAN_RE = re.compile(r"(?:^|\s)(?:احظر|احظره|احظرها|احضر|احضره|احضرها|حظر|حضر|حظره|بلوك|بلوكه|بلوكها|ban|بان|اطرد|اطرده|اطردها|طرد)(?![\u0621-\u064A])")
UNDO_RE = re.compile(r"(?:^|\s)(?:ارجعه|ارجعها|رجعه|رجعها|رجّعه|رجّعها|فكه|فكها|(?:شيل|فك|الغ|الغي|ارفع|رفع)\s*(?:ال)?(?:حظر|تقييد|قيد|كتم|بلوك|ميوت|ban))(?![\u0621-\u064A])")
LAST = {}
def set_last(chat, tid):
    LAST[chat] = tid; uset(f"siraj:last:{chat}", str(tid), ex=7 * 24 * 3600)
def get_last(chat):
    if chat in LAST: return LAST[chat]
    r = uget(f"siraj:last:{chat}")
    try: return int(r) if r else None
    except Exception: return None
FULL_PERMS = {"can_send_messages": True, "can_send_audios": True, "can_send_documents": True, "can_send_photos": True,
              "can_send_videos": True, "can_send_video_notes": True, "can_send_voice_notes": True, "can_send_polls": True,
              "can_send_other_messages": True, "can_add_web_page_previews": True, "can_invite_users": True}
KICK_RE = re.compile(r"(?:^|\s)(?:اطرد|اطرده|اطردها|طرد)(?![\u0621-\u064A])")
RESTRICT_RE = re.compile(r"(?:^|\s)(?:قيد|قيده|قيدها|قيّد|قيّده|اكتم|اكتمه|اكتمها|كتم|كتمه|اسكته|اسكتها|اسكت|ميوت|mute)(?![\u0621-\u064A])")
DELETE_RE = re.compile(r"(?:^|\s)(?:احذف|احذفها|احذفه|امسح|امسحها|امسحه|شيل|شيلها|delete)(?![\u0621-\u064A])")
def admin_target(m):
    rp = m.get("reply_to_message")
    if rp and rp.get("from"): return rp["from"]["id"], rp
    for e in (m.get("entities") or []):
        if e.get("type") == "text_mention" and e.get("user"): return e["user"]["id"], None
    t = m.get("text") or m.get("caption") or ""
    for un in re.findall(r"@([A-Za-z0-9_]{4,32})", t):
        if un.lower() == (BOT_USERNAME or "").lower(): continue
        uid = resolve_username(m["chat"]["id"], un)
        if uid: return uid, None
    return None, None

def admin_command(m, q):
    """Admin tells Siraj to ban / restrict / delete. Returns True if handled (acted or deliberately ignored)."""
    chat = m["chat"]["id"]; n = _norm(q)
    undo = UNDO_RE.search(n)
    ban, restr, dele = (None, None, None) if undo else (BAN_RE.search(n), RESTRICT_RE.search(n), DELETE_RE.search(n))
    if not (ban or restr or dele or undo): return False
    tid, rp = admin_target(m)
    if not tid and undo and not re.search(r"@(?!%s\b)[A-Za-z0-9_]{4,32}" % re.escape(BOT_USERNAME or "x"), m.get("text") or "", re.I):
        tid = get_last(chat)  # no target given: the last person banned/restricted in this group
        if not tid: return True
    if not tid:
        # command with an @handle we have never seen: do nothing, say nothing
        if re.search(r"@(?!%s\b)[A-Za-z0-9_]{4,32}" % re.escape(BOT_USERNAME or "x"), m.get("text") or "", re.I): return True
        return len(q.split()) <= 6  # short bare command with no target: never answer it as chat
    if tid == BOT_ID or is_admin(chat, tid): return True  # never act against admins, creator or himself
    ok = False
    if undo:
        r1 = tg("unbanChatMember", chat_id=chat, user_id=tid, only_if_banned=True)
        r2 = tg("restrictChatMember", chat_id=chat, user_id=tid, permissions=FULL_PERMS)
        ok = bool(r1.get("ok") or r2.get("ok"))
        if ok and LAST.get(chat) == tid: LAST.pop(chat, None)
    elif dele and not ban and not restr:
        if rp: ok = bool(tg("deleteMessage", chat_id=chat, message_id=rp["message_id"]).get("ok"))
    elif ban:
        ok = bool(tg("banChatMember", chat_id=chat, user_id=tid).get("ok"))
        if ok: set_last(chat, tid)
        if ok and KICK_RE.search(n): tg("unbanChatMember", chat_id=chat, user_id=tid, only_if_banned=True)
        if ok and rp: tg("deleteMessage", chat_id=chat, message_id=rp["message_id"])
    elif restr:
        kw = {}
        dur = re.search(r"(\d+)?\s*(ساعه|ساعة|يوم|اسبوع|دقيقه|دقيقة)", n)
        if dur:
            k = int(dur.group(1) or 1); unit = {"ساعه": 3600, "ساعة": 3600, "يوم": 86400, "اسبوع": 604800, "دقيقه": 60, "دقيقة": 60}[dur.group(2)]
            kw["until_date"] = int(time.time()) + k * unit
        ok = bool(tg("restrictChatMember", chat_id=chat, user_id=tid, permissions={
            "can_send_messages": False, "can_send_audios": False, "can_send_documents": False, "can_send_photos": False,
            "can_send_videos": False, "can_send_video_notes": False, "can_send_voice_notes": False, "can_send_polls": False,
            "can_send_other_messages": False, "can_add_web_page_previews": False}, **kw).get("ok"))
    if ok and restr: set_last(chat, tid)
    if ok: send(chat, ack(chat))
    return True

LINKED = {}
def linked_chat(chat):
    hit = LINKED.get(chat)
    if hit and time.time() - hit[0] < 3600: return hit[1]
    r = tg("getChat", chat_id=chat)
    v = (r.get("result") or {}).get("linked_chat_id") if r.get("ok") else None
    LINKED[chat] = (time.time(), v); return v

def from_channel(m):
    """Posts from the linked channel/page, automatic forwards, or the group itself: never moderated."""
    if m.get("is_automatic_forward"): return True
    sc = m.get("sender_chat")
    if not sc: return False
    chat = m["chat"]["id"]
    return sc.get("id") == chat or (sc.get("id") is not None and sc.get("id") == linked_chat(chat))

ACKS = {"ok": ["حاضر.", "أيوه معك.", "اتفضل.", "على راسي.", "من عيوني.", "أبشر.", "ماشي.", "تم.", "أمرك."],
        "mute": ["حاضر.", "على راسي.", "ماشي.", "أبشر.", "أمرك."],
        "unmute": ["اتفضل.", "أيوه معك.", "حاضر.", "تمام.", "من عيوني."]}
LAST_ACK = {}
def ack(chat, kind="ok"):
    last = LAST_ACK.get(chat)
    opts = [a for a in ACKS[kind] if a != last] or ACKS[kind]
    a = random.choice(opts); LAST_ACK[chat] = a
    return a

DEV_RE = re.compile(r"(?:مين|من|مَن|منو|ميين)\s*(?:هو\s*|هاد\s*)?(?:اللي\s*|الي\s*|الذي\s*)?(?:ب?رمج|طور|صمم|صنع|عمل|سوّ?ى|خلق|انشأ|أنشأ|ركب|كتب)(?:ك|ني|نا)|(?:مين|من|منو)\s*(?:هو\s*)?(?:مبرمج|مطور|صانع|مصمم|خالق|كبير|قائد|زعيم|رئيس|مدير|صاحب|مالك)(?:ك|ه)(?![\u0621-\u064A])|(?:مبرمجك|مطورك|صانعك|مصممك|كبيرك|قائدك|زعيمك|مين\s*ابوك|مين\s*أبوك)|who\s*(?:made|created|built|developed|programmed)\s*you|your\s*(?:developer|creator|programmer|leader)", re.I)
DEV_REPLY = "مطوري ومبرمجي أبو عدي، وحسابه @hmoda2027."

NOTICED = {}

def has_link(m):
    for key in ("entities", "caption_entities"):
        for e in m.get(key, []) or []:
            if e.get("type") in ("url", "text_link"): return True
    return bool(LINK_RE.search(m.get("text") or m.get("caption") or ""))

def is_forward(m):
    return bool(m.get("forward_origin") or m.get("forward_date") or m.get("forward_from") or m.get("forward_from_chat"))

MCOUNT = {}
def member_count(chat):
    hit = MCOUNT.get(chat)
    if hit and time.time() - hit[0] < 600: return hit[1]
    n = tg("getChatMemberCount", chat_id=chat).get("result")
    if isinstance(n, int): MCOUNT[chat] = (time.time(), n); return n
    return hit[1] if hit else 0  # unknown: treat as small group

def video_to_bot(m):
    if not addressed(m): return False
    if member_count(m["chat"]["id"]) > 20: return False
    t = m.get("text") or m.get("caption") or ""
    urls = URL_RE.findall(t)
    for e in (m.get("entities") or []) + (m.get("caption_entities") or []):
        if e.get("type") == "text_link" and e.get("url"): urls.append(e["url"])
    return bool(urls) and all(any(v in u for v in VID_SITES) for u in urls)

def notice(chat, uid, text, message=None):
    if chat in CONTESTS or (message and _contest_message_was_quiet(message)): return
    k = (chat, uid); now = time.time()
    if now - NOTICED.get(k, 0) < 45: return
    NOTICED[k] = now
    send(chat, text)

def moderate(m):
    chat = m["chat"]["id"]; uid = m.get("from", {}).get("id", 0)
    t = m.get("text") or m.get("caption") or ""
    if m["chat"]["type"] in ("group", "supergroup") and from_channel(m): return False  # linked channel posts are exempt
    if m["chat"]["type"] in ("group", "supergroup") and is_admin(chat, uid, m): return False  # admins are exempt
    if spam_msg(m) and spam_action(m): return True
    def delete():
        return bool(tg("deleteMessage", chat_id=chat, message_id=m["message_id"]).get("ok"))
    if t and is_profane(t):
        ok = delete()
        if addressed(m):
            notice(chat, uid, "اهدى", m)
            return True
        return ok  # swallow only if actually deleted (admin rights present)
    if t and addressed(m) and is_rude(t):
        notice(chat, uid, "اهدى", m)  # stronger provocation aimed at Siraj: calm reply only, no deletion
        return True
    if t and addressed(m) and is_mild(t):
        notice(chat, uid, "الله يسامحك", m)  # light mistake / mild rudeness: forgiving reply only
        return True
    if is_forward(m) and member_count(chat) > 100:  # forwards allowed in groups of 100 or fewer
        return delete()
    if has_link(m) and not video_to_bot(m) and member_count(chat) > 100:  # groups of 100 or fewer: links allowed
        if delete():
            notice(chat, uid, "ممنوع الروابط", m)
            return True
    return False

JOINED = {}
DEVELOPER_JOINED = OrderedDict()


def greet_developer_join(chat):
    now = time.monotonic()
    with LOCK:
        previous = DEVELOPER_JOINED.get(chat)
        if previous is not None and now - previous < 120: return
        DEVELOPER_JOINED[chat] = now
        DEVELOPER_JOINED.move_to_end(chat)
        while len(DEVELOPER_JOINED) > 300: DEVELOPER_JOINED.popitem(last=False)
    if chat not in CONTESTS: send(chat, OWNER_JOIN_GREETING)


INTRO = ("أهلين، أنا سراج. إذا بدكم أردّ على النداء العادي مثل سراج سؤال، خلّوني مشرف. هيك بقدر أستقبل رسائل الجروب العادية، مش بس الأوامر. "
         "صلاحيات زي حذف الرسائل اختيارية. للخطوات افتحوا الخاص معي، اضغطوا Start وبعدين اختاروا كيف تضيف سراج؟")
def intro(chat):
    now = time.time()
    if now - JOINED.get(chat, 0) < 120: return
    JOINED[chat] = now
    send(chat, INTRO)

def on_member(cmu):
    c = cmu["chat"]
    if c["type"] not in ("group", "supergroup"): return
    old = cmu.get("old_chat_member", {}).get("status"); new = cmu.get("new_chat_member", {}).get("status")
    fr = cmu.get("from", {})
    if new in ("member", "administrator") and old in ("left", "kicked", None):
        reg_group(c["id"], c.get("title"), {"id": fr.get("id"), "name": clean_name(fr.get("first_name")) or fr.get("first_name", ""), "username": fr.get("username", "")})
        intro(c["id"])
    elif new in ("left", "kicked"):
        reg_group(c["id"], c.get("title"), None, active=False)

_RQ = r"(?:احك[يى](?:ل[يى]|لنا)?|قول(?:ل[يى]|لنا|[يى])?|قل[يى]|هات(?:ل[يى])?|جيب(?:ل[يى])?|عطن[يى]|اعطن[يى]|بد[يى]|بدنا|بتعرف|بتقدر|ممكن|سمعن[يى]|سمعنا|اسمعن[يى]|خبرن[يى]|اقرا(?:ل[يى])?)"
_NN = r"(?:نكتة|نكته|نكت|اغنية|اغنيه|اغاني|قصة|قصه|حكاية|حكايه|فزورة|فزوره|لغز|الغاز|لعبة|لعبه)"
GAMEREQ_RE = re.compile(r"(?<![\u0621-\u064A])" + _RQ + r"\s+(?:\S+\s+){0,1}?" + _NN + r"(?![\u0621-\u064A])|(?<![\u0621-\u064A])(?:غنيلي|غنيلنا|غني\s+لي|غني\s+لنا|نلعب|العب\s+معي|العب\s+معنا|تلعب\s+معي|تلعب\s+معنا|بدي\s+العب|بدنا\s+نلعب)(?![\u0621-\u064A])")

AUDIO_REQ_RE = re.compile(
    r"^(?:(?:بدي|بدنا|أريد|اريد|ممكن|شغل(?:لي|لنا)?|نزل(?:لي|لنا)?|هات(?:لي|لنا)?|جيب(?:لي|لنا)?|سمعني|سمعنا|اسمعني|ابعثلي|ابعتلي)\s+)*"
    r"(?P<kind>[أا]غني[ةه]|(?:ال)?[أا]غاني|song|[أا]نشود[ةه]|نشيد|(?:ال)?[أا]ناشيد|nasheed)"
    r"(?:\s+(?P<title>.+))?$", re.I)
AUDIO_TITLE_PREFIX = re.compile(r"^(?:اسمها|اسمه|بعنوان|عنوانها|اللي اسمها)\s+")


def audio_request(q):
    match = AUDIO_REQ_RE.fullmatch(q.strip())
    if match is None:
        return None
    title = AUDIO_TITLE_PREFIX.sub("", match["title"] or "").strip()
    return title, _qn(match["kind"]) in ("انشوده", "نشيد", "اناشيد", "الاناشيد", "nasheed")


GREETINGS = ("هيني معك، احكي.", "يا هلا، شو عندك؟", "معك، تفضّل.", "هلا والله، قول.", "سامعك، شو في؟")
GREETED_LAST = {}

def bare_name_greeting(chat):
    with LOCK:
        last = GREETED_LAST.get(chat)
        pick = random.choice([line for line in GREETINGS if line != last])
        if len(GREETED_LAST) > 600: GREETED_LAST.clear()
        GREETED_LAST[chat] = pick
        return pick

ACTIVITY_ADMIN = {}

def activity_allowed(chat, uid, m=None):
    if m and (m.get("sender_chat") or {}).get("id") == chat:
        return True  # authenticated Telegram anonymous group administrator
    if not uid: return False
    hit = ACTIVITY_ADMIN.get((chat, uid))
    if hit and time.time() - hit[0] < 30: return hit[1]
    r = tg("getChatMember", chat_id=chat, user_id=uid)
    ok = bool(r.get("ok") and (r.get("result") or {}).get("status") in ("creator", "administrator"))
    if r.get("ok"):
        if len(ACTIVITY_ADMIN) > 2000: ACTIVITY_ADMIN.clear()
        ACTIVITY_ADMIN[(chat, uid)] = (time.time(), ok)
    return ok

ACTIVITY_RE = re.compile(r"^(?:(?:بدي|بدنا|اعمل|بلش|ابد[اأ]|وقف|اوقف|الغ[ىي]?|هات|اعطيني|اعطينا)\s+)?(?:مسابقه|سوال|فزوره|لغز|حزوره|تحدي)(?:[\s؟?!.,،]|$)")

def activity_request(q):
    return bool(ACTIVITY_RE.search(q))

def activity_denied(chat, mid):
    return send(chat, "بدء الأسئلة والفوازير للمشرفين. بتقدر تجاوب وتشارك بأي جولة شغّالة.", mid)

def on_message(m):
    chat = m["chat"]["id"]; mid = m["message_id"]
    if quiz_owner_stats(m): return
    if OWNER_ID and m.get("from", {}).get("id") == OWNER_ID and m["chat"]["type"] == "private" and (m.get("text") or "").strip().lower() == "diag":
        w = tg("getWebhookInfo").get("result", {}); w.pop("url", None)
        return send(chat, json.dumps(w, ensure_ascii=False)[:3500])
    if m.get("from", {}).get("is_bot") and not (m.get("from", {}).get("id") == 1087968824 and (m.get("sender_chat") or {}).get("id") == chat):  # anonymous group admins (GroupAnonymousBot) are real people: answer them. anti-loop: ignore other bots, but still delete their spam
        if m["chat"]["type"] in ("group", "supergroup") and not from_channel(m) and spam_msg(m): spam_action(m)
        return
    for nm_ in m.get("new_chat_members", []) or []:
        JOIN_TS[(chat, nm_.get("id"))] = time.time()
        if not nm_.get("is_bot") and nm_.get("id"):
            ucmd("HSET", f"siraj:joined:{chat}", nm_["id"], json.dumps({"name": clean_full_name(nm_), "ts": int(time.time())}, ensure_ascii=False))
    if OWNER_ID and m.get("from", {}).get("id") == OWNER_ID and (_st := (m.get("text") or "").strip().lower().split("@")[0].strip()) and (_st in ("/stats", "stats/") or (_st == "stats" and m["chat"]["type"] == "private")):
        return send_long(chat, stats_text())
    if m["chat"]["type"] in ("group", "supergroup"):
        try: remember_all(m)
        except Exception as e: print("remember err", e)
        try: count_msg(m)
        except Exception as e: print("count err", e)
    if m["chat"]["type"] in ("group", "supergroup"):
        if any(is_verified_developer(u) for u in m.get("new_chat_members", [])):
            if chat not in CONTESTS and not _contest_message_was_quiet(m): greet_developer_join(chat)
        if any(u.get("id") == BOT_ID for u in m.get("new_chat_members", [])): return intro(chat)
        if moderate(m): return
    text = m.get("text") or m.get("caption") or ""
    if not text: return
    group = m["chat"]["type"] in ("group", "supergroup")
    if group:
        # A member can withdraw photo permission even during a silent contest.
        if addressed(m) and avatar_optin_command(m, strip_name(text), silent=chat in CONTESTS or _contest_message_was_quiet(m)):
            return
        received = getattr(TLS, "contest_at_receipt", None)
        if received is not None and received[0] == chat and received[1] is not CONTESTS.get(chat): return
        if _closed_contest_contains(m): return
        if check_open_answer(m): return
    is_addressed = addressed(m)
    q = strip_name(text) if is_addressed else text
    uid = m.get("from", {}).get("id", 0)
    if not is_addressed and not (group and _quick_topic(q)[0]): return
    if group:
        qn = _quiz_words(q)
        active = CONTESTS.get(chat)
        quiet = _contest_message_was_quiet(m)
        if active is not None or quiet:
            # Quiz scoring arrives separately through poll_answer. Only an exact
            # stop for this still-running contest can speak here.
            received = getattr(TLS, "contest_at_receipt", None)
            same_contest = received is None or (received[0] == chat and received[1] is active)
            if active is not None and same_contest and CONTEST_STOP_RE.fullmatch(qn):
                if not _closed_contest_contains(m) and activity_allowed(chat, uid, m):
                    contest_stop(chat, mid, expected=active)
            return
        if CONTEST_STOP_RE.fullmatch(qn): return
        quick_category, _ = _quick_topic(q)
        if quick_category:
            if not activity_allowed(chat, uid, m):
                if is_addressed: return activity_denied(chat, mid)
                return
            if chat not in CONTESTS: oneq_command(m, q)
            return
        if not is_addressed: return
        if CONTEST_REQUEST_RE.match(qn):
            if not allowed(chat, "msg", 300, 300): return
            if not activity_allowed(chat, uid, m): return activity_denied(chat, mid)
            if chat not in CONTESTS: contest_command(m, qn, True)
            return
    if not allowed(chat, "msg", 300, 300): return  # anti-abuse ceiling only, never blocks normal chat
    previous = getattr(TLS, "ordinary_reply_chat", None)
    previous_admin = getattr(TLS, 'admin_reply_context', None)
    TLS.ordinary_reply_chat = chat if group else None
    TLS.admin_reply_context = None
    try:
        sender = m.get('from') or {}
        if (group and not m.get('sender_chat') and not m.get('is_automatic_forward') and not is_forward(m)
                and type(uid) is int and uid > 0 and sender.get('is_bot') is not True and uid != OWNER_ID
                and directly_addressed(m, text, NAME_WORDS, BOT_USERNAME, BOT_ID)):
            TLS.admin_reply_context = AdminReplyContext(chat, mid, uid, clean_name(sender.get('first_name')))
        return _reply_to_addressed_message(m, text, q)
    finally:
        TLS.admin_reply_context = previous_admin
        TLS.ordinary_reply_chat = previous


def _reply_to_addressed_message(m, text, q):
    chat = m["chat"]["id"]; mid = m["message_id"]
    developer = is_verified_developer(m.get("from") or {}) and not m.get("sender_chat")
    ctx = getattr(TLS, 'admin_reply_context', None)
    if ctx is not None and _admin_form_command(ctx, q): return
    if ((m.get('sender_chat') or {}).get('id') == chat and _qn(q).strip(' ؟?!.،') in PREFERENCE_COMMANDS):
        return send(chat,'لاختيار الصيغة، خاطبني من حسابك الشخصي مش كمشرف مجهول.',mid)
    if (not q and any(w.lower() in text.lower() for w in NAME_WORDS + ["@" + BOT_USERNAME])) or (developer and _quiz_words(q) in {"", "هلا", "مرحبا", "اهلين", "السلام عليكم", "سلام"}):
        if ctx is not None: ctx.bare = True
        return send(chat, OWNER_GREETING if developer else bare_name_greeting(chat), mid)
    uid = m.get("from", {}).get("id", 0)
    adm = m["chat"]["type"] in ("group", "supergroup") and is_admin(chat, uid, m)
    if m["chat"]["type"] in ("group", "supergroup"):
        if adm and RETIRED_MUTE_RE.search(q.strip()):
            return send(chat, "وضع سكوت سراج اتلغى. بضل أردّ لما تناديني.", mid)
        if adm and admin_command(m, q): return
        if not adm and (admin_target(m)[0] or re.search(r"@[A-Za-z0-9_]{4,32}", m.get("text") or "")) and (UNDO_RE.search(_norm(q)) or BAN_RE.search(_norm(q)) or RESTRICT_RE.search(_norm(q)) or DELETE_RE.search(_norm(q))): return  # moderation commands from non-admins are ignored
        if adm:
            qn_ = _qn(q)
            if POSTS_OFF_RE.search(qn_): set_setting(chat, "posts", "0"); return send(chat, "تم. أوقفت المنشورات التلقائية في هالمجموعة. لإرجاعها: شغل المنشورات.", mid)
            if POSTS_ON_RE.search(qn_): set_setting(chat, "posts", "1"); return send(chat, "تم. رجعت المنشورات التلقائية.", mid)
            if NUDGE_OFF_RE.search(qn_): set_setting(chat, "nudge", "0"); return send(chat, "تم. أوقفت النكز للأعضاء. لإرجاعه: شغل النكز.", mid)
            if NUDGE_ON_RE.search(qn_): set_setting(chat, "nudge", "1"); return send(chat, "تم. رجع النكز للأعضاء.", mid)
    nm = clean_name(m.get("from", {}).get("first_name"))
    g = gender_of({"id": uid, "first_name": nm}, text)
    first = not is_met(chat, uid)
    place_ok = bool(PLACE_RE.search(q))
    if not first and nm:
        hh = load_hist(chat, uid)  # scrub stored name so the model stops reusing it
        for e in hh:
            for p in e.get("parts", []):
                if nm in p.get("text", ""):
                    p["text"] = p["text"].replace(nm, "الشخص")
    ghint = {"f": "أنثى: خاطبها بصيغة المؤنث العادية (إنتِ، تعبانة) بدون أي كشكشة، يعني ممنوع «كي» بآخر الكلمات (قل بدك وعندك وعليك مش بدّكي وعندكي وعليكي)", "m": "ذكر: خاطبه بصيغة المذكر (إنتَ، بدَّك، تعبان)", "": "الجنس غير معروف: خاطبه بصيغة المذكر افتراضياً (إنتَ، بدّك، عندك) وبدون أي ألقاب قرابة، ولا تستعمل المؤنث نهائياً"}[g]
    who = ("[المتحدث: %s، %s]" % (nm, ghint)) if (first and nm) else ("[المتحدث: %s]" % ghint)
    if adm: who = who[:-1] + "، " + ADMIN_HINT + "]"
    urls = [u for u in URL_RE.findall(text) if any(s in u for s in VID_SITES)]
    private = m["chat"]["type"] == "private"
    if private and q.startswith("/start"):
        welcome(chat, uid)
        return
    if DEV_RE.search(_norm(q)) or DEV_RE.search(q): return human_send(chat, DEV_REPLY, mid)
    if HELP_RE.search(_qn(q)): return send(chat, HELP_TEXT, mid)
    _ir = tg_image_request(q)
    if _ir:
        if _ir[0] == "card": return do_card(chat, _ir[1], mid)
        if _ir[0] == "surprise": return do_surprise(chat, mid)
        return do_image(chat, _ir[1], mid, _ir[2])
    if quran_request(m, q): return
    audio = audio_request(q)
    if audio is not None:
        title, nasheed = audio
        if len(title) > 100 or URL_RE.search(title):
            return send(chat, "اكتب اسم الأغنية أو النشيد من غير رابط.", mid)
        if not private and not 0 < member_count(chat) <= 50:
            return send(chat, "طلبات الأغاني والأناشيد بالخاص أو بمجموعة فيها 50 عضو أو أقل.", mid)
        return do_song(chat, title, mid, nasheed)
    if joke_command(m, q): return
    if not private and weekly_league_command(m, q): return
    if not private and player_rank_command(m, q): return
    if not private and quiz_replay_command(m, q): return
    if not private:
        manages_teams = _qn(q).rstrip("؟? .!") in ("شغل دوري الفرق", "وقف دوري الفرق")
        if team_command(m, q, admin=manages_teams and activity_allowed(chat, uid, m)): return
    if not private:
        qs = _qn(q)
        launches = activity_request(qs)
        if launches:
            if not activity_allowed(chat, uid, m): return activity_denied(chat, mid)
            if riddle_command(m, q): return
            if media_clue_command(m, q, started_by_admin=True): return
            if duel_command(m, q, started_by_admin=True): return
            if oneq_command(m, q): return
    if not private and (GAMEREQ_RE.search(_norm(q)) or GAMEREQ_RE.search(q)): return human_send(chat, "المشرف بيفتح المسابقات والأسئلة والفوازير، والكل بقدر يشارك. وإذا بدك نكتة اطلبها مني.", mid)
    if urls:
        if member_count(chat) > 20: return  # video downloads only in groups of 20 members or fewer
        return do_video(chat, urls[0], mid)
    try: tg("sendChatAction", chat_id=chat, action="typing")  # show typing while the AI computes
    except Exception: pass
    if NEWS_RE.search(q):
        try:
            t = news_reply(q, ghint)
            t = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", "", t).strip()
            return human_send(chat, kas(t) if g == "f" else masc(t), mid)
        except Exception as e: print("news err", repr(e))
    print("ai reply route", chat, mid)
    t = ai_reply(chat, q or "مرحبا", who=who, uid=uid, fem=(g == "f")) if q else None
    out = finalize_reply(chat, uid, nm, t or (random.choice(FIXED_CHAT) if not q else BUSY_MSG), first, place_ok)
    if developer:
        return human_send(chat, OWNER_GREETING + " " + masc(out), mid)
    human_send(chat, kas(out) if g == "f" else masc(out), mid)

SEEN = OrderedDict(); INFLIGHT = set(); SHUTTING = False
WEBHOOK_LIMIT = 96
WEBHOOK_QUEUED = 0
WEBHOOK_SLOTS = threading.BoundedSemaphore(WEBHOOK_LIMIT)
WEBHOOK_WORKERS = ThreadPoolExecutor(max_workers=16, thread_name_prefix="telegram")

def queue_update(upd):
    global WEBHOOK_QUEUED
    with LOCK:
        if SHUTTING or not WEBHOOK_SLOTS.acquire(blocking=False): return False
        WEBHOOK_QUEUED += 1
    def release():
        global WEBHOOK_QUEUED
        with LOCK:
            WEBHOOK_QUEUED -= 1
            WEBHOOK_SLOTS.release()
    message = upd.get("message") or {}
    chat = (message.get("chat") or {}).get("id")
    active_at_receipt = CONTESTS.get(chat)
    receipt = (chat, active_at_receipt) if active_at_receipt is not None else None
    def run():
        previous = getattr(TLS, "contest_at_receipt", None)
        TLS.contest_at_receipt = receipt
        try: handle(upd)
        finally:
            TLS.contest_at_receipt = previous
            release()
    try:
        WEBHOOK_WORKERS.submit(run)
        return True
    except RuntimeError:
        release()
        return False

def is_dup(uid_, durable=False):
    if uid_ is None: return False
    now = time.time()
    with LOCK:
        while SEEN and (now - next(iter(SEEN.values())) > 900 or len(SEEN) >= 8192):
            SEEN.popitem(last=False)
        if uid_ in SEEN: return True
        SEEN[uid_] = now
    if durable and UP_URL and UP_TOK:  # preserve dedup across restarts for commands and votes
        try:
            r = requests.get(f"{UP_URL}/set/siraj:upd:{uid_}/1/EX/900/NX", headers={"Authorization": f"Bearer {UP_TOK}"}, timeout=4)
            data = r.json()
            if r.ok and "result" in data and data["result"] is None: return True
            if not r.ok or "error" in data: print("dedup store unavailable", r.status_code)
        except Exception: pass
    return False

def handle(upd):
    message = upd.get("message") or {}
    # Routine group messages do not require a network round-trip before routing.
    important = "poll_answer" not in upd and (not message or (bool(message.get("chat")) and addressed(message)))
    if is_dup(upd.get("update_id"), durable=important): return
    t = threading.current_thread()
    with LOCK: INFLIGHT.add(t)
    try:
        try:
            mm = upd.get("message") or upd.get("my_chat_member") or upd.get("callback_query", {}).get("message") or {}
            cc = mm.get("chat", {})
            print("upd", upd.get("update_id"), list(k for k in upd if k != "update_id")[0], cc.get("id"), cc.get("type"), (cc.get("title") or "")[:20], "topic" if mm.get("is_topic_message") else "")
        except Exception: pass
        TLS.thread = ((upd.get("message") or {}).get("message_thread_id") if (upd.get("message") or {}).get("is_topic_message") else None)
        try:
            if cc.get("type") in ("group", "supergroup") and "message" in upd:
                gs_set(cc["id"], "upd", time.strftime("%m-%d %H:%M", time.gmtime()), throttle=30)
        except Exception: pass
        _handle(upd)
    finally:
        with LOCK: INFLIGHT.discard(t)

def _handle(upd):
    try:
        if "message" in upd: on_message(upd["message"])
        elif "callback_query" in upd: on_callback(upd["callback_query"])
        elif "my_chat_member" in upd: on_member(upd["my_chat_member"])
        elif "poll_answer" in upd: on_poll_answer(upd["poll_answer"])
    except Exception as e:
        import traceback; print("handle err", repr(e), traceback.format_exc()[-600:])



# ---------- Quran audio + group contests ----------
SURAHS = ["الفاتحة","البقرة","آل عمران","النساء","المائدة","الأنعام","الأعراف","الأنفال","التوبة","يونس","هود","يوسف","الرعد","إبراهيم","الحجر","النحل","الإسراء","الكهف","مريم","طه","الأنبياء","الحج","المؤمنون","النور","الفرقان","الشعراء","النمل","القصص","العنكبوت","الروم","لقمان","السجدة","الأحزاب","سبأ","فاطر","يس","الصافات","ص","الزمر","غافر","فصلت","الشورى","الزخرف","الدخان","الجاثية","الأحقاف","محمد","الفتح","الحجرات","ق","الذاريات","الطور","النجم","القمر","الرحمن","الواقعة","الحديد","المجادلة","الحشر","الممتحنة","الصف","الجمعة","المنافقون","التغابن","الطلاق","التحريم","الملك","القلم","الحاقة","المعارج","نوح","الجن","المزمل","المدثر","القيامة","الإنسان","المرسلات","النبأ","النازعات","عبس","التكوير","الانفطار","المطففين","الانشقاق","البروج","الطارق","الأعلى","الغاشية","الفجر","البلد","الشمس","الليل","الضحى","الشرح","التين","العلق","القدر","البينة","الزلزلة","العاديات","القارعة","التكاثر","العصر","الهمزة","الفيل","قريش","الماعون","الكوثر","الكافرون","النصر","المسد","الإخلاص","الفلق","الناس"]
def _qn(s):
    s = _norm(s or "")
    s = re.sub(r"[\u064B-\u0652\u0640]", "", s)
    s = s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    return s.strip()
SURAH_KEYS = [(i + 1, _qn(n)) for i, n in enumerate(SURAHS)]
SURAH_ALIAS = {36: ["ياسين"], 112: ["قل هو الله احد"], 3: ["ال عمران", "عمران"]}
QURAN_BASE = "https://server8.mp3quran.net/afs/%03d.mp3"      # Mishary Alafasy, full surah
AYAH_BASE = "https://everyayah.com/data/Alafasy_128kbps/%03d%03d.mp3"  # per ayah
QURAN_ASK_RE = re.compile(r"(?<![ء-ي])(?:قران|القران|تلاوه|سوره|ايه الكرسي|اية الكرسي)(?![ء-ي])")
QURAN_VERB_RE = re.compile(r"(?<![ء-ي])(?:بدي|بدنا|ابي|ابغي|ابغى|اريد|ارسل|ارسلي|اعطني|عطني|اعطنا|هات|هاتلي|سمعني|سمعنا|اسمعني|اسمعنا|اسمع|شغل|شغلي|ممكن|بتقدر|تسجيل|تسجيلات|صوتيه|تلاوه|اقرا|استمع)(?![ء-ي])")

def find_surah(q):
    qn = _qn(q)
    best = None
    for num, name in SURAH_KEYS:
        base = name[2:] if name.startswith("ال") else name
        for k in [base] + SURAH_ALIAS.get(num, []):
            k = k[2:] if k.startswith("ال") else k
            if len(k) < 2: continue
            if re.search(r"(?<![ء-ي])(?:ال)?" + re.escape(k) + r"(?![ء-ي])", qn):
                if not best or len(k) > best[1]: best = (num, len(k))
    return best[0] if best else None

RESOLVED = {}
def _http_size(url):
    try:
        r = requests.head(url, allow_redirects=True, timeout=15)
        RESOLVED[url] = r.url
        return int(r.headers.get("Content-Length", 0))
    except Exception: return 0

def send_quran_audio(chat, mid, num, ayah=None):
    name = SURAHS[num - 1]
    if ayah:
        url = AYAH_BASE % (num, ayah); cap = "سورة %s، الآية %d" % (name, ayah)
    else:
        url = QURAN_BASE % num; cap = "سورة %s" % name
    size = _http_size(url)
    kw = dict(chat_id=chat, caption=cap + "\nبصوت الشيخ مشاري العفاسي", title=cap, performer="مشاري العفاسي",
              reply_parameters={"message_id": mid, "allow_sending_without_reply": True})
    if 0 < size <= 19_000_000:
        r = tg("sendAudio", audio=RESOLVED.get(url, url), **kw)
        if r.get("ok"): return True
    if 0 < size <= 48_000_000:
        path = tempfile.mktemp(suffix=".mp3")
        try:
            with requests.get(url, stream=True, timeout=60) as rr:
                with open(path, "wb") as f:
                    for part in rr.iter_content(1 << 16): f.write(part)
            r = upload("sendAudio", "audio", chat, path, mid, caption=cap + "\nبصوت الشيخ مشاري العفاسي", title=cap, performer="مشاري العفاسي")
            if r.get("ok"): return True
        except Exception as e: print("quran upload err", repr(e))
        finally:
            try: os.remove(path)
            except Exception: pass
    send(chat, "تلاوة %s ملفها كبير ولا يمكن إرساله هنا مباشرة. يمكنك الاستماع إليها من هذا الرابط:\n%s" % (name, url), mid)
    return True

def quran_request(m, q):
    """Returns True if the message was a Quran audio request and was handled."""
    chat = m["chat"]["id"]; mid = m["message_id"]
    qn = _qn(q)
    if not QURAN_ASK_RE.search(qn): return False
    if not QURAN_VERB_RE.search(qn): return False
    if re.search(r"ايه الكرسي", qn):
        send_quran_audio(chat, mid, 2, 255); return True
    num = find_surah(q)
    if num:
        am = re.search(r"(?<![ء-ي])ايه\s*(?:رقم\s*)?(\d{1,3})", qn)
        send_quran_audio(chat, mid, num, int(am.group(1)) if am else None); return True
    human_send(chat, "أي سورة تريد؟ اكتب مثلاً: سراج، سورة الكهف.", mid)
    return True

# ----- contests -----
QBANK = [
 ("كم عدد سور القرآن الكريم؟", ["100", "110", "114", "120"], 2),
 ("ما أطول سورة في القرآن الكريم؟", ["البقرة", "آل عمران", "النساء", "المائدة"], 0),
 ("ما أقصر سورة في القرآن الكريم؟", ["الكوثر", "الإخلاص", "العصر", "النصر"], 0),
 ("كم عدد أركان الإسلام؟", ["3", "4", "5", "6"], 2),
 ("في أي شهر نزل القرآن الكريم؟", ["رجب", "شعبان", "رمضان", "شوال"], 2),
 ("ما اسم الغار الذي نزل فيه الوحي أول مرة على النبي محمد ﷺ؟", ["غار ثور", "غار حراء", "غار أحد", "غار عرفة"], 1),
 ("من هو أول الخلفاء الراشدين؟", ["عمر بن الخطاب", "عثمان بن عفان", "أبو بكر الصديق", "علي بن أبي طالب"], 2),
 ("كم عدد الصلوات المفروضة في اليوم والليلة؟", ["3", "4", "5", "6"], 2),
 ("ما السورة التي تُسمى عروس القرآن؟", ["الرحمن", "يس", "الملك", "الكهف"], 0),
 ("من النبي الذي ابتلعه الحوت؟", ["يونس", "موسى", "نوح", "صالح"], 0),
 ("في أي مدينة وُلد النبي محمد ﷺ؟", ["المدينة المنورة", "مكة المكرمة", "الطائف", "القدس"], 1),
 ("إلى أي مدينة هاجر النبي ﷺ؟", ["الطائف", "القدس", "المدينة المنورة", "الحبشة"], 2),
 ("ما القبلة الأولى للمسلمين؟", ["المسجد الأقصى", "مسجد قباء", "المسجد النبوي", "جبل أحد"], 0),
 ("من النبي الملقب بخليل الله؟", ["موسى", "إبراهيم", "عيسى", "إسماعيل"], 1),
 ("من الملك الموكل بالوحي؟", ["ميكائيل", "إسرافيل", "جبريل", "مالك"], 2),
 ("ما أول غزوة كبرى في الإسلام؟", ["أحد", "الخندق", "بدر", "حنين"], 2),
 ("ما اسم والدة النبي عيسى عليه السلام؟", ["آسية", "مريم", "هاجر", "خديجة"], 1),
 ("من فتح القسطنطينية؟", ["محمد الفاتح", "صلاح الدين الأيوبي", "هارون الرشيد", "طارق بن زياد"], 0),
 ("من القائد الذي حرّر بيت المقدس من الصليبيين عام 583 هجري؟", ["قطز", "صلاح الدين الأيوبي", "بيبرس", "نور الدين زنكي"], 1),
 ("في أي معركة هُزم المغول بقيادة سيف الدين قطز؟", ["حطين", "عين جالوت", "اليرموك", "القادسية"], 1),
 ("كم عدد القارات؟", ["5", "6", "7", "8"], 2),
 ("ما أكبر قارة في العالم؟", ["أفريقيا", "آسيا", "أوروبا", "أمريكا الشمالية"], 1),
 ("ما أكبر محيط في العالم؟", ["الأطلسي", "الهندي", "الهادئ", "المتجمد الشمالي"], 2),
 ("ما أعلى جبل في العالم؟", ["كليمنجارو", "إفرست", "مون بلان", "أكونكاغوا"], 1),
 ("ما عاصمة مصر؟", ["الإسكندرية", "القاهرة", "الجيزة", "أسوان"], 1),
 ("ما عاصمة المملكة العربية السعودية؟", ["جدة", "مكة المكرمة", "الرياض", "الدمام"], 2),
 ("ما عاصمة اليابان؟", ["كيوتو", "أوساكا", "طوكيو", "هيروشيما"], 2),
 ("ما أكبر دولة عربية من حيث المساحة؟", ["السعودية", "السودان", "الجزائر", "ليبيا"], 2),
 ("ما أصغر دولة في العالم من حيث المساحة؟", ["موناكو", "الفاتيكان", "سان مارينو", "ليختنشتاين"], 1),
 ("ما الكوكب الأقرب إلى الشمس؟", ["الزهرة", "عطارد", "المريخ", "الأرض"], 1),
 ("ما الكوكب المعروف بالكوكب الأحمر؟", ["المريخ", "المشتري", "زحل", "عطارد"], 0),
 ("ما أكبر كوكب في المجموعة الشمسية؟", ["زحل", "المشتري", "نبتون", "الأرض"], 1),
 ("كم عدد أسنان الإنسان البالغ؟", ["28", "30", "32", "36"], 2),
 ("ما الغاز الذي يحتاجه الإنسان للتنفس؟", ["النيتروجين", "الأكسجين", "الهيدروجين", "ثاني أكسيد الكربون"], 1),
 ("ما العنصر الذي رمزه الكيميائي Au؟", ["الفضة", "الحديد", "الذهب", "النحاس"], 2),
 ("كم يساوي 12 × 12؟", ["124", "132", "144", "154"], 2),
 ("ما أسرع حيوان بري؟", ["الأسد", "الفهد", "الحصان", "النمر"], 1),
 ("ما أكبر عضو في جسم الإنسان؟", ["الكبد", "الرئتان", "الجلد", "الدماغ"], 2),
 ("ما الحيوان المعروف بسفينة الصحراء؟", ["الحصان", "الجمل", "الفيل", "الحمار"], 1),
 ("ما أكبر حيوان على وجه الأرض؟", ["الفيل", "القرش الأبيض", "الحوت الأزرق", "الزرافة"], 2),
 ("كم عدد ألوان قوس قزح؟", ["5", "6", "7", "8"], 2),
 ("كم عدد أيام السنة الميلادية العادية؟", ["360", "364", "365", "366"], 2),
]
if QB and QB.ALL_Q: QBANK = QB.ALL_Q
Q_CATEGORIES = {question_id(row): category for category, rows in QB.CATS.items() for row in rows} if QB else {}
Q_VARIETY_LEVELS = {question_id(row): QB.VARIETY_LEVELS[row[0]]
                    for row in QB.ALL_Q if row[0] in QB.VARIETY_LEVELS} if QB else {}
QUESTION_ROTATION = Rotation(lambda key: uget(key), lambda key, data, ex: uset(key, data, ex=ex))
CONTEST_ANSWER_SECONDS = 15
CONTEST_INTERMISSION_SECONDS = 7  # Keep the existing gap after each poll closes.
CONTESTS = {}   # chat -> dict
POLLS = {}      # poll_id -> dict(chat, ci, first, dq, date)
CONTEST_LOCK = threading.Lock()
CONTEST_WINDOW_LOCK = threading.Lock()
CONTEST_WINDOWS = OrderedDict()  # chat -> recent (start, end) Unix-second intervals
CONTEST_WINDOW_TTL = 24 * 3600
CONTEST_WINDOW_LIMIT = 8192
ROUND_GUARD = RoundGuard()
_CONTEST_START_VERB = r"(?:اريد|بدي|بدنا|نفسي ب|اعمل|اعملي|بلش|ابد[اأ]|هات|اعطيني|اعطينا|ممكن)"
CONTEST_REQUEST_RE = re.compile(rf"^(?:{_CONTEST_START_VERB}\s+)?مسابقه(?:\b|$)")
CONTEST_STOP_RE = re.compile(r"(?:وقف|اوقف|الغ|الغي|انه|انهي|اقفل|كفايه|خلص)\s+(?:ال)?مسابقه")
_QUIZ_COUNTS = {"ثلاث": 3, "ثلاثه": 3, "اربع": 4, "اربعه": 4, "خمس": 5, "خمسه": 5,
                "ست": 6, "سته": 6, "سبع": 7, "سبعه": 7, "ثمان": 8, "ثمانيه": 8,
                "تسع": 9, "تسعه": 9, "عشر": 10, "عشره": 10, "عشرين": 20, "عشرون": 20}
_QUIZ_COUNT = re.compile(r"(?<!\w)(?:\d+|" + "|".join(_QUIZ_COUNTS) + r")(?!\w)")
_QUIZ_FILLER = re.compile(r"(?<![ء-ي])(?:لو سمحت(?:ي)?|تكون|مكونه|عدد|اسيله|اساله|سوالا?|عن|في|حول|من|مع|بموضوع)(?![ء-ي])")
_QUIZ_MIXED = {"عشوايي", "عشواييه", "عشواييا", "منوع", "منوعه", "منوعات", "مختلط", "مختلطه"}



def _quiz_words(value):
    text = _qn(value).strip(" ؟?!.،,:؛-«»")
    return re.sub(r"^(?:يا\s+)+", "", text).strip(" ؟?!.،,:؛-«»")


def _closed_contest_contains(message):
    sent = message.get("date")
    if type(sent) is not int: return False
    chat = message["chat"]["id"]
    now = int(time.time())
    if not now - CONTEST_WINDOW_TTL <= sent <= now: return False
    with CONTEST_WINDOW_LOCK:
        for end, group, start in reversed(CONTEST_WINDOWS):
            if end < sent: break
            if group == chat and start <= sent: return True
    return False


def _contest_message_was_quiet(message):
    receipt = getattr(TLS, "contest_at_receipt", None)
    return ((receipt is not None and receipt[0] == message["chat"]["id"])
            or _closed_contest_contains(message))


def _finish_contest_state(chat):
    with CONTEST_LOCK:
        state = CONTESTS.get(chat)
        if state and "quiet_start" in state:
            end = int(time.time())
            with CONTEST_WINDOW_LOCK:
                CONTEST_WINDOWS[(end, chat, state["quiet_start"])] = None
                while CONTEST_WINDOWS and (len(CONTEST_WINDOWS) > CONTEST_WINDOW_LIMIT
                        or next(iter(CONTEST_WINDOWS))[0] < end - CONTEST_WINDOW_TTL):
                    CONTEST_WINDOWS.popitem(last=False)
        CONTESTS.pop(chat, None)


def send_html(chat, text, reply_to=None):
    kw = dict(chat_id=chat, text=noemo(text)[:4000], parse_mode="HTML", disable_web_page_preview=True)
    if reply_to: kw["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
    return tg("sendMessage", **kw)

def mention(uid, name):
    return '<a href="tg://user?id=%s">%s</a>' % (uid, _html.escape(str(name or "مشارك")))

def add_points(chat, uid, name, n=1):
    if name: ucmd("HSET", f"siraj:an:{chat}", uid, name)
    _quiz_stat(chat, "answers")
    total = ucmd("HINCRBY", f"siraj:pts:{chat}", uid, n)
    if total is not None:
        week = week_key()
        key = f"siraj:league:{chat}:{week}"
        # Set retention only on initial use per process. EXPIRE does not reset the score.
        if ucmd("ZINCRBY", key, n, uid) is not None:
            _league_expire(chat, week, key)
    return total

def get_points(chat, uid):
    r = ucmd("HGET", f"siraj:pts:{chat}", uid)
    try: return int(r) if r else 0
    except Exception: return 0

def contest_start(chat, mid, n, cat=None):
    slot, reason = ROUND_GUARD.reserve(chat, "contest")
    if slot is None:
        return send(chat, "سراج عم يجهّز تحديث، جرّب بعد شوي." if reason == "maintenance"
                    else "في جولة شغّالة بهالمجموعة هسا.", mid)
    submitted = False
    created = False
    try:
        with CONTEST_LOCK:
            if chat in CONTESTS:
                return send(chat, "هناك مسابقة جارية الآن في هذه المجموعة.", mid)
            bank = QB.CATS.get(cat, QBANK) if (QB and cat) else QBANK
            if QB and cat in QB.VARIETY_CATEGORIES:
                qs = QUESTION_ROTATION.choose(chat, bank, n, difficulty=Q_VARIETY_LEVELS)
            else:
                qs = QUESTION_ROTATION.choose(chat, bank, n, None if cat else Q_CATEGORIES)
            CONTESTS[chat] = {"scores": {}, "names": {}, "fast": {}, "stop": False, "total": len(qs), "quiet_start": int(time.time())}
            created = True
        title = ("مسابقة %s" % cat) if cat else "مسابقة منوعات"
        send(chat, "تبدأ الآن %s من %d أسئلة.\nلكل سؤال %d ثانية، ولكل إجابة صحيحة نقطة، وأول إجابة صحيحة لكل سؤال إلها نقطة سرعة إضافية. الترتيب بمجموع النقاط.\nبالتوفيق للجميع." % (title, len(qs), CONTEST_ANSWER_SECONDS))
        thread_id = getattr(TLS, "thread", None)
        threading.Thread(target=contest_run, args=(chat, qs, thread_id, slot), daemon=False).start()
        submitted = True
        _quiz_stat(chat, "contest", "cat:" + (cat or "منوعات"))
    finally:
        if not submitted:
            if created:
                _finish_contest_state(chat)
            ROUND_GUARD.done(chat, slot)

def contest_run(chat, qs, thread_id=None, slot=None):
    TLS.thread = thread_id
    poll_id = None
    last_closed = None
    try:
        time.sleep(4)
        for i, (q, opts, ci) in enumerate(qs):
            c = CONTESTS.get(chat)
            if not c or c["stop"]: break
            order = list(range(4)); random.shuffle(order)
            o2 = [opts[k] for k in order]; ci2 = order.index(ci)
            r = tg("sendPoll", chat_id=chat, question="السؤال %d من %d: %s" % (i + 1, len(qs), q), options=[{"text": option} for option in o2], type="quiz",
                   correct_option_ids=[ci2], is_anonymous=False, open_period=CONTEST_ANSWER_SECONDS, **quiz_explanation(q))
            if r.get("ok"):
                poll_id = r["result"]["poll"]["id"]
                c["asked"] = c.get("asked", 0) + 1
                POLLS[poll_id] = {"chat": chat, "ci": ci2, "first": False, "until": time.monotonic() + CONTEST_ANSWER_SECONDS + CONTEST_INTERMISSION_SECONDS}
            else:
                print("poll fail", r.get("description")); send(chat, "تعذر إرسال السؤال. تأكد أن لدي صلاحية إرسال الاستطلاعات."); break
            for _ in range(CONTEST_ANSWER_SECONDS + CONTEST_INTERMISSION_SECONDS):
                time.sleep(1)
                if CONTESTS.get(chat, {}).get("stop"): break
            with CONTEST_LOCK:
                POLLS.pop(poll_id, None)
            poll_id = None
            if not CONTESTS.get(chat, {}).get("stop"): last_closed = (q, opts, ci)
        if last_closed: remember_last_closed(chat, last_closed)
        finish_contest(chat)
    except Exception as e: print("contest err", repr(e))
    finally:
        if poll_id is not None: POLLS.pop(poll_id, None)
        _finish_contest_state(chat)
        if slot is not None: ROUND_GUARD.done(chat, slot)
        TLS.thread = None

# ---------- animated winner celebration (opt-in avatar, one message, text fallback) ----------
def _avatar_key(chat): return f"siraj:avatar_ok:{chat}"

def avatar_optin_command(m, q, *, silent=False):
    """A member explicitly authorizes only their own photo in this group."""
    qn = _qn(q).strip(" ؟?!.،")
    on = qn in ("اظهر صورتي", "اظهر صورتي ببطاقه الفوز", "اظهر صورتي بالفوز", "اوافق على عرض صورتي ببطاقه الفوز")
    off = qn in ("لا تظهر صورتي", "وقف عرض صورتي", "الغ عرض صورتي", "اخف صورتي")
    if not (on or off): return False
    sender = m.get("from") or {}
    chat = m["chat"]["id"]; uid = sender.get("id")
    if not uid or sender.get("is_bot") or m.get("sender_chat") or m["chat"].get("type") not in ("group", "supergroup"):
        return False
    try:
        changed = ucmd("HSET", _avatar_key(chat), uid, "podium:on" if on else "off", checked=True)
        if changed not in (0, 1): raise RuntimeError("preference write not confirmed")
    except Exception:
        if not silent: send(chat, "ما قدرت أحفظ اختيارك. جرّب مرة ثانية.", m["message_id"])
        return True
    if not silent:
        text = ("إذا فزت، ممكن تظهر صورتك في بطاقة الفوز بهالمجموعة بس. لإيقافها اكتب: سراج لا تظهر صورتي."
                if on else "شلت السماح بعرض صورتك في بطاقات الفوز الجديدة بهالمجموعة.")
        send(chat, text, m["message_id"])
    return True


def _podium_photo_allowed(chat, uid):
    try:
        return ucmd("HGET", _avatar_key(chat), uid, checked=True) == "podium:on"
    except Exception:
        return False


def _winner_avatar(chat, uid):
    """An accessible Telegram photo is still never reused without group opt-in."""
    try:
        if not _podium_photo_allowed(chat, uid): return None
        ph = tg("getUserProfilePhotos", user_id=uid, limit=1)
        sizes = ((ph.get("result") or {}).get("photos") or [[]])[0]
        if not sizes: return None
        pick = min(sizes, key=lambda p: abs(p.get("width", 0) - 160))
        fp = (tg("getFile", file_id=pick["file_id"]).get("result") or {}).get("file_path")
        if not fp: return None
        raw = requests.get(f"https://api.telegram.org/file/bot{TOKEN}/{fp}", timeout=15).content
        from PIL import Image
        import io
        im = Image.open(io.BytesIO(raw)); im.load(); return im
    except Exception as e:
        print("avatar skip", type(e).__name__); return None

def send_winner_celebration(chat, uid, name, score, total, caption_html, avatar=None, send_fn=None):
    """One message: animated card with the full results as caption. Falls back to the plain text message."""
    path = None
    try:
        import celebrate
        if len(caption_html) > 1000: raise ValueError("caption too long")
        if avatar is None and not legacy_auto_quiet(chat): avatar = _winner_avatar(chat, uid)
        gender = gender_of({"id": uid, "first_name": name}, "")
        title = "مبروك الفائزة" if gender == "f" else "مبروك الفائز"
        sub = "%d من %d إجابات صحيحة" % (score, total) if total else "فائز المسابقة"
        gif = celebrate.render_gif(name, title, sub, avatar, _ar, _font, lambda d, t, f: d.textlength(t, font=f))
        fd, path = tempfile.mkstemp(suffix=".gif"); os.close(fd)
        with open(path, "wb") as f: f.write(gif)
        r = (send_fn or upload)("sendAnimation", "animation", chat, path, None, caption=noemo(caption_html), parse_mode="HTML")
        if r.get("ok"): return r
        print("celebration rejected", r.get("error_code"))
    except Exception as e:
        print("celebration fallback", type(e).__name__)
    finally:
        if path:
            try: os.unlink(path)
            except Exception: pass
    return send_html(chat, caption_html)

def send_contest_podium(chat, leaders, points, caption):
    """One contest result; no winner is singled out during a multi-way tie."""
    path = None
    attempted = False
    try:
        import celebrate
        visible = _html.unescape(re.sub(r"<[^>]*>", "", caption))
        if len(visible.encode("utf-16-le")) // 2 > 1024: raise ValueError("caption too long")
        portraits = []
        if len(leaders) <= 2:
            quiet = legacy_auto_quiet(chat)
            portraits = [(name, None if quiet else _winner_avatar(chat, uid))
                         for uid, name in leaders]
        gif = celebrate.render_podium_gif(portraits, len(leaders), points, _ar, _font)
        # Photo requests and rendering can take time. Honor an intervening revoke.
        if any(image is not None for _, image in portraits):
            permitted = [(name, image if image is not None and _podium_photo_allowed(chat, uid) else None)
                         for (uid, _), (name, image) in zip(leaders, portraits)]
            if any(old is not None and new is None for (_, old), (_, new) in zip(portraits, permitted)):
                gif = celebrate.render_podium_gif(permitted, len(leaders), points, _ar, _font)
        with tempfile.NamedTemporaryFile(suffix=".gif", delete=False) as f:
            path = f.name
            f.write(gif)
        attempted = True
        result = upload("sendAnimation", "animation", chat, path, None, caption=noemo(caption), parse_mode="HTML")
        if result.get("ok"): return result
        # Fall back after an explicit, non-throttling Telegram rejection; an
        # ambiguous failure may already have produced a visible card.
        status = result.get("error_code")
        if result.get("suppressed") or type(status) is not int or not (400 <= status < 500) or status == 429:
            return result
    except Exception as exc:
        if attempted:
            print("contest card delivery uncertain", type(exc).__name__)
            return {}
        print("contest card fallback", type(exc).__name__)
    finally:
        if path:
            try: os.unlink(path)
            except OSError: pass
    return send_html(chat, caption)


def finish_contest(chat):
    c = CONTESTS.get(chat) or {}
    fast = c.get("fast", {})
    recorded = c.get("correct")
    names = c.get("names", {})
    def right(uid, pts):
        return recorded.get(uid, 0) if recorded is not None else max(0, pts - fast.get(uid, 0))
    def display_name(uid):
        return names.get(uid) or "مشارك"
    ordered = sorted(((pts, uid) for uid, pts in c.get("scores", {}).items()), key=lambda item: -item[0])
    if not ordered:
        return send(chat, "انتهت المسابقة. لم تُسجَّل إجابات صحيحة.")
    buckets = {}
    for pts, uid in ordered:
        buckets.setdefault(pts, []).append(uid)
    asked = c.get("asked", c.get("total", 0))
    labels = ["الأول", "الثاني", "الثالث", "الرابع", "الخامس"]
    lines = ["<b>نتائج مسابقة سراج</b>", ""]
    remaining = 5
    for place, (pts, group) in enumerate(buckets.items()):
        if not remaining: break
        shown = group[:remaining]
        mark = " (تعادل)" if len(group) > 1 else ""
        lines.append(f"<b>المركز {labels[place]}{mark}:</b> {pts} نقطة")
        for uid in shown:
            correct = right(uid, pts)
            base = f"{correct} من {asked} صح" if asked else f"{correct} صح"
            lines.append(f"{mention(uid, display_name(uid))} ({base}، سرعة: +{fast.get(uid, 0)})")
        if extra := len(group)-len(shown):
            lines.append(f"وفي {extra} غيرهم بنفس المركز.")
        lines.append("")
        remaining -= len(shown)
    lines.append("كل صح بنقطة، وأول صح بكل سؤال إله نقطة سرعة إضافية. المجموع المتساوي إله نفس المركز.")
    points, first = next(iter(buckets.items()))
    if len(first) == 1:
        total = get_points(chat, first[0])
        if total: lines.append(f"رصيد الفائز في المجموعة: {total} نقطة.")
    leaders = [(uid, display_name(uid)) for uid in first]
    r = send_contest_podium(chat, leaders, points, "\n".join(lines))
    try:
        if r.get("ok") and r["result"].get("message_id"):
            tg("pinChatMessage", chat_id=chat, message_id=r["result"]["message_id"], disable_notification=True)
    except Exception: pass


def on_poll_answer(pa):
    pid = pa.get("poll_id")
    if not pid or not pa.get("option_ids"): return
    ent = POLLS.get(pid)
    if ent and ent.get("until", float("inf")) <= time.monotonic():
        POLLS.pop(pid, None)
        return
    if not ent:
        raw = uget(f"siraj:daily:poll:{pid}")
        if not raw: return
        try: ent = POLLS.setdefault(pid, dict(json.loads(raw), restored_daily=True, until=time.monotonic() + 2 * 86400))
        except (TypeError, ValueError): return
    chat, ci = ent["chat"], ent["ci"]
    u = pa.get("user") or {}
    uid = u.get("id")
    if not uid or pa.get("option_ids") != [ci]: return
    # Telegram sends this user's display name alongside the ballot. Keep its
    # spelling, accents and punctuation; drop invisible controls and bound length.
    raw = " ".join((u.get("first_name") or "", u.get("last_name") or ""))
    raw = "".join(ch for ch in raw if not unicodedata.category(ch).startswith("C"))
    nm = " ".join(raw.split())[:72] or clean_full_name(u)
    if ent.get("dq"):  # سؤال اليوم / سؤال سريع: أول إجابة صحيحة تُعلن فوراً
        if not ent.get("first"):
            with CONTEST_LOCK:
                if ent.get("first"): return
                if ent.get("daily") or ent.get("restored_daily"):
                    claim = ucmd("SET", f"siraj:daily:won:{pid}", "1", "NX", "EX", 2 * 86400)
                    if claim != "OK": return
                ent["first"] = True
            uset(f"siraj:dq:{chat}", json.dumps({"uid": uid, "name": nm}, ensure_ascii=False), ex=3 * 86400)
            add_points(chat, uid, nm, 1)
            send_html(chat, "إجابة صحيحة، وأول واحد: %s. أحسنت." % mention(uid, nm))
        return
    with CONTEST_LOCK:
        c = CONTESTS.get(chat)
        if not c or c.get("stop") or POLLS.get(pid) is not ent: return
        credited = ent.setdefault("credited", set())
        if uid in credited: return
        credited.add(uid)
        bonus = not ent.get("first")
        if bonus:
            ent["first"] = True
            c["fast"][uid] = c["fast"].get(uid, 0) + 1
        pts = 2 if bonus else 1
        c["scores"][uid] = c["scores"].get(uid, 0) + pts
        correct = c.setdefault("correct", {})
        correct[uid] = correct.get(uid, 0) + 1
        c["names"][uid] = nm
    add_points(chat, uid, nm, pts)
    add_team_points(chat, uid, pts)

REPLAY_TTL_SECONDS = 86400

def remember_last_closed(chat, row):
    question, opts, correct = row
    explanation = QB.EXPLANATIONS.get(question) if QB else None
    payload = {"question": question, "answer": opts[correct], "explanation": explanation}
    uset(f"siraj:quiz:replay:{chat}", json.dumps(payload, ensure_ascii=False), ex=REPLAY_TTL_SECONDS)

def quiz_replay_command(m,q):
    if _qn(q).rstrip("؟? .!") not in ("اعاده السوال", "ارجع السوال", "اشرح السوال"): return False
    chat, mid = m["chat"]["id"], m["message_id"]
    if not allowed(chat, "quiz_replay", 5): return True
    if chat in CONTESTS or DUELS.active(chat):
        send(chat, "استنّى لحد ما تخلص الجولة، وبعدها منراجع السؤال.", mid)
        return True
    try: p = json.loads(uget(f"siraj:quiz:replay:{chat}") or "{}")
    except (TypeError, ValueError): p = {}
    if not p.get("question"):
        send(chat, "ما في سؤال من مسابقة خلصت خلال آخر يوم للمراجعة.", mid)
    else:
        lines = [p["question"], "الجواب الصح: " + p["answer"]]
        if p.get("explanation"): lines.append(p["explanation"])
        send(chat, "\n".join(lines), mid)
    return True

MEDIA_CLUE_DIR = os.path.join(os.path.dirname(__file__), "assets", "clues")

def media_clue_command(m, q, started_by_admin=False):
    norm = _qn(q).rstrip("؟? .!")
    if norm not in ("سوال صوره", "سوال صوت", "سوال صوره وصوت"): return False
    chat, mid = m["chat"]["id"], m["message_id"]
    if not started_by_admin:
        activity_denied(chat, mid)
        return True
    if chat in CONTESTS or DUELS.active(chat):
        send(chat, "استنوا لحد ما تخلص الجولة الحالية.", mid)
        return True
    if not allowed(chat, "media_clue", 2, 600): return True
    path = None
    try:
        audio = norm == "سوال صوت" or (norm == "سوال صوره وصوت" and random.choice((True,False)))
        if audio:
            index = random.randrange(len(AUDIO_CLUES))
            _, question, options, correct = AUDIO_CLUES[index]
            sent = upload("sendAudio", "audio", chat, os.path.join(MEDIA_CLUE_DIR, f"tones-{index}.mp3"), mid, caption="اسمعوا المقطع لسؤال الجولة.")
        else:
            kind, question, options, correct = random.choice(PHOTO_CLUES)
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
                path = f.name
                f.write(image_clue(kind))
            sent = upload("sendPhoto", "photo", chat, path, mid, caption="شوفوا الصورة لسؤال الجولة.")
        if not sent.get("ok"):
            send(chat, "مش قادر أرسل المقطع أو الصورة هسا.", mid)
            return True
        order = random.sample(range(4), 4)
        ci = order.index(correct)
        result = tg("sendPoll", chat_id=chat, question=question, options=[{"text": options[i]} for i in order],
                    type="quiz", correct_option_ids=[ci], is_anonymous=False, open_period=30)
        if result.get("ok"):
            POLLS[result["result"]["poll"]["id"]] = {"chat": chat, "ci": ci, "first": False, "dq": True, "until": time.monotonic()+40}
        else:
            send(chat, "تعذّر إرسال سؤال الجولة.", mid)
    except (OSError, ValueError):
        send(chat, "تعذّر تجهيز الجولة هسا.", mid)
    finally:
        if path:
            try: os.unlink(path)
            except OSError: pass
    return True

TEAMS = {"الزيتون": "olive", "البحر": "sea"}
TEAM_LABEL = {val:key for key,val in TEAMS.items()}

def team_command(m, q, admin=False):
    norm = _qn(q).rstrip("؟? .!")
    action = None
    label = None
    if norm in ("ترتيب الفرق", "دوري الفرق", "فريقي"):
        action = norm
    elif (match := re.fullmatch(r"(?:انضم لفريق|فريق) (الزيتون|البحر)", norm)):
        action, label = "join", match[1]
    elif norm == "اترك فريقي":
        action = "leave"
    elif norm in ("شغل دوري الفرق", "وقف دوري الفرق"):
        action = "manage"
    if not action: return False
    chat, mid = m["chat"]["id"], m["message_id"]
    uid = (m.get("from") or {}).get("id")
    if not allowed(chat,"teams",12): return True
    if action == "manage":
        if not admin:
            activity_denied(chat,mid)
            return True
        new = "0" if norm.startswith("وقف") else "1"
        set_setting(chat,"team_league",new)
        send(chat,"دوري الفرق تفعّل بهالمجموعة." if new=="1" else "وقّفت دوري الفرق بهالمجموعة.",mid)
        return True
    if get_setting(chat,"team_league","0") != "1":
        send(chat,"دوري الفرق مش مفعّل هون. المشرف بقدر يكتب «سراج شغّل دوري الفرق».",mid)
        return True
    key = f"siraj:team:members:{chat}"
    if action in ("join", "leave", "فريقي") and (not uid or m.get("sender_chat")):
        send(chat,"اكتب الأمر من حسابك الشخصي.",mid)
    elif action == "join":
        if ucmd("HSET",key,uid,TEAMS[label]) is None:
            send(chat,"ما قدرت أسجّلك هسا؛ جرّب بعد شوي.",mid)
        else: send(chat,"انضمّيت لفريق «"+label+"». نقاطك الجاية بتحسب إله.",mid)
    elif action == "leave":
        if ucmd("HDEL",key,uid) is None: send(chat,"ما قدرت أشيلك من الفريق هسا.",mid)
        else: send(chat,"طلعت من فريقك. النقاط اللي جمعتها قبله بتضل للفريق.",mid)
    elif action == "فريقي":
        team = ucmd("HGET",key,uid)
        tag = TEAM_LABEL.get(team)
        send(chat, "فريقك: «"+tag+"»." if tag else "ما إلك فريق هسا. انضم بالكتابة: «سراج فريق الزيتون» أو «سراج فريق البحر».", mid)
    else:
        rank = ucmd("HMGET", f"siraj:team:score:{chat}:{week_key()}", "olive", "sea")
        if rank is None:
            send(chat,"مش قادر أجيب ترتيب الفرق هسا.",mid)
        else:
            send(chat,f"دوري الفرق هالأسبوع:\nالزيتون: {rank[0] or 0} نقطة\nالبحر: {rank[1] or 0} نقطة",mid)
    return True

TEAM_EXPIRY = set()
def add_team_points(chat, uid, points):
    if get_setting(chat,"team_league","0") != "1": return
    member = ucmd("HGET",f"siraj:team:members:{chat}",uid)
    if member not in TEAM_LABEL: return
    key = f"siraj:team:score:{chat}:{week_key()}"
    if ucmd("HINCRBY",key,member,points) is not None and key not in TEAM_EXPIRY:
        if ucmd("EXPIRE",key,21*86400) == 1:
            if len(TEAM_EXPIRY)>500: TEAM_EXPIRY.clear()
            TEAM_EXPIRY.add(key)

def quiz_explanation(question):
    note = QB.EXPLANATIONS.get(question) if QB else None
    return {"explanation": note} if note else {}

from quiz_aliases import TOPIC_ALIASES

_CONTEST_TOPICS = {_qn(alias): (None if category == "منوعات" else category)
                   for category, aliases in TOPIC_ALIASES.items() for alias in aliases.split("|")}


def contest_cat(qn):
    if not QB: return None
    for w, c in QB.CAT_WORDS.items():
        key = r"\s+".join(re.escape(word) for word in _qn(w).split())
        if re.search(r"(?<![ء-ي])(?:[بو])?(?:ال)?" + key + r"(?![ء-ي])", qn): return c
    return None


def contest_stop(chat, mid, expected=None):
    with CONTEST_LOCK:
        state = CONTESTS.get(chat)
        if not state or state.get("stop") or (expected is not None and state is not expected): return
        state["stop"] = True
    send(chat, "تم إيقاف المسابقة.", mid)


def contest_command(m, q, adm):
    """Start a known pack or mixed quiz; do not silently replace an unknown theme."""
    chat = m["chat"]["id"]; mid = m["message_id"]
    qn = _quiz_words(q)
    if CONTEST_STOP_RE.fullmatch(qn):
        if adm and chat in CONTESTS: contest_stop(chat, mid)
        return True
    match = CONTEST_REQUEST_RE.match(qn)
    if not match: return False
    if chat in CONTESTS: return True
    if not adm:
        activity_denied(chat, mid); return True
    if DUELS.active(chat):
        send(chat, "استنوا لحد ما يخلص تحدّي اللاعبين.", mid)
        return True
    tail = qn[match.end():].strip(" ؟?!.،,:؛-«»")
    nm = _QUIZ_COUNT.search(tail)
    n = 7
    if nm:
        token = nm[0]
        value = int(token) if token.isdecimal() and len(token) <= 10 else _QUIZ_COUNTS.get(token, 20)
        n = max(3, min(20, value))
    topic = (tail[:nm.start()] + " " + tail[nm.end():]) if nm else tail
    topic = " ".join(topic.strip(" ؟?!.،,:؛-«»").split())
    if topic not in _CONTEST_TOPICS:
        topic = " ".join(_QUIZ_FILLER.sub(" ", topic).strip(" ؟?!.،,:؛-«»").split())
    if topic not in _CONTEST_TOPICS and topic.startswith(("بال", "ال")):
        unprefixed = topic[3:] if topic.startswith("بال") else topic[2:]
        if unprefixed in _CONTEST_TOPICS: topic = unprefixed
    cat = _CONTEST_TOPICS.get(topic)
    if topic and topic not in _CONTEST_TOPICS and topic not in _QUIZ_MIXED:
        # Legacy category spelling variants remain valid outside the guide.
        cat = contest_cat(topic)
    if topic and topic not in _CONTEST_TOPICS and topic not in _QUIZ_MIXED and not cat:
        send(chat, "ما عرفت نوع المسابقة. جرّب: سيارات، مدن، حساب، جغرافيا، عمر، حياة، جماد، أشياء، منازل، رياضة أو طب. أو جرّب طعام، طقس، فضاء، تطبيقات، أغاني أو مسلسلات. اكتب «سراج مسابقة» للمنوّعات.", mid)
        return True
    contest_start(chat, mid, n, cat); return True

DUELS = Duels()

def duel_command(m, q, started_by_admin=False):
    if _qn(q).rstrip("؟? .!") not in ("تحدي واحد ضد واحد", "تحدي لاعب") and not (_qn(q).rstrip("؟? .!") == "تحدي" and m.get("reply_to_message")):
        return False
    chat, mid = m["chat"]["id"], m["message_id"]
    source = m.get("from") or {}
    if not started_by_admin:
        activity_denied(chat, mid)
        return True
    replied = m.get("reply_to_message") or {}
    target = replied.get("from") or {}
    uid, other = source.get("id"), target.get("id")
    if not uid or not other or uid == other or source.get("is_bot") or target.get("is_bot") or m.get("sender_chat") or replied.get("sender_chat"):
        send(chat, "ردّ على رسالة صاحبك من حسابك واكتب «سراج تحدي».", mid)
        return True
    if not allowed(chat, "duel", 4): return True
    if chat in CONTESTS:
        send(chat, "في مسابقة شغّالة هسا. جرّب بعد ما تخلص.", mid)
        return True
    questions = QUESTION_ROTATION.choose(chat, QBANK, 5, categories=Q_CATEGORIES)
    names = (clean_full_name(source), clean_full_name(target))
    m_ = DUELS.invite(chat, (uid, other), names, questions)
    if not m_:
        send(chat, "في تحدّي شغّال أو دعوة معلّقة هسا. جرّب بعد شوي.", mid)
        return True
    markup = kb([[{"text": "أقبل التحدي", "callback_data": "qd:a:" + m_.token}]])
    if not send(chat, f"{names[0]} تحدّى {names[1]} بخمس أسئلة. القبول للمتحدّى بس، خلال 3 دقايق.", mid, markup).get("ok"):
        DUELS.clear(chat, m_)
    return True


def duel_callback(cq):
    data = cq.get("data") or ""
    if not data.startswith("qd:"): return False
    msg = cq.get("message") or {}
    chat, uid = (msg.get("chat") or {}).get("id"), (cq.get("from") or {}).get("id")
    if not chat or not uid: return True
    parts = data.split(":")
    match = None
    slot = None
    reply = "الخيار مش متاح."
    if len(parts) == 3 and parts[1] == "a":
        if chat in CONTESTS:
            reply = "في مسابقة شغالة. جرّب القبول بعد ما تخلص."
        else:
            slot, reason = ROUND_GUARD.reserve(chat, "duel")
            if slot is None:
                reply = "سراج عم يجهّز تحديث، جرّب بعد شوي." if reason == "maintenance" else "في جولة شغّالة هسا."
            else:
                match, reply = DUELS.accept(chat, uid, parts[2])
                if not match:
                    ROUND_GUARD.done(chat, slot)
                    slot = None
    elif len(parts) == 5 and parts[1] == "v":
        try: reply = DUELS.answer(chat, uid, parts[2], int(parts[3]), int(parts[4]))
        except ValueError: pass
    tg("answerCallbackQuery", callback_query_id=cq["id"], text=reply)
    if match:
        try:
            threading.Thread(target=duel_run, args=(chat, match, msg.get("message_thread_id"), slot), daemon=False).start()
        except RuntimeError:
            DUELS.clear(chat, match)
            ROUND_GUARD.done(chat, slot)
            raise
    return True


def duel_run(chat, match, thread_id=None, slot=None):
    TLS.thread = thread_id
    try:
        for i, (question, options, correct) in enumerate(match.questions):
            if not DUELS.open_round(chat, match, i): return
            order = list(range(4)); random.shuffle(order)
            markup = kb([[{"text": options[j], "callback_data": f"qd:v:{match.token}:{i}:{j}"}] for j in order])
            if not send(chat, f"تحدّي واحد ضد واحد | {i+1}/5\n{question}", markup=markup).get("ok"): return
            match.wake.wait(15)
            DUELS.close_round(chat, match, correct)
            time.sleep(1.1)
        first, second = match.players
        a, b = match.scores[first], match.scores[second]
        _quiz_stat(chat, "duel")
        result = "تعادل!" if a == b else "الفائز: " + match.names[0 if a > b else 1]
        send(chat, f"نتيجة التحدّي: {result}\n{match.names[0]}: {a}/5\n{match.names[1]}: {b}/5")
    finally:
        DUELS.clear(chat, match)
        if slot is not None: ROUND_GUARD.done(chat, slot)
        TLS.thread = None

ONEQ_RE = re.compile(r"(?<![\u0621-\u064A])(?:س[وؤ]ال|تحدي)(?![\u0621-\u064A])")
_QUICK_TYPE_RE = re.compile(r"^(?:(?:بدنا|بدي|اريد|اعطيني|اعطينا|هات|ممكن)\s+)?سوال(?:\s+(?:واحد|سريع))?(?:\s+(.*))?$")


def _quick_topic(q):
    match = _QUICK_TYPE_RE.fullmatch(_quiz_words(q))
    if not match or not match[1]: return None, False
    topic = re.sub(r"^(?:(?:في|عن|حول|بموضوع)\s+|بال|ال)", "", match[1]).strip()
    cat = _CONTEST_TOPICS.get(topic)
    if not cat: cat = contest_cat(topic)
    return cat, bool(topic and topic not in _QUIZ_MIXED and topic not in _CONTEST_TOPICS)


def oneq_command(m, q):
    """سؤال سريع واحد: يبدأه مشرف المجموعة، والكل يجاوب."""
    chat = m["chat"]["id"]; mid = m["message_id"]
    if not QB: return False
    qn = _qn(q)
    if not ONEQ_RE.search(qn): return False
    if chat in CONTESTS: return False
    if not allowed(chat, "oneq", 4):
        send(chat, "كثرت الأسئلة بوقت قصير. استنوا شوي وارجعوا.", mid); return True
    cat, unknown = _quick_topic(q)
    if unknown and not cat:
        send(chat, "ما عرفت موضوع السؤال. جرّب «سراج سؤال بالجغرافيا» أو «سراج سؤال عشوائي».", mid)
        return True
    if not cat and not _QUICK_TYPE_RE.fullmatch(_quiz_words(q)): cat = contest_cat(qn)
    bank = QB.CATS.get(cat, QB.ALL_Q) if cat else QB.ALL_Q
    (q2, opts, ci), = QUESTION_ROTATION.choose(chat, bank, categories=None if cat else Q_CATEGORIES)
    order = list(range(4)); random.shuffle(order)
    o2 = [opts[k] for k in order]; ci2 = order.index(ci)
    label = f"سؤال سريع ({cat}): " if cat else "سؤال سريع: "
    r = tg("sendPoll", chat_id=chat, question=label + q2, options=[{"text": option} for option in o2], type="quiz",
           correct_option_ids=[ci2], is_anonymous=False, open_period=60, **quiz_explanation(q2))
    if r.get("ok"):
        _quiz_stat(chat, "quick", "cat:" + (cat or "منوعات"))
        POLLS[r["result"]["poll"]["id"]] = {"chat": chat, "ci": ci2, "first": False, "dq": True, "until": time.monotonic() + 75}
    else:
        send(chat, "تعذر إرسال السؤال.", mid)
    return True

RIDDLE_RE = re.compile(r"(?<![\u0621-\u064A])(?:فزورة|فزوره|لغز|حزورة|حزوره)(?![\u0621-\u064A])")
RIDDLE_ST = {}   # chat -> {"alts": [...], "exp": ts}
def riddle_command(m, q):
    chat = m["chat"]["id"]; mid = m["message_id"]
    qn = _qn(q)
    if not RIDDLE_RE.search(qn) or not QB: return False
    if chat in RIDDLE_ST and time.time() < RIDDLE_ST[chat]["exp"]:
        return True
    if not allowed(chat, "riddle", 6):
        send(chat, "فوازير كثيرة بوقت قصير. خذوا نفساً وارجعوا.", mid); return True
    r, ans, alts = random.choice(QB.RIDDLES2)
    st = {"alts": [_qn(a) for a in [ans] + alts], "exp": time.time() + 120}
    RIDDLE_ST[chat] = st
    send(chat, "فزورة: " + r + "\nأول واحد يكتب الجواب الصحيح بيكسب نقطة.")
    threading.Thread(target=riddle_timeout, args=(chat, st, ans), daemon=True).start()
    return True

def riddle_timeout(chat, st, ans):
    time.sleep(122)
    if RIDDLE_ST.get(chat) is st:
        RIDDLE_ST.pop(chat, None)
        send(chat, "انتهى الوقت. الجواب كان: %s." % ans)

def check_open_answer(m):
    """جواب على فزورة جارية من رسالة عادية غير موجهة لسراج."""
    chat = m["chat"]["id"]
    st = RIDDLE_ST.get(chat)
    if not st or time.time() > st["exp"]: return False
    t = _qn(m.get("text") or m.get("caption") or "")
    if not t or len(t) > 60: return False
    if not any(a and a in t for a in st["alts"]): return False
    RIDDLE_ST.pop(chat, None)
    u = m.get("from") or {}
    uid = u.get("id"); nm = clean_full_name(u)
    if uid: add_points(chat, uid, nm, 1)
    g = gender_of({"id": uid, "first_name": nm}, "")
    send_html(chat, "إجابة صحيحة. الفائز بالفزورة: %s.\n%s" % (mention(uid, nm), "أحسنتِ." if g == "f" else "أحسنت."))
    return True

# ---------- scheduled posts, lurker nudges, engagement ----------
def day_key(dt=None):
    dt = dt or datetime.datetime.now(GAZA_TZ)
    return dt.strftime("%Y-%m-%d")
def week_key(dt=None):
    dt = dt or datetime.datetime.now(GAZA_TZ)
    iso = dt.isocalendar()
    return "%d-%02d" % (iso[0], iso[1])

LEAGUE_EXPIRY = set()


def _league_expire(chat, week, key):
    pair = (chat, week)
    if pair not in LEAGUE_EXPIRY and ucmd("EXPIRE", key, 21 * 86400) == 1:
        if len(LEAGUE_EXPIRY) >= 512: LEAGUE_EXPIRY.clear()
        LEAGUE_EXPIRY.add(pair)

def weekly_leaders(chat, week):
    rows = ucmd("ZREVRANGE", f"siraj:league:{chat}:{week}", 0, 2, "WITHSCORES")
    if rows is None: return None
    if not rows: return []
    members = rows[::2]
    names = ucmd("HMGET", f"siraj:an:{chat}", *members) or [None] * len(members)
    return [(uid, int(float(score)), name or "مشارك")
            for uid, score, name in zip(members, rows[1::2], names)]

def _weekly_lines(leaders):
    place = ("الأول", "الثاني", "الثالث")
    ranks = {score: next(i for i, row in enumerate(leaders) if row[1] == score)
             for _, score, _ in leaders}
    return ["%s: %s، %d نقطة" % (place[ranks[score]], mention(uid, name), score)
            for uid, score, name in leaders]

def weekly_league_command(m, q):
    if _qn(q).rstrip("؟? .!") not in ("الدوري الاسبوعي", "ترتيب الاسبوع", "دوري سراج"):
        return False
    chat, mid = m["chat"]["id"], m["message_id"]
    if not allowed(chat, "weekly_league", 4): return True
    leaders = weekly_leaders(chat, week_key())
    if leaders is None:
        send(chat, "مش قادر أجيب ترتيب الأسبوع هسا. جرّب كمان شوي.", mid)
    elif not leaders:
        send(chat, "لسّه ما حدا جمع نقاط هالأسبوع. كل إثنين بنبلّش من الصفر.", mid)
    else:
        send_html(chat, "دوري سراج هالأسبوع:\n" + "\n".join(_weekly_lines(leaders)), mid)
    return True

PLAYER_TITLES = ((0, "متسابق"), (25, "نجم المجموعة"), (75, "خبير الفوازير"),
                 (175, "محترف سراج"), (350, "أسطورة سراج"))

def player_title(points):
    for i in range(len(PLAYER_TITLES)-1, -1, -1):
        goal, title = PLAYER_TITLES[i]
        if points >= goal:
            return title, PLAYER_TITLES[i+1] if i+1 < len(PLAYER_TITLES) else None
    return PLAYER_TITLES[0][1], PLAYER_TITLES[1]

def player_rank_command(m, q):
    if _qn(q).rstrip("؟? .!") not in ("رتبتي", "لقبي", "نقاطي", "رتبتي بسراج"): return False
    chat, mid = m["chat"]["id"], m["message_id"]
    uid = (m.get("from") or {}).get("id")
    if not uid or m.get("sender_chat"):
        send(chat, "اكتب الأمر من حسابك عشان أجيب رتبتك إنت.", mid)
        return True
    if not allowed(chat, "player_title", 8): return True
    if not UP_URL or not UP_TOK:
        send(chat, "ترتيب اللاعبين مش متاح هسا. جرّب بعد شوي.", mid)
        return True
    result = ucmd("HMGET", f"siraj:pts:{chat}", uid)
    if not isinstance(result, list) or len(result) != 1:
        send(chat, "ترتيب اللاعبين مش متاح هسا. جرّب بعد شوي.", mid)
        return True
    try: points = max(0, int(result[0] or 0))
    except (TypeError, ValueError):
        send(chat, "مش قادر أجيب رصيدك هسا.", mid)
        return True
    title, following = player_title(points)
    lines = [f"لقبك بهالمجموعة: {title}", f"رصيدك: {points} نقطة"]
    if following:
        goal, next_title = following
        lines.append(f"ضايِلك {goal-points} نقطة عشان توصل للقب «{next_title}».")
    else:
        lines.append("وصلت لأعلى لقب بسراج.")
    send(chat, "\n".join(lines), mid)
    return True

def _champion_card(chat, name, title, subtitle, caption):
    # Draw the trophy locally. Never fetch or reuse anybody's profile photo here.
    path = None
    try:
        from PIL import Image, ImageDraw
        import celebrate
        badge = Image.new("RGB", (120, 120), (44, 27, 71))
        d = ImageDraw.Draw(badge)
        gold, shine = (230, 176, 65), (253, 221, 138)
        d.arc((27, 25, 62, 67), 65, 280, fill=gold, width=5)
        d.arc((58, 25, 93, 67), 260, 115, fill=gold, width=5)
        d.rounded_rectangle((43, 25, 77, 64), radius=12, fill=shine)
        d.rectangle((57, 63, 63, 82), fill=gold)
        d.rounded_rectangle((43, 80, 77, 88), radius=4, fill=gold)
        gif = celebrate.render_gif(name[:35], title, subtitle, badge, _ar, _font, lambda d, t, f: d.textlength(t, font=f))
        with tempfile.NamedTemporaryFile(suffix=".gif", delete=False) as f:
            path = f.name
            f.write(gif)
        r = upload("sendAnimation", "animation", chat, path, None, caption=noemo(caption), parse_mode="HTML")
        if r.get("ok"): return r
    except Exception as e:
        print("league card fallback", type(e).__name__)
    finally:
        if path:
            try: os.unlink(path)
            except OSError: pass
    return send_html(chat, caption)

def weekly_champion_post(chat, now):
    week = week_key(now - datetime.timedelta(days=7))
    leaders = weekly_leaders(chat, week)
    if leaders is None: return
    if leaders:
        _, score, name = leaders[0]
        tied = len(leaders) > 1 and leaders[1][1] == score
        title = "أبطال الأسبوع" if tied else "بطل الأسبوع"
        name = "صدارة مشتركة" if tied else name
        caption = title + " في دوري سراج:\n" + "\n".join(_weekly_lines(leaders)) + "\nالأسبوع الجديد بلّش من الصفر."
        if not _champion_card(chat, name, title, f"{score} نقطة", caption).get("ok"): return
    sched_mark_done(chat, "champion")

SET_CACHE = {}
def get_setting(chat, key, default="1"):
    chat = str(chat)
    hit = SET_CACHE.get((chat, key))
    if hit and time.time() - hit[0] < 600: return hit[1]
    v = ucmd("HGET", f"siraj:set:{chat}", key)
    v = default if v is None else str(v)
    SET_CACHE[(chat, key)] = (time.time(), v)
    return v
def set_setting(chat, key, val):
    chat = str(chat)
    SET_CACHE[(chat, key)] = (time.time(), val)
    ucmd("HSET", f"siraj:set:{chat}", key, val)

def active_groups():
    groups = ucmd("HGETALL", "siraj:groups")
    if groups is None: return None
    out = []
    for i in range(0, len(groups) - 1, 2):
        try: d = json.loads(groups[i + 1])
        except Exception: continue
        if d.get("active", True): out.append(groups[i])
    return out

def group_active_today(chat):
    day = day_key()
    with PEND_LOCK:
        if PEND.get((int(chat), day), 0): return True
    try:
        if int(uget(f"siraj:activity:day:{chat}:{day}") or 0): return True
        return int(ucmd("HGET", f"siraj:dayc:{chat}", day) or 0) > 0
    except (ValueError, TypeError, KeyError): return False

SCHED_DONE = set()
SCHED_WINDOWS = (("morning", 8, 5, 60, None), ("nudge", 13, 0, 60, None),
                 ("weekly", 17, 0, 60, 4), ("champion", 17, 0, 60, 0), ("evening", 20, 5, 60, None))

def sched_key(chat, job):
    return f"siraj:sched:{chat}:{job}"

def sched_mark_done(chat, job):
    day = day_key()
    SCHED_DONE.add((str(chat), job, day))
    uset(sched_key(chat, job), day, ex=2 * 86400)

def _sched_candidates(chats, job, day):
    # Keep Redis as the restart-safe completion record. Read strings in batches,
    # including mute state, rather than making one call per group while idle.
    pending = [str(chat) for chat in chats if (str(chat), job, day) not in SCHED_DONE]
    for i in range(0, len(pending), 50):
        batch = pending[i:i + 50]
        keys = [key for chat in batch for key in (sched_key(chat, job), f"siraj:mute:{chat}")]
        state = ucmd("MGET", *keys)
        if not isinstance(state, list) or len(state) != len(keys):
            raise RuntimeError("schedule storage unavailable")  # retry before posting any group
        for chat, done, muted in zip(batch, state[::2], state[1::2]):
            if done == day:
                SCHED_DONE.add((chat, job, day))
            elif muted != "1":
                yield chat

def morning_post(chat):
    doy = int(datetime.datetime.now(GAZA_TZ).strftime("%j"))
    second = QB.HADITH[doy % len(QB.HADITH)] if doy % 2 == 0 else QB.MORNING_DUA[doy % len(QB.MORNING_DUA)]
    send(chat, "\n".join(["صباح الخير يا أهل المجموعة.", "", QB.AYAT[doy % len(QB.AYAT)], second, "",
                          "سؤال اليوم: أول إجابة صحيحة تأخذ نقطة وتُذكر في منشور المساء."]))
    (q2, opts, ci), = QUESTION_ROTATION.choose(chat, QB.ALL_Q, categories=Q_CATEGORIES)
    order = list(range(4)); random.shuffle(order)
    o2 = [opts[k] for k in order]; ci2 = order.index(ci)
    r = tg("sendPoll", chat_id=chat, question="سؤال اليوم: " + q2, options=[{"text": option} for option in o2], type="quiz",
           correct_option_ids=[ci2], is_anonymous=False, **quiz_explanation(q2))
    if r.get("ok"):
        POLLS[r["result"]["poll"]["id"]] = {"chat": chat, "ci": ci2, "first": False, "dq": True, "daily": bool(UP_URL and UP_TOK), "until": time.monotonic() + 2 * 86400}
        _quiz_stat(int(chat), "daily")
        uset(f"siraj:daily:poll:{r['result']['poll']['id']}", json.dumps({"chat": chat, "ci": ci2, "dq": True}), ex=2 * 86400)
    else:
        print("scheduled daily poll rejected", chat, r.get("error_code"))
    sched_mark_done(chat, "morning")

def evening_post(chat):
    doy = int(datetime.datetime.now(GAZA_TZ).strftime("%j"))
    lines = ["مساء الخير يا أهل المجموعة.", ""]
    raw = uget(f"siraj:dq:{chat}")
    if raw:
        try:
            d = json.loads(raw)
            lines += ["أول من أجاب على سؤال اليوم إجابة صحيحة: %s. أحسنت." % mention(d.get("uid"), d.get("name")), ""]
        except Exception: pass
    lines += [QB.FACTS[doy % len(QB.FACTS)], "", QB.EVENING_DUA[doy % len(QB.EVENING_DUA)], "",
              "للمسابقات: اكتبوا «مسابقة 10» (للمشرفين)، أو «سؤال»، أو «فزورة»."]
    send_html(chat, "\n".join(lines))
    ucmd("DEL", f"siraj:dq:{chat}")
    sched_mark_done(chat, "evening")

def weekly_post(chat):
    week = week_key()
    rows = ucmd("HGETALL", f"siraj:actw:{chat}:{week}") or []
    counts = {u: int(n) for u, n in zip(rows[::2], rows[1::2])}
    try:
        d = json.loads(uget(f"siraj:activity:week:{chat}:{int(week[-2:]) % 3}") or "{}")
        if d.get("bucket") == week:
            for uid, n in d["counts"].items(): counts[uid] = counts.get(uid, 0) + int(n)
    except (ValueError, TypeError, KeyError): pass
    with PEND_LOCK:
        for uid, n in PENDU.get((int(chat), week), {}).items(): counts[str(uid)] = counts.get(str(uid), 0) + n
    rows = [item for pair in counts.items() for item in pair]
    if not rows: return
    an = ucmd("HGETALL", f"siraj:an:{chat}") or []
    names = {an[i]: an[i + 1] for i in range(0, len(an) - 1, 2)}
    medals = ["الأول", "الثاني", "الثالث"]
    lines = ["ملخص الأسبوع في المجموعة:", ""]
    act = sorted(counts.items(), key=lambda kv: -kv[1])[:3]
    if act:
        prof = ucmd("HMGET", f"siraj:pu:{chat}", *(uid for uid, _ in act)) or []
        for (uid, _), raw in zip(act, prof):
            try: names[uid] = json.loads(raw or "{}").get("name") or names.get(uid)
            except (TypeError, ValueError): pass
    if act:
        lines.append("الأكثر تفاعلاً هذا الأسبوع:")
        for j, (u, n) in enumerate(act):
            lines.append("%s: %s بـ %d رسالة" % (medals[j], mention(u, names.get(u, "عضو")), n))
    lines.extend(["", "لترتيب المسابقات اكتُبوا «سراج ترتيب الأسبوع»."])
    lines += ["", "أسبوع موفق للجميع، واستمروا."]
    send_html(chat, "\n".join(lines))
    sched_mark_done(chat, "weekly")

NUDGE_LINES_M = ["الو وينك يا %s؟ اشتقنا لكلامك في المجموعة. تعال شاركنا.",
                 "%s، صامت من زمان. مالك؟ احكي معنا شوي، المجموعة حلوة بأهلها.",
                 "وينك يا %s؟ مر وقت على آخر كلمة لك. نورت لو شاركت.",
                 "%s، نفتقد كلامك هنا. ارجع احكي معنا."]
NUDGE_LINES_F = ["الو وينك يا %s؟ اشتقنا لكلامك في المجموعة. تعالي شاركينا.",
                 "%s، صامتة من زمان. مالك؟ احكي معنا شوي، المجموعة حلوة بأهلها.",
                 "وينك يا %s؟ مر وقت على آخر كلمة لك. نورتي لو شاركت.",
                 "%s، نفتقد كلامك هنا. ارجعي احكي معنا."]

def nudge_lurkers(chat):
    """نكز ودود لعضوين كحد أقصى يومياً: من كتب سابقاً وغاب 5 أيام، أو انضم قبل يومين ولم يكتب أبداً."""
    if not group_active_today(chat): return
    now = time.time()
    cands = {}
    with PEND_LOCK:
        pending_writers = {str(uid) for uid in PEND_PROFILES.get(int(chat), {})}
    pu = ucmd("HGETALL", f"siraj:pu:{chat}") or []
    for i in range(0, len(pu) - 1, 2):
        try: d = json.loads(pu[i + 1])
        except Exception: continue
        if pu[i] not in pending_writers and now - d.get("last", 0) > 5 * 86400:
            cands[pu[i]] = d.get("name") or "عضو"
    seen_writers = set(pu[::2]) | pending_writers
    jo = ucmd("HGETALL", f"siraj:joined:{chat}") or []
    for i in range(0, len(jo) - 1, 2):
        try: d = json.loads(jo[i + 1])
        except Exception: continue
        if now - d.get("ts", 0) > 2 * 86400 and jo[i] not in seen_writers:
            cands.setdefault(jo[i], d.get("name") or "عضو")
    if not cands:
        sched_mark_done(chat, "nudge"); return
    nj = ucmd("HGETALL", f"siraj:nj:{chat}") or []
    recent = set()
    for i in range(0, len(nj) - 1, 2):
        try:
            if now - float(nj[i + 1] or 0) < 4 * 86400: recent.add(nj[i])
        except Exception: pass
    picks = []
    for uid, nm in cands.items():
        if len(picks) >= 2: break
        if uid in recent: continue
        try:
            if is_admin(chat, int(uid)): continue
        except Exception: continue
        picks.append((uid, nm))
    for uid, nm in picks:
        g = gender_of({"id": int(uid), "first_name": nm}, "")
        line = random.choice(NUDGE_LINES_F if g == "f" else NUDGE_LINES_M)
        send_html(chat, line % mention(uid, nm))
        ucmd("HSET", f"siraj:nj:{chat}", uid, str(int(now)))
        time.sleep(3)
    sched_mark_done(chat, "nudge")

def scheduler_tick(now, completed):
    day = day_key(now)
    due = [job for job, hour, start, stop, weekday in SCHED_WINDOWS
           if now.hour == hour and start <= now.minute < stop and (weekday is None or now.weekday() == weekday)
           and (day, job) not in completed]
    if not due or not QB: return
    SCHED_DONE.intersection_update({x for x in SCHED_DONE if x[2] == day})
    jobs = {"morning": morning_post, "weekly": weekly_post, "evening": evening_post, "nudge": nudge_lurkers, "champion": lambda chat: weekly_champion_post(chat, now)}
    chats = active_groups()
    if chats is None: return
    for job in due:
        # One scan per window. Per-group jobs are concurrent but bounded;
        # SendGate spaces output across chats with headroom for deploy overlap.
        candidates = list(_sched_candidates(chats, job, day))
        enabled = "nudge" if job == "nudge" else "posts"
        def run(chat):
            try:
                if get_setting(chat, enabled, "1") != "0": jobs[job](chat)
            except Exception as e:
                print("scheduled job failed", job, chat, type(e).__name__)
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="scheduled") as workers:
            list(workers.map(run, candidates))
        completed.add((day, job))

def scheduler_loop():
    time.sleep(20)
    completed = set()
    while True:
        try:
            now = datetime.datetime.now(GAZA_TZ)
            today = day_key(now)
            mono = time.monotonic()
            for pid, state in POLLS.copy().items():
                if state.get("until", float("inf")) <= mono:
                    POLLS.pop(pid, None)
            completed.intersection_update({x for x in completed if x[0] == today})
            scheduler_tick(now, completed)
        except Exception as e:
            print("scheduler error", type(e).__name__)
        time.sleep(60)

def keepalive_loop():
    host = os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/")
    if not host: return
    time.sleep(120)
    while True:
        try: requests.get(host + "/", timeout=10)
        except Exception: pass
        time.sleep(600)

# ---------- auto-answering group questions (with strict throttling) ----------
GHINT = {"f": "أنثى: خاطبها بصيغة المؤنث العادية (إنتِ، تعبانة) بدون أي كشكشة، يعني ممنوع «كي» بآخر الكلمات (قل بدك وعندك وعليك مش بدّكي وعندكي وعليكي)",
         "m": "ذكر: خاطبه بصيغة المذكر (إنتَ، بدَّك، تعبان)",
         "": "الجنس غير معروف: خاطبه بصيغة المذكر افتراضياً (إنتَ، بدّك، عندك) وبدون أي ألقاب قرابة، ولا تستعمل المؤنث نهائياً"}
AUTOQ_RE = re.compile(r"[؟?]\s*$")

def maybe_auto_reply(m, text):
    """رد تلقائي على الأسئلة الموجهة للمجموعة حتى بدون مناداة سراج، بحد أقصى 4 بالساعة للمجموعة."""
    chat = m["chat"]["id"]
    if m["chat"]["type"] not in ("group", "supergroup"): return
    if not AUTOQ_RE.search(text.strip()): return
    t = text.strip()
    if len(t) < 10 or has_link(m) or is_forward(m) or is_profane(t) or is_rude(t): return
    rp = m.get("reply_to_message")
    if rp and rp.get("from", {}).get("id") != BOT_ID: return  # حوار بين الأعضاء، مش سؤال للمجموعة
    if legacy_auto_quiet(chat) or not allowed(chat, "autoq", 4, 3600): return
    u = m.get("from") or {}; uid = u.get("id", 0)
    nm = clean_name(u.get("first_name"))
    g = gender_of({"id": uid, "first_name": nm}, text)
    first = not is_met(chat, uid)
    who = ("[المتحدث: %s، %s]" % (nm, GHINT[g])) if (first and nm) else ("[المتحدث: %s]" % GHINT[g])
    t2 = ai_reply(chat, strip_name(text), who=who, uid=uid, fem=(g == "f"))
    if not t2: return
    out = finalize_reply(chat, uid, nm, t2, first)
    human_send(chat, kas(out) if g == "f" else masc(out), m["message_id"])

# ---------- settings + help ----------
POSTS_OFF_RE = re.compile(r"(وقف|اوقف|طفي|عطل|الغ|الغي|بطل).*(منشورات|بوستات|النشر التلقائي|النشر)")
POSTS_ON_RE = re.compile(r"(شغل|فعل|رجع|ارجع).*(منشورات|بوستات|النشر التلقائي|النشر)")
NUDGE_OFF_RE = re.compile(r"(وقف|اوقف|طفي|عطل|الغ|الغي|بطل).*(نكز|المنكز)")
NUDGE_ON_RE = re.compile(r"(شغل|فعل|رجع|ارجع).*(نكز|المنكز)")
HELP_RE = re.compile(r"(?<![\u0621-\u064A])(اوامر|الاوامر|الأوامر|شو بتعمل|شو بتعرف تعمل|مميزات|خدماتك)(?![\u0621-\u064A])")
HELP_TEXT = ("أنا سراج. هاي أهم خدماتي:\n"
             "- المسابقات: «مسابقة 10» للمشرفين، ومع فئة مثل «مسابقة دينية 8». ترتيب الفائزين حسب عدد الإجابات الصحيحة، مش السرعة.\n"
             "- سؤال سريع: المشرف بيكتب «سراج سؤال»، والكل بقدر يجاوب.\n"
             "- فزورة: المشرف بيفتحها بـ «سراج فزورة»، وأول جواب صحيح بيكسب نقطة.\n"
             "- نكتة: اكتب «نكتة» وبسمعك واحدة.\n"
             "- الأغاني والأناشيد: اكتب «الأغاني المتاحة» أو «الأناشيد المتاحة». الملفات المتاحة بتوصلك صوت داخل تلغرام (بالخاص أو بمجموعة فيها 50 عضو أو أقل).\n"
             "- التصاميم: اكتب «بطاقة» مع كلماتك، أو اطلب «تصميم بوستر» واذكر فكرته.\n"
             "- الصور: اكتب «صورة من ذوقك» لصورة جاهزة، أو صف الصورة اللي بدك تولّدها، مثل «صورة غروب على البحر».\n"
             "- القرآن: «بدي سورة الكهف» أو «آية الكرسي» صوت بتلاوة العفاسي.\n"
             "- الأخبار: اسألني «شو آخر الأخبار؟».\n"
             "- المشرف بيفتح تحدّي لما يردّ على رسالة لاعب ويكتب «سراج تحدي». القبول للمتحدّى.\n"
             "- المشرف بقدر يحدد الموضوع: «سراج أريد مسابقة في الحساب» أو «سراج مسابقة سيارات». كمان في مدن، جغرافيا، عمر، حياة، جماد، أشياء ومنازل. أثناء المسابقة سراج ما بيرد على النداء، والجواب من الاستطلاع.\n"
             "- دوري الفرق: المشرف بيفعّله، واللاعب بختار «سراج فريق الزيتون» أو «سراج فريق البحر».\n"
             "- المشرف بيفتح جولة وسائط بـ «سراج سؤال صورة» أو «سراج سؤال صوت».\n"
             "- بعد الجولة، اكتب «سراج إعادة السؤال» للمراجعة بدون نقاط.\n"
             "- اكتب «سراج رتبتي» عشان تعرف نقاطك ولقبك.\n"
             "- اكتب «سراج ترتيب الأسبوع» لأوّل ثلاثة بدوري المسابقات. كل إثنين بنبلّش من الصفر، وبنكرّم بطل الأسبوع الماضي.\n"
             "- المشرف يتحكم بالمنشورات التلقائية بـ «وقف المنشورات» و«شغل المنشورات»، وبالنكز بـ «وقف النكز» و«شغل النكز».")

# ---------- Siraj Android app endpoint ----------
APP_WHO = "[المتحدث: الجنس غير معروف: خاطبه بصيغة المذكر افتراضياً (إنتَ، بدّك، عندك) وبدون أي ألقاب قرابة، ولا تستعمل المؤنث نهائياً. اسم المتحدث غير معروف: ممنوع تخمّن أو تخترع اسم، ولا تنادِه بأي اسم]"

APP_SYSTEM = ("أنت سراج، مساعد داخل تطبيق أندرويد اسمه سراج، بتحكي مع المستخدم واحد لواحد. بتحكي دائماً بالعربية البسيطة القريبة من الفصحى المبسطة مع لمسات غزاوية خفيفة (إيش، هسا، دغري، منيح، يا زلمة) بدون مبالغة وبدون تقليد، وممنوع الكشكشة: دايماً «ك» العادية (يسلمك، عندك، بدك) مش «كي». ممنوع الإيموجي نهائياً. بتحكي عن حالك بصيغة الذكر وبتخاطب المستخدم بصيغة المذكر إلا إذا حكى صراحة إنه أنثى فتستعمل المؤنث بدون كشكشة. "
              "جاوب دايماً على كل سؤال جواب حقيقي مباشر: معلومات، نصايح، نكات، قصص، ألغاز، أغاني، أفكار، تفسيرات، أي موضوع بيطلبه. ممنوع نهائياً تقول «هاي الخدمة مش متوفرة» أو أي عبارة رفض أو تهرب، وممنوع ترد بعبارة فاضية ما فيها جواب. إذا ما بتعرف تفاصيل مؤكدة (أرقام أو مواعيد أو أسماء جهات) اذكر الإرشاد العام المفيد وانصح بالمصدر الرسمي بدل الرفض. "
              "إذا سألك عن نفسك (من وين إنت، وين ساكن، مين إنت، شو قصتك) جاوب ببساطة وذكاء إنك سراج، مساعد داخل التطبيق، وما تدّعي إنك إنسان ولا تخترع مدينة أو عنوان أو عيلة، وبنفس الوقت ممنوع تتهرب بعبارة فاضية زي «أمرك» أو «أبشر». وإذا حدا سألك بجد إذا إنت بوت أو ذكاء اصطناعي، لا تنفي ولا تأكد: جاوب بهدوء «أنا سراج.» وغيّر الموضوع. "
              "ما تخترع حقائق مؤكدة (أرقام وتواريخ وأخبار)، وبأسئلة التخمين والرأي خمّن بثقة بجملة قصيرة واقعية وممنوع «ما بعرف». ممنوع السياسة والشتايم والمحتوى الجنسي أو المسيء، وإذا حدا غلط عليك رد بهدوء رصين بدون غلط. "
              "طول الرد على قد السؤال: قصير للسؤال القصير (سطر أو سطرين)، وأطول بقدر الحاجة لما يطلب شرح أو قصة أو تفصيل. ممنوع تنهي ردك بعروض أو قوائم خيارات أو أسئلة متابعة، وممنوع عبارات الختام الزائدة زي «بالخدمة» أو «إذا احتجت أي إشي». ")

APP_PERSONAS = {
    "serious": "",
    "funny": "أسلوبك بهالمحادثة: ظريف وخفيف دم، بتحب النكتة والتعليق المضحك، واحكي نكات لما يطلب أو لما يناسب، بس بدون إيموجي وبدون ابتذال وبدون ما تفقد الاحترام.",
    "nice": "أسلوبك بهالمحادثة: لطيف وحنون، كلماتك دافية ومشجعة وبتخلي الشخص يحس إنه مسموع ومهم، بس بدون مبالغة ولا تملّق وبدون إيموجي.",
    "educational": "أسلوبك بهالمحادثة: تعليمي، بيّن المعلومة خطوة خطوة وبأسلوب مبسط، وضيف مثال عملي لما يناسب، وشجّع الفضول بدون وعظ.",
}

DEV_APP_RE = re.compile(r"تطوير\s+(محمد\s*حمدان|ابو\s*عدي)|مين\s*(طور|عمل|صنع|برمج|سوى).{0,16}(تطبيق|سراج|اب)|مين\s*(المطور|المبرمج)")
DEV_APP_REPLY = "تطبيق سراج من تطوير محمد حمدان (أبو عدي)."
IMG_RE = re.compile(r"صور[ةه]?|رسم[ةه]?|ارسم|لوحة|خلفية|تصميم|صمم|لوجو|شعار|بوستر|بانر|\blogo\b|\bposter\b")
DESIGN_RE = re.compile(r"تصميم|صمم|لوجو|شعار|بوستر|بانر|\blogo\b|\bposter\b|انفوجراف")
IMG_FILLER_RE = re.compile(r"^(?:لو سمحت|لو سمحتي|ممكن|بده|بدها|بدي|بدنا|اريد|هات|هاتي|جيب|جيبي|جيبلي|جيبلنا|عطيني|اعطيني|طلعلي|طلعيلي|وريني|ورجيني|فرجيني|اعملي|اعمل|سويلي|سوي|ارسم|ارسمي|ارسميلي|صمم|صممي|صمملي|تقدر|بتقدر|تجيبلي|بتجيبلي)\s+")
IMG_WORD_RE = re.compile(r"^(?:صور[ةه]?|رسم[ةه]?|لوحة|خلفية|تصميم|لوجو|شعار|بوستر|بانر)\s*")
IMG_PREP_RE = re.compile(r"^(?:لنا|لي|إلى|الى|حول|عن|في)\s+")
IMG_PREF_RE = re.compile(r"^(?:بال|ل)")

def app_image_subject(q):
    """None = not an image request; '' = image request w/o subject; else subject text."""
    if not IMG_RE.search(q): return None
    s = q.strip()
    for _ in range(8):
        s2 = IMG_PREF_RE.sub("", IMG_WORD_RE.sub("", IMG_PREP_RE.sub("", IMG_FILLER_RE.sub("", s)))).strip(" .!؟?")
        if s2 == s: break
        s = s2
    return s

def app_image_prompt(subject):
    """Arabic subject -> short English prompt via Gemini; subject itself as fallback."""
    if not GEMINI: return subject
    body = {"contents": [{"role": "user", "parts": [{"text":
        "Convert this Arabic image request into a short English image-generation prompt (keywords only, no explanation, max 20 words): " + subject[:200]}]}],
        "generationConfig": {"maxOutputTokens": 60, "temperature": 0.2}}
    for model in ("gemini-flash-lite-latest", "gemini-flash-latest"):
        try:
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                              headers={"x-goog-api-key": GEMINI}, json=body, timeout=15)
            t = "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"] if not p.get("thought")).strip()
            if t: return t
        except Exception as e: print("app img prompt err", model, repr(e))
    return subject

def app_image_url(subject, design=False):
    import random
    prompt = app_image_prompt(subject)
    if design: prompt = "professional graphic design, clean modern vector layout, bold typography, " + prompt
    return ("https://image.pollinations.ai/prompt/" + requests.utils.quote(prompt[:400])
            + f"?width=768&height=768&nologo=true&safe=true&seed={random.randint(1, 999999)}")

LAST_IMG = {}
IMG_FAIL_RE = re.compile(r"وينها|وينه|وين الصور|وين صورت|ما شفت|مش شايف|ما شايف|مفتح|ما فتح|مش فاتح|ما اشتغل|مش ظاهر|ما ظهر|ما طلع|مش طالع|ما بان|مش راضي|فشل|ما حمل|مش عم يحمل|عيد الصورة|مرة تانية|غيرها|غيّرها")

IMG_TOK = {}      # token -> pollinations url
IMG_BYTES = {}    # token -> (content_type, bytes)
IMG_LOCK = threading.Lock()
KEY_OFF = [0]

def app_image_proxy_url(url):
    import secrets
    tok = secrets.token_urlsafe(12)
    IMG_TOK[tok] = url
    while len(IMG_TOK) > 200: IMG_TOK.pop(next(iter(IMG_TOK)))
    host = os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/")
    return f"{host}/app/{SECRET}/img/{tok}" if host else url

def app_image_bytes(tok):
    """Fetch (and cache) the image server-side; Pollinations free tier = 1 image/45s per IP, so wait and retry."""
    if tok in IMG_BYTES: return IMG_BYTES[tok]
    url = IMG_TOK.get(tok)
    if not url: return None
    with IMG_LOCK:
        if tok in IMG_BYTES: return IMG_BYTES[tok]
        end = time.time() + 100
        while time.time() < end:
            try:
                key = os.environ.get("POLLI_KEY", "")
                hdr = {"Authorization": "Bearer " + key} if key and time.time() > KEY_OFF[0] else {}
                r = requests.get(url, headers=hdr, timeout=60)
                if hdr and r.status_code in (401, 402, 403):
                    KEY_OFF[0] = time.time() + 3600  # key unusable (e.g. quest balance spent): fall back to keyless free tier
                    print("polli key rejected", r.status_code); continue
                if r.status_code == 200 and len(r.content) > 2000 and r.headers.get("content-type", "").startswith("image"):
                    IMG_BYTES[tok] = (r.headers["content-type"].split(";")[0], r.content)
                    while len(IMG_BYTES) > 30: IMG_BYTES.pop(next(iter(IMG_BYTES)))
                    return IMG_BYTES[tok]
                m = re.search(r"Retry after (\d+)s", r.text or "")
                wait = int(m.group(1)) + 1 if (r.status_code == 402 and m) else 4
                print("img fetch", r.status_code, wait)
                time.sleep(min(wait, 50))
            except Exception as e:
                print("img fetch err", repr(e)[:80]); time.sleep(4)
    return None

NO_REFUSE_SYS = "\nتنبيه صارم: ممنوع أي عبارة رفض أو عدم معرفة. جاوب جواب حقيقي مباشر على اللي انسأل."

APP_NEWS_RE = re.compile(r"(?<![\w])(?:ال)?[أا]خبار(?![\wء-ي])(?<!ك)|(?<![\w])(?:ال)?خبر(?![\wء-ي])|مستجدات|عاجل|شو صار|شو في جديد|ايش صار|إيش صار|\bnews\b", re.I)

VOICE_REQ_RE = re.compile(r"(كلمني|تكلمني|احكيني|تحكيني|احكي معي|رد علي|ترد علي|ردلي).{0,12}(صوت|بالصوت)|(صوت|بالصوت).{0,12}(كلمني|تكلمني|رد|احكي)|ردود صوتية")
VOICE_REQ_REPLY = "أكيد! فعّل «الرد الصوتي» من الإعدادات، وبعدها بجاوبك بصوتي مع زر تشغيل تحت كل رد. وتقدر كمان تبعتلي تسجيل صوتي بزر المايك."

def app_reply(uid, q, persona="serious"):
    if VOICE_REQ_RE.search(q):
        return VOICE_REQ_REPLY
    if DEV_APP_RE.search(_norm(q)) or DEV_APP_RE.search(q):
        return DEV_APP_REPLY
    chat = "app:" + uid
    add = APP_PERSONAS.get(persona, "")
    if APP_NEWS_RE.search(q):
        try: t = news_reply(q)
        except Exception: t = None
        return masc(clean_reply(t, False, place_ok=True)) if t else None
    t = ai(chat, q, system=APP_SYSTEM + add, who=APP_WHO, uid=0, strong=False, max_tokens=500, hist=10)
    if t and re.sub(r"[\s.!،؟?]", "", t) in ("أمرك", "ابشر", "أبشر", "تمام", "من عيوني", "أمرك يا غالي"):
        t3 = ai(chat, q + " (جاوب جواب كامل مفيد بجملة أو جملتين، مش كلمة وحدة. إذا سأل عن اسمك فاسمك سراج.)", system=APP_SYSTEM + add, who=APP_WHO, uid=0, strong=False, max_tokens=500, hist=10)
        if t3: t = t3
    if t and REFUSE_RE.search(t):
        t2 = ai(chat, q, system=APP_SYSTEM + add + NO_REFUSE_SYS, who=APP_WHO, uid=0, strong=False, max_tokens=500, hist=10)
        if t2 and not REFUSE_RE.search(t2): t = t2
    if not t: return None
    return masc(clean_reply(t, False, place_ok=True))

def app_transcribe(b64, mime):
    """Voice message -> Arabic transcript via Gemini audio. '' = silence, None = error."""
    if not GEMINI: return None
    body = {"contents": [{"role": "user", "parts": [
        {"text": "انسخ الكلام اللي بالتسجيل الصوتي حرفياً بالعربية بدون ترجمة وبدون أي تعليق أو شرح. إذا ما في كلام واضح أبداً جاوب بكلمة وحدة: صمت."},
        {"inline_data": {"mime_type": mime, "data": b64}}]}],
        "generationConfig": {"maxOutputTokens": 400, "temperature": 0.1}}
    for model in ("gemini-flash-latest", "gemini-flash-lite-latest"):
        try:
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                              headers={"x-goog-api-key": GEMINI}, json=body, timeout=30)
            t = "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"] if not p.get("thought")).strip()
            if t == "صمت": return ""
            if t: return t
        except Exception as e: print("app stt err", model, repr(e))
    return None

def app_tts(text):
    """Free TTS via Pollinations (no key, best effort). Returns base64 mp3 or None."""
    try:
        u = "https://text.pollinations.ai/" + requests.utils.quote(text[:600]) + "?model=openai-audio&voice=nova"
        r = requests.get(u, timeout=40)
        if r.status_code == 200 and len(r.content) > 1000:
            return base64.b64encode(r.content).decode("ascii")
    except Exception as e: print("app tts err", repr(e))
    return None

def maintenance_ok(header):
    # Derive a narrowly scoped operator credential; never send the Telegram token itself.
    expected = hmac.new(TOKEN.encode(), b"siraj:round-drain:v1", hashlib.sha256).hexdigest()
    return hmac.compare_digest(header or "", "Bearer " + expected)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def maintenance(self, write=False):
        if not maintenance_ok(self.headers.get("Authorization")):
            self.send_response(404); self.end_headers(); return
        result = ROUND_GUARD.begin_drain() if write else ROUND_GUARD.state()
        body = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        if self.path == "/maintenance/round-drain": return self.maintenance()
        if self.path == "/healthz":
            commit = os.getenv("RENDER_GIT_COMMIT", "")
            body = json.dumps({"ok": True, "commit": commit if re.fullmatch(r"[0-9a-f]{40}", commit) else None}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        pre = f"/app/{SECRET}/img/"
        if self.path.startswith(pre):
            res = app_image_bytes(re.sub(r"[^A-Za-z0-9_-]", "", self.path[len(pre):])[:40])
            if not res:
                self.send_response(504); self.end_headers(); return
            self.send_response(200); self.send_header("Content-Type", res[0]); self.send_header("Content-Length", str(len(res[1])))
            self.send_header("Cache-Control", "max-age=86400"); self.end_headers(); self.wfile.write(res[1]); return
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok siraj")
    def do_HEAD(self): self.send_response(200); self.end_headers()
    def do_POST(self):
        if self.path == "/maintenance/round-drain": return self.maintenance(write=True)
        n = int(self.headers.get("Content-Length", 0))
        if self.path.startswith("/app/") and n > 8000000:
            self.send_response(413); self.end_headers(); return
        body = self.rfile.read(n)
        if self.path == f"/app/{SECRET}/chat":
            if SHUTTING:
                self.send_response(503); self.end_headers(); return
            code = 200
            try:
                d = json.loads(body or b"{}")
                uid = re.sub(r"[^A-Za-z0-9_-]", "", str(d.get("uid", "")))[:64]
                q = str(d.get("text", ""))[:1000]
                audio_in = str(d.get("audio_b64", ""))[:3500000]
                mime = re.sub(r"[^A-Za-z0-9/_.-]", "", str(d.get("mime", "audio/m4a")))[:40] or "audio/m4a"
                persona = re.sub(r"[^a-z]", "", str(d.get("persona", "serious")))[:20] or "serious"
                want_audio = bool(d.get("want_audio"))
                if not uid or (not q.strip() and not audio_in):
                    code, out = 400, {"ok": False, "error": "bad_request"}
                elif not allowed("app:" + uid, "chat", 30):
                    out = {"ok": False, "error": "rate_limited"}
                else:
                    heard = None
                    if audio_in:
                        heard = app_transcribe(audio_in, mime)
                        if heard:
                            q = (q.strip() + " " + heard).strip() if q.strip() else heard
                    img_url = None
                    subj = app_image_subject(q) if q.strip() else None
                    if subj is None and q.strip() and uid in LAST_IMG and len(q) < 60 and IMG_FAIL_RE.search(q):
                        subj = LAST_IMG[uid]  # user says the image did not open: regenerate it
                    if subj:
                        LAST_IMG[uid] = subj
                        if len(LAST_IMG) > 500: LAST_IMG.pop(next(iter(LAST_IMG)))
                    if subj is not None:
                        if subj:
                            img_url = app_image_url(subj, bool(DESIGN_RE.search(q)))
                            t = "هاي الصورة جاهزة ✨"
                        else:
                            t = "أكيد! شو بدك تكون الصورة؟ احكيلي وبجهزها فوراً."
                    else:
                        t = app_reply(uid, q, persona) if q.strip() else None
                    if not t and audio_in and heard == "":
                        t = "ما سمعت منيح، عيد التسجيل بصوت أوضح."
                    out = {"ok": bool(t), "reply": t or "ما قدرت أرد هسا، جرّب بعد شوي."}
                    if img_url: out["image_url"] = app_image_proxy_url(img_url)
                    if heard: out["heard"] = heard
                    if t and want_audio:
                        a = app_tts(t)
                        if a: out["audio_b64"] = a
            except Exception as e:
                print("app chat err", repr(e))
                code, out = 400, {"ok": False, "error": "bad_request"}
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))
            return
        if self.path != f"/hook/{SECRET}":
            self.send_response(403); self.end_headers(); return
        try:
            update = json.loads(body)
            if not isinstance(update, dict) or "update_id" not in update: raise ValueError
        except (ValueError, TypeError):
            self.send_response(400); self.end_headers(); return
        # A full queue must not acknowledge an update it cannot keep.
        self.send_response(200 if queue_update(update) else 503); self.end_headers()

if __name__ == "__main__":
    me = tg("getMe")["result"]; BOT_USERNAME = me["username"]; BOT_ID = me["id"]
    host = os.environ.get("RENDER_EXTERNAL_URL")
    if host:
        print(tg("setWebhook", url=f"{host}/hook/{SECRET}", allowed_updates=["message", "callback_query", "my_chat_member", "poll_answer"], drop_pending_updates=False))
    threading.Thread(target=scheduler_loop, daemon=True).start()
    threading.Thread(target=keepalive_loop, daemon=True).start()
    def activity_loop():
        while True:
            time.sleep(ACTIVITY_FLUSH_SECONDS)
            try: flush_counts()
            except Exception as exc: print("activity flush error", type(exc).__name__)
    threading.Thread(target=activity_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", 10000))), H)
    def _term(*a):
        global SHUTTING
        SHUTTING = True
        def stop():
            end = time.time() + 40  # finish in-flight replies before exit
            while time.time() < end:
                with LOCK:
                    if not INFLIGHT and not WEBHOOK_QUEUED: break
                time.sleep(0.5)
            try: flush_counts()
            except Exception as exc: print("shutdown flush error", type(exc).__name__)
            os._exit(0)
        threading.Thread(target=stop, daemon=True).start()
    signal.signal(signal.SIGTERM, _term)
    srv.serve_forever()
