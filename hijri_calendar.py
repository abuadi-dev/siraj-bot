"""Civil Umm al-Qura dates for Siraj; never a local moon-sighting verdict."""
import re
import unicodedata
from datetime import date,datetime,timedelta
from zoneinfo import ZoneInfo
from hijridate import Gregorian, Hijri

ZONE = ZoneInfo('Asia/Hebron')
MONTHS = ('محرم', 'صفر', 'ربيع الأول', 'ربيع الآخر', 'جمادى الأولى', 'جمادى الآخرة', 'رجب', 'شعبان', 'رمضان', 'شوال', 'ذو القعدة', 'ذو الحجة')
GREG_MONTHS = ('يناير', 'فبراير', 'مارس', 'أبريل', 'مايو', 'يونيو', 'يوليو', 'أغسطس', 'سبتمبر', 'أكتوبر', 'نوفمبر', 'ديسمبر')
BASIS = 'حسب تقويم أم القرى.'
SIGHTING = 'الموعد الرسمي للصيام يتحدد برؤية الهلال وإعلان الجهة المختصة في بلدك.'
UNAVAILABLE = 'ما قدرت أتحقّق من هالتاريخ حسب تقويم أم القرى، وما بدي أخمّن.'


def normalize(text):
    text = ''.join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in text)
    text = re.sub(r'[\u064B-\u065F\u0670ـ]', '', text.lower())
    text = text.translate(str.maketrans('أإآٱىة', 'اااايه'))
    return re.sub(r'\s+', ' ', text).strip(' ،؟?!.,:')


MONTH_ALIASES = {normalize(n):i for i,n in enumerate(MONTHS,1)}
MONTH_ALIASES.update({'ربيع الثاني':4,'جمادي الثانيه':6,'ذي القعده':11,'ذي الحجه':12})
MONTH_PAT = '|'.join(sorted(MONTH_ALIASES,key=len,reverse=True))
TODAY = re.compile(r'(?:(?:شو|ايش|ما|كم|ماذا|كم تاريخنا|اعطيني) )?(?:هو )?(?:(?:التاريخ|تاريخ|تاريخنا|اليوم|الشهر|السنه|العام) ){0,3}(?:الهجري|هجري|بالهجري)(?: (?:اليوم|هسا|هلق|هلأ|الان|عندنا))?$|^(?:اليوم )?احنا كم (?:بالهجري|هجري)$')
RAMADAN = re.compile(r'(?:(?:كم|قديش|اديش) (?:يوم |شهر |اسبوع |من يوم )?(?:متبقي|تبقي|تبقى|باقي|ضل|ضايل|ضال|بضل|يتبقي|فاضل|بقي) (?:علي |على |ل |لحد |الي |ع )?ل?(?:شهر )?رمضان|(?:متي|امتي|ايمتي|اي يوم|اي تاريخ|في اي يوم) (?:(?:يبدا|ببدا|يجي|ببلش|بيبلش|رح يبدا|بيجي|بكون|يحل|موعد|اول يوم من) )?(?:اول |بدايه )?(?:شهر )?رمضان|(?:موعد|تاريخ|اول يوم من|بدايه) (?:بدايه )?(?:شهر )?رمضان|رمضان (?:امتي|ايمتي|متي|كم باقي عليه|كم متبقي له))(?: (?:القادم|الجاي|الكريم|المبارك|السنه|هالسنه|المقبل|\d{4}|هجري|ميلادي|هـ|ه)){0,4}(?: ?[هم])?$')
LENGTH = re.compile(rf'(?:(?:كم|قديش|اديش) (?:عدد )?(?:يوم|ايام) (?:في |ب)?(?:شهر )?(?P<a>{MONTH_PAT}|(?:هذا |هاد )?الشهر الهجري)|(?:شهر )?(?P<b>{MONTH_PAT}) (?:كم|قديش) (?:عدد )?(?:يوم|ايام)|(?:طول|عدد ايام) (?:شهر )?(?P<c>{MONTH_PAT}|الشهر الهجري))(?: (?P<year>\d{{4}})(?: ?[هم])?)?$')
CONVERT = re.compile(r'(?:حول |حوّل |كم يوافق |شو بوافق |ما يوافق |تاريخ )?(\d{1,4})[ /.-](\d{1,2})[ /.-](\d{1,4})(?: (هجري|ميلادي|هـ|م))?(?: (?:بال|لل|الى )(هجري|ميلادي))?$')
CALENDAR_INTENT = re.compile(r'(?:تاريخ|موعد|اول يوم من|بدايه|متي (?:يبدا|ببدا)|كم باقي (?:ل|علي )|كم متبقي (?:ل|علي )) ?(?:شهر |عيد )?(?:الهجري|هجري|رمضان|شعبان|رجب|شوال|محرم|العيد|الفطر|الاضحي|ذي الحجه)|(?:هجري|رمضان|شعبان|رجب|شوال|محرم|العيد|الحجه).{0,18}(?:كم باقي|كم متبقي|بيوافق|بوافق|متي يبدا)|(?:حول|تحويل).{0,24}(?:هجري|ميلادي)')


