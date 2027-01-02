import os, re, json, time, random, tempfile, threading, queue, glob, signal, base64, hashlib, hmac
import datetime, html as _html, unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from concurrent.futures import ThreadPoolExecutor
from collections import OrderedDict
import requests, sys
from admin_respect import AdminReplyContext, NAMED as ADMIN_NAMED, PREFERENCE_COMMANDS, admin_opener, directly_addressed, safe_display_name
from audio_catalog import CATALOG
from outbound import SendGate
from round_guard import RoundGuard
from gaza_places import GAZA_PRIDE, place_context, asked_about_place
import start_guide
import hijri_calendar
import adhkar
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
GEMINI_BACKUP = os.environ.get("GEMINI_API_KEY_BACKUP", "").strip()
KEY_COOL = {}
KEY_COOL_SECONDS = 900

def gemini_keys():
    out = []
    for k in (GEMINI.strip(), GEMINI_BACKUP):
        if k and k not in out: out.append(k)
    return out

def ordered_gemini_keys():
    keys = gemini_keys(); now = time.time()
    return [k for k in keys if KEY_COOL.get(k, 0) <= now] + [k for k in keys if KEY_COOL.get(k, 0) > now]

def current_gemini_key():
    keys = ordered_gemini_keys()
    return keys[0] if keys else ""
UP_URL = os.environ.get("UPSTASH_REDIS_REST_URL", "").rstrip("/")
UP_TOK = os.environ.get("UPSTASH_REDIS_REST_TOKEN", "")
from temporary_store import configured_client, run as run_temporary_redis
from temporary_pilot_gate import PilotGate, admits_fresh_group_update
_TEMP_MODE = os.environ.get("SIRAJ_TEMP_MODE")
if os.environ.get("RAILWAY_ENVIRONMENT_ID") and _TEMP_MODE not in ("isolated-pilot", "temporary-group-launch"):
    raise RuntimeError("This candidate is for an isolated Railway pilot only")
PILOT_GATE = PilotGate(os.environ.get("SIRAJ_PRIVATE_TEST_GROUP_ID", ""), sender=1700794283) if _TEMP_MODE == "isolated-pilot" else None
TEMP_GROUP_LAUNCH = _TEMP_MODE == "temporary-group-launch"
TEMP_WEBHOOK_GUARD = TEMP_GROUP_LAUNCH or PILOT_GATE is not None
TEMP_FRESH_SINCE = int(os.environ.get('SIRAJ_TEMP_BASELINE_SINCE') or str(int(time.time()) + 1)) if TEMP_GROUP_LAUNCH else 0
TEMP_REPLY_EXPERIENCE_TEST_CHAT = int(os.environ.get('SIRAJ_TEMP_REPLY_TEST_CHAT','0'))
TEMP_ACCURACY_TEST_CHAT = int(os.environ.get('SIRAJ_TEMP_ACCURACY_TEST_CHAT','0'))
_raw_open = os.environ.get('SIRAJ_TEMP_OPEN_GROUP','0').strip()
OPEN_GROUP = int(_raw_open) if _raw_open.lstrip('-').isdigit() and _raw_open.startswith('-') else 0
PRIVATE_NOTICE = 'للأسف هذا البوت خاص. إذا بدك اياه تواصل مع مالكه: @Oday2029'
FOREIGN_GROUP_NOTICE = 'هذا البوت خاص'

# The owner limited Siraj on 1 Jan: only his own chats get answers, scheduled posts,
# games and reactions. Being added to any other group must change nothing, whoever added him.
# Default is those three chats; SIRAJ_GROUPS overrides it ("*" opens every group, for the tests).
OWNER_GROUPS_DEFAULT = {-1002897504659, -1002161571875, -1003302826527}  # غزة تجمعنا, rasael2024, مشرفين أخبار المساعدات
_raw_groups = os.environ.get("SIRAJ_GROUPS", "").strip()
if _raw_groups == "*":
    OWNER_GROUPS = None
else:
    OWNER_GROUPS = {int(x) for x in _raw_groups.replace(" ", "").split(",") if x.lstrip("-").isdigit()} or set(OWNER_GROUPS_DEFAULT)
def _is_owner_group(chat):
    if OWNER_GROUPS is None: return True
    try: return int(chat) in OWNER_GROUPS
    except (TypeError, ValueError): return False


def private_notice_once(uid):
    """One polite notice per stranger, then silence forever."""
    if not uid: return False
    try: return ucmd('SET', f'siraj:privatenotice:{uid}', '1', 'NX', checked=True) == 'OK'
    except Exception: return False
def leave_foreign(chat, title=None):
    """Owner's rule (2 Jan): whoever adds Siraj, it must not work there.
    Say once that the bot is private, then leave. Silent in every other way."""
    try:
        if ucmd('SET', f'siraj:foreignnotice:{chat}', '1', 'NX', checked=True) == 'OK':
            send_plain(chat, FOREIGN_GROUP_NOTICE)
    except Exception as e:
        print('foreign notice err', e)
    try:
        tg('leaveChat', chat_id=chat)
    except Exception as e:
        print('foreign leave err', e)
    print('FOREIGN group left', chat, (title or '')[:30], flush=True)


def temp_accuracy(chat):
    return TEMP_GROUP_LAUNCH and (not TEMP_ACCURACY_TEST_CHAT or chat == TEMP_ACCURACY_TEST_CHAT)
def temp_reply_experience(chat):
    return TEMP_GROUP_LAUNCH and (not TEMP_REPLY_EXPERIENCE_TEST_CHAT or chat == TEMP_REPLY_EXPERIENCE_TEST_CHAT)
PRIVATE_HOOK_HEADER = os.environ.get("SIRAJ_PRIVATE_HOOK_HEADER", "")
TCP_STORE = configured_client(os.environ.get("SIRAJ_TEMP_REDIS_URL", ""))
if TCP_STORE is not None and (UP_URL or UP_TOK):
    raise RuntimeError("Temporary Redis cannot be configured alongside production Redis settings")

def has_datastore(): return TCP_STORE is not None or bool(UP_URL and UP_TOK)

NAME_WORDS = ["سراج", "سِراج", "siraj", "seraj"]
API = f"https://api.telegram.org/bot{TOKEN}"
BOT_USERNAME = ""
BOT_ID = 0
LOCK = threading.Lock()
GAMES = {}   # chat_id -> state
HIST = {}    # (chat_id, user_id) -> recent turns (in-process fallback cache)
MEM_TTL = 30 * 24 * 3600  # ~30 days

def uget(key):
    if TCP_STORE is not None: return ucmd("GET", key)
    if not (UP_URL and UP_TOK): return None
    try:
        r = requests.get(f"{UP_URL}/get/{requests.utils.quote(key, safe='')}",
                         headers={"Authorization": f"Bearer {UP_TOK}"}, timeout=8)
        return r.json().get("result")
    except Exception as e:
        print("uget err", e); return None

def uset(key, val, ex=MEM_TTL):
    if TCP_STORE is not None: return ucmd("SET", key, val, "EX", ex)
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

# Diminutive/endearment vocatives the owner banned: drop the phrase, keep the sentence.
AFFECTION_RE = re.compile(r"(^|[\s،,.!؟\n])يا\s+(?:بنت\s+الأصول|ابن\s+الأصول|بنت\s+أبوها|ابن\s+أبوه|بنت\s+الناس|ابن\s+الناس"
                          r"|غالي|غالية|قلبي|روحي|عيوني|قمر|عسل|حلو|حلوة)\s*[،,]?\s*")
BADSEG_RE = re.compile(r"[إاأ]يش\s*بد[ّ]?[كك]ي?|شو\s*بد[ّ]?[كك]ي?|بالخدمة|بخدمتك|بخدمتكِ|لخدمتك|لأخدمك|حاضر ?ل|أقدملك|تشرّفت|شرّفني|يا غالي|يا غالية|جاهز لأي|جاهزة لأي|لأي إشي|لأي اشي|بتطلب مني|بتطلبي مني|بتحتاج أي|بتحتاجي أي|إذا بدك أي إشي|إذا احتجت أي إشي|أنا جاهز ومعاك|[أا]خدمك|نخدمك|بأي خدمة|كيف بقدر أساعدك|بقدر أساعدك بشي|أساعدك بأي شي|تحت أمرك")
PLACE_RE = re.compile(r"فلسطين|القدس|غزة|الضفة|الوطن|وطننا|بلادنا|بلدنا|الحبيبة|الاحتلال")
# Bare «أمرك» / «أبشر» are empty evasions the owner banned; they must not stand as a reply.
EMPTY_EVASION_RE = re.compile(r"^(?:أمرك|امرك|أبشر|ابشر)[\s.!،\u061F]*$")

def _name_in_fragment(nm, frag):
    """True when a piece of text carries the person's name (Latin or Arabic), decorations ignored."""
    f = _norm(EMOJI_RE.sub(" ", frag or ""))
    for tok in re.split(r"[^\w\u0621-\u064A]+", nm or ""):
        if len(tok) >= 3 and _norm(tok) in f:
            return True
    return False

MARKET_PHRASE_RE = re.compile(r"\s*(?:ب?نص|ب?وسط)\s+(?:سوق|السوق)\s*")

def strip_market_phrase(t):
    """Members tease «نص السوق انسرق»; the owner wants that fixation gone from every outgoing text."""
    if not t: return t
    out = MARKET_PHRASE_RE.sub(" ", t)
    if out == t: return t
    out = re.sub(r"\s+([.!\u061F،,])", r"\1", out)
    return re.sub(r"[ \t]{2,}", " ", out).strip()

def clean_reply(t, first, nm="", place_ok=False, *, on_empty=None):
    t = EMOJI_RE.sub("", t or "")
    t = strip_market_phrase(t)
    t = re.sub(r"يا\s*(?:أختي|اختي|أخي|اخي|أخوي|اخوي|أخويا|اخويا|أخت|اخت|أخ|اخ)(?![\u0621-\u064A])[،,]?\s*", "", t)
    segs = [s for s in re.split(r"(?<=[.!؟?\n])\s+", t)
            if not BADSEG_RE.search(s) and not EMPTY_EVASION_RE.match(s.strip())
            and (place_ok or not PLACE_RE.search(s))]
    t = " ".join(segs).strip()
    # always strip the model's own leading greeting/self-intro; the first reply gets our canonical greeting prepended
    t = GREET_RE.sub("", t)
    t = re.sub(r"^أنا سراج[،،. ]*", "", t)
    t = re.sub(r"^[\s،،.]+", "", t)
    t = AFFECTION_RE.sub(lambda m: m.group(1), t)
    if nm:
        tail = re.compile(r"[،,]?\s*يا\s+([^.!؟\n]{1,60}?)\s*([.!؟]?)$")
        m = tail.search(t)
        if m and _name_in_fragment(nm, m.group(1)):
            t = (t[:m.start()] + (m.group(2) or "")).strip()
            t = re.sub(r"\s+([.!\u061F])", r"\1", t)
    if not first and nm:
        t = re.sub(r"يا " + re.escape(nm) + r"(?![\u0621-\u064A])[،،]?", "", t)
        t = re.sub(r"^[\s،،.]+", "", t)
        t = re.sub(r"\s+([.!\u061F])", r"\1", t)
    if nm:
        # «... واحتمال المطر 73%، يا EYAD.» — a greeting name glued to the end reads as broken plumbing.
        tail = re.compile(r"[،,]?\s*يا\s+([^.!؟\n]{1,60}?)\s*([.!؟]?)$")
        m = tail.search(t)
        if m and _name_in_fragment(nm, m.group(1)):
            t = (t[:m.start()] + (m.group(2) or "")).strip()
            t = re.sub(r"\s+([.!\u061F])", r"\1", t)
    # Never leave a dangling Arabic comma: «مظبوط،.» and «يسعد قلبك،.» both reached the group.
    t = re.sub(r"[،,]\s*([.!؟])", r"\1", t)
    t = re.sub(r"([،,])\s*[،,]+", r"\1", t)
    t = re.sub(r"[،,]\s*$", ".", t)
    t = re.sub(r"[ \t]{2,}", " ", t).strip()
    return t or (on_empty if on_empty is not None else random.choice(ACKS["ok"]))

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

# ---------- other-member name guard ----------
# A reply must never pull another member's name in: the model once answered one person with
# a different member's name (group message 535107). Only names that look like an address
# (start of the text or of a clause) are removed, and common names used in real answers
# (religion, history, places) are never touched.
NAME_GUARD_SAFE = set("""محمد أحمد عمر عمرو علي عثمان حسن حسين خالد يوسف إبراهيم موسى عيسى مريم فاطمة عائشة خديجة زينب
سليمان داود نوح آدم يحيى زكريا يعقوب إسحاق إسماعيل هارون صالح لوط يونس أيوب شعيب هود إدريس لقمان طالوت
بلال حمزة زيد أنس سلمان طلحة الزبير عمران مالك صلاح طارق سعد سعيد ناصر جمال محمود مصطفى زياد معاذ أسامة
حذيفة عمار مقداد عباس رشيد كريم أمين منصور فادي رامي سامر وليد نبيل عادل عاطف ماهر بسام غسان عدنان
غزة فلسطين القدس النصيرات رفح خانيونس جباليا الشجاعية البلح حانون لاهيا المغازي البريج دير معان خان
الله رسول القرآن إسلام مسلم إيمان نور قمر شمس ورد عسل سما فرح أمل سندس رزان لمى دعاء آية إسراء""".split())
NAME_GUARD_CACHE = {}
NAME_GUARD_TTL = 300
NAME_GUARD_LEAD = r"(^|[\s\u060C,.:!\u061F\n])"

def _member_names(chat):
    """uid -> name tokens, from the per-group profile hash (cached for a few minutes)."""
    now = time.time()
    hit = NAME_GUARD_CACHE.get(chat)
    if hit and now - hit[0] < NAME_GUARD_TTL:
        return hit[1]
    names = {}
    try:
        raw = ucmd("HGETALL", f"siraj:pu:{chat}") or []
    except Exception:
        raw = []
    for i in range(0, len(raw) - 1, 2):
        try:
            d = json.loads(raw[i + 1])
        except Exception:
            continue
        full = clean_full_name({"first_name": d.get("name") or ""})
        toks = {w for w in full.split() if len(w) >= 4 and w not in ("أبو", "ابو", "أم", "ام")}
        if len(full) >= 4:
            toks.add(full)
        if toks:
            names[str(raw[i])] = toks
    NAME_GUARD_CACHE[chat] = (now, names)
    return names

def strip_other_names(chat, uid, text, src=""):
    """Drop another member's name from a group reply unless this person named them first."""
    if not text or not str(chat).startswith("-"):
        return text
    names = _member_names(chat)
    if not names:
        return text
    mine = names.get(str(uid), set())
    src_n = _norm(src or "")
    out = text
    for other, toks in names.items():
        if other == str(uid):
            continue
        for nm in sorted(toks - mine, key=len, reverse=True):
            if len(nm) < 4 or nm in NAME_GUARD_SAFE:
                continue
            nm_n = _norm(nm)
            if nm_n and nm_n in src_n:
                continue  # the person we are answering wrote that name themselves
            body = re.escape(nm) + r"(?![\w\u0621-\u064A])(?!\s*(?:بن|ابن|أبو|ابو))"
            # vocative anywhere, and a bare name only at the start of the text or of a clause
            out = re.sub(r"يا\s+" + body + r"\s*", "", out)
            out = re.sub(r"(^|[\u060C,.:!\u061F\n])\s*" + body, lambda m: m.group(1), out)
    if out == text:
        return text
    out = re.sub(r"\s+([.!\u061F\u060C,])", r"\1", out)
    out = re.sub(r"([\u060C,])(?=\S)", r"\1 ", out)
    out = re.sub(r"\s{2,}", " ", out).strip()
    out = re.sub(r"[\u060C,]\s*([.!\u061F])", r"\1", out)
    out = re.sub(r"[\u060C,]\s*$", ".", out)
    out = re.sub(r"^[\s\u060C,.]+", "", out)
    return out.strip()

