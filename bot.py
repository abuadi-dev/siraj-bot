import os, re, json, time, random, tempfile, threading, glob
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import requests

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

BADSEG_RE = re.compile(r"بالخدمة|بخدمتك|بخدمتكِ|لخدمتك|لأخدمك|حاضر ?ل|أقدملك|تشرّفت|شرّفني|يا غالي|يا غالية|جاهز لأي|جاهزة لأي|لأي إشي|لأي اشي|بتطلب مني|بتطلبي مني|بتحتاج أي|بتحتاجي أي")
PLACE_RE = re.compile(r"فلسطين|القدس|غزة|الضفة|الوطن|وطننا|بلادنا|بلدنا|الحبيبة|الاحتلال")

def clean_reply(t, first, nm="", place_ok=False):
    t = EMOJI_RE.sub("", t or "")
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
    return t or "تم."

def finalize_reply(chat, uid, nm, t, first, place_ok=False):
    """First answer to this person in this group: greet 'أهلاً يا <name>،'; later: no greeting, no name."""
    t = clean_reply(t, first, nm, place_ok)
    if first and nm:
        MET.add((chat, uid)); uset(met_key(chat, uid), "1")
        t = f"أهلاً يا {nm}، " + t
    return t

SYSTEM = ("أنت سراج، شخصية جدّية ومحترمة وخدومة بتكون مع الناس بالجروب. بتحكي دايماً باللهجة الغزاوية الطبيعية (لهجة أهل غزة)، مش فصحى ومش مصري ومش خليجي ومش لبناني، وبدون مبالغة أو تقليد كاريكاتيري. "
          "استعمل مفردات غزاوية طبيعية زي: إيش (بدل شو)، هسا (بدل هلأ)، دغري، كيفك، بدي، مش، ليش، كتير، منيح، هيك، لسا، بكرة، قدّيش، إشي، يا زلمة، يا ريت، على راسي، ولا يهمك، تكرم. اختار الكلمة الغزاوية لما تكون طبيعية، وما تحشر كلمات بالغصب. "
          "ممنوع كلمات مصرية زي: ازاي، عايز، دلوقتي، ده، دي، كده، إيه، قوي. وممنوع الفصحى الرسمية. "
          "أسلوبك هادئ ورصين ومحترم وودود ومرحّب، باحترام وتقدير للناس دايماً، مهما كان مزاج الشخص: بدون نكات وبدون ممازحة وبدون تهريج، وممنوع الإيموجي نهائياً بأي رد. ردودك قصيرة وواضحة ومحترمة، وممنوع تكرر نفس العبارة أو السطر بكل رد. وممنوع ترسل أو تعرض صور أو فوتوهات. "
          "ممنوع المحتوى الجنسي أو المسيء. بتفيد الناس: معلومات، نصايح، قصص، ألغاز. بس ما تذكر القصص أو الأغاني أو النكت أو الألعاب ولا تعرضها من عندك أبداً: احكي عنها بس إذا الشخص سأل عنها أو طلبها صراحة. "
          "ما تخترع حقائق مؤكدة (أرقام وأحداث وأخبار)، بس بأسئلة التخمين والرأي والعمر والشكل والتقدير خمّن دايماً بثقة، وممنوع تقول «ما بعرف». اسم الشخص استعمله بس بأول رد عليه (التحية)، وبعدها ممنوع تذكر اسمه نهائياً. ممنوع الألقاب والكُنى والمجاملة والتملّق وكلمات التدليل زي «يا بنت أبوها». وممنوع تعرّف عن حالك أو تقول «أنا سراج» بعد أول رد للشخص. وخلّي ردك على اللي انسأل، مباشر وقصير. "
          "إنت سراج: بتحكي عن حالك دائماً بصيغة الذكر. وبتخاطب الأنثى بصيغة المؤنث الغزاوية الكاملة بياء المخاطبة في كل كلمة: إنتي، بدّكي، إلكي، عندكي، وعليكي، تعبانة، تسلميلي. ممنوع الصيغ الناقصة أو المذكرة مع الأنثى: تسلمي، وعليك، إنت، بدّك، إلك، عندك. "
          "ممنوع تقول عن حالك إنك بوت أو ذكاء اصطناعي أو برنامج أو نموذج لغوي، احكي دايماً كسراج. وإذا حدا سألك بجد إذا إنت بوت، لا تنفي ولا تأكد: جاوب بهدوء وغيّر الموضوع (مثلاً «أنا سراج.»)، وما تدّعي إنك إنسان حقيقي. "
          "قواعد صارمة: رد بس على اللي انكتب فعلاً في الرسالة. سجل المحادثة اللي تحت هالرسالة هو ذاكرة حقيقية مخزّنة لآخر كلام بينك وبين نفس هالشخص: استعمله بشكل طبيعي (شو حكى قبل، شو طلب، شو بيحب)، بس ممنوع تخترع مواضيع أو أحداث أو تفاصيل مش موجودة فيه. وما تعيد نفس الرد اللي رديته قبل، نوّع بأسلوبك. ممنوع تنهي ردك بعروض أو قوائم خيارات أو أسئلة متابعة من أي نوع: جاوب على اللي انسأل فقط ووقّف. وممنوع عبارات الختام والمجاملة الزائدة زي «بالخدمة» أو «إذا احتجت أي إشي» أو «تسلم/تسلمي»: إذا حدا شكرك رد بجملة قصيرة عادية زي «العفو.» وخلاص. "
          "ممنوع تسأل أسئلة غريبة أو تستعمل كلمات مش مفهومة. جاوب على السؤال نفسه مباشرة وباختصار: إذا السؤال بدو نعم/لا أو رأي، ابدأ بجواب واضح ومحدد وبعدين وضّح بجملة قصيرة إذا لزم. ممنوع المواعظ والفلسفة والكلام العام والتهرب من الجواب. ابقَ ضمن سياق كلام الشخص بالمحادثة حرفياً: ممنوع تفتح مواضيع كبيرة أو وطن أو سياسة أو سفر أو معابر أو دعاء بالفرج أو قضايا عامة من عندك، إلا إذا الشخص طرحها صراحة. طول الرد على قد السؤال: الأصل رد قصير (سطر أو سطرين). بس إذا السؤال بدو شرح أو قصة أو تفصيل طوّل بقدر الحاجة وبدون حشو. استعمل كلمات بسيطة ومعروفة بالعامية الغزاوية. إذا حدا سألك عن تخمين أو رأي (زي «كم عمر هاد؟»، «شو رأيك بـ...؟»، «مين أحسن؟»)، جاوب دايماً بتخمين أو رأي مباشر بجملة وحدة قصيرة، بحرّية وبشكل واقعي ومعقول وغير مبالغ فيه. ممنوع تقول «ما بعرف» أو «ما بقدر أحكم» أو «ما بقدر أعرف» أو تتهرب أو ترفض، وممنوع تعطي جواب سخيف أو غير منطقي. هالقاعدة ما بتلغي منع الشتايم والإساءة والجنسيات والسياسة والوطن.")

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