def local_today():
    return datetime.now(ZONE).date()


def civil(d):
    return f'{d.day} {GREG_MONTHS[d.month-1]} {d.year}'


def lunar(h):
    return f'{h.day} {MONTHS[h.month-1]} {h.year} هـ'


def month_in_civil_year(year, month):
    first = Gregorian(year,1,1).to_hijri()
    last = Gregorian(year,12,31).to_hijri()
    values = [Hijri(y,month,1) for y in range(first.year,last.year+1)]
    return [h for h in values if h.to_gregorian().year == year]


def route(question, today=None):
    """Return a deterministic calendar reply or None for noncalendar questions."""
    q = normalize(question)
    ramadan = RAMADAN.fullmatch(q)
    length = LENGTH.fullmatch(q)
    today_match = TODAY.fullmatch(q)
    convert = CONVERT.fullmatch(q)
    if not (ramadan or length or today_match or (convert and (convert[4] or convert[5]))):
        if CALENDAR_INTENT.search(q):
            return 'حتى ما أخمّن، حدّدلي التاريخ أو الشهر والسنة اللي بتسأل عنها، وإذا قصدك هجري ولا ميلادي.'
        return None
    try:
        if convert and (convert[4] or convert[5]):
            a,b,c = (int(convert[i]) for i in (1,2,3))
            y,m,d = (a,b,c) if a >= 1000 else (c,b,a)
            source = convert[4] or ('ميلادي' if convert[5]=='هجري' else 'هجري')
            if source in ('هجري','هـ'):
                h = Hijri(y,m,d); g = h.to_gregorian()
            else:
                g = Gregorian(y,m,d); h = g.to_hijri()
            return f'{lunar(h)} يوافق {civil(g)}. {BASIS}'
        today = today if today is not None else local_today()
        now = Gregorian.fromdate(today).to_hijri()
        if today_match:
            return f'اليوم {lunar(now)}، الموافق {civil(today)}. {BASIS} التاريخ حسب توقيت فلسطين.'
        if length:
            key = length['a'] or length['b'] or length['c']
            month = MONTH_ALIASES.get(key,now.month)
            year = int(length['year']) if length['year'] else now.year
            variants = month_in_civil_year(year,month) if year >= 1900 else [Hijri(year,month,1)]
            if not variants: return UNAVAILABLE
            return '\n'.join(f'شهر {MONTHS[month-1]} {h.year} هـ عدد أيامه {h.month_length()} حسب تقويم أم القرى.' for h in variants)
        y = re.search(r'(?<!\d)\d{4}(?!\d)',q)
        if y:
            year = int(y[0]); targets = month_in_civil_year(year,9) if year >= 1900 else [Hijri(year,9,1)]
        elif now.month==9 and not re.search(r'القادم|الجاي|المقبل',q):
            return f'إحنا برمضان حسب تقويم أم القرى: اليوم {lunar(now)}. {SIGHTING}'
        else: targets = [Hijri(now.year + (now.month>=9),9,1)]
        if not targets: return UNAVAILABLE
        lines = []
        count = bool(re.search(r'^(?:كم|قديش|اديش)|كم باقي|كم متبقي',q))
        for h in targets:
            start = h.to_gregorian()
            days = (start-today).days
            if count and days>0: prefix = f'باقي {days} يوم تقريبًا على أول يوم من رمضان {h.year} هـ، المتوقع '
            elif days==0: prefix = 'أول يوم من رمضان اليوم، '
            elif count and days<0: prefix = f'رمضان {h.year} هـ بدأ قبل {abs(days)} يوم، بتاريخ '
            else: prefix = f'أول يوم من رمضان {h.year} هـ حسب تقويم أم القرى: '
            lines.append(prefix+civil(start)+'.')
        attribution = '' if any('تقويم أم القرى' in line for line in lines) else BASIS+' '
        return '\n'.join(lines)+' '+attribution+SIGHTING
    except (OverflowError,ValueError):
        return UNAVAILABLE