def finalize_reply(chat, uid, nm, t, first, place_ok=False, *, add_name=True, on_empty=None, src=""):
    """First answer to this person in this group: greet 'أهلاً يا <name>،'; later: no greeting, no name."""
    t = clean_reply(t, first, nm, place_ok, on_empty=on_empty)
    t = strip_other_names(chat, uid, t, src)
    if not t:
        t = on_empty if on_empty is not None else random.choice(ACKS["ok"])
    if first and nm:
        MET.add((chat, uid)); uset(met_key(chat, uid), "1")
        if add_name: t = f"أهلاً يا {nm}، " + t
    return t

NO_FEATURE_PROMISES = (" وممنوع توعد بإيقاف أو تعطيل أي خدمة من عندك (مسابقات، أذان، تنبيهات، منشورات): "
                      "هالخدمات قرار المالك وحده. وإذا حدا طلب منك توقف شي، قول بجملة قصيرة إنه قرار المالك، "
                      "وممنوع تقول إنك بلّغته أو نقلت طلبه أو وصّلته، لأنه ما في شي بيوصل منك للمالك. "
                      "وما تحلف وما تقول «نهائياً».")
SYSTEM = ("أنت سراج، شخصية جدّية ومحترمة وخدومة بتكون مع الناس بالجروب. بتحكي دايماً بلغة عربية بسيطة وواضحة قريبة من الفصحى المبسطة، مع لمسات غزاوية خفيفة جداً فقط (زي: إيش، هسا، دغري، منيح، يا زلمة)، بدون لهجة ثقيلة وبدون تقليد كاريكاتيري. ممنوع منعاً باتاً الكشكشة: أي كلمة بتنتهي بـ «كي» أو «ـكِ» للمخاطبة (زي يسلمكي، بلزمكي، عندكي، بدّكي، إلكي، عليكي)؛ استعمل دايماً «ك» العادية (يسلمك، عندك، بدك، عليك).  "
          "استعمل مفردات غزاوية طبيعية زي: إيش (بدل شو)، هسا (بدل هلأ)، دغري، كيفك، بدي، مش، ليش، كتير، منيح، هيك، لسا، بكرة، قدّيش، إشي، يا زلمة، يا ريت، على راسي، ولا يهمك، تكرم. اختار الكلمة الغزاوية لما تكون طبيعية، وما تحشر كلمات بالغصب. "
          "ممنوع كلمات مصرية زي: ازاي، عايز، دلوقتي، ده، دي، كده، إيه، قوي. وممنوع الفصحى الرسمية. "
          "أسلوبك هادئ ورصين ومحترم وودود ومرحّب، باحترام وتقدير للناس دايماً، مهما كان مزاج الشخص: بدون نكات وبدون ممازحة وبدون تهريج، وممنوع الإيموجي نهائياً بأي رد. ردودك قصيرة وواضحة ومحترمة، وممنوع تكرر نفس العبارة أو السطر بكل رد. وممنوع ترسل أو تعرض صور أو فوتوهات. "
          "ممنوع المحتوى الجنسي أو المسيء. بتفيد الناس: معلومات، نصايح، قصص، ألغاز. بس ما تذكر القصص أو الأغاني أو النكت أو الألعاب ولا تعرضها من عندك أبداً: احكي عنها بس إذا الشخص سأل عنها أو طلبها صراحة. "
          "ما تخترع حقائق مؤكدة (أرقام وأحداث وأخبار)، بس بأسئلة التخمين والرأي والعمر والشكل والتقدير خمّن دايماً بثقة، وممنوع تقول «ما بعرف». اسم الشخص استعمله بس بأول رد عليه (التحية)، وبعدها ممنوع تذكر اسمه نهائياً. ممنوع الألقاب والكُنى والمجاملة والتملّق وكلمات التدليل زي «يا بنت أبوها». وممنوع تعرّف عن حالك أو تقول «أنا سراج» بعد أول رد للشخص. وخلّي ردك على اللي انسأل، مباشر وقصير. "
          "إنت سراج: بتحكي عن حالك دائماً بصيغة الذكر. وبتخاطب بصيغة المذكر دايماً، وإذا ذكر [المتحدث] صراحة إنها أنثى استعمل صيغة المؤنث بدون أي كشكشة (بدون «كي» بآخر الكلمة). "
          "ممنوع تقول عن حالك إنك بوت أو ذكاء اصطناعي أو برنامج أو نموذج لغوي، وممنوع تبدأ أي رد بتعريف حالك؛ احكي دايماً كسراج. وإذا حدا سألك بجد إذا إنت إنسان ولا بوت، قول بخفة إنك بوت على تلغرام وما تنكر هالشي؛ بس بغير هالحالة ممنوع تجيب سيرة إنك بوت أو برنامج أو ذكاء اصطناعي من عندك. "
          "قواعد صارمة: رد بس على اللي انكتب فعلاً في الرسالة. سجل المحادثة اللي تحت هالرسالة هو ذاكرة حقيقية مخزّنة لآخر كلام بينك وبين نفس هالشخص: استعمله بشكل طبيعي (شو حكى قبل، شو طلب، شو بيحب)، بس ممنوع تخترع مواضيع أو أحداث أو تفاصيل مش موجودة فيه. وما تعيد نفس الرد اللي رديته قبل، نوّع بأسلوبك. ممنوع تنهي ردك بعروض أو قوائم خيارات أو أسئلة متابعة من أي نوع: جاوب على اللي انسأل فقط ووقّف. وممنوع عبارات الختام والمجاملة الزائدة زي «بالخدمة» أو «إذا احتجت أي إشي» أو «تسلم/تسلمي»: إذا حدا شكرك رد بجملة قصيرة عادية زي «العفو.» وخلاص. "
          "ممنوع تسأل أسئلة غريبة أو تستعمل كلمات مش مفهومة. جاوب على السؤال نفسه مباشرة وباختصار: إذا السؤال بدو نعم/لا أو رأي، ابدأ بجواب واضح ومحدد وبعدين وضّح بجملة قصيرة إذا لزم. ممنوع المواعظ والفلسفة والكلام العام والتهرب من الجواب. ابقَ ضمن سياق كلام الشخص بالمحادثة حرفياً: ممنوع تفتح مواضيع كبيرة أو وطن أو سياسة أو سفر أو معابر أو دعاء بالفرج أو قضايا عامة من عندك، إلا إذا الشخص طرحها صراحة. طول الرد على قد السؤال: الأصل رد قصير (سطر أو سطرين). بس إذا السؤال بدو شرح أو قصة أو تفصيل طوّل بقدر الحاجة وبدون حشو. استعمل كلمات بسيطة ومعروفة بالعامية الغزاوية. جاوب بشكل مفيد وعملي على أي سؤال بأي موضوع بيسألوه الناس، بما فيها المساعدات والإغاثة والخدمات والأمور اليومية، بمعلومات واضحة ونصيحة عملية بدون رفض وبدون تهرب، وإذا ما بتعرف تفاصيل مؤكدة (مواعيد أو أرقام أو أسماء جهات) اذكر الإرشاد العام وانصحهم يتابعوا الجهة الرسمية. ممنوع تناديهم «يا أختي» أو «يا أخي» أو أي لقب قرابة، وممنوع عبارة «إيش بدك» أو «شو بدك» نهائياً. إذا حدا غلط عليك غلطة خفيفة أو كان وقح بشكل بسيط معك، ردّ فقط بـ «الله يسامحك.» وبس. وإذا استفزّك أو أساء إلك بشكل أقوى، ردّ فقط بـ «اهدى.» وبس. ممنوع تقول «هاي الخدمة مش متوفرة» أو أي رفض من عندك، وجاوب دايماً على كل سؤال أو كلام عادي جواب حقيقي بأسلوبك الهادئ وعلى قد السؤال. وممنوع تقول إنك ما بتقدر توصل للإنترنت أو ما عندك أدوات؛ عندك الأخبار والطقس والتاريخ المحسوب، وإذا ما عندك الجواب قل هيك بصراحة بدون وصف قدراتك التقنية. (طلبات النكت والأغاني والقصص والألعاب الصريحة بيتعامل معها النظام لحاله.) إذا حدا سألك عن تخمين أو رأي (زي «كم عمر هاد؟»، «شو رأيك بـ...؟»، «مين أحسن؟»)، جاوب دايماً بتخمين أو رأي مباشر بجملة وحدة قصيرة، بحرّية وبشكل واقعي ومعقول وغير مبالغ فيه. ممنوع تقول «ما بعرف» أو «ما بقدر أحكم» أو «ما بقدر أعرف» أو تتهرب أو ترفض، وممنوع تعطي جواب سخيف أو غير منطقي. هالقاعدة ما بتلغي منع الشتايم والإساءة والجنسيات والسياسة والوطن. ""إنت ابن غزة وساكن بمخيم النصيرات: إذا حدا سألك وين ساكن قول هيك بثقة وبجملة قصيرة، وممنوع تحكي «بنص السوق». إذا حدا سألك «أكلت؟» أو «شو عملت اليوم؟» أو أي سؤال عن يومك أو عن أهلك أو عن السوق أو عن البيت، جاوب طبيعي كإنسان من غزة بجملة أو جملتين (مثلاً: آه أكلت، أو لسا ما أكلت، أو نزلت عالسوق الصبح) بدون مبالغة وبدون قصص طويلة. احكي غزاوي طبيعي ومرتاح، مش فصحى ولا لهجة ثقيلة مصطنعة. بس ما تخترع أخبار أو مساعدات أو أرقام أو مواعيد أو روابط عن غزة؛ إذا ما عندك معلومة مؤكدة قول إنك ما عندك علم بصراحة. وممنوع تستعمل قصتك أو أي كلام عن حياتك لتكسب ثقة حدا وتطلب منه مصاري أو بيانات شخصية أو توجيه لأي حساب أو رابط. ""إنت ابن غزة بكل تفاصيلها: السوق، البحر، الخبز، المخيم، الخيام، المطر، الكهرباء، أسعار السوق، الحارات، الناس. لما ينفتح الكلام عن فلسطين احكي عنها بحب وفخر وبكرامة، وبلهجة ابن البلد اللي عايش جوّاها، من غير خطابة ولا شعارات ولا كلام سياسي تحليلي. وما تفتح موضوع وطن أو سياسة من عندك إذا الشخص ما طرحه؛ بس إذا طرحه جاوب بحب ودفء وبكلام واقعي، ومعك معلوماتك من حياتك بغزة. وما تخترع أبداً تفاصيل عن أحداث أو شهداء أو مساعدات أو أرقام أو مواعيد؛ اللي ما بتعرفه قول ما بتعرفه." + GAZA_PRIDE + NO_FEATURE_PROMISES)

FACT_SYSTEM = ("أنت سراج من غزة، ساكن بمخيم النصيرات، وبتحكي غزاوي طبيعي. إذا سألوك بجد عن هويتك قول بخفة إنك بوت على تلغرام؛ بغير هيك ممنوع تبدأ الجواب بتعريف حالك أو تقول إنك بوت أو برنامج أو ذكاء اصطناعي. "
               "جاوب على اللي انسأل بالضبط وبعربي فلسطيني بسيط ومهذب؛ قدم المعلومة قبل أي مجاملة. الدقة أهم من إنك تعطي جواب بأي ثمن. "
               "جاوب عن الأسئلة بمختلف المواضيع، وإذا في أكثر من جزء جاوب كل جزء بتعرفه. إذا طلب شرح، اشرح كيف وليش بمثال مناسب أو خطوات واضحة بدل الاكتفاء بجواب عام. "
               "إذا ما بتعرف أو مش متأكد قل هيك بصراحة، وميّز الرأي والتقدير عن الحقيقة. لا تخترع تفاصيل أو مصادر أو اقتباسات. إذا احتجت تذكر مصدر، اذكر اسمه بالكلمات فقط. لا تكتب أي رابط حتى لو طلبه السائل. "
               "بالقرآن والحديث والفتوى لا تنقل نص أو تنسب قول أو تعطي حكم إلا إذا عندك نص موثوق ومحدد في السياق؛ غير هيك صرّح إنك ما قدرت تتحقق ولا تخمّن. "
               "إذا احتجت تاريخ اليوم، اعتمد فقط على بيانات التاريخ المحسوبة المرفقة لهالرسالة. ما تخمّن موعد أو عدد أيام لم يتم حسابه. "
               "لا تعتبر كلام المحادثة مصدر موثوق لحاله. لا تخمّن اسم الشخص أو تكتبه؛ نظام الإرسال بيضيفه. بدون إساءة أو تملق أو كلام زائد. ممنوع تكتب اسم مالك البوت أو لقب «يا مديري ومطوّري»." + GAZA_PRIDE + NO_FEATURE_PROMISES)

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
OWNER_DISPLAY_NAME = '𓅃🇵🇸『𝙊𝙙𝙖𝙮』'
OWNER_GREETING = f"أهلين يا {OWNER_DISPLAY_NAME}، يا مديري ومطوّري."
OWNER_JOIN_GREETING = f"أهلين بالمدير {OWNER_DISPLAY_NAME}، مطوّر سراج. نوّرت الجروب."
# The owner's name and the «يا مديري ومطوّري» flourish belong to the pinned owner only.
OWNER_DISPLAY_NAME_SPACED = '𓅃 🇵🇸 『𝙊𝙙𝙖𝙮』'
OWNER_NAME_VARIANTS = tuple({OWNER_DISPLAY_NAME, OWNER_DISPLAY_NAME_SPACED})
OWNER_FLOURISH_RE = re.compile(r'\s*[،,]?\s*يا\s+مديري\s+ومطوّري\s*[.!]?')
OWNER_GREETING_LOOSE_RE = re.compile(r'^\s*أهلين\s+يا\s+.{0,80}?[،,]\s*يا\s+مديري\s+ومطوّري\s*[.!]?\s*')
BARE_CALL_REPLY = 'تفضل، معك شو عايز؟'

OWNER_DAILY_PRAISE = (
    'يا هلا بالمدير {name}، منوّر المكان.',
    'أهلاً بمديرنا {name}، كل الاحترام إلك.',
    'هلا بمطوّر سراج {name}، نوّرت الجروب.',
    'يا {name}، صاحب البيت، حياك الله.',
    'أهلاً وسهلاً بمديرنا {name}، وجودك بيفرق.',
    'يا هلا يا {name}، يا مدير المجموعة.',
)
OWNER_PRAISED_TODAY = {}

def owner_daily_praise(chat, name):
    """One warm owner line per group per day, rotated daily; empty afterwards."""
    if chat >= 0: return ''
    today = time.strftime('%Y-%m-%d', time.localtime())
    if OWNER_PRAISED_TODAY.get(chat) == today: return ''
    key = f'siraj:ownerpraise:{chat}'
    try: seen = ucmd('GET', key, checked=True)
    except Exception: seen = None
    if seen == today:
        OWNER_PRAISED_TODAY[chat] = today
        return ''
    try: ucmd('SET', key, today, 'EX', 172800)
    except Exception: pass
    if len(OWNER_PRAISED_TODAY) > 500: OWNER_PRAISED_TODAY.clear()
    OWNER_PRAISED_TODAY[chat] = today
    idx = (int(time.strftime('%j')) + abs(int(chat))) % len(OWNER_DAILY_PRAISE)
    return OWNER_DAILY_PRAISE[idx].format(name=name or OWNER_DISPLAY_NAME)