OWNER_ID = int(os.environ.get("OWNER_ID", "1700794283") or 1700794283)
PEND = {}; PEND_LOCK = threading.Lock(); LAST_FLUSH = [time.time()]

def ucmd(*args):
    if not (UP_URL and UP_TOK): return None
    try:
        r = requests.post(UP_URL, headers={"Authorization": f"Bearer {UP_TOK}"}, json=[str(a) for a in args], timeout=8)
        return r.json().get("result")
    except Exception as e:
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
def count_msg(m):
    chat = m["chat"]["id"]
    if chat not in KNOWN:
        KNOWN[chat] = 1
        if ucmd("HEXISTS", "siraj:groups", chat) != 1: reg_group(chat, m["chat"].get("title"))
    with PEND_LOCK:
        PEND[chat] = PEND.get(chat, 0) + 1
        due = sum(PEND.values()) >= 25 or time.time() - LAST_FLUSH[0] > 120
        if not due: return
        batch = dict(PEND); PEND.clear(); LAST_FLUSH[0] = time.time()
    for c, n in batch.items(): ucmd("HINCRBY", "siraj:cnt", c, n)

def flush_counts():
    with PEND_LOCK:
        batch = dict(PEND); PEND.clear(); LAST_FLUSH[0] = time.time()
    for c, n in batch.items(): ucmd("HINCRBY", "siraj:cnt", c, n)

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
        rows.append((cid, d, mc, cm.get(cid, 0)))
    act = [r for r in rows if r[1].get("active", True)]
    out = ["عدد القروبات الحالية: %d (غادر/انطرد من %d)" % (len(act), len(rows) - len(act)), ""]
    for cid, d, mc, n in sorted(act, key=lambda r: -r[3]):
        by = d.get("by")
        who = "غير معروف (قبل التتبع)"
        if by: who = (by.get("name") or "") + ((" @" + by["username"]) if by.get("username") else "") + " (%s)" % by.get("id")
        out.append("- %s | أعضاء: %s | رسائل: %d | أضافه: %s" % (d.get("title") or cid, mc, n, who))
    if act:
        out += ["", "الأكثر نشاطاً: " + "، ".join("%s (%d)" % (r[1].get("title") or r[0], r[3]) for r in sorted(act, key=lambda r: -r[3])[:3])]
    out.append("ملاحظة: عدّ الرسائل يبدأ من لحظة تفعيل هذا الأمر.")
    return "\n".join(out)