def context(today=None):
    """Current verified calendar fields, safe as context for calendar concepts."""
    try:
        d = today if today is not None else local_today()
        h = Gregorian.fromdate(d).to_hijri()
        r = Hijri(h.year+(h.month>9),9,1).to_gregorian()
        return f'بيانات تقويم أم القرى المحسوبة بتوقيت فلسطين: اليوم {civil(d)} يوافق {lunar(h)}؛ طول الشهر الحالي {h.month_length()} يوم؛ بداية رمضان لهذه الدورة {civil(r)}. لا تخمّن تواريخ أخرى، والأشهر الدينية محليًا حسب رؤية الهلال.'
    except (OverflowError,ValueError):
        return 'لا توجد بيانات تقويم هجري موثقة لهذا اليوم؛ لا تخمّن تاريخًا.'


WEEKDAYS = ('الاثنين','الثلاثاء','الأربعاء','الخميس','الجمعة','السبت','الأحد')
_DAY_KEYS = {normalize(v): i for i,v in enumerate(WEEKDAYS)}
_DAY_KEYS.update({v:i for i,v in enumerate(('monday','tuesday','wednesday','thursday','friday','saturday','sunday'))})
_DAY_KEYS.update({'اتنين':0,'اثنين':0,'تلاتا':1,'اربعاء':2,'جمعه':4,'سبت':5,'احد':6})
_GREG_KEYS = {normalize(v): i for i,v in enumerate(GREG_MONTHS,1)}
_GREG_KEYS.update({v:i for i,v in enumerate(('كانون الثاني','شباط','اذار','نيسان','ايار','حزيران','تموز','اب','ايلول','تشرين الاول','تشرين الثاني','كانون الاول'),1)})
_DAY_TOKEN = '|'.join(sorted(_DAY_KEYS,key=len,reverse=True))
_MONTH_TOKEN = '|'.join(sorted(_GREG_KEYS,key=len,reverse=True))
_COUNT_PREFIX = r'(?:(?:كم|قديش|اديش) (?:يوم )?(?:يوم |اسبوع )?(?:باقي|متبقي|ضايل|ضال|ضل|فاضل|بقي)|(?:كم|قديش|اديش) يوم(?= ل)|بعد كم يوم|how many days (?:left )?until|(?:متي|امتي|ايمتي) (?:(?:بيجي|بيصادف|رح يكون) )?)'
_COUNT = re.compile(rf'{_COUNT_PREFIX} ?(?:(?:علي|ع|ل|الي|لحد|ليوم|يوم) )*(?P<target>.+)')
_REL = {'اليوم':0,'هسا':0,'today':0,'بكرا':1,'بكره':1,'غدا':1,'غد':1,'tomorrow':1,'امبارح':-1,'مبارح':-1,'البارحه':-1,'امس':-1,'yesterday':-1,'بعد بكره':2,'بعد بكرا':2,'بعد غد':2,'اول امبارح':-2,'اول مبارح':-2,'اول امس':-2}
_REL_WORD = '|'.join(sorted(_REL,key=len,reverse=True))
_DATE_QUERY = re.compile(rf'(?:(?:كم|قديش|شو|ايش|ما|ما هو|اي) )?(?:هو )?(?:التاريخ|تاريخ(?:نا)?|تاريخ يوم|يوم|اليوم)? ?(?P<rel>{_REL_WORD})?(?: (?:بالميلادي|ميلادي|بالهجري|هجري|بالضبط|احنا))?$')
_N_WORD = {'واحد':1,'يومين':2,'اثنين':2,'اتنين':2,'ثلاث':3,'ثلاثه':3,'تلات':3,'تلاته':3,'اربع':4,'اربعه':4,'خمس':5,'خمسه':5,'ست':6,'سته':6,'سبع':7,'سبعه':7,'ثمانيه':8,'تسعه':9,'عشره':10}
_SHIFT = re.compile(r'(?:(?:شو|ايش|ما|كم) (?:رح يكون )?(?:التاريخ|تاريخ|اليوم) |(?:التاريخ|تاريخ|اي يوم) )?(?P<sign>بعد|قبل|من) (?:(?P<n>\d{1,4}|واحد|اثنين|اتنين|ثلاث|ثلاثه|تلات|تلاته|اربع|اربعه|خمس|خمسه|ست|سته|سبع|سبعه|ثمانيه|تسعه|عشره) (?P<unit>يوم|ايام|اسبوع|اسابيع|شهر|اشهر|شهور)|(?P<two>يومين|اسبوعين|شهرين))(?: (?:من اليوم|من هسه|شو التاريخ|اي يوم|بالميلادي|بالهجري))?$')
_EID = {'العيد':None,'عيد':None,'عيد الفطر':(10,1,'عيد الفطر'),'الفطر':(10,1,'عيد الفطر'),'عيد الاضحي':(12,10,'عيد الأضحى'),'الاضحي':(12,10,'عيد الأضحى')}