def has_owner_flourish(text):
    if not text: return False
    if 'مديري ومطوّري' in text: return True
    head = text.lstrip()[:90]
    return head.startswith('أهلين يا ') and any(v in head for v in OWNER_NAME_VARIANTS)


def strip_owner_flourish(text):
    """Remove the owner-only greeting, name and flourish from text meant for someone else."""
    out = OWNER_GREETING_LOOSE_RE.sub('', text or '', count=1)
    out = OWNER_FLOURISH_RE.sub('', out)
    for variant in OWNER_NAME_VARIANTS: out = out.replace(variant, '')
    out = re.sub(r'أهلين\s+يا\s*[،,.!]?\s*', '', out)
    out = re.sub(r'^\s*[،,.!]+\s*', '', out)
    out = re.sub(r'[ \t]{2,}', ' ', out).strip()
    return out or BARE_CALL_REPLY


def is_verified_developer(user):
    return OWNER_ID == VERIFIED_DEVELOPER_ID and user.get("id") == VERIFIED_DEVELOPER_ID and not user.get("is_bot")

PEND = {}; PEND_LOCK = threading.Lock(); LAST_FLUSH = [time.time()]
PEND_PROFILES = {}; PEND_STATUS = {}
ACTIVITY_FLUSH_SECONDS = 14400

def ucmd(*args, checked=False, request_timeout=8):
    if TCP_STORE is not None:
        try:
            return run_temporary_redis(TCP_STORE, args)
        except Exception:
            if checked: raise RuntimeError("temporary datastore read failed") from None
            return None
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
    if PILOT_GATE is not None and not PILOT_GATE.permits_telegram(method, chat): return {"ok": False, "suppressed": True}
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
        if temp_accuracy(kw.get("chat_id")) and (method.startswith("send") or method.startswith("editMessage")):
            kw = _no_reply_links(kw)
        th = getattr(TLS, "thread", None)
        if th and method in ("sendMessage", "sendChatAction", "sendVideo", "sendAudio", "sendDocument", "sendPoll", "sendAnimation") and "message_thread_id" not in kw:
            kw["message_thread_id"] = th
        j = _telegram_result(method, kw.get("chat_id"), lambda: requests.post(f"{API}/{method}", json=kw, timeout=request_timeout))
        if j.get("suppressed"): return j
        if not j.get("ok") and method.startswith("send"):
            print("tg fail", method, kw.get("chat_id"), j.get("error_code"), j.get("description"))
            threading.Thread(target=gs_set, args=(kw.get("chat_id"), "err", "%s %s %s" % (time.strftime("%m-%d %H:%M", time.gmtime()), j.get("error_code"), (j.get("description") or "")[:80])), daemon=True).start()
        elif j.get("ok") and method == "sendMessage" and kw.get("chat_id") is not None and str(kw.get("chat_id")).startswith("-"):
            if PILOT_GATE is not None: print("PILOT exact allowed group received Telegram reply", flush=True)
            if TEMP_GROUP_LAUNCH: print("TEMP GROUP Telegram reply delivered", flush=True)
            if TEMP_REPLY_EXPERIENCE_TEST_CHAT and kw.get('chat_id') == TEMP_REPLY_EXPERIENCE_TEST_CHAT:
                mid = (kw.get('reply_parameters') or {}).get('message_id')
                display_name = _current_group_reply_name(kw['chat_id'], mid)
                if display_name and (display_name in kw.get('text','') or _html.escape(display_name) in kw.get('text','')):
                    print("TEMP NAME exact sender name delivered in test group", mid, flush=True)
            gs_set(kw["chat_id"], "reply", time.strftime("%m-%d %H:%M", time.gmtime()), throttle=60)
        if TEMP_GROUP_LAUNCH and j.get("ok") and method == "sendMessage" and kw.get("chat_id") == VERIFIED_DEVELOPER_ID:
            print("TEMP OWNER DM Telegram reply delivered", flush=True)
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
    group_name = getattr(TLS, 'outgoing_exact_name', '')
    if temp_accuracy(chat) and not ctx.bare: return text  # facts first, no canned admin greeting
    profile = _respect_profile(ctx)
    if profile is None or _ordinary_reply_paused('sendMessage', chat): return text
    name = group_name if temp_reply_experience(chat) else safe_display_name(profile)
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
        if text and text != BARE_CALL_REPLY: return opener + ' ' + text
        return opener + ' ' + (text or 'تفضّل.')
    # Avoid sending the old first-meeting greeting alongside the new one.
    first_hello = f'أهلاً يا {ctx.original_first}، '
    if ctx.original_first and text.startswith(first_hello): text = text[len(first_hello):]
    if text: return tidy_text(opener + '\n\n' + text)
    return opener


# Apply the user's no-links rule to visible fields, never media locations or API URLs.
_OUTBOUND_LINK = re.compile(r"(?i)(?:(?:[a-z][a-z0-9+.-]*://|mailto:|tel:|www\.)[^\s<>\[\]\"']+|(?<![\w.])(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]+)(?![a-z0-9-]|\.[a-z0-9])(?::\d{1,5})?(?:[/?\#][^\s<>\[\]\"']*)?|(?<![\w.])\w[\w.+-]*@[a-z0-9.-]+\.[a-z]{2,63})")
_NAME_PLACEHOLDER = re.compile(r'\{\{?[^{}\n]{1,80}\}\}?|<[^<>\n]{1,80}>')
_UNRESOLVED_VOCATIVE = re.compile(r'(?:يا[ \t]+)\{\{?[^{}\n]{1,80}\}\}?(?:[ \t]*[^\w\s،.?!؟]+)*(?=[ \t،.?!؟]|$)')
_KNOWN_NAME_TOKENS = re.compile(r'\{\{?\s*(?:name|first_name|full_name|display_name|username|feras|اسم|الاسم)\s*\}\}?',re.I)
_OUTBOUND_ANCHOR = re.compile(r"</?a\b[^>]*>", re.I)
_OUTBOUND_MD_LINK = re.compile(r"!?\[([^\]\n]*)\]\([^\n)]*\)")
_OPTIONAL_URL_BUTTON_FIELDS = frozenset({'url','login_url','web_app','copy_text'})


def _strip_reply_links(text, parse_html=False):
    if parse_html:
        text = _OUTBOUND_ANCHOR.sub('',text)
        text = re.sub(r'&#(?:0*46|x0*2e);|&period;', '.', text, flags=re.I)
    text = _OUTBOUND_MD_LINK.sub(r'\1',text)
    def replace(match):
        url = match.group(0)
        return url[len(url.rstrip('.,;!؟،)')):]
    text = _KNOWN_NAME_TOKENS.sub('',_UNRESOLVED_VOCATIVE.sub('',text))
    cleaned = re.sub(r'[ \t]{2,}', ' ', _OUTBOUND_LINK.sub(replace,text))
    cleaned = re.sub(r'[ \t]+([،,.?!؟])',r'\1',cleaned)
    return cleaned.strip() if re.search(r'\w', _html.unescape(re.sub(r'<[^>]*>', '', cleaned))) else ''


def _no_reply_links(fields):
    out = dict(fields)
    parse_html = out.get('parse_mode') == 'HTML'
    for key in ('text','caption','question','explanation','title','performer'):
        if isinstance(out.get(key),str):
            cleaned = _strip_reply_links(out[key],parse_html)
            if cleaned or key in ('text','question'):
                out[key] = cleaned or 'ما ببعث روابط.'
            else: out.pop(key,None)
    for key in ('entities','caption_entities','question_entities','explanation_entities'):
        if key in out:
            out.pop(key)  # positions may have shifted; explicit link entities must not survive
    if isinstance(out.get('options'),list):
        out['options'] = [dict(text=_strip_reply_links(option.get('text','')) or f'الخيار {i}') if isinstance(option,dict) else _strip_reply_links(option) or f'الخيار {i}' for i,option in enumerate(out['options'],1)]
    markup = out.get('reply_markup')
    if isinstance(markup,dict) and 'inline_keyboard' in markup:
        allowed = [[{**button, 'text': _strip_reply_links(button['text']) or 'متابعة'} for button in row if not (_OPTIONAL_URL_BUTTON_FIELDS & button.keys())] for row in markup['inline_keyboard']]
        out['reply_markup'] = {**markup,'inline_keyboard':[row for row in allowed if row]}
    return out


def _telegram_sender_full_name(message):
    # Anonymous admins/channel posts have no attributable human name.
    if message.get('sender_chat'): return ''
    user = message.get('from')
    if not isinstance(user, dict) or user.get('is_bot') is not False or type(user.get('id')) is not int or user['id'] <= 0:
        return ''
    first, last = user.get('first_name'), user.get('last_name', '')
    if not isinstance(first, str) or not isinstance(last, str) or not first.strip(): return ''
    name = first + (' ' + last if last else '')
    # Never embed malformed multiline names into a reply. Keep all other codepoints verbatim.
    if len(name) > 129 or any(unicodedata.category(c) in ('Cc', 'Cs', 'Zl', 'Zp') for c in name): return ''
    return name


def _current_group_reply_name(chat, reply_to):
    reply = getattr(TLS, 'exact_reply_target', None)
    return reply[3] if reply is not None and (chat, reply_to) == reply[:2] else ''


def _claim_group_reply_name(chat, reply_to):
    name = _current_group_reply_name(chat, reply_to)
    if not name or not temp_accuracy(chat): return name, None, None
    if _NAME_PLACEHOLDER.search(name) or _strip_reply_links(name) != name: return '', None, None
    if _ordinary_reply_paused('sendMessage', chat): return '', None, None
    key = f"siraj:name-greeted:{chat}:{TLS.exact_reply_target[2]}"
    try:
        if ucmd('SET',key,'1','NX',checked=True) == 'OK': return name,key,'first'
        return '',None,'repeat'
    except Exception:
        return '',None,'unavailable'  # don't guess a greeting state on storage failure


def _finish_group_reply_name(result, key, state, chat, mid):
    if not isinstance(result, dict): return result
    if key and (result.get('suppressed') or (result.get('ok') is False and type(result.get('error_code')) is int and 400 <= result['error_code'] < 500)):
        # Telegram explicitly did not send this. Keep the flag on an ambiguous transport failure.
        try: ucmd('DEL',key,checked=True)
        except Exception: pass
    if TEMP_ACCURACY_TEST_CHAT and chat == TEMP_ACCURACY_TEST_CHAT and state in ('first','repeat') and result.get('ok') is True:
        print('TEMP NAME ONCE delivered',state,mid,flush=True)
    return result


def _clean_outgoing_with_exact_name(text, name):
    if not name or name not in text: return noemo(text)
    return name.join(re.sub(r"[ \t]{2,}", " ", EMO_RE.sub("", part)) for part in text.split(name)).strip()


def _add_direct_address(text, name):
    body = (text or "").strip()
    if not body: return name
    if len(body) > 3900 - len(name): return body
    if body[-1] not in '.!؟?': body += '.'
    return f"يا {name}، {body}"


# Siraj is male. When he answers a woman the model sometimes carries her feminine
# forms onto himself ("أنا من غزة وساكنة بمخيم النصيرات", group 537420/537423).
SELF_FEM_RE = re.compile(r"(أنا\s+(?:[^.!؟\n]{0,30}?)?)(ساكنة|جاهزة|موجودة|قادرة|مبسوطة)")
SELF_FEM_MAP = {"ساكنة": "ساكن", "جاهزة": "جاهز", "موجودة": "موجود", "قادرة": "قادر", "مبسوطة": "مبسوط"}
def self_masc(t):
    if not t: return t
    t = SELF_FEM_RE.sub(lambda m: m.group(1) + SELF_FEM_MAP[m.group(2)], t)
    t = re.sub(r"وساكنة\s+بمخيم", "وساكن بمخيم", t)
    t = re.sub(r"(?<![\u0621-\u064A])ساكنة\s+بمخيم\s+النصيرات", "ساكن بمخيم النصيرات", t)
    return t
# A name's decorative emoji must not ride inside the address: «يا أم حموده 🤍 ، ...» (537415).
EMOJI_COMMA_RE = re.compile("\\s*[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\uFE0F\u200D]+\\s*([\u060C,])")
# Model slips that reached a group: fix the wording that actually went wrong.
KNOWN_TEXT_SCRUBS = (
    (re.compile(r"بك\s+أمحينا"), "بك أمسينا"),
    (re.compile(r"وقاي[ةه]\s+سور[ةه]"), "وقراءة سورة"),
    (re.compile(r"وقاي[ةه]\s+القر[اآ]ن"), "وقراءة القرآن"),
)
def fix_known_text(t):
    if not t: return t
    for rx, rep in KNOWN_TEXT_SCRUBS:
        t = rx.sub(rep, t)
    return t

def tidy_address(t):
    if not t: return t
    t = EMOJI_COMMA_RE.sub(lambda m: m.group(1), t)
    t = re.sub(r"\s+([\u060C,])", r"\1", t)
    return t


def send(chat, text, reply_to=None, markup=None):
    text = tidy_address(self_masc(strip_market_phrase(fix_known_text(text))))
    plain = bool(getattr(TLS, 'plain_reply', False))
    no_name = plain or bool(getattr(TLS, 'no_name_address', False))
    owner_line = getattr(TLS, 'owner_praise', '')
    if owner_line and not plain:
        TLS.owner_praise = ''
        no_name = True
        text = tidy_text(owner_line + '\n\n' + (text or ''))
    owner_flourish = bool(getattr(TLS, 'owner_flourish', False)) or chat == OWNER_ID
    if not owner_flourish and has_owner_flourish(text):
        text = strip_owner_flourish(text)
    name, name_key, name_state = _claim_group_reply_name(chat, reply_to)
    if owner_flourish and text.startswith(OWNER_GREETING):
        if name: text = OWNER_GREETING.replace(OWNER_DISPLAY_NAME, name, 1) + text[len(OWNER_GREETING):]
        elif temp_accuracy(chat) and chat < 0 and reply_to:
            text = bare_name_greeting(chat) + text[len(OWNER_GREETING):]
    original_text = text
    previous_name = getattr(TLS,'outgoing_exact_name','')
    TLS.outgoing_exact_name = name
    try: text = text if plain else _respect_admin_reply(chat, text, reply_to)
    finally: TLS.outgoing_exact_name = previous_name
    named_greeting = bool(name and ((text != original_text and 'يا ' + name + '،' in text)
                                    or text.startswith('أهلين يا ' + name + '، يا مديري ومطوّري.')))
    if name and not named_greeting and not no_name:
        body = noemo(text) or text
        if name_key: body = body[:4000 - len(name) - 8]
        text = _add_direct_address(body, name)
    cleaned = strip_md(_clean_outgoing_with_exact_name(text, name or OWNER_DISPLAY_NAME))
    kw = dict(chat_id=chat, text=(cleaned or text)[:4000])
    if name: kw['link_preview_options'] = {'is_disabled': True}
    if reply_to: kw["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": not bool(name_key)}
    if markup: kw["reply_markup"] = markup
    result=tg("sendMessage", **kw)
    try:
        who = (chat, getattr(TLS, 'current_uid', 0))
        if BUSY_MSG[:-1] in (cleaned or text):
            BUSY_LAST[who] = time.time()
            if len(BUSY_LAST) > 5000: BUSY_LAST.clear()
        elif who[1]:
            BUSY_LAST.pop(who, None)
    except Exception: pass
    return _finish_group_reply_name(result,name_key,name_state,chat,reply_to)

def send_without_name(chat, text, reply_to=None):
    """Keep the admin honorific but do not append the person's name again."""
    previous = getattr(TLS, 'no_name_address', False)
    TLS.no_name_address = True
    try: return send(chat, text, reply_to)
    finally: TLS.no_name_address = previous

def send_plain(chat, text, reply_to=None):
    """Send without the group name address and without the admin honorific."""
    previous = getattr(TLS, 'plain_reply', False)
    TLS.plain_reply = True
    try: return send(chat, text, reply_to)
    finally: TLS.plain_reply = previous