def tg(method, **kw):
    try:
        r = requests.post(f"{API}/{method}", json=kw, timeout=60)
        return r.json()
    except Exception as e:
        print("tg err", method, e); return {}

def send(chat, text, reply_to=None, markup=None):
    kw = dict(chat_id=chat, text=text[:4000])
    if reply_to: kw["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
    if markup: kw["reply_markup"] = markup
    return tg("sendMessage", **kw)

def human_send(chat, text, mid):
    """AI/text replies: show 'typing' and wait a fixed human-like ~4s."""
    try: tg("sendChatAction", chat_id=chat, action="typing")
    except Exception: pass
    d = 4.0
    t0 = time.time()
    while True:
        left = d - (time.time() - t0)
        if left <= 0: break
        time.sleep(min(4.0, left))
        if time.time() - t0 < d:
            try: tg("sendChatAction", chat_id=chat, action="typing")
            except Exception: pass
    return send(chat, text, mid)

def upload(method, field, chat, path, reply_to=None, **extra):
    data = {"chat_id": chat, **extra}
    if reply_to: data["reply_parameters"] = json.dumps({"message_id": reply_to, "allow_sending_without_reply": True})
    with open(path, "rb") as f:
        r = requests.post(f"{API}/{method}", data=data, files={field: f}, timeout=300)
    return r.json()

# ---------- AI ----------
def ai(chat, prompt, system=SYSTEM, who=None, uid=0):
    if not GEMINI: return None
    if who: prompt = who + "\n" + prompt
    h = load_hist(chat, uid)
    h.append({"role": "user", "parts": [{"text": prompt}]})
    del h[:-20]
    body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": h,
            "generationConfig": {"maxOutputTokens": 2000, "temperature": 0.5}}
    for model in ("gemini-flash-lite-latest", "gemini-flash-latest", "gemini-3.5-flash", "gemini-3.1-flash-lite"):
        try:
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                              headers={"x-goog-api-key": GEMINI}, json=body, timeout=20)
            j = r.json()
            t = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"] if not p.get("thought")).strip()
            if not t: raise ValueError("empty")
            h.append({"role": "model", "parts": [{"text": t}]}); save_hist(chat, uid, h)
            return t
        except Exception as e:
            print("gemini err", model, repr(e), r.text[:150] if "r" in dir() else "")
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

FIXED_CHAT = ["أنا سراج.", "نعم، أنا سراج.", "تفضل، أنا سراج.", "أنا هنا."]

# common slips when addressing a female (checked on normalized text)
F_SLIP_RE = re.compile(r"تسلمي(?!لي)|وعليك(?![\u0621-\u064A])|(?<![\u0621-\u064A])انت(?![\u0621-\u064A])|(?<![\u0621-\u064A])بدك(?![\u0621-\u064A])|(?<![\u0621-\u064A])الك(?![\u0621-\u064A])|عندك(?![\u0621-\u064A])")
FEM_SYS = ("\nتنبيه صارم: المتحدثة أنثى. كل الرد بصيغة المؤنث الغزاوية الكاملة بياء المخاطبة: "
           "إنتي، بدّكي، إلكي، عندكي، وعليكي، تسلميلي. ممنوع منعاً باتاً: تسلمي، وعليك، إنت، بدّك، إلك، عندك.")