def _days_label(n):
    return 'اليوم' if n==0 else 'بكرا' if n==1 else 'بعد يومين' if n==2 else f'بعد {n} أيام' if 3<=n<=10 else f'بعد {n} يوم'


def _full_date(d, mode='both'):
    greg = f'{WEEKDAYS[d.weekday()]} {civil(d)}'
    if mode=='gregorian': return f'{greg}، حسب توقيت فلسطين.'
    try: lunar_date = lunar(Gregorian.fromdate(d).to_hijri())
    except OverflowError:
        return UNAVAILABLE if mode=='hijri' else f'{greg}، حسب توقيت فلسطين. ما قدرت أحوّله للهجري حسب تقويم أم القرى.'
    if mode=='hijri': return f'{lunar_date}، حسب تقويم أم القرى وتوقيت فلسطين.'
    return f'{greg}، الموافق {lunar_date} حسب تقويم أم القرى. التوقيت: فلسطين.'


def _date_mode(q):
    if re.search(r'(?:^| )(?:بالميلادي|ميلادي)$',q): return 'gregorian'
    if re.search(r'(?:^| )(?:بالهجري|هجري)$',q): return 'hijri'
    return 'both'


def _eid_answer(key,d):
    try:
        current = Gregorian.fromdate(d).to_hijri()
        holidays = (_EID['عيد الفطر'],_EID['عيد الاضحي']) if _EID[key] is None else (_EID[key],)
        candidates = [(Hijri(y,m,day).to_gregorian(), label) for y in (current.year,current.year+1) for m,day,label in holidays]
        target,label = min((target,label) for target,label in candidates if target>=d)
        lead = 'إذا قصدك أقرب عيد، ' if _EID[key] is None else ''
        return f'{lead}{label} متوقّع {_days_label((target-d).days)}، يوم {WEEKDAYS[target.weekday()]} {civil(target)}. {BASIS} الموعد الرسمي حسب رؤية الهلال وإعلان بلدك.'
    except (OverflowError,ValueError): return UNAVAILABLE