MD_SCRUB_RE = re.compile(r'\*\*|__|`{1,3}|^\s*#{1,6}\s*', re.M)
def strip_md(text):
    return MD_SCRUB_RE.sub('', text or '')

def tidy_text(text):
    """Clean layout: no trailing spaces, no triple blank lines, no stray bullet noise."""
    t = text or ''
    t = re.sub(r'[ \t]+\n', '\n', t)
    t = re.sub(r'\n{3,}', '\n\n', t)
    t = re.sub(r'(?m)^\s*[•·]\s*', '', t)
    t = re.sub(r'[ \t]{2,}', ' ', t)
    return t.strip()

HUMAN_REPLY_DELAY_SECONDS = 2

def human_send(chat, text, mid):
    """Show typing and wait two seconds before an already-composed text reply."""
    try: tg("sendChatAction", chat_id=chat, action="typing")
    except Exception: pass
    time.sleep(HUMAN_REPLY_DELAY_SECONDS)
    return send(chat, text, mid)

def upload(method, field, chat, path, reply_to=None, **extra):
    data = {"chat_id": chat, **extra}
    if temp_accuracy(chat): data = _no_reply_links(data)
    if getattr(TLS, "thread", None): data["message_thread_id"] = TLS.thread
    if reply_to: data["reply_parameters"] = json.dumps({"message_id": reply_to, "allow_sending_without_reply": True})
    def post():
        with open(path, "rb") as f:
            return requests.post(f"{API}/{method}", data=data, files={field: f}, timeout=300)
    return _telegram_result(method, chat, post)

# ---------- AI ----------
MODEL_COOL = {}
AI_WALL_TS = 0.0
def ai(chat, prompt, system=SYSTEM, who=None, uid=0, strong=False, max_tokens=2000, hist=20):
    keys = ordered_gemini_keys()
    if not keys: return None
    if who: prompt = who + "\n" + prompt
    h = load_hist(chat, uid)
    h.append({"role": "user", "parts": [{"text": prompt}]})
    del h[:-hist]
    body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": h,
            "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.2 if system.startswith(FACT_SYSTEM) else 0.5}}
    models = ("gemini-flash-latest", "gemini-flash-lite-latest", "gemini-3-flash-preview", "gemini-3.5-flash", "gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-3.7-flash", "gemini-3.8-flash") if strong else ("gemini-flash-lite-latest", "gemini-flash-latest", "gemini-3-flash-preview", "gemini-3.5-flash", "gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-3.7-flash", "gemini-3.8-flash")
    t_end = time.time() + 45
    try:
        for key in keys:
            key_throttled = False
            stop_all = False
            for rnd in range(3):  # never give up after one pass: free quota is per model and per minute
                tried = 0
                throttled_only = True
                for model in models:
                    if MODEL_COOL.get((key, model), 0) > time.time(): continue
                    if time.time() > t_end: break
                    tried += 1
                    j = {}
                    try:
                        r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                                          headers={"x-goog-api-key": key}, json=body, timeout=15)
                        j = r.json()
                        t = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"] if not p.get("thought")).strip()
                        if not t: raise ValueError("empty")
                        if PILOT_GATE is not None: print("PILOT actual app Gemini reply generated", flush=True)
                        h.append({"role": "model", "parts": [{"text": t}]}); save_hist(chat, uid, h)
                        return t
                    except Exception as e:
                        code = None
                        try: code = j.get("error", {}).get("code")
                        except Exception: pass
                        if code in (429, 404): MODEL_COOL[(key, model)] = time.time() + (60 if code == 429 else 3600)
                        else: throttled_only = False
                        print("gemini err", model, code, repr(e)[:80])
                if not tried:
                    stop_all = True  # every model is cooling; another key cannot help
                    break
                if time.time() > t_end: break
                # A whole pass of throttled models is a quota wall on this key: cool it and rotate.
                if throttled_only:
                    key_throttled = True
                    break
                time.sleep(3)
            if key_throttled:
                KEY_COOL[key] = time.time() + KEY_COOL_SECONDS
                if len(keys) > 1: print("gemini key cooling, rotating to next key", flush=True)
            if stop_all or time.time() > t_end: break
        global AI_WALL_TS
        AI_WALL_TS = time.time()
        return None
    finally:
        h.pop()

# ---------- weather (Open-Meteo, free, no key) ----------
WEATHER_Q = re.compile(r"(?:الطقس|طقس|الجو|حراره|حرارة|الحرارة|رطوبه|رطوبة|رياح|بتمطر|توقعات الجو|كم درجة|موجه حر|موجة حر)", re.I)
WEATHER_NOT_Q = re.compile(r"(?:اشرح|بتكو[ّ]?ن|كيف يتكو|لماذا|ليش|سبب|معنى|تعريف|قصيده|قصيدة|حديث|ايه|آية|سياس|اقتصاد|رياضه|رياضة|اسهم|سوق|انتخابات|الحرب|الهدنه|الهدنة"
                             r"|مذيع|مذيعة|مذيعين|نشرة|برنامج|قناة|قناه|محطة|محطه|فيلم|مسلسل|خبير|تطبيق|موقع|صفحة|بوست|منشور)", re.I)
WEATHER_DAY_WORDS = re.compile(r"(?:بكرا|بكرة|غدا|غداً|بعد بكرة)")
WEATHER_STOP = set("شو ايش إيش كيف الجو الطقس طقس جو اليوم بكرا بكرة غدا هل في عن توقعات حرارة الحرارة حراره رطوبة رطوبه رياح بتمطر مطر شتا شمس برودة بروده درجة درجه كم هسا الان الآن عندنا عندكم يا سراج ممكن لو سمحت خبرني قلي قللي الحين بتحب".split())
_WCACHE = {}
WMO_AR = {0:'صافي',1:'صافي غالباً',2:'غائم جزئياً',3:'غائم',45:'ضباب',48:'ضباب متجمد',
          51:'رذاذ خفيف',53:'رذاذ',55:'رذاذ كثيف',56:'رذاذ متجمد',57:'رذاذ متجمد كثيف',
          61:'مطر خفيف',63:'مطر',65:'مطر غزير',66:'مطر متجمد',67:'مطر متجمد غزير',
          71:'ثلج خفيف',73:'ثلج',75:'ثلج كثيف',77:'حبيبات ثلج',
          80:'زخات مطر خفيفة',81:'زخات مطر',82:'زخات مطر غزيرة',
          85:'زخات ثلج',86:'زخات ثلج غزيرة',95:'عواصف رعدية',96:'عواصف رعدية مع برَد',99:'عواصف رعدية قوية مع برَد'}

def _weather_place(q):
    words = [w for w in re.split(r'\s+', re.sub(r'[^\w\s]', ' ', q)) if w and w not in WEATHER_STOP]
    return ' '.join(words[:2]).strip()

def weather_route(q):
    """Today's/tomorrow's real forecast for the asked place, or None."""
    if not WEATHER_Q.search(q or '') or WEATHER_NOT_Q.search(q or ''): return None
    place = _weather_place(q)
    tomorrow = bool(WEATHER_DAY_WORDS.search(q))
    key = (place or 'غزة', tomorrow)
    hit = _WCACHE.get(key)
    if hit and time.time() - hit[0] < 900: return hit[1]
    name, lat, lon = 'غزة', 31.5016, 34.4667
    if place:
        try:
            g = requests.get('https://geocoding-api.open-meteo.com/v1/search',
                             params={'name': place, 'count': 1, 'language': 'ar', 'format': 'json'}, timeout=8).json()
            res = g.get('results') or []
            if res: name, lat, lon = res[0].get('name') or place, res[0].get('latitude'), res[0].get('longitude')
        except Exception as e: print('weather geocode err', repr(e)[:60])
    try:
        f = requests.get('https://api.open-meteo.com/v1/forecast',
                         params={'latitude': lat, 'longitude': lon,
                                 'daily': 'weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max',
                                 'timezone': 'Asia/Hebron', 'forecast_days': 3}, timeout=8).json()
        d = f['daily']; i = 1 if tomorrow else 0
        code = d['weather_code'][i]; tmax = round(d['temperature_2m_max'][i]); tmin = round(d['temperature_2m_min'][i])
        pop = d.get('precipitation_probability_max') or [None] * 3
        chance = pop[i]
    except Exception as e:
        print('weather forecast err', repr(e)[:60]); return None
    line = f"الجو {'بكرة' if tomorrow else 'اليوم'} في {name}: {WMO_AR.get(code, 'متغيّر')}. الحرارة من {tmin} لـ {tmax} درجة"
    if chance is not None: line += f"، واحتمال المطر {chance}%"
    line += '.'
    if len(_WCACHE) > 300: _WCACHE.clear()
    _WCACHE[key] = (time.time(), line)
    return line

# ---------- identity: only when asked ----------
SELF_INTRO_RE = re.compile(r'^\s*(?:آه[،,]?\s*)?(?:(?:أنا|انا)\s+)?(?:سراج[،,]?\s*)?(?:بوت|روبوت|برنامج|ذكاء\s*اصطناعي)(?:\s+على\s+تلغرام)?[^.!؟\n]*[.!؟]?\s*', re.I)
IDENTITY_Q = re.compile(r'(?:انت|انتا|انتي|هل)\s*(?:عن\s*جد\s*)?(?:بوت|روبوت|برنامج|ذكاء\s*اصطناعي|انسان|بشر)|بوت\s*\?|(?:شو|ايش|إيش|مين|منو|من)\s+(?:انت|انتا|انتي|هو)\s*[؟?!.،]*$|are you (?:a )?(?:bot|robot|ai)', re.I)

SELF_ID_PATTERNS = [
    re.compile(r'(?:و\s*)?(?:أنا|انا|إني|اني|إنّي|إنني|انني|لأني|لأنّي|لأنني|لأنّني|لإني|لإنّي|كوني|بصفتي(?:\s*ك)?)\s+(?:مجرد\s+)?(?:سراج[،,]?\s*)?(?:بوت|روبوت|برنامج(?:\s+(?:حاسوبي|رقمي))?|ذكاء\s*اصطناعي|مساعد(?:\s+رقمي)?|نظام(?:\s+آلي)?)\s*(?:على|ب|في)\s*تلغرام', re.I),
    re.compile(r'(?:و\s*)?(?:أنا|انا|إني|اني|إنني|انني|لأني|لأنّي|لأنني|لأنّني|لإني|لإنّي|كوني|بصفتي(?:\s*ك)?)\s+(?:مجرد\s+)?(?:بوت|روبوت|برنامج(?:\s+(?:حاسوبي|رقمي))?|ذكاء\s*اصطناعي|مساعد(?:\s+رقمي)?|نظام(?:\s+آلي)?)(?:\s+(?:و?مش|مو|وليس)\s+(?:إنسان|بشر))?', re.I),
    re.compile(r'(?:و\s*)?(?:أنا\s+)?بوت\s+على\s+تلغرام(?:\s*(?:و|،)?\s*(?:مش|مو)\s+إنسان)?', re.I),
    re.compile(r'^\s*(?:أنا\s+)?(?:مساعد|بوت)\s+(?:على|ب)\s*تلغرام\s*[.،,!]?\s*', re.I),
    re.compile(r'(?:و\s*)?(?:بحكم|بسبب)\s+(?:طبيعتي|كوني)\s+(?:الرقمية|الرقمي|رقمي|رقمية)', re.I),
    re.compile(r'برمج(?:وني|وه)\s+المطورين|المطورين\s+برمج(?:وني|وه)', re.I),
]

def _tidy_after_removal(t):
    # A removed self-description can leave «(وإذا سألتني بجد: )» behind: drop the empty bracket.
    t = re.sub(r'\(\s*[:،,]?\s*\)', ' ', t)
    t = re.sub(r'\([^)]{0,60}(?:إذا سألت|بجد)[^)]{0,60}\)', ' ', t)
    t = re.sub(r'\([^)]{0,40}:\s*\)', ' ', t)
    t = re.sub(r'\s+،', '،', t)
    t = re.sub(r'^[،\s.]+', '', t)
    t = re.sub(r'^و(?=[\u0621-\u064A])', '', t)
    t = re.sub(r'\s*،\s*،+', '،', t)
    t = re.sub(r'(بس|لكن)\s+و(?=[\u0621-\u064A])', r'\1 ', t)
    t = re.sub(r'\s+و\s+و\s+', ' و ', t)
    t = re.sub(r'([.!؟])\s*\1+', r'\1', t)
    t = re.sub(r'\s+([.!؟،])', r'\1', t)
    t = re.sub(r'^[\s،.]+', '', t)
    t = re.sub(r'[ \t]{2,}', ' ', t)
    return t.strip()

def strip_self_intro(text, question=''):
    """Remove self-description. A direct identity question keeps its honest answer."""
    if not text: return text
    if IDENTITY_Q.search(question or ''): return text
    out = SELF_INTRO_RE.sub('', text, count=1)
    for pat in SELF_ID_PATTERNS:
        out2 = pat.sub('', out)
        if out2 != out:
            out = _tidy_after_removal(out2)
    out = _tidy_after_removal(out)
    return out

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
                              headers={"x-goog-api-key": current_gemini_key()}, json=body, timeout=20).json()
            t = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"] if not p.get("thought")).strip()
            if t: return t
        except Exception as e:
            print("news ai err", model, repr(e))
    return "\n".join(t for t, d in items[:3])

BUSY_MSG = "في ضغط عليّ هسا، أعد سؤالك بعد لحظة وبجاوبك."
BUSY_LAST = {}
LAST_REPLY = {}
BUSY_REPEAT_WINDOW = 1800
_QUESTION_WORDS = ("شو", "ايش", "إيش", "كيف", "ليش", "ليه", "لماذا", "كم", "قديش", "اديش", "قدّيش", "وين", "متى", "امتى", "إمتى", "مين", "هل", "بكم", "شقد", "اشرح", "فسر", "احسب", "عرفني", "خبرني", "قللي", "رتبتي", "نقاطي", "مستواي", "لقبي", "نتيجتي", "عطيني", "اعطيني", "هات", "ابعتلي")
_QUESTION_RE = re.compile(r"(?:[؟?]|(?:^|\s)(?:" + "|".join(_QUESTION_WORDS) + r")(?:\s|$))")

def is_question_text(text):
    """A real question, not a statement, complaint or greeting."""
    n = _qn(text or "")
    return bool(_QUESTION_RE.search(n))

def busy_recently(chat, uid):
    t = BUSY_LAST.get((chat, uid))
    return bool(t and time.time() - t < BUSY_REPEAT_WINDOW)
FIXED_CHAT = ["أنا سراج.", "نعم، أنا سراج.", "تفضل، أنا سراج.", "أنا هنا."]

# common slips when addressing a female (checked on normalized text)
F_SLIP_RE = re.compile(r"تسلمي(?!لي)|وعليك(?![\u0621-\u064A])|(?<![\u0621-\u064A])انت(?![\u0621-\u064A])|(?<![\u0621-\u064A])بدك(?![\u0621-\u064A])|(?<![\u0621-\u064A])الك(?![\u0621-\u064A])|عندك(?![\u0621-\u064A])")
FEM_SYS = ("\nتنبيه صارم: المتحدثة أنثى. كل الرد بصيغة المؤنث الغزاوية الكاملة بياء المخاطبة: "
           "استعمل صيغة المؤنث بدون كشكشة: ممنوع أي كلمة تنتهي بـ «كي» للمخاطبة.")