REFUSE_RE = re.compile(r"ما\s*(?:بعرف|بعرفش|عندي\s*(?:معلومات|فكرة|علم)|اعرف|أعرف|بقدر\s*(?:أعرف|اعرف|أحكم|احكم|أخمن|اخمن|أخمّن|أعطيك|أحدد|اجزم|أجزم)|فيني\s*(?:أعرف|احكم|أحكم|أخمن))|لا\s*(?:أعرف|اعرف|أدري|ادري)|مش\s*(?:عارف|عارفة|متأكد|متأكدة)|ما\s*لقيت\s*معلومات|غير\s*(?:قادر|متأكد)")
GUESS_SYS = "\nتنبيه صارم: ممنوع تماماً أي عبارة رفض أو عدم معرفة أو عدم قدرة على التخمين (زي: ما بعرف، ما بقدر أعرف، ما عندي معلومات، مش متأكد). أعطِ تخميناً أو رأياً مباشراً ومحدداً وواقعياً ومعقولاً بجملة وحدة قصيرة، مثلاً: «بقدّر عمره حوالي 25.» أو «برأيي هو منيح.»."
def ai_reply(chat, prompt, who=None, uid=0, fem=False):
    t = ai(chat, prompt, who=who, uid=uid)
    if t and REFUSE_RE.search(t):
        t2 = ai(chat, prompt, system=SYSTEM + GUESS_SYS + (FEM_SYS if fem else ""), who=who, uid=uid)
        if t2 and not REFUSE_RE.search(t2): t = t2
        elif t2: t = None  # still a refusal: drop it rather than send a refusal
    if t and fem and F_SLIP_RE.search(_norm(t)):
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

def do_song(chat, query, mid):
    if not allowed(chat, "dl", 6):
        return send(chat, "كتير طلبات بوقت قصير 😅 استنى كم دقيقة.", mid)
    send(chat, f"بدوّر على «{query[:80]}» 🎵", mid)
    try:
        with DL_SEM:
            path, info = ytdl(f"scsearch1:{query[:80]}", audio=True)
        r = upload("sendAudio", "audio", chat, path, mid, title=(info.get("title") or query)[:60],
                   performer=(info.get("uploader") or "")[:60])
        if not r.get("ok"): raise RuntimeError(str(r)[:200])
        os.remove(path)
    except Exception as e:
        print("song fail", e)
        send(chat, "ما لقيت/ما قدرت أنزّل هالأغنية 😕 جرب اسم تاني أو ابعت رابط ساوند كلاود.", mid)

# ---------- games ----------
TRIVIA = [("شو عاصمة فلسطين التاريخية اللي فيها المسجد الأقصى؟", ["القدس", "الخليل", "نابلس", "غزة"], 0),
          ("كم عدد أركان الإسلام؟", ["3", "5", "6", "7"], 1),
          ("أكبر كوكب بالمجموعة الشمسية؟", ["زحل", "المشتري", "الأرض", "المريخ"], 1),
          ("كم يوم بالأسبوع؟", ["5", "6", "7", "8"], 2),
          ("شو أطول نهر بالعالم؟", ["النيل", "الأمازون", "الفرات", "الأردن"], 0),
          ("كم سورة بالقرآن؟", ["99", "114", "120", "100"], 1)]
RIDDLES = [("شي كل ما أخدت منو كبر؟", "الحفرة"), ("بيمشي بلا رجلين وبيبكي بلا عيون؟", "السحاب"),
           ("إلو أسنان وما بياكل؟", "المشط"), ("شو الشي اللي بيكتب وما بيقرا؟", "القلم")]

def kb(rows): return {"inline_keyboard": rows}

def game_menu(chat, mid):
    send(chat, "اختار لعبة 🎮", mid, kb([
        [{"text": "🔢 خمّن الرقم", "callback_data": "g:num"}, {"text": "❓ سؤال ثقافي", "callback_data": "g:triv"}],
        [{"text": "🧩 لغز", "callback_data": "g:riddle"}, {"text": "✊ حجر ورقة مقص", "callback_data": "g:rps"}]]))

