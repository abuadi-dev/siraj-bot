"""A deterministic 1,000-question addition; no network or model calls at runtime."""
from hashlib import blake2s
from random import Random
from quiz_geo_data import CAPITALS
from quiz_arab_cities import ARAB_CITIES, COUNTRIES, city_prompt
from quiz_medicine import MEDICINE
from quiz_topic_facts import FACTS, LEGACY_PACK_TOPUPS


def _rand(label):
    return Random(int.from_bytes(blake2s(label.encode(), digest_size=8).digest(), 'big'))


def _row(topic, prompt, answer, distractors, note=None):
    question = prompt.rstrip('؟') + '؟'
    answer = str(answer)
    choices = [answer, *(str(value) for value in distractors)]
    _rand(question).shuffle(choices)
    return topic, (question, choices, choices.index(answer)), note or f'الإجابة: {answer}.'


def _number(topic, prompt, answer, note):
    offsets = [i for i in range(-6, 7) if i and answer + i >= 0]
    return _row(topic, prompt, answer, [answer+i for i in _rand(prompt).sample(offsets, 3)], note)


def _facts():
    for topic, block in FACTS.items():
        rows = [line.split('|') for line in block.strip().splitlines()]
        options = [r[1] for r in rows]
        for question, answer in rows:
            wrong = _rand(question).sample([x for x in options if x != answer], 3)
            yield _row(topic, question, answer, wrong)
    for topic, block in {'طب': MEDICINE, **LEGACY_PACK_TOPUPS}.items():
        for line in block.strip().splitlines():
            question, answer, *wrong = line.split('|')
            yield _row(topic, question, answer, wrong)


def _places():
    cap_names = [city for city, _, _ in CAPITALS]
    countries = sorted(COUNTRIES.values())
    for city, country, _ in CAPITALS:
        q = f'أي مدينة هي عاصمة {country}'
        yield _row('جغرافيا', q, city, _rand(q).sample([x for x in cap_names if x != city], 3),
                   f'{city} هي عاصمة {country}.')
    for cc, _, city, _ in ARAB_CITIES:
        country = COUNTRIES[cc]
        q = city_prompt(city)
        yield _row('مدن', q, country, _rand(q).sample([x for x in countries if x != country], 3),
                   f'{city} تقع في {country}.')