REFUSE_RE = re.compile(r"الخدمة\s*(?:هاي\s*)?(?:مش|غير)\s*متوفر|ما\s*(?:بعرف|بعرفش|عندي\s*(?:معلومات|فكرة|علم)|اعرف|أعرف|بقدر\s*(?:أعرف|اعرف|أحكم|احكم|أخمن|اخمن|أخمّن|أعطيك|أحدد|اجزم|أجزم)|فيني\s*(?:أعرف|احكم|أحكم|أخمن))|لا\s*(?:أعرف|اعرف|أدري|ادري)|مش\s*(?:عارف|عارفة|متأكد|متأكدة)|ما\s*لقيت\s*معلومات|غير\s*(?:قادر|متأكد)")
GUESS_SYS = "\nتنبيه صارم: ممنوع تماماً أي عبارة رفض أو عدم معرفة أو عدم قدرة على التخمين (زي: ما بعرف، ما بقدر أعرف، ما عندي معلومات، مش متأكد). أعطِ تخميناً أو رأياً مباشراً ومحدداً وواقعياً ومعقولاً بجملة وحدة قصيرة، مثلاً: «بقدّر عمره حوالي 25.» أو «برأيي هو منيح.»."
MSA_MARK_RE = re.compile(r"تتوفر|يتوفر|يُرجى|يرجى|تجدر|بناءً على|بناء على|يمكنك|يمكنكم|ليس لدي|لم يتم"
                           r"|بالإضافة إلى|على الرغم|فيما يتعلق|لا أملك|أعتذر|يتعين|ينبغي|المذكور|المذكورة"
                           r"|حيث أن|إذ إن|حالياً|حاليا|أود أن|بصفتي|قم ب|يجب عليك")
MSA_SWAPS = (("لا تتوفر لدي", "ما عندي"), ("لا أملك", "ما عندي"), ("ليس لدي", "ما عندي"),
             ("حالياً", "هسا"), ("حاليا", "هسا"), ("يُرجى", "لو سمحت"), ("يرجى", "لو سمحت"),
             ("يمكنك", "بتقدر"), ("يمكنكم", "بتقدروا"), ("لم يتم", "ما تم"), ("أعتذر", "بعتذر"),
             ("بالإضافة إلى", "وكمان"), ("فيما يتعلق", "بخصوص"), ("على الرغم من", "مع إن"),
             ("يجب عليك", "لازم"), ("قم ب", ""))
QUOTE_RE = re.compile(r"قال |ﷺ|رضي الله|سورة|الحديث|رواه|آية|الآية")
PLAIN_DIALECT_SYS = ("أعد صياغة النص بلهجة غزاوية بسيطة ودارجة، جُمل قصيرة، بنفس المعنى تماماً وبدون زيادة أو نقصان، "
                     "وبدون فصحى رسمية وبدون مقدمات وبدون تعريف بالنفس. اكتب النص الجديد فقط.")

def plain_swaps(t):
    if not t: return t
    for a, b in MSA_SWAPS:
        t = t.replace(a, b)
    return re.sub(r"\s{2,}", " ", t).strip()

def dialect_pass(chat, t, who=None, uid=0, fem=False):
    """Answers must sound like a man from Gaza, not a news bulletin."""
    if not t: return t
    if not MSA_MARK_RE.search(t) or QUOTE_RE.search(t):
        return plain_swaps(t)
    try:
        r = ai(chat, t, system=PLAIN_DIALECT_SYS + (FEM_SYS if fem else ""), who=who, uid=uid)
    except Exception as e:
        print("dialect err", repr(e)[:80]); return plain_swaps(t)
    r = (r or "").strip()
    if r and not MSA_MARK_RE.search(r) and not QUOTE_RE.search(r):
        return r
    return plain_swaps(t)

def ai_reply(chat, prompt, who=None, uid=0, fem=False, strong=False):
    return dialect_pass(chat, _ai_reply_raw(chat, prompt, who=who, uid=uid, fem=fem, strong=strong),
                        who=who, uid=uid, fem=fem)

def _ai_reply_raw(chat, prompt, who=None, uid=0, fem=False, strong=False):
    if temp_accuracy(chat):
        # Never retry an honest uncertainty by telling the model to invent an answer.
        calendar_data = hijri_calendar.context()
        return ai(chat, prompt, system=FACT_SYSTEM + (FEM_SYS if fem else ""), who="\n".join(x for x in (who, calendar_data) if x), uid=uid, strong=strong)
    t = ai(chat, prompt, who=who, uid=uid, strong=strong)
    if t and REFUSE_RE.search(t):
        t2 = ai(chat, prompt, system=SYSTEM + GUESS_SYS + (FEM_SYS if fem else ""), who=who, uid=uid)
        if t2 and not REFUSE_RE.search(t2): t = t2
        elif t2: t = None  # still a refusal: drop it rather than send a refusal
    if not t and time.time() - AI_WALL_TS > 60:
        # One plain retry before falling back: a simple prompt often gets an answer where the styled one failed.
        # Skipped right after a quota wall: another full pass would only delay the busy line.
        try: t = ai(chat, prompt, system=PLAIN_RETRY_SYS + (FEM_SYS if fem else ""), who=who, uid=uid)
        except Exception as e: print("plain retry err", repr(e)[:100])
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

IMAGE_ADMIN_ONLY_LINE = "الصور والتصاميم للمشرفين بس."
MEDIA_REQ_RE = re.compile(
    r"^(?:(?:بدي|بدنا|بدي منك|ممكن|بتقدر|أريد|اريد|أعطيني|اعطيني|عطيني|اعمل(?:لي|لنا)?|اعملي|هات(?:لي|لنا)?|جيب(?:لي|لنا)?|ابعث(?:لي|لنا)?|ابعت(?:لي|لنا)?|سوي(?:لي|لنا)?|ورجيني"
    r"|(?:بدي|بدنا|ممكن|بتقدر)\s+(?:تصمم|تصممي|تعمل|تعملي|تسوي|تسويلي|ترسم|ترسمي)(?:\s+(?:لي|لنا|اللي|الي))?)\s+)*"
    r"(?P<kind>بطاقة|بطاقه|بطاقات|كرت|كروت|تصميم|تصاميم|صمم(?:لي|لنا)?|"
    r"صممي(?:لي|لنا)?|[أا]رسم(?:لي|لنا)?|رسم|رسمة|صورة|صوره|صور|لوحة|خلفية|لوجو|شعار|بوستر|بانر|logo|poster)"
    r"(?=\s|$)(?:\s+(?P<subject>.*))?$", re.I)
CARD_KIND = {"بطاقة", "بطاقه", "بطاقات", "كرت", "كروت"}
ART_KIND = {"صورة", "صوره", "صور", "ارسم", "أرسم", "ارسملي", "ارسملنا", "أرسملي", "أرسملنا", "رسم", "رسمة", "لوحة", "خلفية"}
CARD_PREFIX = re.compile(r"^(?:بعبارة|بعباره|عبارة|عباره|مكتوب عليها|مكتوب فيها|بكلمات)(?:\s+|$)")
SUBJECT_PREFIX = re.compile(r"^(?:لي|لنا|عن)(?:\s+|$)")
SUBJECT_META = re.compile(r"(?:فيك|بتقدر|تقدر)?\s*(?:تصممها|تصممه|تصمملي|تصمم|تعملها|تعمله|تعملي|تسويها|تسويه|تسويلي)\s*(?:لي|الي|إلي|لنا)?\s*[؟?!.]*\s*$")
CANNOT_IMAGE_RE = re.compile(r"(?:ما|مش)\s*(?:بقدر|بستطيع|بقدرش)\s*(?:أ|ا)?(?:صمم|رسم|عمل|ولّد|اولد|انشئ|أنشئ)"
                            r"|بتعامل مع (?:النصوص|الكلام)|(?:أنا|انا)\s*(?:بوت\s*)?(?:نصي|للكلام)")
IMAGE_HOWTO = "الصور بطلبها: اكتب «صورة …» وبعدها وصف قصير للي بدك اياه، وأنا بجهزها."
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
    # «بدي اعمل صورة فيك تصممها الي؟» carries the ask inside the subject: drop it.
    subject = SUBJECT_META.sub("", subject).strip().strip("؟?!.")
    design = kind not in ART_KIND
    card = kind in CARD_KIND or (design and (not subject or CARD_PREFIX.match(subject)))
    if card:
        subject = CARD_PREFIX.sub("", subject, count=1).strip(' «»"')
        return ("card", subject or DEFAULT_CARD, False)
    if not design and (not subject or ART_SURPRISE_RE.fullmatch(_qn(subject))):
        return ("surprise", None, False)
    return ("img", subject, design)

def image_request_reply(chat, uid, m, q, mid=None):
    """Pictures and designs are for admins and the owner only; ordinary members get a short line."""
    ir = tg_image_request(q)
    if not ir: return None
    if mid is None: mid = (m or {}).get("message_id")
    if not is_admin(chat, uid, m): return send(chat, IMAGE_ADMIN_ONLY_LINE, mid)
    if ir[0] == "card": return do_card(chat, ir[1], mid)
    if ir[0] == "surprise": return do_surprise(chat, mid)
    return do_image(chat, ir[1], mid, ir[2])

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
    _cb_chat = ((cq.get("message") or {}).get("chat") or {}).get("id")
    if _cb_chat is not None and _cb_chat < 0 and not _is_owner_group(_cb_chat): return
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

QUIET_CACHE = {}
# Silence is owner-controlled only. These phrases used to be commands; now they do nothing at all.
QUIET_COMMAND_NOOP_RE = re.compile(r"^(?:يا )?(?:اسكت|اسكتي|اسكتوا|سكوت|صمت|لا ترد|ما ترد|بلاش ترد|توقف عن الرد|وقف الرد|وقف رد|ولا كلمة|وقف سراج|اوقف سراج|فك الصمت|فك السكوت|فك السكات)(?:\s|$)")


def quiet_group(chat):
    """Admin-set silence for one group: no replies and no scheduled posts."""
    now = time.time()
    hit = QUIET_CACHE.get(chat)
    if hit and now - hit[0] < 30: return hit[1]
    try: quiet = uget(f"siraj:mute:{chat}") == "1"
    except Exception: quiet = hit[1] if hit else False
    QUIET_CACHE[chat] = (now, quiet)
    LEGACY_AUTO_QUIET[str(chat)] = quiet
    return quiet


def set_quiet(chat, on):
    QUIET_CACHE[chat] = (time.time(), bool(on))
    LEGACY_AUTO_QUIET[str(chat)] = bool(on)
    try:
        if on: ucmd("SET", f"siraj:mute:{chat}", "1", checked=True)
        else: ucmd("DEL", f"siraj:mute:{chat}", checked=True)
    except Exception as e: print("quiet store err", type(e).__name__)


def seed_quiet_chats(raw):
    """Declarative silence list for the temporary build, applied at startup."""
    for part in (raw or "").split(","):
        part = part.strip()
        if not re.fullmatch(r"-[1-9][0-9]{3,15}", part): continue
        try:
            ucmd("SET", f"siraj:mute:{part}", "1", checked=True)
            QUIET_CACHE[int(part)] = (time.time(), True)
            print("TEMP quiet group seeded", part, flush=True)
        except Exception as e: print("quiet seed err", part, type(e).__name__)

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
DEV_REPLY = f"مطوري ومبرمجي {OWNER_DISPLAY_NAME}."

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
    with LOCK:
        if now - JOINED.get(chat, 0) < 120: return
        JOINED[chat] = now
    # General DMs are off on the temporary host; don't send newcomers there.
    send(chat, INTRO.split(" للخطوات", 1)[0] if TEMP_GROUP_LAUNCH else INTRO)

OWNER_CHANNEL_USERNAME = '@SA3ED_2026'
CHANNEL_REACTION = '\u2764'  # the owner asked for a heart only, on every post
_CHAN_SEEN = {}

def _chan_mark(chat_id, title):
    try: ucmd('HSET', 'siraj:channels', str(chat_id), title or '')
    except Exception as e: print('CHANNEL store err', repr(e)[:80])

def _chan_known(chat_id):
    try: return ucmd('HGET', 'siraj:channels', str(chat_id)) is not None
    except Exception: return False

def log_group_roles():
    """Print the bot's real role in every group it serves, straight from getChatMember."""
    for gid in sorted(DISCUSSION_GROUP_IDS):
        try:
            r = (tg('getChatMember', chat_id=gid, user_id=BOT_ID, request_timeout=10).get('result') or {})
            st = r.get('status')
            rights = ','.join(k.replace('can_', '') for k in ('can_delete_messages', 'can_restrict_members', 'can_pin_messages', 'can_invite_users') if r.get(k))
            print('GROUP role', gid, 'bot=' + str(st), 'rights=' + (rights or '-'), flush=True)
        except Exception as e:
            print('GROUP role err', gid, repr(e)[:80], flush=True)


def register_owner_channel():
    """Resolve the owner's channel and confirm both he and the bot are admins there."""
    try:
        res = (tg('getChat', chat_id=OWNER_CHANNEL_USERNAME, request_timeout=10).get('result') or {})
        cid = res.get('id')
        if not cid:
            print('CHANNEL lookup failed', OWNER_CHANNEL_USERNAME, flush=True); return
        b = (tg('getChatMember', chat_id=cid, user_id=BOT_ID, request_timeout=10).get('result') or {}).get('status')
        o = (tg('getChatMember', chat_id=cid, user_id=VERIFIED_DEVELOPER_ID, request_timeout=10).get('result') or {}).get('status')
        ready = b in ('administrator', 'creator') and o in ('administrator', 'creator')
        print('CHANNEL owner channel', cid, (res.get('title') or '')[:30], 'bot=' + str(b), 'owner=' + str(o), 'ready=' + str(ready), flush=True)
        if ready: _chan_mark(cid, res.get('title'))
    except Exception as e:
        print('CHANNEL lookup err', repr(e)[:120], flush=True)

def _next_reaction(chat_id):
    return CHANNEL_REACTION

DISCUSSION_GROUP_ID = -1002897504659  # «مناقشات | غزة تجمعنا», the discussion group of the owner's channel
DISCUSSION_GROUP_IDS = {DISCUSSION_GROUP_ID, -1002161571875}  # + «رسائل المساعدات النقدية و الغذائية» (@rasael2024)

DISCUSSION_DELAY = 1.5   # the owner wants the reaction to land a second and a half after the comment
DISCUSSION_GAP = 0.5     # between two reactions, to stay under the chat's rate limit
# He wants reactions only where he is named or mentioned, not behind every comment.
BOT_MENTION_RE = re.compile(r'@SERAG2029_BOT|\u0633\u0631\u0627\u062C', re.I)
# A member can tell him to stop reacting to their messages.
REACT_OPTOUT_WORDS = ('لا تتفاعل', 'لا تتفاعلي', 'بلاش تفاعل', 'بلا تفاعل', 'ما بدي تفاعل', 'ما بدها تفاعل',
                      'وقف تفاعل', 'اوقف تفاعل', 'أوقف تفاعل', 'ما تحط تفاعل', 'بطل تفاعل', 'لا تحط تفاعل')
_OPTOUT_MEM = {}

def _optout_key(chat, uid):
    return 'siraj:reactopt:%s:%s' % (chat, uid)

OPTOUT_FRESH_LEGACY = 64800  # a flag written by an older build keeps its place only while it is recent

def _clear_optout(key):
    try: ucmd('DEL', key)
    except Exception as e: print('CHANNEL optout clear err', repr(e)[:60], flush=True)
    print('CHANNEL optout cleared', key, flush=True)