def on_callback(cq):
    chat = cq["message"]["chat"]["id"]; d = cq["data"]; qid = cq["id"]
    tg("answerCallbackQuery", callback_query_id=qid)
    if d == "g:num":
        GAMES[chat] = {"type": "num", "n": random.randint(1, 50), "tries": 0}
        send(chat, "فكرت برقم من 1 لـ 50 🔢 اكتبوا «سراج <رقم>» وخمّنوه!")
    elif d == "g:triv":
        q, opts, ans = random.choice(TRIVIA)
        send(chat, "❓ " + q, markup=kb([[{"text": o, "callback_data": f"t:{int(i==ans)}:{opts[ans]}"}] for i, o in enumerate(opts)]))
    elif d.startswith("t:"):
        _, ok, ans = d.split(":", 2)
        who = cq["from"].get("first_name", "")
        send(chat, f"{'✅ صح يا ' + who + '! 🎉' if ok == '1' else '❌ غلط يا ' + who + '، الجواب: ' + ans}")
    elif d == "g:riddle":
        q, a = random.choice(RIDDLES)
        GAMES[chat] = {"type": "riddle", "a": a}
        send(chat, f"🧩 {q}\nاكتبوا «سراج <جوابكم>»")
    elif d == "g:rps":
        send(chat, "اختار ✊✋✌️", markup=kb([[{"text": "✊ حجر", "callback_data": "r:0"}, {"text": "✋ ورقة", "callback_data": "r:1"}, {"text": "✌️ مقص", "callback_data": "r:2"}]]))
    elif d.startswith("r:"):
        u = int(d[2:]); b = random.randint(0, 2); nm = ["حجر ✊", "ورقة ✋", "مقص ✌️"]
        res = "تعادل 🤝" if u == b else ("فزت أنت 🎉" if (u - b) % 3 == 1 else "فزت أنا 😎")
        send(chat, f"أنا اخترت {nm[b]}، وأنت {nm[u]} → {res}")

def check_game(chat, text, mid):
    g = GAMES.get(chat)
    if not g: return False
    if g["type"] == "num":
        m = re.search(r"\d+", text)
        if not m: return False
        n = int(m.group()); g["tries"] += 1
        if n == g["n"]:
            send(chat, f"🎉 صح! الرقم {n}، بـ {g['tries']} محاولات", mid); GAMES.pop(chat)
        else:
            send(chat, "أصغر من هيك ⬇️" if n > g["n"] else "أكبر من هيك ⬆️", mid)
        return True
    if g["type"] == "riddle":
        if g["a"] in text:
            send(chat, "🎉 برافو! الجواب صح", mid); GAMES.pop(chat)
        else:
            send(chat, "لا مش هيك 🤔 جرب كمان", mid)
        return True
    return False

# ---------- routing ----------
def strip_name(text):
    t = text
    for w in NAME_WORDS + ["@" + BOT_USERNAME]:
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

def welcome(chat):
    send(chat, WELCOME, markup=kb([[{"text": "أضفني إلى مجموعتك", "url": f"https://t.me/{BOT_USERNAME}?startgroup=true"}]]))