def _arithmetic():
    for i in range(17):
        a, b = i + 14, i % 7 + 3
        yield _number('رياضيات', f'ما ناتج {a} + {b}', a+b, f'{a} + {b} = {a+b}.')
        yield _number('رياضيات', f'اطرح {b} من {a+21}؛ كم يبقى', a+21-b, f'{a+21} − {b} = {a+21-b}.')
        x, y = i // 5 + 3, i % 5 + 8
        yield _number('رياضيات', f'ما حاصل ضرب {x} في {y}', x*y, f'{x} × {y} = {x*y}.')
        yield _number('رياضيات', f'كم يساوي {y*(x+9)} ÷ {y}', x+9, f'{y} × {x+9} = {y*(x+9)}.')
        p, unit = (i%5+1)*10, (i//5+2)*10
        yield _number('رياضيات', f'كم يساوي {p}٪ من العدد {unit}', p*unit//100, f'{p} × {unit} ÷ 100 = {p*unit//100}.')
        yield _number('رياضيات', f'ما باقي قسمة {i*7+23} على 9', (i*7+23)%9, f'{i*7+23} = 9 × {(i*7+23)//9} + {(i*7+23)%9}.')


def _ages():
    for i in range(20):
        a, b = i+8, i%6+2
        yield _number('عمر', f'عمر نور اليوم {a} سنة. كم يصير عمرها بعد {b} سنوات', a+b, f'{a} + {b} = {a+b} سنة.')
        yield _number('عمر', f'عمر سامر {a+5} سنة الآن. كم كان عمره قبل {b} سنوات', a+5-b, f'{a+5} − {b} = {a+5-b} سنة.')
        yield _number('عمر', f'عمر ليلى {a+6} سنة وأخوها أصغر منها بـ{b} سنوات. كم عمره', a+6-b, f'{a+6} − {b} = {a+6-b} سنة.')
        yield _number('عمر', f'مجموع عمري أخوين {2*a+b} سنة والفرق بينهما {b} سنوات. كم عمر الأصغر', a, f'({2*a+b} − {b}) ÷ 2 = {a} سنة.')
        y = 1994+i
        yield _number('عمر', f'وُلد شخص في سنة {y}. كم يبلغ في عيد ميلاده من سنة {y+24+i%5}', 24+i%5, f'{y+24+i%5} − {y} = {24+i%5} سنة.')


def _scenarios():
    for i in range(15):
        a, b, c = i+3, 2+i%4, 1+i%3
        n, m = 10+i, 5+i%5
        for topic, q, answer, why in (
            ('سيارات', f'كم إطاراً على الأرض تحت {a} سيارات، لكل سيارة 4 إطارات', 4*a, f'{a} × 4 = {4*a} إطاراً.'),
            ('سيارات', f'سيارة قطعت {n*b} كم في {b} ساعات بسرعة ثابتة؛ كم كم/ساعة', n, f'{n*b} ÷ {b} = {n} كم/ساعة.'),
            ('سيارات', f'في الخزان {n+10} لتراً واستُهلك {m} لترات؛ كم لتراً بقي', n+10-m, f'{n+10} − {m} = {n+10-m} لتراً.'),
            ('سيارات', f'بدأ عداد الرحلة من الصفر. قطعت السيارة {n+17} كم ثم {m} كم. ماذا يقرأ العداد بالكيلومتر', n+17+m, f'{n+17} + {m} = {n+17+m} كم.'),
            ('سيارات', f'كل موقف يتسع لسيارة. هناك {n+9} موقفاً شاغلاً؛ كم يبقى بعد وصول {a} سيارات', n+9-a, f'{n+9} − {a} = {n+9-a} موقفاً.'),
            ('منازل', f'غرفة مستطيلة طولها {a} أمتار وعرضها {b} أمتار؛ ما مساحتها بالمتر المربع', a*b, f'{a} × {b} = {a*b} م².'),
            ('منازل', f'نحتاج {a} بلاطات في كل صف و{b} صفوف. كم بلاطة نحتاج', a*b, f'{a} × {b} = {a*b} بلاطة.'),
            ('منازل', f'درج منزل فيه مجموعتان: الأولى {n} درجات والثانية {m} درجات. كم درجة بالمجموع', n+m, f'{n} + {m} = {n+m} درجة.'),
            ('منازل', f'خزان بيت سعته {n*10} لتراً وفيه {m*10} لتراً؛ كم لتراً ينقص ليمتلئ', 10*(n-m), f'{n*10} − {m*10} = {10*(n-m)} لتراً.'),
            ('منازل', f'تريد تغطية جدار مساحته {n+10} م²، منه باب مساحته {c} م². كم م² يبقى للطلاء', n+10-c, f'{n+10} − {c} = {n+10-c} م².'),
            ('أشياء', f'في كل علبة {a} أقلام. كم قلماً في {b} علب', a*b, f'{a} × {b} = {a*b} قلماً.'),
            ('أشياء', f'مسطرة مرقمة بالسنتيمتر؛ يبدأ الخيط عند {c} وينتهي عند {n}. ما طوله', n-c, f'{n} − {c} = {n-c} سم.'),
            ('أشياء', f'ملف فيه {n} مشبكاً وأضفت إليه {m} مشابك. كم مشبكاً فيه الآن', n+m, f'{n} + {m} = {n+m} مشبكاً.'),
            ('أشياء', f'كم مجموعة كاملة من {b} بطاقات نصنع من {b*a} بطاقة', a, f'{b*a} ÷ {b} = {a} مجموعات.'),
            ('أشياء', f'من {n} ظرفاً ورقياً استُخدم {m}. كم ظرفاً غير مستخدم', n-m, f'{n} − {m} = {n-m} أظرف.'),
            ('جماد', f'صف من {a} أحجار، كتلة كل حجر {b} كغ. كم كغ كتلة الصف', a*b, f'{a} × {b} = {a*b} كغ.'),
            ('جماد', f'معك {n} قطعة خشب و{m} قطع معدن. كم قطعة جماد عندك', n+m, f'{n} + {m} = {n+m} قطعة.'),
            ('جماد', f'لوح زجاج طوله {n} سم. فُصل منه طرف طوله {c} سم. كم سم بقي', n-c, f'{n} − {c} = {n-c} سم.'),
            ('جماد', f'ذابت {m} من أصل {n} مكعبات ثلج. كم مكعباً بقي صلباً', n-m, f'{n} − {m} = {n-m} مكعبات.'),
            ('جماد', f'كم علبة نحتاج لحفظ {a*b} حصاة، إذا وضعت {b} في كل علبة', a, f'{a*b} ÷ {b} = {a} علب.'),
            ('حياة', f'دفعت {n+10} وحدة نقدية لشيء ثمنه {m} وحدات. كم الباقي', n+10-m, f'{n+10} − {m} = {n+10-m} وحدة.'),
            ('حياة', f'لديك موعد الساعة 8:{n:02d}. وصلت قبله بـ{c} دقائق. ما رقم الدقائق عند وصولك', n-c, f'وقت الوصول 8:{n-c:02d}.'),
            ('حياة', f'في قائمة اليوم {n} مهمة، أتممت {m}. كم مهمة بقيت', n-m, f'{n} − {m} = {n-m} مهام.'),
            ('حياة', f'قطعت مشياً {a*b} كم في {b} أيام بالتساوي. كم كم مشيت في اليوم', a, f'{a*b} ÷ {b} = {a} كم.'),
            ('حياة', f'رحلة مدتها {n} دقيقة وتأخرت انطلاقتها {m} دقائق. كم دقيقة من الموعد الأصلي إلى الوصول', n+m, f'{n} + {m} = {n+m} دقيقة.'),
        ):
            yield _number(topic, q, answer, why)


TOPIC_QUESTIONS = (*_facts(), *_places(), *_arithmetic(), *_ages(), *_scenarios())


def _map_practice():
    # The coordinate frame is defined in each prompt. Answers follow from signs,
    # not a geocoding service or assumptions about how a particular map is drawn.
    dirs = (('شمالاً','الجنوب'), ('شرقاً','الغرب'), ('جنوباً','الشمال'), ('غرباً','الشرق'))
    cardinals = [x[1] for x in dirs]
    diagonals = [('شمالاً','شرقاً','الشمال الشرقي'),('شمالاً','غرباً','الشمال الغربي'),
                 ('جنوباً','شرقاً','الجنوب الشرقي'),('جنوباً','غرباً','الجنوب الغربي')]
    for i in range(12):
        direction, reverse = dirs[i % 4]
        q = f'على مخطط، تحرّك شخص {i+2} مربعات {direction}. في أي جهة يرجع إلى نقطة البداية بالطريق نفسه'
        yield _row('جغرافيا',q,reverse,[c for c in cardinals if c!=reverse],f'اتجاه الرجوع هو {reverse}.')
        ns, ew, answer = diagonals[i % 4]
        q = f'تحرّك الرحّالة {i+1} كم {ns} ثم {i+2} كم {ew}. في أي جهة تقع نهايته بالنسبة إلى بدايته'
        yield _row('جغرافيا',q,answer,[d[2] for d in diagonals if d[2]!=answer],f'يجمع الموقع الاتجاهين، فهو في {answer}.')


FOLLOWUP_QUESTIONS = tuple(_map_practice())