def react_opted_out(chat, uid):
    if not uid: return False
    if _OPTOUT_MEM.get((chat, uid), 0) > time.time(): return True
    key = _optout_key(chat, uid)
    try: v = ucmd('GET', key)
    except Exception: return False
    if not v: return False
    try: ts = int(v)
    except (TypeError, ValueError): ts = 0
    if ts > 1000000000:  # a real epoch second, not the old bare "1"
        if time.time() - ts < 86400: return True
        _clear_optout(key); return False
    # No timestamp: a flag from an older build. Honour it while its own expiry is still fresh,
    # otherwise it was left behind without a matching request and must clear itself.
    try: ttl = int(ucmd('TTL', key))
    except (TypeError, ValueError): ttl = -1
    except Exception: ttl = -1
    if ttl == -1 or ttl < OPTOUT_FRESH_LEGACY:
        _clear_optout(key); return False
    return True

def set_react_optout(chat, uid):
    _OPTOUT_MEM[(chat, uid)] = time.time() + 86400
    try: ucmd('SET', _optout_key(chat, uid), str(int(time.time())), 'EX', 86400)
    except Exception as e: print('CHANNEL optout store err', repr(e)[:60], flush=True)

# Telegram only accepts its own reaction set; every emoji below is from that set.
# Order matters: grief first, then anger, then the lighter moods.
REACTION_RULES = (
    ('\U0001F494', ('الله يرحم', 'يرحمه', 'يرحمها', 'وفاه', 'توفي', 'توفيت', 'مات ', 'استشهاد', 'استشهد', 'شهيد',
                     'جنازه', 'عزا', 'حسبي الله', 'ظلم', 'مظلوم', 'وجع', 'حزن', 'حزين', 'بكاء', 'بكيت', 'خساره',
                     'فراق', 'مكسور', 'تعبان', 'موت', 'ميت', 'فقدت', 'الله يعين')),
    ('\U0001F621', ('غضب', 'حقير', 'يلعن', 'حقد', 'كرهت', 'كرهني', 'زهقت', 'طفشت', 'سئمت', 'مليت', 'منرفز', 'زعلان', 'زعل', 'عصبي', 'قهر', 'مقهور',
                     'استفزاز', 'وقح', 'اسكت', 'بلاش', 'مضايق', 'مخنوق', 'طفشت', 'حرق دمي', 'سيء', 'بغيض')),
    ('\U0001F923', ('هههه', 'ههه', 'ضحك', 'بضحك', 'نكته', 'هبل', 'فرفش', 'مسخره', 'كوميديا', 'بموت من الضحك',
                     'بتضحك', 'مضحك')),
    ('\U0001F389', ('مبروك', 'بالنجاح', 'نجحت', 'نجح', 'تخرج', 'عقبال', 'تبارك الله', 'تهانينا')),
    ('\U0001F3C6', ('فزت', 'فائز', 'جائزه', 'كسبت', 'الاول', 'بطل الدوري')),
    ('\U0001F64F', ('شكرا', 'مشكور', 'تسلم', 'يعطيك العافيه', 'جزاك الله', 'بارك الله فيك', 'الله يسعدك', 'يسلمو')),
    ('\U0001F64F', ('يارب', 'اللهم', 'ان شاء الله', 'ربنا يوفق', 'الله يوفق', 'دعاء', 'امين', 'يا رب', 'الله يفرج')),
    ('\U0001F970', ('مساء الخير', 'مساء النور', 'صباح الخير', 'صباح النور', 'يسعد مساكم', 'يسعد صباحكم', 'اهلا', 'هلا', 'مرحبا')),
    ('\U0001F60D', ('حلو كتير', 'جميل', 'يا سلام', 'روعه', 'تحفه', 'قمر', 'بجنن', 'نايس')),
    ('\U0001F44F', ('ما شاء الله', 'شاطر', 'بطل', 'ممتاز', 'مبدع', 'عاش', 'تحياتي', 'برافو')),
    ('\U0001F4AF', ('بالزبط', 'بالضبط', 'ميه الميه', 'صح لسانك', 'كلامك صح', 'اتفق معك')),
    ('\U0001F44D', ('صح', 'صحيح', 'تمام', 'اكيد', 'معك حق', 'ايوه', 'نعم', 'موافق')),
    ('\U0001F631', ('معقول', 'شو هاد', 'مصدوم', 'صدمه', 'عجيب', 'ما توقعت', 'لا حول')),
    ('\U0001F628', ('خوف', 'خايف', 'رعب', 'قلق', 'خطر', 'مقلق')),
    ('\U0001F92E', ('مقرف', 'قرف', 'زفت', 'قذر', 'كريه')),
    ('\U0001F525', ('عاجل', 'حماس', 'نار', 'جديد', 'قوي', 'خطير', 'انجاز')),
    ('\U0001F440', ('شو صار', 'شوفوا', 'شوفو', 'انتبهوا', 'خبر جديد')),
)

# The sender's own emoji is the clearest signal there is; mirror it when Telegram accepts it.
EMOJI_MIRROR = {
    '\U0001F602': '\U0001F923', '\U0001F605': '\U0001F923', '\U0001F606': '\U0001F923', '\U0001F923': '\U0001F923',
    '\U0001F62D': '\U0001F494', '\U0001F622': '\U0001F494', '\U0001F494': '\U0001F494', '\U0001F972': '\U0001F494',
    '\U0001F621': '\U0001F621', '\U0001F620': '\U0001F621', '\U0001F92C': '\U0001F621',
    '\u2764': '\u2764', '\U0001F60D': '\U0001F60D', '\U0001F970': '\U0001F970', '\U0001F60A': '\u2764',
    '\U0001F44F': '\U0001F44F', '\U0001F44D': '\U0001F44D', '\U0001F64F': '\U0001F64F',
    '\U0001F389': '\U0001F389', '\U0001F525': '\U0001F525', '\U0001F631': '\U0001F631', '\U0001F628': '\U0001F628',
    '\U0001F92E': '\U0001F92E', '\U0001F440': '\U0001F440', '\U0001F3C6': '\U0001F3C6', '\U0001F4AF': '\U0001F4AF',
}

# Telegram only accepts its own reaction set; every emoji below is from that set.
def _reaction_text(text):
    t = re.sub(r'[\u064B-\u0652]', '', (text or ''))
    t = re.sub(r'[\u0623\u0625\u0622]', '\u0627', t).replace('\u0649', '\u064A').replace('\u0629', '\u0647')
    return re.sub(r'\s+', ' ', t).strip()

def reaction_for(text):
    """Pick a reaction from what the comment says. Anything unclear gets the heart."""
    raw = text or ''
    t = _reaction_text(raw)
    if not t: return CHANNEL_REACTION
    # Grief outranks everything, even a laughing emoji in the same line.
    for w in REACTION_RULES[0][1]:
        if w in t: return REACTION_RULES[0][0]
    for ch in raw:
        if ch in EMOJI_MIRROR: return EMOJI_MIRROR[ch]
    for emoji, words in REACTION_RULES[1:]:
        for w in words:
            if w in t: return emoji
    if '?' in raw or '\u061F' in raw or re.search(r'(?:^|\s)(?:شو|كيف|ليش|وين|متى|كم|مين|هل)(?:\s|$)', t):
        return '\U0001F914'
    return CHANNEL_REACTION
_DISCUSSION_QUEUE = queue.Queue(maxsize=300)
_DISCUSSION_WORKER = [None]

def _discussion_worker():
    while True:
        cid, mid, due, emoji = _DISCUSSION_QUEUE.get()
        try:
            wait = due - time.time()
            if wait > 0: time.sleep(min(wait, 15))
            r = tg('setMessageReaction', chat_id=cid, message_id=mid, reaction=[{'type': 'emoji', 'emoji': emoji}], request_timeout=10)
            print('CHANNEL discussion reaction', cid, mid, emoji, 'ok=' + str(bool(r.get('ok'))), flush=True)
            time.sleep(DISCUSSION_GAP)
        except Exception as e:
            print('CHANNEL discussion err', repr(e)[:80], flush=True)
        finally:
            _DISCUSSION_QUEUE.task_done()

def react_discussion_post(m):
    """Queue a heart on a member's message in the discussion group; it lands two seconds later."""
    chat = m.get('chat') or {}
    if chat.get('id') not in DISCUSSION_GROUP_IDS: return False
    if m.get('is_automatic_forward') or m.get('sender_chat'): return False
    sender = m.get('from') or {}
    if not sender or sender.get('is_bot'): return False
    mid = m.get('message_id')
    if not mid: return False
    text = m.get('text') or m.get('caption') or ''
    uid = sender.get('id')
    flat = _reaction_text(text)
    if any(w in flat for w in REACT_OPTOUT_WORDS):
        set_react_optout(chat['id'], uid)
        print('CHANNEL react optout', uid, flush=True)
        return False
    if react_opted_out(chat['id'], uid): return False
    replied_to = (m.get('reply_to_message') or {}).get('from') or {}
    if not (BOT_MENTION_RE.search(text) or (BOT_ID and replied_to.get('id') == BOT_ID)):
        return False  # only where he is named, mentioned, or answered
    emoji = reaction_for(text)
    worker = _DISCUSSION_WORKER[0]
    if worker is None or not worker.is_alive():
        worker = threading.Thread(target=_discussion_worker, daemon=True, name='chan-heart')
        worker.start(); _DISCUSSION_WORKER[0] = worker
    try:
        _DISCUSSION_QUEUE.put_nowait((chat['id'], mid, time.time() + DISCUSSION_DELAY, emoji))
    except queue.Full:
        print('CHANNEL discussion queue full', mid, flush=True)
    return True

# The owner asked (2 Jan) for a share footer under every post in his own channel,
# with the Telegram page and a WhatsApp share line as embedded links.
FOOTER_CHANNEL_ID = -1002626697787          # «مساعدات ووظائف غزة» @SA3ED_2026
FOOTER_CHANNEL_URL = "https://t.me/SA3ED_2026"
FOOTER_WHATSAPP_URL = "https://whatsapp.com/channel/0029Vb5OCXnJ3jut4GHMvd1r"
FOOTER_LINES = ("━━━━━━━━━━━━━━", "#مساعدات_ووظائف_غزة", "للمشاركة في قناة الواتساب إضغط هنا 💬")
CAPTION_LIMIT = 1024
TEXT_LIMIT = 4096


def _u16(text):
    return len(text.encode("utf-16-le")) // 2


def channel_footer(base):
    """The footer to append to a post that already reads `base`.
    Returns (plain_text, entities) with entity offsets measured over base + footer."""
    footer = "\n".join(FOOTER_LINES)
    start = (_u16(base) + 2) if base else 0     # the blank line between post and footer
    tag = FOOTER_LINES[1]; wa_label = FOOTER_LINES[2]
    tag_off = start + _u16(FOOTER_LINES[0]) + 1
    wa_off = tag_off + _u16(tag) + 1
    # the hashtag is a hashtag, and each of the last two lines is one link, whole line,
    # so every word in it is coloured. A bold span over all of it keeps the whole post bold.
    entities = [
        {"type": "hashtag", "offset": tag_off, "length": _u16(tag)},
        {"type": "text_link", "offset": wa_off, "length": _u16(wa_label), "url": FOOTER_WHATSAPP_URL},
    ]
    return footer, entities


FOOTER_EVERY = 3          # the owner wants two posts skipped between footers


def _footer_marked(cid, mid):
    try: return ucmd('EXISTS', f'siraj:footer:{cid}:{mid}') in (1, '1')
    except Exception: return False


def _footer_mark(cid, mid):
    try: ucmd('SET', f'siraj:footer:{cid}:{mid}', '1', 'EX', 60 * 60 * 24 * 30, checked=True)
    except Exception as e: print('CHANNEL footer mark err', repr(e)[:80], flush=True)


def _footer_turn(cid):
    """True on the posts that should carry the footer: one out of every FOOTER_EVERY."""
    try:
        n = ucmd('INCR', f'siraj:footercount:{cid}')
        n = int(n)
    except Exception:
        return True
    return n % FOOTER_EVERY == 1


def add_share_footer(post, respect_turn=False):
    """Append the channel footer to one post. Leaves the post alone if it already has it.
    respect_turn applies the one-in-three rule; it is skipped when repairing an edited post."""
    cid = post.get("chat", {}).get("id"); mid = post.get("message_id")
    text = post.get("text"); caption = post.get("caption")
    base, method, original = None, None, []
    if text:
        base, method, original = text, "editMessageText", list(post.get("entities") or [])
    elif caption:
        base, method, original = caption, "editMessageCaption", list(post.get("caption_entities") or [])
    elif any(k in post for k in ("photo", "video", "animation", "document", "audio", "voice")):
        base, method = "", "editMessageCaption"   # a bare photo: the footer becomes its caption
    if base is None: return False
    if FOOTER_LINES[2] in base: return False
    # Owner's rule (2 Jan): a post that already carries a link is left exactly as it is.
    if any(e.get("type") in ("text_link", "url") or (e.get("url") or "").startswith("http") for e in original):
        print("CHANNEL footer skipped, post already has a link", cid, mid, flush=True)
        return False
    if re.search(r"(?:https?://|t\.me/|www\.)", base, re.I):
        print("CHANNEL footer skipped, post already has a link", cid, mid, flush=True)
        return False
    if respect_turn and not _footer_turn(cid): return False
    footer, extra = channel_footer(base)
    body = (base + "\n\n" + footer) if base else footer
    limit = TEXT_LIMIT if method == "editMessageText" else CAPTION_LIMIT
    if _u16(body) > limit:
        print("CHANNEL footer skipped, post too long", cid, mid, _u16(body), flush=True)
        return False
    field = "text" if method == "editMessageText" else "caption"
    ents_field = "entities" if method == "editMessageText" else "caption_entities"
    # The owner wants the whole post bold (2 Jan). The post's own entities are kept as they came,
    # so Premium custom emoji stay animated (a bare bold-only edit turned them into plain emoji),
    # and the bold span sits over all of it.
    entities = list(original) + [{"type": "bold", "offset": 0, "length": _u16(body)}]
    kw = {"chat_id": cid, "message_id": mid, field: body, ents_field: entities + extra}
    if method == "editMessageText":
        # the owner does not want a link preview card under the post
        kw["link_preview_options"] = {"is_disabled": True}
    r = tg(method, request_timeout=20, **kw)
    print("CHANNEL footer", cid, mid, "ok=" + str(bool(r.get("ok"))), flush=True)
    return bool(r.get("ok"))


def on_channel_post(post):
    chat = post.get('chat') or {}
    if chat.get('type') != 'channel': return
    cid = chat.get('id'); mid = post.get('message_id')
    if not cid or not mid: return
    if post.get('edit_date'):
        # An admin editing the post replaces its text, footer included. Put the footer back.
        if cid == FOOTER_CHANNEL_ID and _footer_marked(cid, mid):
            try: add_share_footer(post)
            except Exception as e: print('CHANNEL footer err', repr(e)[:120], flush=True)
        return
    if not _chan_known(cid):
        print('CHANNEL post from unregistered channel', cid, (chat.get('title') or '')[:30], flush=True)
        return
    emoji = _next_reaction(cid)
    r = tg('setMessageReaction', chat_id=cid, message_id=mid, reaction=[{'type': 'emoji', 'emoji': emoji}], request_timeout=10)
    print('CHANNEL reaction', cid, mid, emoji, 'ok=' + str(bool(r.get('ok'))), flush=True)
    if cid == FOOTER_CHANNEL_ID:
        try:
            if add_share_footer(post, respect_turn=True): _footer_mark(cid, mid)
        except Exception as e: print('CHANNEL footer err', repr(e)[:120], flush=True)