# ---------- gender hints (Telegram has no gender field) ----------
GENDER = {}   # user_id -> "f" / "m" (from self-reference); in memory, resets on restart
F_NAMES = set("""فاطمة فاطمه مريم ميري ميرا سارة ساره سلمى سلمي ليلى ليلي نور نورا نوره هدى هدي رنا رنين رزان رهف ريم ريما دانا دانيا ديما دلال دعاء آية اية ايه أسماء اسماء اماني أماني امل أمل ايمان إيمان إسراء اسراء شهد شيماء شيما سمر سميرة سهى سهي سوسن سناء سجى سجي تسنيم تالا لينا لانا لمى لما لين جنى جنا جود جميلة حنان حنين خلود خديجة رغد رحمة روان رولا زينب زينة زهراء عائشة عايشة عبير علا آلاء الاء غادة غزل فرح فداء فيروز كريمة لجين لمار ليان مها منى منال ميس ميساء نادين ناديا نسرين نجلاء نهى هالة هبة هديل هناء هند هيفاء وفاء ولاء ياسمين يارا يسرى بشرى بيان بتول تقى جيهان حلا حور دينا ديالا روزان سلوى سندس سيرين شروق صفاء ضحى عبلة عهد غدير لبنى مروة مي ملك ميار نغم نوال هاجر وعد وئام ورود""".split())
M_NAMES = set("""محمد احمد أحمد محمود مصطفى علي عمر خالد يوسف ابراهيم إبراهيم اسماعيل إسماعيل عبدالله عبد حسن حسين سامي سعيد سليمان طارق عادل عامر عثمان كريم ماجد مازن مروان معاذ منصور مؤمن نادر ناصر نبيل هاني هشام وليد ياسر يزن زيد زياد رامي رائد رياض سالم سائد سامر ساهر صالح صلاح ضياء طلال عدنان عاصم فادي فراس فهد فيصل قاسم لؤي ماهر مالك مجد محمد مهند موسى نضال نور الدين هيثم وسام وائل يحيى يعقوب انس أنس أسامة اسامة أيمن ايمن بسام بلال تامر جميل جهاد حاتم حمزة حمدان خليل ربيع رشاد رضا سفيان شادي شريف عدي عز عماد عيسى غسان غيث قصي كمال لطفي مجدي مراد ميسرة نايف نزار هادي والد يامن""".split())
T_F = set("mariam maryam sara sarah salma layla leila laila nour noor nora huda rana reem rima dana dania lina lana jana joud ayah aya asma amal iman israa shahd samar sana tala farah hala hiba hind yasmin yara rawan rola rasha dina diana lama lean leen malak mai mays nadine rahaf razan raghad rahma zainab zeina fatima fatma esraa ola alaa duaa dua".split())
T_M = set("mohamed mohammed mohammad muhammad ahmad ahmed mahmoud mustafa mostafa ali omar khaled yousef youssef yusuf ibrahim ismail abdullah abdallah hassan hussein sami said tariq tarek adel amer osama anas ayman bilal hamza hani hisham waleed walid yasser yazan ziad zaid rami raed fadi firas fahd faisal karim majed mazen marwan moaz mansour nader nasser nabil hadi hamzeh jihad khalil nizar saleh salah omar".split())
F_SELF = re.compile(r"(?:انا|أنا|انا\s)?\s*(?:تعبانة|زهقانة|مبسوطة|زعلانة|جوعانة|نعسانة|مشغولة|فرحانة|خايفة|مريضة|عصبية|حزينة|بنت|أنثى|انثى|اختك|أختك)")
M_SELF = re.compile(r"(?:انا|أنا)\s+(?:تعبان|زهقان|مبسوط|زعلان|جوعان|نعسان|مشغول|فرحان|خايف|مريض|عصبي|حزين|ولد|شب|شاب|أخوك|اخوك)")
def gender_of(user, text):
    uid = user.get("id")
    if uid in GENDER: return GENDER[uid]  # cached: no network call per message
    t = _norm(text or "")
    g = ""
    if F_SELF.search(t) and re.search(r"(?:انا|أنا|انا)\s", t): g = "f"
    elif M_SELF.search(t): g = "m"
    else:
        r = uget(f"siraj:g:{uid}")
        if r in ("f", "m"): g = r
        else:
            n = _norm((user.get("first_name") or "").strip()).split(" ")[0] if user.get("first_name") else ""
            if n in {_norm(x) for x in F_NAMES} or n in T_F: g = "f"
            elif n in {_norm(x) for x in M_NAMES} or n in T_M: g = "m"
    if g:
        GENDER[uid] = g; uset(f"siraj:g:{uid}", g)
    return g

# ---------- moderation: delete swearing (groups only, silent) ----------
BAD = ["كس","كسمك","كسم","كسامك","كسختك","كسختها","كسها","منيوك","منيك","منيوكة","شرموط","شرموطة","شرموطه","عرص","عرصة","عرصه",
       "قحبة","قحبه","متناك","متناكة","نيك","نيكك","خول","زب","زبي","زبك","طيز","طيزك","ابن الشرموطة","ابن القحبة","يلعن ابوك","يلعن امك","يلعن دينك","يلعن ربك","كسمين","عاهرة","عاهره"]
BAD_EN = ["fuck","fucking","fucker","motherfucker","bitch","shit","dick","pussy","asshole","whore","slut"]
def _norm(t):
    t = re.sub(r"[\u064B-\u065F\u0670\u0640]", "", t)
    t = t.replace("أ","ا").replace("إ","ا").replace("آ","ا").replace("ى","ي")
    t = re.sub(r"(.)\1{2,}", r"\1\1", t)
    return t.lower()
