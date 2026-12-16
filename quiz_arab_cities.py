"""City/country mappings adapted from GeoNames cities15000 (CC BY 4.0).
https://www.geonames.org/export/ and https://download.geonames.org/export/dump/cities15000.zip
Arabic names and difficulty are editorial. GeoNames ID and ISO codes enable independent audit.
"""
COUNTRIES = {
    'DZ':'الجزائر','MA':'المغرب','LY':'ليبيا','TN':'تونس','EG':'مصر','PS':'فلسطين',
    'JO':'الأردن','LB':'لبنان','SY':'سوريا','IQ':'العراق','SA':'السعودية','AE':'الإمارات',
    'OM':'عُمان','QA':'قطر','KW':'الكويت','BH':'البحرين','YE':'اليمن','SD':'السودان',
    'MR':'موريتانيا','SO':'الصومال','DJ':'جيبوتي','KM':'جزر القمر',
}

CITY_ROWS = '''
DZ|E|وهران|2485926
DZ|E|قسنطينة|2501152
DZ|M|عنابة|2506999
DZ|M|سطيف|2481700
DZ|M|بسكرة|2503826
MA|E|الدار البيضاء|2553604
MA|E|مراكش|2542997
MA|M|فاس|2548885
MA|M|طنجة|2530335
MA|M|أكادير|2561668
LY|E|بنغازي|88319
LY|M|مصراتة|2214846
LY|M|طبرق|81302
LY|M|سبها|2212775
LY|M|أجدابيا|89113
TN|M|صفاقس|2467454
TN|M|سوسة|2464915
TN|M|القيروان|2473449
TN|M|بنزرت|2472706
EG|E|الإسكندرية|361058
EG|E|الجيزة|360995
EG|M|بورسعيد|358619
EG|M|طنطا|347497
EG|M|المنصورة|360761
PS|E|غزة|281133
PS|E|نابلس|282615
PS|M|خان يونس|281124
PS|M|الخليل|285066
PS|M|طولكرم|281577
JO|E|عمّان|250441
JO|M|الزرقاء|250090
JO|M|إربد|248946
JO|M|السلط|250258
LB|E|بيروت|276781
LB|M|صيدا|268064
LB|M|صور|267008
LB|M|زحلة|266045
SY|E|دمشق|170654
SY|E|حلب|170063
SY|M|حمص|169577
SY|M|اللاذقية|173576
IQ|E|بغداد|98182
IQ|M|الموصل|99072
IQ|M|البصرة|99532
IQ|M|أربيل|95446
SA|E|مكة المكرمة|104515
SA|E|المدينة المنورة|109223
SA|E|جدّة|105343
SA|M|الدمام|110336
SA|M|أبها|110690
AE|E|دبي|292223
AE|E|أبوظبي|292968
AE|M|الشارقة|292672
AE|M|رأس الخيمة|291074
OM|E|مسقط|287286
OM|M|صلالة|286621
OM|M|صحار|286282
QA|E|الدوحة|290030
QA|M|الريان|289888
KW|E|مدينة الكويت|285787
KW|M|الأحمدي|285839
BH|E|المنامة|290340
BH|M|المحرّق|290332
YE|E|صنعاء|71137
YE|M|عدن|415189
YE|M|تعز|70225
SD|E|الخرطوم|379252
SD|M|أم درمان|365137
SD|M|بورتسودان|377039
MR|E|نواكشوط|2377450
MR|M|نواذيبو|2377457
SO|E|مقديشو|53654
SO|M|كسمايو|55671
DJ|M|تاجورة|220782
KM|M|موروني|921772
'''

ARAB_CITIES = tuple(tuple(line.split('|')) for line in CITY_ROWS.strip().splitlines())

# Direct questions from other packs that ask where a non-Arab city is or ask
# for the name of such a city. Do not use a blanket place-name filter: older
# world-capital, history and other geography questions remain in their packs.
NON_ARAB_CITY_PROMPTS = frozenset((
    'أي دولة بتقع فيها مدينة إسطنبول؟',
    'في أي مدينة يقع مبنى الإمبراطورية؟',
))


def city_prompt(city):
    place = city if city.startswith('مدينة ') else f'مدينة {city}'
    return f'في أي بلد تقع {place}؟'