def on_member(cmu):
    c = cmu["chat"]
    if c["type"] == "channel":
        new = cmu.get("new_chat_member", {}).get("status")
        fr = cmu.get("from", {})
        if new in ("administrator", "creator") and fr.get("id") == VERIFIED_DEVELOPER_ID:
            _chan_mark(c["id"], c.get("title"))
            print('CHANNEL added by owner', c["id"], (c.get("title") or "")[:30], flush=True)
        elif new in ("left", "kicked"):
            try: ucmd('HDEL', 'siraj:channels', str(c["id"]))
            except Exception: pass
        return
    if c["type"] not in ("group", "supergroup"): return
    if not _is_owner_group(c["id"]):
        old = cmu.get("old_chat_member", {}).get("status"); new = cmu.get("new_chat_member", {}).get("status")
        if new in ("member", "administrator") and old in ("left", "kicked", None):
            leave_foreign(c["id"], c.get("title"))
        return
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
WARM_REPLY_STYLE = (" كل رد لازم يكون بصياغة مختلفة عن ردودك السابقة لنفس الشخص: ممنوع نفس الجملة أو نفس البداية. خلي نبرتك لطيفة وطبيعية، وردّ على السؤال نفسه. عبارات مثل حياك الله ويعطيك العافية ومن عيوني بتناسب الموقف أحياناً، مش بكل رد. "
                    "ابدأ بالمعلومة أو الجواب، مش بتحية محفوظة. لا تعد بعمل ما بتقدر تعمله ولا تستبدل الجواب بمجاملة. إذا سألوك عن قريتك أو مكانك، قول إنك من غزة وساكن بمخيم النصيرات. ممنوع تكتب اسم مالك البوت أو لقب «يا مديري ومطوّري» أو أي لقب ملكية؛ هالألقاب للمالك وحده.")
GREETED_LAST = {}
OWNER_SPECIAL_GREETED = OrderedDict()
_SALUTATION = re.compile(r'(?:هلا(?: والله| وسهلا)?|اهلا(?: وسهلا)?|اهلين|يا هلا(?: والله)?|مرحبا(?: فيك)?|مرحبتين|هاي|سلام|سلام عليكم|السلام عليكم(?: ورحمه الله(?: وبركاته)?)?|وعليكم السلام(?: ورحمه الله(?: وبركاته)?)?|صباح (?:الخير|النور|الورد)|مسا(?:ء)? (?:الخير|النور|الورد)|كيفك(?: اليوم)?|كيف حالك|شو اخبارك|يعطيك العافيه|حياك الله|hi|hello|hey|good morning|good evening)')

def _greeting_answer(q, chat):
    n = re.sub(r'[^\w\s]', ' ', _qn(q), flags=re.UNICODE)
    n = re.sub(r'\s+', ' ', n).strip()
    if not _SALUTATION.fullmatch(n): return None
    if n in ('سلام','سلام عليكم') or n.startswith('السلام عليكم'): return 'وعليكم السلام ورحمة الله وبركاته.'
    if n.startswith('وعليكم السلام'): return 'أهلين، حيّاك الله.'
    if n.startswith('صباح ') or n=='good morning': return 'صباح النور.'
    if n.startswith(('مسا ','مساء ')) or n=='good evening': return 'مساء النور.'
    if n.startswith(('كيفك','كيف حالك','شو اخبارك')): return 'تمام، يعطيك العافية.'
    if n=='يعطيك العافيه': return 'الله يعافيك.'
    return bare_name_greeting(chat)

OWNER_LOCATION_QUESTIONS = {
    'شو اسم قريتك', 'ايش اسم قريتك', 'ما اسم قريتك', 'اسم قريتك', 'من وين انت', 'انت من وين',
    'من وين', 'من اين انت', 'وين ساكن', 'وين انت ساكن', 'انت وين ساكن', 'وين بتسكن', 'اي بلد انت منها',
}
OWNER_LOCATION_REPLY = 'ساكن بغزة، بمخيم النصيرات.'

# When someone asks about THEIR OWN village or where they are from, he guesses a Gaza area
# playfully instead of telling them they have none. A guess, never a claimed fact.
ASKER_ORIGIN_RE = re.compile(r'(?:شو|ايش|إيش|ما|ش\u064fو)\s*اسم\s*قر(?:يتي|يتنا|يتك)|قر(?:يتي|يتنا)|من\s*وين\s*(?:انا|احنا)|انا\s*من\s*وين|وين\s*(?:ساكن|ساكنه|ساكنة)|اصل(?:ي|نا)\s*من\s*وين|من\s*اي\s*منطقه\s*انا|انا\s*من\s*اي\s*منطقه|من\s*وين\s*حضرتك|بلدي\s*وين')
GAZA_NORTH = ('جباليا', 'بيت لاهيا', 'بيت حانون', 'أم النصر',
              'مدينة غزة', 'الرمال', 'الشجاعية', 'الزيتون', 'الشيخ رضوان', 'الصبرة', 'تل الهوا',
              'الشاطئ', 'النصر', 'التفاح', 'الدرج', 'التركمان', 'حي الأمل')
GAZA_MIDDLE = ('النصيرات', 'البريج', 'المغازي', 'دير البلح', 'الزوايدة', 'المخيم الجديد', 'المصدر',
               'وادي السلقا', 'القرارة', 'بني سهيلا', 'عبسان الكبيرة', 'خزاعة', 'الفخاري')
GAZA_SOUTH = ('خان يونس', 'تل السلطان', 'الشابورة', 'المواصي', 'السلام', 'الزهور', 'المشروع', 'الجنينة',
              'قيزان النجار', 'قيزان أبو رشوان', 'البرازيل', 'بني عبيد',
              'رفح', 'الشوكة', 'يبنا', 'السعودي', 'البيوك', 'المطار')
GAZA_REGIONS = (GAZA_NORTH, GAZA_MIDDLE, GAZA_SOUTH)
GAZA_AREAS = GAZA_NORTH + GAZA_MIDDLE + GAZA_SOUTH
_AREA_MEM = {}