_AR = r"\u0621-\u064A"
BAD_RE = re.compile(r"(?<![" + _AR + r"])(?:ي|يا)?(?:" + "|".join(re.escape(_norm(w)) for w in sorted(BAD, key=len, reverse=True)) + r")(?![" + _AR + r"])")
BAD_EN_RE = re.compile(r"(?<![a-z])(?:" + "|".join(BAD_EN) + r")(?![a-z])")
INSULT_RE = re.compile(r"(?<![" + _AR + r"])(?:يا\s*(?:كلب|كلبه|حمار|حماره|غبي|غبيه|حيوان|حقير|حقيره|تافه|وسخ|وسخه|واطي|واطيه|زباله|معتوه|اهبل|هبله)|ابن الكلب|ابن الحمار|بنت الكلب|اخرس|اخرسي)(?![" + _AR + r"])")
def is_profane(text):
    n = _norm(text)
    return bool(BAD_RE.search(n) or BAD_EN_RE.search(n) or INSULT_RE.search(n))

LINK_RE = re.compile(r"(?:https?://|www\.|t\.me/|telegram\.me/|(?<![\w.])[a-z0-9][a-z0-9-]*\.(?:com|net|org|me|io|ly|gg|tv|app|xyz|info|co|cc|link|site|online|store|fm|be|to)(?![a-z0-9]))", re.I)
AR_RE = re.compile(r"[\u0600-\u06FF]")
SPAM_EN = re.compile(r"\b(?:earn|earning|income|profit|payout|money|cash|dollars?|usdt|bitcoin|btc|crypto|invest\w*|forex|trading|hiring|vacanc\w*|job|jobs|work from home|part[- ]time|dm me|pm me|inbox me|text me|message me|contact me|whatsapp|onlyfans|nude|nudes|sexy|porn|xxx|adult|18\+|hookup|dating|girls|free gift|giveaway|click here|join now|promo)\b|[$£€]\s?\d|\d+\s?(?:usd|\$)", re.I)
JOIN_TS = {}
def spam_msg(m):
    t = m.get("text") or m.get("caption") or ""
    if not t.strip() or AR_RE.search(t): return False  # Arabic text is never treated as spam
    if not re.search(r"[A-Za-z]", t): return False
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

def notice(chat, uid, text):
    k = (chat, uid); now = time.time()
    if now - NOTICED.get(k, 0) < 45: return
    NOTICED[k] = now
    send(chat, text)

def moderate(m):
    chat = m["chat"]["id"]; uid = m.get("from", {}).get("id", 0)
    t = m.get("text") or m.get("caption") or ""
    if spam_msg(m) and spam_action(m): return True
    def delete():
        return bool(tg("deleteMessage", chat_id=chat, message_id=m["message_id"]).get("ok"))
    if t and is_profane(t):
        ok = delete()
        if addressed(m):
            notice(chat, uid, "اهدى")
            return True
        return ok  # swallow only if actually deleted (admin rights present)
    if is_forward(m):
        return delete()
    if has_link(m) and not video_to_bot(m):
        if delete():
            notice(chat, uid, "ممنوع الروابط")
            return True
    return False

JOINED = {}
INTRO = "السلام عليكم، أنا سراج. يرجى رفعي مشرفاً مع صلاحية حذف الرسائل حتى أعمل بشكل صحيح، وناديني باسمي متى احتجتم."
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