def computed_date_route(question,today=None):
    q = normalize(question)
    if not q: return None
    d = today if today is not None else local_today()
    # Strip only a leading generic polite prompt, not arbitrary words from the question.
    q = re.sub(r'^(?:ممكن |لو سمحت |يا ريت )+', '', q)
    if q in ('what is today\'s date','what is the date today','what\'s today\'s date','what date is it','what day is it today'):
        return 'اليوم '+_full_date(d)
    # Delegate well-defined calendar operations before interpreting a generic countdown.
    hijri_answer = route(q,d)
    if hijri_answer and not hijri_answer.startswith('حتى ما أخمّن'): return hijri_answer
    year_length = re.fullmatch(r'(?:(?:كم|قديش) (?:يوم في|عدد ايام|طول)|طول|عدد ايام) (?:السنه|سنه|العام) (?:الهجريه|هجريه|الهجري)(?: (\d{4})(?: ه)?)?',q)
    if year_length:
        try:
            y = int(year_length[1]) if year_length[1] else Gregorian.fromdate(d).to_hijri().year
            return f'السنة الهجرية {y} هـ فيها {sum(Hijri(y,m,1).month_length() for m in range(1,13))} يوم حسب تقويم أم القرى.'
        except (OverflowError,ValueError): return UNAVAILABLE
    relative = _DATE_QUERY.fullmatch(q)
    if relative and (relative['rel'] or re.search(r'تاريخ|التاريخ|اليوم',q)):
        rel = relative['rel'] or 'اليوم'
        # A bare ordinary "today" isn't a question unless it comes with date wording.
        if q in _REL and q not in ('today','اليوم'): return None
        day = d + timedelta(days=_REL[rel])
        return ('اليوم ' if _REL[rel]==0 else '') + _full_date(day,_date_mode(q))
    shift = _SHIFT.fullmatch(q)
    if shift:
        from calendar import monthrange
        raw = shift['n']
        n = (int(raw) if raw.isdigit() else _N_WORD[raw]) if raw else 2
        unit = shift['unit'] or shift['two']
        if shift['sign'] in ('قبل','من'): n = -n
        try:
            if unit.startswith(('شهر','اشهر','شهور')):
                target_n = (d.year*12+d.month-1)+n
                y,m0 = divmod(target_n,12); m=m0+1
                target = d.replace(year=y,month=m,day=min(d.day,monthrange(y,m)[1]))
            else:
                target = d + timedelta(days=n*(7 if unit.startswith(('اسبوع','اسابيع')) else 1))
            return f'التاريخ بيطلع {_full_date(target,_date_mode(q))}'
        except (OverflowError,ValueError): return UNAVAILABLE
    count = _COUNT.fullmatch(q)
    if count:
        target = count['target'].strip()
        if target.startswith('لل'): target = 'ال' + target[2:]
        elif target.startswith('ل'): target = target[1:]
        if target in _EID: return _eid_answer(target,d)
        if target.startswith('رمضان'):
            return route('كم باقي ل'+target,d) or UNAVAILABLE
        day = re.fullmatch(rf'(?P<day>{_DAY_TOKEN})(?: (?P<next>القادم|الجاي|next|المقبل))?',target)
        if day:
            offset = (_DAY_KEYS[day['day']]-d.weekday())%7
            if offset==0 and day['next']: offset=7
            out = d+timedelta(days=offset)
            return f'{WEEKDAYS[out.weekday()]} {_days_label(offset)}، {civil(out)}، حسب توقيت فلسطين.'
        fixed = re.fullmatch(rf'(?P<day>\d{{1,2}}) (?P<month>{_MONTH_TOKEN})(?: (?P<year>\d{{4}}))?',target)
        if fixed:
            try:
                out=date(int(fixed['year']) if fixed['year'] else d.year,_GREG_KEYS[fixed['month']],int(fixed['day']))
                if not fixed['year'] and out<d: out=out.replace(year=d.year+1)
            except ValueError: return UNAVAILABLE
            elapsed=(out-d).days
            return (f'كان قبل {abs(elapsed)} يوم، ' if elapsed<0 else f'{_days_label(elapsed)}، ') + f'{WEEKDAYS[out.weekday()]} {civil(out)}، حسب توقيت فلسطين.'
        if re.match(r'^(?:عيد|رأس السنه|راس السنه|اجازه|العطله)',target):
            return 'أي عيد أو مناسبة تقصد، وفي أي بلد؟ من غير هالمعلومة ما بقدر أحدد التاريخ بدقّة.'
        if re.match(r'^(?:كم|قديش|اديش) يوم (?:باقي|متبقي|ضايل)|^بعد كم يوم|^how many days',q):
            return 'لأي يوم أو موعد تحديدًا؟ إذا عطيتني تاريخ واضح، بحسبلك كم باقي من اليوم.'
    # Never invent a date when the question looks like a calendar calculation but lacks a supported target.
    if hijri_answer: return hijri_answer
    if re.match(r'^(?:كم|قديش|اديش|شو|ايش|ما) (?:هو )?(?:تاريخ|التاريخ|يوم اليوم)|^متي (?:عيد|رمضان)|^(?:بعد|قبل) \d+ (?:يوم|ايام|اسبوع|اسابيع|شهر)',q):
        return 'ما قدرت أحدد التاريخ المطلوب. وضّحلي اليوم أو المناسبة والسنة عشان أحسبه بدون تخمين.'
    return None