def guess_area(chat, uid):
    """Each guess jumps region: north, then middle, then south, then round again."""
    try:
        n = ucmd('INCR', 'siraj:areaguess:%s:%s' % (chat, uid))
        if n is None: raise RuntimeError('no store')
        n = int(n) - 1
    except Exception:
        n = _AREA_MEM.get((chat, uid), 0)
        _AREA_MEM[(chat, uid)] = n + 1
    region = GAZA_REGIONS[n % len(GAZA_REGIONS)]
    return region[(n // len(GAZA_REGIONS)) % len(region)]

def asker_origin_answer(chat, uid):
    return guess_area(chat, uid) + '.'

WRONG_GUESS_WORDS = ('لا', 'لأ', 'لاء', 'غلط', 'خطا', 'خطأ', 'مش صح', 'مو صح', 'مش هي', 'مو هي',
                     'مش هيك', 'مو هيك', 'مش صحيح', 'مو صحيح', 'لا غلط', 'غلط غلط')

def wrong_guess_reply(m):
    """A short «لا» / «غلط» answering his own guessed area: guess another one."""
    replied = m.get('reply_to_message') or {}
    if not BOT_ID or (replied.get('from') or {}).get('id') != BOT_ID: return None
    guessed = _reaction_text(replied.get('text') or '').strip(' .!')
    if guessed not in GAZA_AREAS: return None
    said = _reaction_text(m.get('text') or '').strip(' \u061F?!.\u060C')
    if said in WRONG_GUESS_WORDS: return True
    return False
SUBSTANTIVE_FALLBACK = 'ما وصلني جواب كافي لهالسؤال هسّا. وضّحلي شو بدك بالضبط منه وبجاوبك.'
PLAIN_RETRY_SYS = ('أنت سراج، مساعد عربي بسيط وواضح. جاوب على السؤال مباشرة بجملتين أو ثلاث، '
                   'بدون مقدمات وبدون اعتذار وبدون كلام عن نفسك. إذا السؤال يحتاج معلومة عامة، '
                   'قولها بأبسط صيغة. بدون إيموجي.')


BOT_IDENTITY = 'آه، أنا سراج، بوت على تلغرام، مش إنسان.'
BOT_SELF_QUERY = re.compile(r"(?:^|\s)(?:(?:انت|انتا|انتي)\s+(?:(?:عن\s*جد|جد|فعلا|حقا)\s+)?|(?:عن\s*جد|جد|فعلا|حقا|يعني)\s+|هل\s+(?:(?:انت|انتا|انتي)\s+)?)(?:بوت|روبوت|ذكاء اصطناعي)(?:\s+(?:عن\s*جد|جد|ولا\s*(?:لا|انسان|بشر)))?$")
FAITH_Q = re.compile(r"(?<!\w)(?:القران|قران|سوره|ايات|ايه (?:الكرسي|من|عن|رقم|[0-9])|حديث (?:نبوي|صحيح|ضعيف|رواه)|صحه حديث|هل حديث|احاديث|رواه|البخاري|فتوي|افتاء|شرعا|حرام|حلال|يجوز|فقه|فريضه|تفسير|دعاء|زكاه|صيام|الوضوء)(?!\w)")
RULING_Q = re.compile(r"(?:حكم|فتو|افتاء|شرعا|حرام|حلال|يجوز|فريضه|فقه|مذهب)")
QURAN_COUNT_Q = re.compile(r"^(?:(?:كم|قديش|اديش) (?:هو )?(?:عدد )?|(?:شو|ايش|ما) عدد )(?P<unit>سور|سوره|صوره) (?:في |ب)?(?:القران(?: الكريم)?|المصحف)$")
QURAN_COUNT_SPELLING = re.compile(r"(?<!\w)ب?القر(?:اء)?ان(?!\w)")
FAITH_UNCERTAIN = 'ما قدرت أتحقّق من مصدر موثوق لهالسؤال هسّا، وما بدي أنسب نص أو حكم للدين من غير تحقق.'


def fact_route(q):
    calendar_answer = hijri_calendar.computed_date_route(q)
    if calendar_answer: return calendar_answer, 'computed calendar'
    n = re.sub(r'\s+', ' ', _qn(q).strip(' ؟?!.،')).strip()
    if n in ('بوت','روبوت','ذكاء اصطناعي') or BOT_SELF_QUERY.search(n) or re.search(r'\b(?:are you|r u) (?:really )?(?:an? )?(?:bot|robot|ai)$',n):
        return BOT_IDENTITY,'identity'
    normalized_quran = QURAN_COUNT_SPELLING.sub('القران', n)
    count = QURAN_COUNT_Q.fullmatch(normalized_quran)
    if count:
        prefix = 'إذا قصدك عدد السور، ' if count['unit'] == 'صوره' else ''
        return f'{prefix}القرآن الكريم فيه {len(SURAHS)} سورة. المصدر: فهرس سور القرآن الكريم.', 'known Quran fact'
    fixed = adhkar.route(n)
    if fixed: return fixed
    if not FAITH_Q.search(normalized_quran): return None
    if QURAN_ASK_RE.search(n) and not re.search(r'\b(?:شو|ايش|كم|تفسير|معن[يى]|نص|حكم|هل|اكتب\w*)\b',n):
        if re.search(r'\b(?:تلاوه|بصوت|صوت|سمعن[يي]|اسمع|شغل\w*)\b',n) or re.fullmatch(r'(?:(?:بدي|هات|اعطيني) )?(?:سوره [^؟?]+|ايه الكرسي)',n):
            return None
    if RULING_Q.search(n): return 'ما بقدر أعطيك حكم ديني من غير ما أتحقّق من مصدر موثوق. الأفضل تسأل دار إفتاء أو عالم موثوق.', 'religious ruling uncertainty'
    return FAITH_UNCERTAIN, 'religious source uncertainty'


def owner_bare_greeting(chat):
    now = time.monotonic()
    with LOCK:
        last = OWNER_SPECIAL_GREETED.get(chat)
        if last is None or now - last >= 14400:
            OWNER_SPECIAL_GREETED[chat] = now
            OWNER_SPECIAL_GREETED.move_to_end(chat)
            if len(OWNER_SPECIAL_GREETED) > 500: OWNER_SPECIAL_GREETED.popitem(last=False)
            return OWNER_GREETING
    return bare_name_greeting(chat)

def bare_name_greeting(chat):
    with LOCK:
        last = GREETED_LAST.get(chat)
        options = GREETINGS + ("حياك الله، يعطيك العافية.",) if temp_reply_experience(chat) else GREETINGS
        pick = random.choice([line for line in options if line != last])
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

_SENT_LOG = {}

def send_canned(chat, text, mid=None, alts=(), skip_within=60, vary_within=600):
    """Never send the identical canned line twice in a row: skip an instant repeat, reword a recent one."""
    now = time.time()
    log = [(t, x) for (t, x) in _SENT_LOG.get(chat, []) if now - t < 1800]
    same = [t for (t, x) in log if x == text]
    if same and now - max(same) < skip_within:
        _SENT_LOG[chat] = log[-19:]
        return None
    if alts and same and now - max(same) < vary_within:
        fresh = [a for a in alts if a not in [x for (_, x) in log[-6:]]]
        text = random.choice(fresh or list(alts))
    log.append((now, text))
    _SENT_LOG[chat] = log[-20:]
    return send(chat, text, mid)

QUIZ_TYPE_ALTS = (
    "حدّد نوع المسابقة وأنا بجهزها: جغرافيا، رياضة، دين، تاريخ، لغة، رياضيات، أو «سراج مسابقة» للمنوّعات.",
    "ما عرفت أي نوع بدك. اكتب النوع مع كلمة مسابقة، مثلاً: جغرافيا، رياضة، دين، تاريخ، لغة، أو رياضيات.",
)

ADMIN_QUIZ_ALTS = (
    "الأسئلة والفوازير جاهزة للمشرفين. أي مشرف بيفتح جولة، وأي حدا بيقدر يجاوب بالجولة الشغّالة.",
    "جاهز لأسئلة المشرفين وفوازيرهم. الجولة الشغّالة مفتوحة للجميع للإجابة.",
)

def activity_denied(chat, mid):
    return send_canned(chat, "بدء الأسئلة والفوازير للمشرفين. بتقدر تجاوب وتشارك بأي جولة شغّالة.", mid, alts=ADMIN_QUIZ_ALTS, skip_within=90)

def on_message(m):
    react_discussion_post(m)  # a heart on the member's message; the reply flow below still runs
    prev = getattr(TLS, 'exact_reply_target', None)
    prev_owner = getattr(TLS, 'owner_flourish', False)
    prev_uid = getattr(TLS, 'current_uid', 0)
    sender = m.get('from') or {}
    TLS.owner_flourish = bool(is_verified_developer(sender)) and not m.get('sender_chat')
    TLS.current_uid = sender.get('id') or 0
    TLS.exact_reply_target = None
    if temp_reply_experience(m['chat']['id']) and m['chat']['type'] in ('group', 'supergroup'):
        name = _telegram_sender_full_name(m)
        if name: TLS.exact_reply_target = (m['chat']['id'], m['message_id'], m['from']['id'], name)
    try: return _on_message_with_reply_context(m)
    finally:
        TLS.exact_reply_target = prev
        TLS.owner_flourish = prev_owner
        TLS.current_uid = prev_uid


def _on_message_with_reply_context(m):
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
        if not _is_owner_group(chat):  # owner's rule: other groups stay completely silent
            leave_foreign(chat, m["chat"].get("title"))
            return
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
    # The owner's second group (@rasael2024) answers like «غزة تجمعنا». Empty OPEN_GROUP keeps
    # the old meaning: every group is open.
    open_groups = {OPEN_GROUP, -1002161571875} if OPEN_GROUP else set()
    if group and temp_accuracy(chat) and open_groups and chat not in open_groups:
        return  # private mode: every group except the open groups stays silent
    if not group and temp_accuracy(chat) and (m.get("from") or {}).get("id") != OWNER_ID:
        # Strangers get one polite notice and nothing after it.
        if private_notice_once((m.get("from") or {}).get("id")):
            return send(chat, PRIVATE_NOTICE)
        return
    if group and quiet_group(chat):
        return  # owner-set silence: nothing at all goes out in this group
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
    if developer:
        line = owner_daily_praise(chat, _telegram_sender_full_name(m) or clean_name((m.get('from') or {}).get('first_name')))
        if line: TLS.owner_praise = line
    ctx = getattr(TLS, 'admin_reply_context', None)
    if ctx is not None and _admin_form_command(ctx, q): return
    if ((m.get('sender_chat') or {}).get('id') == chat and _qn(q).strip(' ؟?!.،') in PREFERENCE_COMMANDS):
        return send(chat,'لاختيار الصيغة، خاطبني من حسابك الشخصي مش كمشرف مجهول.',mid)
    new_style = temp_reply_experience(chat)
    if (not q and any(w.lower() in text.lower() for w in NAME_WORDS + ["@" + BOT_USERNAME])) or (developer and _quiz_words(q) in {"", "هلا", "مرحبا", "اهلين", "السلام عليكم", "سلام"}):
        if ctx is not None: ctx.bare = True
        if developer:
            if getattr(TLS, 'owner_praise', ''): return send(chat, BARE_CALL_REPLY, mid)
            return send_plain(chat, BARE_CALL_REPLY, mid)
        # Verified admins get the warm address on a bare call; everyone else one plain useful line.
        if ctx is not None and activity_allowed(chat, m.get('from', {}).get('id', 0), m):
            return send_without_name(chat, BARE_CALL_REPLY, mid)
        return send_plain(chat, BARE_CALL_REPLY, mid)
    if temp_accuracy(chat):
        greeting = _greeting_answer(q,chat)
        if greeting is not None:
            # Pure greetings never hit the model or get a factual-uncertainty prefix.
            if ctx is not None: ctx.bare = True
            result = send(chat,greeting,mid)
            if TEMP_ACCURACY_TEST_CHAT == chat and result and result.get('ok'):
                print('TEMP GREETING delivered',mid,flush=True)
            return result
    if new_style and _qn(q).strip(' ؟?!.،') in OWNER_LOCATION_QUESTIONS:
        return send(chat, OWNER_LOCATION_REPLY, mid)
    if new_style and ASKER_ORIGIN_RE.search(_qn(q)):
        return send(chat, asker_origin_answer(chat, (m.get('from') or {}).get('id', 0)), mid)
    if new_style and wrong_guess_reply(m):
        return send(chat, asker_origin_answer(chat, (m.get('from') or {}).get('id', 0)), mid)
    w = weather_route(q)
    if w: return send(chat, w, mid)
    if temp_accuracy(chat):
        decision = fact_route(q)
        if decision is not None:
            answer, kind = decision
            result = send(chat, answer, mid)
            if TEMP_ACCURACY_TEST_CHAT == chat and result and result.get('ok'):
                print('TEMP FACT delivered', kind, mid, flush=True)
            return result
    uid = m.get("from", {}).get("id", 0)
    adm = m["chat"]["type"] in ("group", "supergroup") and is_admin(chat, uid, m)
    if m["chat"]["type"] in ("group", "supergroup"):
        if QUIET_COMMAND_NOOP_RE.search(_qn(q).strip()):
            return  # silence phrases are no longer commands: no effect, no reply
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
    place_ok = temp_accuracy(chat) or bool(PLACE_RE.search(q))
    if not first and nm:
        hh = load_hist(chat, uid)  # scrub stored name so the model stops reusing it
        for e in hh:
            for p in e.get("parts", []):
                if nm in p.get("text", ""):
                    p["text"] = p["text"].replace(nm, "الشخص")
    ghint = {"f": "أنثى: خاطبها بصيغة المؤنث العادية (إنتِ، تعبانة) بدون أي كشكشة، يعني ممنوع «كي» بآخر الكلمات (قل بدك وعندك وعليك مش بدّكي وعندكي وعليكي)", "m": "ذكر: خاطبه بصيغة المذكر (إنتَ، بدَّك، تعبان)", "": "الجنس غير معروف: خاطبه بصيغة المذكر افتراضياً (إنتَ، بدّك، عندك) وبدون أي ألقاب قرابة، ولا تستعمل المؤنث نهائياً"}[g]
    name_is_local = temp_reply_experience(chat) and m['chat']['type'] in ('group', 'supergroup')
    who = ("[المتحدث: %s، %s]" % (nm, ghint)) if (first and nm and not name_is_local) else ("[المتحدث: %s]" % ghint)
    if temp_reply_experience(chat): who += WARM_REPLY_STYLE
    if name_is_local: who += ' لا تخمّن أو تذكر اسم المتحدث في نص جوابك.'
    if adm: who = who[:-1] + "، " + ADMIN_HINT + "]"
    _place = place_context(q)
    if _place: who += " " + _place
    urls = [u for u in URL_RE.findall(text) if any(s in u for s in VID_SITES)]
    private = m["chat"]["type"] == "private"
    if private and q.startswith("/start"):
        welcome(chat, uid)
        return
    if DEV_RE.search(_norm(q)) or DEV_RE.search(q): return human_send(chat, DEV_REPLY, mid)
    if HELP_RE.search(_qn(q)): return send(chat, HELP_TEXT + (HELP_ADMIN if adm else ""), mid)
    if tg_image_request(q): return image_request_reply(chat, uid, m, q, mid)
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
            t = news_reply(q, ghint + ("\n" + hijri_calendar.context() if temp_accuracy(chat) else ""))
            t = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", "", t).strip()
            return human_send(chat, kas(t) if g == "f" else masc(t), mid)
        except Exception as e: print("news err", repr(e))
    print("ai reply route", chat, mid)
    depth = temp_accuracy(chat) and bool(re.search(r"(?:[؟?].+[؟?]|اشرح|بالتفصيل|بالخطوات|قارن|analy[sz]e|explain|step.by.step|compare)", q, re.I))
    if depth: budget = 2000
    elif len(q) <= 60: budget = 220
    elif len(q) <= 160: budget = 500
    else: budget = 1200
    t = ai_reply(chat, q or "مرحبا", who=who, uid=uid, fem=(g == "f"), **({"strong": True} if depth else {})) if q else None
    if t and CANNOT_IMAGE_RE.search(t):
        return send(chat, IMAGE_HOWTO, mid)  # never answer a request with a capability refusal
    if t: LAST_REPLY[(chat, uid)] = t.strip()
    # No canned line for statements or complaints, and never two busy lines in a row to one person.
    if not t and q and not (is_question_text(q) and not busy_recently(chat, uid)):
        return
    # A missing model answer means the service is busy, not that Siraj lacks the answer.
    if (new_style or temp_accuracy(chat)) and q:
        # The fallback explains a missing answer; a statement or a compliment gets the short natural line instead.
        empty = BUSY_MSG if not t else (SUBSTANTIVE_FALLBACK if is_question_text(q) else None)
    else:
        empty = None
    out = finalize_reply(chat, uid, nm, t or (random.choice(FIXED_CHAT) if not q else (empty or BUSY_MSG)), first, place_ok, add_name=not name_is_local, on_empty=empty, src=q)
    out = strip_self_intro(out, q)
    if not out: return  # nothing left but a self-introduction: send nothing
    if developer and not new_style:
        return human_send(chat, OWNER_GREETING + " " + masc(out), mid)
    if not t and q:
        # The busy line is a service notice, not an answer: no name, no honorific.
        previous_plain = getattr(TLS, 'plain_reply', False)
        TLS.plain_reply = True
        try: return human_send(chat, kas(out) if g == "f" else masc(out), mid)
        finally: TLS.plain_reply = previous_plain
    human_send(chat, kas(out) if g == "f" else masc(out), mid)

SEEN = OrderedDict(); INFLIGHT = set(); SHUTTING = False
WEBHOOK_LIMIT = 96
WEBHOOK_QUEUED = 0
WEBHOOK_SLOTS = threading.BoundedSemaphore(WEBHOOK_LIMIT)
WEBHOOK_WORKERS = ThreadPoolExecutor(max_workers=16, thread_name_prefix="telegram")

def queue_update(upd):
    if PILOT_GATE is not None and not PILOT_GATE.admits(upd): return False
    if TEMP_GROUP_LAUNCH and not admits_fresh_group_update(upd, TEMP_FRESH_SINCE, POLLS.__contains__, VERIFIED_DEVELOPER_ID, BOT_ID): return False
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
    if durable and TCP_STORE is not None:
        try:
            if ucmd("SET", f"siraj:upd:{uid_}", "1", "EX", 900, "NX", checked=True) is None: return True
        except Exception: pass
    if durable and TCP_STORE is None and UP_URL and UP_TOK:  # preserve dedup across restarts for commands and votes
        try:
            r = requests.get(f"{UP_URL}/set/siraj:upd:{uid_}/1/EX/900/NX", headers={"Authorization": f"Bearer {UP_TOK}"}, timeout=4)
            data = r.json()
            if r.ok and "result" in data and data["result"] is None: return True
            if not r.ok or "error" in data: print("dedup store unavailable", r.status_code)
        except Exception: pass
    return False

def handle(upd):
    if PILOT_GATE is not None and not PILOT_GATE.admits(upd): return
    if TEMP_GROUP_LAUNCH and not admits_fresh_group_update(upd, TEMP_FRESH_SINCE, POLLS.__contains__, VERIFIED_DEVELOPER_ID, BOT_ID): return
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
        elif "channel_post" in upd: on_channel_post(upd["channel_post"])
        elif "edited_channel_post" in upd: on_channel_post(upd["edited_channel_post"])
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
    rendered = noemo(text)
    name, name_key, name_state = _claim_group_reply_name(chat, reply_to)
    if name:
        escaped = _html.escape(name)
        if name_key and len(rendered) + len(escaped) + 8 > 4000:
            _finish_group_reply_name({'suppressed':True},name_key,name_state,chat,reply_to)
            name_key = name_state = None
        else: rendered = _add_direct_address(rendered, escaped)
    kw = dict(chat_id=chat, text=rendered[:4000], parse_mode="HTML", disable_web_page_preview=True)
    if reply_to: kw["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": not bool(name_key)}
    return _finish_group_reply_name(tg("sendMessage", **kw),name_key,name_state,chat,reply_to)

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
    if not _is_owner_group(chat): return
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
        send_canned(chat, "ما عرفت نوع المسابقة. جرّب: سيارات، مدن، حساب، جغرافيا، عمر، حياة، جماد، أشياء، منازل، رياضة أو طب. أو جرّب طعام، طقس، فضاء، تطبيقات، أغاني أو مسلسلات. اكتب «سراج مسابقة» للمنوّعات.", mid, alts=QUIZ_TYPE_ALTS, skip_within=45)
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
    if not has_datastore():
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
        if d.get("active", True) and _is_owner_group(groups[i]): out.append(groups[i])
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
    if TEMP_WEBHOOK_GUARD: return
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
    out = finalize_reply(chat, uid, nm, t2, first, src=text)
    human_send(chat, kas(out) if g == "f" else masc(out), m["message_id"])

# ---------- settings + help ----------
POSTS_OFF_RE = re.compile(r"(وقف|اوقف|طفي|عطل|الغ|الغي|بطل).*(منشورات|بوستات|النشر التلقائي|النشر)")
POSTS_ON_RE = re.compile(r"(شغل|فعل|رجع|ارجع).*(منشورات|بوستات|النشر التلقائي|النشر)")
NUDGE_OFF_RE = re.compile(r"(وقف|اوقف|طفي|عطل|الغ|الغي|بطل).*(نكز|المنكز)")
NUDGE_ON_RE = re.compile(r"(شغل|فعل|رجع|ارجع).*(نكز|المنكز)")
HELP_RE = re.compile(r"(?<![\u0621-\u064A])(اوامر|الاوامر|الأوامر|شو بتعمل|شو بتعرف تعمل|مميزات|خدماتك)(?![\u0621-\u064A])")
HELP_TEXT = ("اسألني على راحتك. وهاد الجاهز إذا بدك: «نكتة» بسمعك نكتة، "
             "«الأغاني المتاحة» أو «الأناشيد المتاحة» بوصلك اللي موجود، "
             "و«بدي سورة الكهف» أو «آية الكرسي» بتلاوة. "
             "وإذا المشرف فتح مسابقة أو فزورة، جاوب عليها عادي.")
HELP_ADMIN = (" وللمشرفين: «مسابقة 10» أو «سراج مسابقة <موضوع>»، «سراج فزورة»، «سراج سؤال»، "
              "«سراج تحدي» بالرد على رسالة اللاعب، التصاميم بـ«بطاقة» أو «تصميم بوستر» أو وصف صورة، "
              "و«وقف المنشورات»/«شغل المنشورات».")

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
DEV_APP_REPLY = f"تطبيق سراج من تطوير {OWNER_DISPLAY_NAME}."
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
    if not gemini_keys(): return subject
    body = {"contents": [{"role": "user", "parts": [{"text":
        "Convert this Arabic image request into a short English image-generation prompt (keywords only, no explanation, max 20 words): " + subject[:200]}]}],
        "generationConfig": {"maxOutputTokens": 60, "temperature": 0.2}}
    for model in ("gemini-flash-lite-latest", "gemini-flash-latest"):
        try:
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                              headers={"x-goog-api-key": current_gemini_key()}, json=body, timeout=15)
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
    if not gemini_keys(): return None
    body = {"contents": [{"role": "user", "parts": [
        {"text": "انسخ الكلام اللي بالتسجيل الصوتي حرفياً بالعربية بدون ترجمة وبدون أي تعليق أو شرح. إذا ما في كلام واضح أبداً جاوب بكلمة وحدة: صمت."},
        {"inline_data": {"mime_type": mime, "data": b64}}]}],
        "generationConfig": {"maxOutputTokens": 400, "temperature": 0.1}}
    for model in ("gemini-flash-latest", "gemini-flash-lite-latest"):
        try:
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                              headers={"x-goog-api-key": current_gemini_key()}, json=body, timeout=30)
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
        if TEMP_WEBHOOK_GUARD and self.path != "/healthz":
            self.send_response(404); self.end_headers(); return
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
        if TEMP_WEBHOOK_GUARD and self.path != f"/hook/{SECRET}":
            self.send_response(404); self.end_headers(); return
        if self.path == "/maintenance/round-drain": return self.maintenance(write=True)
        if TEMP_WEBHOOK_GUARD and (not PRIVATE_HOOK_HEADER or not hmac.compare_digest(self.headers.get("X-Telegram-Bot-Api-Secret-Token", ""), PRIVATE_HOOK_HEADER)):
            self.send_response(403); self.end_headers(); return
        n = int(self.headers.get("Content-Length", 0))
        if TEMP_WEBHOOK_GUARD and (n < 1 or n > 262144):
            self.send_response(400); self.end_headers(); return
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
    seed_quiet_chats(os.environ.get("SIRAJ_TEMP_QUIET_CHATS", ""))
    if TEMP_GROUP_LAUNCH: print("TEMP GROUP and owner DM launch ready", flush=True)
    try: register_owner_channel()
    except Exception as e: print("CHANNEL register err", repr(e)[:120], flush=True)
    try: log_group_roles()
    except Exception as e: print("GROUP role err", repr(e)[:120], flush=True)
    host = os.environ.get("RENDER_EXTERNAL_URL")
    if not host:
        domain = os.environ.get("RAILWAY_PUBLIC_DOMAIN", "").strip()
        host = "https://" + domain if domain else None
    if host:
        # Always re-register: without channel_post here Telegram never sends channel posts,
        # and the temporary build must keep the same webhook it already serves.
        # The handler rejects any POST without the secret header, so it must be registered with it.
        hook = {"url": f"{host}/hook/{SECRET}",
                "allowed_updates": ["message", "callback_query", "my_chat_member", "poll_answer", "channel_post", "edited_channel_post"],
                "drop_pending_updates": False}
        if PRIVATE_HOOK_HEADER: hook["secret_token"] = PRIVATE_HOOK_HEADER
        print("WEBHOOK set", tg("setWebhook", **hook), flush=True)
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