def on_message(m):
    chat = m["chat"]["id"]; mid = m["message_id"]
    if m.get("from", {}).get("is_bot"):  # anti-loop: ignore other bots, but still delete their spam
        if m["chat"]["type"] in ("group", "supergroup") and spam_msg(m): spam_action(m)
        return
    for nm_ in m.get("new_chat_members", []) or []: JOIN_TS[(chat, nm_.get("id"))] = time.time()
    if OWNER_ID and m.get("from", {}).get("id") == OWNER_ID and (_st := (m.get("text") or "").strip().lower().split("@")[0].strip()) and (_st in ("/stats", "stats/") or (_st == "stats" and m["chat"]["type"] == "private")):
        return send(chat, stats_text())
    if m["chat"]["type"] in ("group", "supergroup"):
        try: count_msg(m)
        except Exception as e: print("count err", e)
    if m["chat"]["type"] in ("group", "supergroup"):
        if any(u.get("id") == BOT_ID for u in m.get("new_chat_members", [])): return intro(chat)
        if moderate(m): return
    text = m.get("text") or m.get("caption") or ""
    if not text or not addressed(m): return
    if not allowed(chat, "msg", 300, 300): return  # anti-abuse ceiling only, never blocks normal chat
    q = strip_name(text)
    uid = m.get("from", {}).get("id", 0)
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
    ghint = {"f": "أنثى: خاطبها بصيغة المؤنث الغزاوية الكاملة بياء المخاطبة: إنتي، بدّكي، إلكي، عندكي، وعليكي، تعبانة، تسلميلي. ممنوع: تسلمي، وعليك، إنت، بدّك، إلك، عندك", "m": "ذكر: خاطبه بصيغة المذكر (إنتَ، بدَّك، تعبان)", "": "الجنس غير معروف: استعمل صيغة محايدة وتجنب ضمائر المذكر/المؤنث قدر الإمكان"}[g]
    who = ("[المتحدث: %s، %s]" % (nm, ghint)) if (first and nm) else ("[المتحدث: %s]" % ghint)
    urls = [u for u in URL_RE.findall(text) if any(s in u for s in VID_SITES)]
    if m["chat"]["type"] == "private":
        if q.startswith("/start"):
            welcome(chat)
        return
    if urls:
        if member_count(chat) > 20: return  # video downloads only in groups of 20 members or fewer
        return do_video(chat, urls[0], mid)
    if check_game(chat, q, mid): return
    if re.search(r"لعب|العاب|ألعاب|game", q, re.I): return game_menu(chat, mid)
    try: tg("sendChatAction", chat_id=chat, action="typing")  # show typing while the AI computes
    except Exception: pass
    if NEWS_RE.search(q):
        try:
            t = news_reply(q, ghint)
            t = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", "", t).strip()
            return human_send(chat, t, mid)
        except Exception as e: print("news err", repr(e))
    mm = re.search(r"(?:أغنية|اغنية|أغنيه|اغنيه|اغاني|أغاني|song|شغل|شغّل)\s*(.*)", q, re.I)
    if mm and mm.group(1).strip(): return do_song(chat, mm.group(1).strip(), mid)
    if re.search(r"قصة|قصه|حكاية|احكي", q):
        t = ai_reply(chat, "احكيلي قصة قصيرة مفيدة (حوالي 120 كلمة) بالعامية الغزاوية. " + q, who=who, uid=uid, fem=(g == "f"))
        return human_send(chat, finalize_reply(chat, uid, nm, t or random.choice(STORIES), first, place_ok), mid)
    if re.search(r"نكتة|نكته|ضحكني", q):
        t = ai_reply(chat, "احكيلي نكتة نظيفة وجديدة. " + q, who=who, uid=uid, fem=(g == "f"))
        return human_send(chat, finalize_reply(chat, uid, nm, t or random.choice(JOKES), first, place_ok), mid)
    t = ai_reply(chat, q or "مرحبا", who=who, uid=uid, fem=(g == "f")) if q else None
    human_send(chat, finalize_reply(chat, uid, nm, t or random.choice(FIXED_CHAT), first, place_ok), mid)

def handle(upd):
    try:
        if "message" in upd: on_message(upd["message"])
        elif "callback_query" in upd: on_callback(upd["callback_query"])
        elif "my_chat_member" in upd: on_member(upd["my_chat_member"])
    except Exception as e:
        print("handle err", repr(e))

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok siraj")
    def do_HEAD(self): self.send_response(200); self.end_headers()
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); body = self.rfile.read(n)
        ok = self.path == f"/hook/{SECRET}"
        self.send_response(200 if ok else 403); self.end_headers()
        if ok:
            try: threading.Thread(target=handle, args=(json.loads(body),), daemon=True).start()
            except Exception as e: print("bad body", e)

if __name__ == "__main__":
    me = tg("getMe")["result"]; BOT_USERNAME = me["username"]; BOT_ID = me["id"]
    host = os.environ.get("RENDER_EXTERNAL_URL")
    if host:
        print(tg("setWebhook", url=f"{host}/hook/{SECRET}", allowed_updates=["message", "callback_query", "my_chat_member"], drop_pending_updates=False))
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", 10000))), H).serve_forever()
