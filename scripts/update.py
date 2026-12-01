#!/usr/bin/env python3
"""Builds data.json for Thames Fishing.

Sources (both free, CC BY 4.0):
  * Open-Meteo weather (ECMWF) and marine forecasts  https://open-meteo.com
  * LINZ tide predictions for Auckland, converted to Thames with the LINZ
    secondary-port table (Thames: HW -17 min, LW -10 min, range ratio 1.14)
The app keeps its built-in data as an offline fallback, so if anything here
fails the script exits without touching data.json.
"""
import json, math, os, re, sys, time, statistics, urllib.request
import datetime as dt
from zoneinfo import ZoneInfo
import ephem

NZ = ZoneInfo('Pacific/Auckland')
UTC = dt.timezone.utc
HERE = os.path.dirname(os.path.abspath(__file__))
SP = json.load(open(os.path.join(HERE, 'spots.json'), encoding='utf-8'))
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, '..', 'data.json')
UA = {'User-Agent': 'thames-fishing-updater (github.com/Makersmark98/thames-fishing)'}
DIAG = {}

# ---------------------------------------------------------------- fetching
def get(url, key, tries=3):
    mock = os.environ.get('MOCK_DIR')
    if mock:
        p = os.path.join(mock, key)
        if not os.path.exists(p):
            raise IOError('no mock ' + key)
        return open(p, 'rb').read()
    err = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except Exception as e:  # noqa
            err = e
            time.sleep(4 * (i + 1))
    raise err

# Wind zones (offshore points, so the model cell is sea, not land)
WZ = [('W0', -37.05, 175.42, 0), ('W1', -36.88, 175.33, 0), ('W2', -36.62, 175.36, 0),
      ('E3', -36.47, 175.62, 1), ('E4', -36.66, 175.90, 1), ('E5', -36.93, 175.94, 1),
      ('E6', -37.13, 175.97, 1), ('E7', -37.31, 176.00, 1), ('T', -37.14, 175.54, 0)]
# Marine points (east coast swell; Firth for sea level and water temperature)
MZ = [('M3', -36.45, 175.72), ('M4', -36.66, 176.00), ('M5', -36.93, 176.03),
      ('M6', -37.13, 176.06), ('M7', -37.31, 176.06), ('MF', -36.98, 175.40), ('MG', -36.85, 175.32)]

def series(js, n):
    if isinstance(js, dict):
        js = [js]
    if len(js) != n:
        raise ValueError('expected %d locations, got %d' % (n, len(js)))
    out = []
    for loc in js:
        h = loc['hourly']
        out.append({k: v for k, v in h.items()})
    return out

def load_weather():
    lat = ','.join(str(z[1]) for z in WZ); lon = ','.join(str(z[2]) for z in WZ)
    base = ('https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s'
            '&hourly=wind_speed_10m,wind_direction_10m,wind_gusts_10m,temperature_2m,precipitation,cloud_cover,pressure_msl'
            '&wind_speed_unit=kn&timezone=Pacific%%2FAuckland&past_days=2&forecast_days=7') % (lat, lon)
    for m in ('&models=ecmwf_ifs', ''):
        try:
            js = json.loads(get(base + m, 'forecast%s.json' % ('_ecmwf' if m else '')))
            s = series(js, len(WZ))
            if sum(v is not None for v in s[0]['wind_speed_10m']) > 24 * 6:
                DIAG['weather'] = 'ECMWF IFS' if m else 'Open-Meteo best match'
                return s
        except Exception as e:  # noqa
            DIAG['weather_err' + m] = str(e)[:200]
    raise SystemExit('weather fetch failed')

def load_marine():
    lat = ','.join(str(z[1]) for z in MZ); lon = ','.join(str(z[2]) for z in MZ)
    url = ('https://marine-api.open-meteo.com/v1/marine?latitude=%s&longitude=%s'
           '&hourly=wave_height,wave_direction,wave_period,swell_wave_height,swell_wave_direction,swell_wave_period,'
           'sea_level_height_msl,sea_surface_temperature&timezone=Pacific%%2FAuckland&past_days=1&forecast_days=7') % (lat, lon)
    try:
        return series(json.loads(get(url, 'marine.json')), len(MZ))
    except Exception as e:  # noqa
        DIAG['marine_err'] = str(e)[:200]
        return None

# ---------------------------------------------------------------- time helpers
NOW = dt.datetime.now(NZ)
if os.environ.get('FAKE_NOW'):
    NOW = dt.datetime.fromisoformat(os.environ['FAKE_NOW']).replace(tzinfo=NZ)
D0 = NOW.date()
DATES = [D0 + dt.timedelta(days=i) for i in range(5)]
WD = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
WDF = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

def t12(h, m=0, quarter=False):
    if quarter:
        tot = int(round((h * 60 + m) / 15.0) * 15); h, m = divmod(tot, 60)
    h %= 24
    return '%d%s%s' % ((h + 11) % 12 + 1, (':%02d' % m) if m else '', 'am' if h < 12 else 'pm')

def t12d(x):  # x = local datetime
    return t12(x.hour, x.minute)

def hrs(x):  # wall-clock hours since D0 midnight
    return (x.date() - D0).days * 24 + x.hour + x.minute / 60.0

# ---------------------------------------------------------------- weather access
W = load_weather()
M = load_marine()
WI = {z[0]: i for i, z in enumerate(WZ)}
MI = {z[0]: i for i, z in enumerate(MZ)}
TIDX = {t: i for i, t in enumerate(W[0]['time'])}
MIDX = {t: i for i, t in enumerate(M[0]['time'])} if M else {}

def key(d, h):
    return '%sT%02d:00' % (d.isoformat(), h)

def wv(z, var, d, h):
    i = TIDX.get(key(d, h))
    if i is None:
        return None
    return W[WI[z]][var][i]

def mv(z, var, d, h):
    if not M:
        return None
    i = MIDX.get(key(d, h))
    if i is None:
        return None
    v = M[MI[z]].get(var)
    return None if v is None else v[i]

def vals(f, hs):
    return [v for v in (f(h) for h in hs) if v is not None]

def mean(a, dflt=0.0):
    return sum(a) / len(a) if a else dflt

def vdir(sp, dr):
    x = sum(s * math.sin(math.radians(d)) for s, d in zip(sp, dr))
    y = sum(s * math.cos(math.radians(d)) for s, d in zip(sp, dr))
    if abs(x) + abs(y) < 1e-6:
        return dr[0] if dr else 0
    return (math.degrees(math.atan2(x, y)) + 360) % 360

C8 = lambda d: ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'][int(round((d % 360) / 45.0)) % 8]
C16 = lambda d: ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW'][int(round((d % 360) / 22.5)) % 16]
CW = {'N': 'northerly', 'NE': 'north-easterly', 'E': 'easterly', 'SE': 'south-easterly', 'S': 'southerly',
      'SW': 'south-westerly', 'W': 'westerly', 'NW': 'north-westerly'}
WINDOWS = [(6, 12), (12, 18)]  # am, pm

def wind_win(z, d, pi):
    h0, h1 = WINDOWS[pi]
    sp = [wv(z, 'wind_speed_10m', d, h) for h in range(h0, h1)]
    dr = [wv(z, 'wind_direction_10m', d, h) for h in range(h0, h1)]
    gu = [wv(z, 'wind_gusts_10m', d, h) for h in range(h0, h1)]
    pr = [wv(z, 'precipitation', d, h) for h in range(h0, h1)]
    ok = [(s, r) for s, r in zip(sp, dr) if s is not None and r is not None]
    if not ok:
        return dict(w=0, d=0, g=0, rain=0)
    s_ = [a for a, _ in ok]; d_ = [b for _, b in ok]
    w = max(mean(s_), 0.85 * max(s_))
    g = max([x for x in gu if x is not None] or [w * 1.4])
    return dict(w=w, d=vdir(s_, d_), g=g, rain=sum(x for x in pr if x))

def marine_win(z, d, pi):
    h0, h1 = WINDOWS[pi]
    hs = vals(lambda h: mv(z, 'swell_wave_height', d, h), range(h0, h1)) or vals(lambda h: mv(z, 'wave_height', d, h), range(h0, h1))
    wh = vals(lambda h: mv(z, 'wave_height', d, h), range(h0, h1))
    sd = vals(lambda h: mv(z, 'swell_wave_direction', d, h), range(h0, h1)) or vals(lambda h: mv(z, 'wave_direction', d, h), range(h0, h1))
    T = vals(lambda h: mv(z, 'swell_wave_period', d, h), range(h0, h1)) or vals(lambda h: mv(z, 'wave_period', d, h), range(h0, h1))
    if not hs:
        return dict(h=0.6, d=60, T=8, wh=0.7, est=1)
    return dict(h=mean(hs), d=vdir([1] * len(sd), sd) if sd else 60, T=mean(T, 8), wh=mean(wh, mean(hs)))

def rain_sum(z, d0, h0, d1, h1):
    tot = 0.0; x = dt.datetime.combine(d0, dt.time(h0)); end = dt.datetime.combine(d1, dt.time(h1))
    while x < end:
        v = wv(z, 'precipitation', x.date(), x.hour)
        tot += v or 0; x += dt.timedelta(hours=1)
    return tot

# ---------------------------------------------------------------- sun & moon
OBS_LAT, OBS_LON = '-37.14', '175.54'

def obs_at(local_dt):
    o = ephem.Observer(); o.lat, o.lon = OBS_LAT, OBS_LON; o.pressure = 0; o.horizon = '-0:34'
    o.date = ephem.Date(local_dt.astimezone(UTC).replace(tzinfo=None))
    return o

def to_local(ed):
    return ephem.Date(ed).datetime().replace(tzinfo=UTC).astimezone(NZ)

SUN = []
for d in DATES:
    o = obs_at(dt.datetime.combine(d, dt.time(0), NZ))
    r = to_local(o.next_rising(ephem.Sun())); s = to_local(o.next_setting(ephem.Sun()))
    SUN.append((r, s))

def moon_day(d):
    mid = dt.datetime.combine(d, dt.time(0), NZ); noon = mid + dt.timedelta(hours=12)
    m = ephem.Moon(); m.compute(ephem.Date(noon.astimezone(UTC).replace(tzinfo=None)))
    illum = m.phase / 100.0
    pn = ephem.previous_new_moon(ephem.Date(noon.astimezone(UTC).replace(tzinfo=None)))
    age = ephem.Date(noon.astimezone(UTC).replace(tzinfo=None)) - pn
    names = [(1.5, 'New moon'), (6.4, 'Waxing crescent'), (8.4, 'First quarter'), (13.8, 'Waxing gibbous'),
             (15.8, 'Full moon'), (21.1, 'Waning gibbous'), (23.1, 'Last quarter'), (28.0, 'Waning crescent'), (99, 'New moon')]
    name = next(n for a, n in names if age < a)
    waxing = age < 14.77
    near = lambda c, w: abs(age - c) < w
    if near(0, 2.5) or near(29.53, 2.5) or near(14.77, 2.5):
        rate = ('Good', '#5fc35f')
    elif near(7.38, 2.0) or near(22.15, 2.0):
        rate = ('Lean', '#e2582f')
    else:
        rate = ('Fair', '#f3cf3f')
    bites = []
    for kind in ('transit', 'anti'):
        o2 = obs_at(mid)
        for _ in range(2):
            ed = o2.next_transit(ephem.Moon()) if kind == 'transit' else o2.next_antitransit(ephem.Moon())
            t = to_local(ed)
            if t.date() == d:
                bites.append(t)
            o2.date = ed + 1e-3
    bites.sort()
    quarter = None
    for fn, lbl in ((ephem.next_new_moon, 'New moon'), (ephem.next_first_quarter_moon, 'First quarter'),
                    (ephem.next_full_moon, 'Full moon'), (ephem.next_last_quarter_moon, 'Last quarter')):
        t = to_local(fn(ephem.Date(mid.astimezone(UTC).replace(tzinfo=None))))
        if t.date() == d:
            quarter = '%s %s' % (lbl, t12d(t))
    return dict(illum=illum, name=name, waxing=waxing, rate=rate, bites=bites, age=age, quarter=quarter)

MOON = [moon_day(d) for d in DATES]

# ---------------------------------------------------------------- tides
TH_HW, TH_LW, TH_MSL, TH_RATIO, AK_MSL = -17, -10, 1.9, 1.14, 1.92
EC_HW, EC_LW = -22, -14  # east coast (Whitianga/Tairua) relative to Thames

def linz_events():
    evs = []; tzword = ''
    for y in sorted({D0.year, (D0 + dt.timedelta(days=7)).year, (D0 - dt.timedelta(days=2)).year}):
        try:
            raw = get('https://static.charts.linz.govt.nz/tide-tables/maj-ports/csv/Auckland%%20%d.csv' % y, 'linz%d.csv' % y).decode('utf-8', 'replace')
        except Exception as e:  # noqa
            DIAG['linz_err%d' % y] = str(e)[:160]; continue
        head = raw[:600]
        if re.search(r'daylight', head, re.I):
            tzword = 'daylight'
        elif re.search(r'standard|NZST|\+12', head, re.I):
            tzword = tzword or 'standard'
        for line in raw.splitlines():
            c = [x.strip() for x in line.split(',')]
            ints = [(i, int(x)) for i, x in enumerate(c) if re.fullmatch(r'\d{1,4}', x)]
            yrs = [(i, v) for i, v in ints if 1990 < v < 2100]
            if not yrs or len(ints) < 3:
                continue
            yi, yy = yrs[0]
            before = [v for i, v in ints if i < yi]
            if len(before) < 2:
                continue
            day, mon = before[0], before[-1]
            if not (1 <= day <= 31 and 1 <= mon <= 12):
                continue
            for i, x in enumerate(c):
                mm = re.fullmatch(r'(\d{1,2}):(\d{2})', x)
                if mm and i + 1 < len(c):
                    try:
                        h = float(c[i + 1])
                    except ValueError:
                        continue
                    try:
                        evs.append((dt.datetime(yy, mon, day, int(mm.group(1)), int(mm.group(2))), h))
                    except ValueError:
                        pass
    evs.sort()
    DIAG['linz_n'] = len(evs); DIAG['linz_tz'] = tzword
    return evs, tzword

def classify(evs):
    out = []
    for i, (t, h) in enumerate(evs):
        nb = [evs[j][1] for j in (i - 1, i + 1) if 0 <= j < len(evs)]
        if not nb:
            continue
        out.append((t, h, 'H' if h > max(nb) else 'L'))
    return out

def om_events():
    """Turning points of the Firth sea level from the Open-Meteo marine model."""
    if not M:
        return []
    s = M[MI['MF']].get('sea_level_height_msl') or []
    tm = M[MI['MF']]['time']
    pts = [(dt.datetime.fromisoformat(t).replace(tzinfo=NZ), v) for t, v in zip(tm, s) if v is not None]
    ev = []
    for i in range(1, len(pts) - 1):
        a, b, c = pts[i - 1][1], pts[i][1], pts[i + 1][1]
        if (b >= a and b > c) or (b <= a and b < c):
            den = a - 2 * b + c
            off = 0.5 * (a - c) / den if den else 0
            off = max(-0.5, min(0.5, off))
            hv = b - 0.25 * (a - c) * off
            ev.append((pts[i][0] + dt.timedelta(hours=off), hv + TH_MSL, 'H' if b > a else 'L'))
    return ev

def thames_from_linz(evs, mode):
    out = []
    for t, h, k in classify(evs):
        if mode == 'local':
            lt = t.replace(tzinfo=NZ)
        else:  # times in NZST all year
            lt = (t - dt.timedelta(hours=12)).replace(tzinfo=UTC).astimezone(NZ)
        lt += dt.timedelta(minutes=TH_HW if k == 'H' else TH_LW)
        out.append((lt, round((h - AK_MSL) * TH_RATIO + TH_MSL, 2), k))
    return out

def match_err(a, b):
    if not a or not b:
        return None
    diffs = []
    for t, h, k in a:
        c = [abs((t - u).total_seconds()) / 60 for u, _, kk in b if kk == k]
        if c:
            diffs.append(min(c))
    return statistics.median(diffs) if diffs else None

lo_t = dt.datetime.combine(D0 - dt.timedelta(days=1), dt.time(0), NZ)
hi_t = dt.datetime.combine(D0 + dt.timedelta(days=6), dt.time(0), NZ)
OM = [e for e in om_events() if lo_t <= e[0] <= hi_t]
TIDES = []
try:
    raw, tzword = linz_events()
    if raw:
        cand = {m: [e for e in thames_from_linz(raw, m) if lo_t <= e[0] <= hi_t] for m in ('local', 'nzst')}
        errs = {m: match_err(cand[m], OM) for m in cand}
        DIAG['tide_match_min'] = errs
        if errs['local'] is not None and errs['nzst'] is not None:
            mode = 'local' if errs['local'] <= errs['nzst'] else 'nzst'
        else:
            mode = 'local' if tzword != 'standard' else 'nzst'
        TIDES = cand[mode]; DIAG['tide_src'] = 'LINZ Auckland (%s times) -> Thames' % mode
except Exception as e:  # noqa
    DIAG['tide_err'] = str(e)[:200]
if len(TIDES) < 12 and OM:
    TIDES = OM; DIAG['tide_src'] = 'Open-Meteo marine sea level (Firth)'
if len(TIDES) < 12:
    raise SystemExit('no tide data')

def tides_on(d, h0=4, h1=22, east=False):
    out = []
    for t, h, k in TIDES:
        if east:
            t = t + dt.timedelta(minutes=EC_HW if k == 'H' else EC_LW)
        if t.date() == d and h0 <= t.hour + t.minute / 60 < h1:
            out.append((t, h, k))
    return out

def tide_level(x):  # 0 = low, 1 = high (cosine between turning points), x: datetime
    for (a, ha, ka), (b, hb, kb) in zip(TIDES, TIDES[1:]):
        if a <= x <= b:
            f = (1 - math.cos(math.pi * (x - a).total_seconds() / (b - a).total_seconds())) / 2
            return f if ka == 'L' else 1 - f
    return 0.5

# ---------------------------------------------------------------- per-zone, per-day weather
def nearest(lat, lon, names, table):
    best = None
    for n in names:
        z = next(t for t in table if t[0] == n)
        dd = (z[1] - lat) ** 2 + ((z[2] - lon) * 0.8) ** 2
        if best is None or dd < best[0]:
            best = (dd, n)
    return best[1]

WEST = ['W0', 'W1', 'W2']; EAST = ['E3', 'E4', 'E5', 'E6', 'E7']; MEAST = ['M3', 'M4', 'M5', 'M6', 'M7']
WIN = {z[0]: [[wind_win(z[0], d, p) for p in (0, 1)] for d in DATES] for z in WZ}
MAR = {z[0]: [[marine_win(z[0], d, p) for p in (0, 1)] for d in DATES] for z in MZ}
RAIN_DAY = [rain_sum('T', d, 0, d + dt.timedelta(days=1), 0) for d in DATES]
RAIN_DAY_E = [rain_sum('E5', d, 0, d + dt.timedelta(days=1), 0) for d in DATES]
RAIN_PREV = [rain_sum('T', d - dt.timedelta(days=2), 0, d, 0) for d in DATES]

def daylight_wind(z, i):
    d = DATES[i]
    sp = [wv(z, 'wind_speed_10m', d, h) for h in range(6, 19)]
    dr = [wv(z, 'wind_direction_10m', d, h) for h in range(6, 19)]
    ok = [(a, b) for a, b in zip(sp, dr) if a is not None and b is not None]
    return [a for a, _ in ok], vdir([a for a, _ in ok], [b for _, b in ok]) if ok else 0

def chop(w_kn, fetch_km):
    u = w_kn * 0.5144
    f = min(fetch_km, 60.0) * 1000
    hs = 0.0016 * u * math.sqrt(f / 9.81)
    return min(hs, 0.0245 * u * u)

def fidx(dirdeg):
    return int(round((dirdeg % 360) / 22.5)) % 16

def exposure(fetch, dirdeg):
    e = 0
    for o in (-1, 0, 1):
        f = fetch[(fidx(dirdeg) + o) % 16]
        e += 1.0 if f >= 40 else 0.15 + 0.35 * min(1, f / 40.0)
    return e / 3

# Clarity regime per day: 0 NE onshore, 1 calm, 2 westerly, 3 storm, 4 after rain
REG = []
for i in range(5):
    sp, dr = daylight_wind('W0', i)
    wmax = max(sp) if sp else 0
    if RAIN_DAY[i] >= 15 or wmax >= 22:
        r = 3
    elif RAIN_PREV[i] >= 15 or RAIN_DAY[i] >= 8:
        r = 4
    elif wmax < 8:
        r = 1
    elif 200 <= dr <= 340:
        r = 2
    else:
        r = 0
    REG.append(r)
VIS0 = SP['VIS']
def vis(n, i):
    v = VIS0.get(n)
    return v[REG[i]] if v else None

def storm(i, pi, z):
    x = WIN[z][i][pi]
    # ECMWF sea gusts run ~2.5x the mean in showery flow, so lean on the mean wind
    return x['w'] >= 20 or x['g'] >= 38

# A storm anywhere that day caps boat and water scores: forecasts drift, and fronts arrive early
DAYSTORM = [any(storm(i, p, z) for z in ('W0', 'W1', 'E4', 'E5') for p in (0, 1)) for i in range(5)]
DIAG['wind_wg'] = {z: [[round(max(WIN[z][i][p]['w'] for p in (0, 1))), round(max(WIN[z][i][p]['g'] for p in (0, 1)))] for i in range(5)]
                   for z in ('W0', 'W1', 'E4', 'E5')}

# tide/moon bonus for fishing windows
def fish_bonus(i, pi):
    d = DATES[i]; h0, h1 = WINDOWS[pi]
    lo = dt.datetime.combine(d, dt.time(h0), NZ); hi = dt.datetime.combine(d, dt.time(h1), NZ)
    sr, ss = SUN[i]
    b = 0.0
    turns = [t for t, _, _ in TIDES if lo - dt.timedelta(hours=1) <= t <= hi]
    for t in turns:
        if abs((t - sr).total_seconds()) < 2.5 * 3600 or abs((t - ss).total_seconds()) < 2.5 * 3600:
            b += 0.7; break
    for m in MOON[i]['bites']:
        if lo <= m <= hi and any(abs((m - t).total_seconds()) < 3600 for t in turns):
            b += 0.5; break
    b += {'Good': 0.3, 'Fair': 0, 'Lean': -0.3}[MOON[i]['rate'][0]]
    # falling barometer ahead of a front
    p0 = wv('T', 'pressure_msl', d, h0); p1 = wv('T', 'pressure_msl', d, h1 - 1)
    if p0 and p1 and p0 - p1 >= 2.5:
        b += 0.4
    return b

clamp = lambda v: int(max(0, min(10, round(v))))

# ---------------------------------------------------------------- scoring
def zone_for(o):
    return nearest(o['lat'], o['lon'], EAST if o['E'] else WEST, WZ)

def mzone_for(o):
    return nearest(o['lat'], o['lon'], MEAST, MZ)

SC = {'FISH': {}, 'DIVE': {}, 'SWIM': {}, 'SURF': {}}
SINFO = {}

for o in SP['FISH']:
    z = zone_for(o); mz = mzone_for(o); rows = []
    for i in range(5):
        r = []
        for pi in (0, 1):
            x = WIN[z][i][pi]
            ch = chop(x['w'], o['f'][fidx(x['d'])])
            sw = MAR[mz][i][pi]['h'] * exposure(o['f'], MAR[mz][i][pi]['d']) if o['E'] else 0
            # small boat: the run out matters as much as the spot, so wind costs points everywhere
            pen = max(0, ch - 0.3) * 7 + max(0, sw - 1.2) * 2 + max(0, x['w'] - 12) * 0.4 + max(0, x['g'] - 30) * 0.15
            pen += 1.5 if x['rain'] > 5 else 0.5 if x['rain'] > 1.5 else 0
            v = vis(o['n'], i)
            if v is not None and v < 2:
                pen += 0.7
            s = clamp(o['q'] - 0.5 + fish_bonus(i, pi) - pen)
            if storm(i, pi, z):
                s = min(s, 1)
            elif DAYSTORM[i]:
                s = min(s, 3)
            r.append(s)
        rows.append(r)
    SC['FISH'][o['n']] = rows

for o in SP['DIVE']:
    z = zone_for(o); mz = mzone_for(o); rows = []
    for i in range(5):
        r = []
        for pi in (0, 1):
            x = WIN[z][i][pi]
            ch = chop(x['w'], o['f'][fidx(x['d'])])
            sw = MAR[mz][i][pi]['h'] * exposure(o['f'], MAR[mz][i][pi]['d'])
            v = vis(o['n'], i)
            pen = max(0, ch - 0.2) * 6 + max(0, sw - 0.5) * 4 + max(0, x['w'] - 15) * 0.3
            pen += 1.0 if x['rain'] > 5 else 0
            if v is not None:
                pen += 3 if v < 3 else 1.5 if v < 5 else 0.5 if v < 8 else 0
            s = clamp(o['q'] - pen)
            if storm(i, pi, z):
                s = min(s, 1)
            elif DAYSTORM[i]:
                s = min(s, 3)
            r.append(s)
        rows.append(r)
    SC['DIVE'][o['n']] = rows

for o in SP['SWIM']:
    z = zone_for(o); mz = mzone_for(o); rows = []
    for i in range(5):
        r = []
        for pi in (0, 1):
            x = WIN[z][i][pi]; wind, dr = x['w'], x['d']; face = o.get('face')
            on = math.cos(math.radians(dr - face)) if face is not None else 0
            pen = max(0, on) * max(0, wind - 3) * 0.35 + max(0, wind - 15) * 0.25
            if face is None:
                pen += max(0, wind - 12) * 0.3
            if o['E'] and face is not None:
                m = MAR[mz][i][pi]
                son = math.cos(math.radians(m['d'] - face))
                pen += max(0, son) * max(0, m['wh'] - 0.3) * 6
            v = vis(o['n'], i)
            if v is not None:
                pen += 2.5 if v < 2 else 1.2 if v < 4 else 0.4 if v < 6 else 0
            if REG[i] in (3, 4):
                pen += 3.5 if o.get('r') else 0.6
            pen += 1.5 if x['rain'] > 5 else 0.5 if x['rain'] > 1 else 0
            s = clamp(o['q'] - pen)
            if storm(i, pi, z):
                s = min(s, 1)
            elif DAYSTORM[i]:
                s = min(s, 3)
            r.append(s)
        rows.append(r)
    SC['SWIM'][o['n']] = rows

TGT = {'low': .15, 'midlow': .33, 'mid': .5, 'midhigh': .68, 'high': .85}
def east_tide_level(x):
    # east coast runs ~20 min ahead of Thames, so look 20 min later on the Thames curve
    return tide_level(x + dt.timedelta(minutes=18))

for o in SP['SURF']:
    z = zone_for(o); mz = mzone_for(o); rows = []; info = []
    for i in range(5):
        r = []; inf = []
        for pi in (0, 1):
            m = MAR[mz][i][pi]; x = WIN[z][i][pi]
            hs, sd, T = m['h'], m['d'], m['T']
            e = max(.15, math.cos(math.radians(sd - o['face']))) ** .7
            kp = min(1.1, .75 + .05 * (T - 5))
            hb = hs * e * kp * o['sh']
            size = .5 if hb < .25 else min(7, 1.5 + (hb - .25) * 9)
            Wk, D = x['w'], x['d']
            c = math.cos(math.radians(D - o['off']))
            if Wk <= 4:
                w = 2; ws = 'glassy'
            elif Wk <= 6:
                w = 1.5 + c * .5; ws = 'light ' + ('offshore' if c > .5 else 'cross-off' if c > .2 else 'cross' if c > -.3 else 'onshore')
            elif c > .5:
                w = 2 - max(0, Wk - 18) * .2; ws = 'offshore'
            elif c > .2:
                w = 1 - (Wk - 6) * .08; ws = 'cross-offshore'
            elif c > -.3:
                w = -(Wk - 4) * .15; ws = 'cross-shore'
            else:
                w = -(Wk - 4) * .35; ws = 'onshore'
            s = size * .85 + w
            mn = {'Whangamata Bar': 1.0, 'Kuaotunu': .7}.get(o['n'], 0)
            if hb < mn:
                s -= (mn - hb) * 4
            if REG[i] in (3, 4) and o.get('riv'):
                s -= 1
            s = clamp(s)
            if storm(i, pi, z):
                s = min(s, 2)
            w0, w1 = (6, 12) if pi == 0 else (12, 20)
            best = None
            for k in range(int((w1 - w0) * 2) + 1):
                t = w0 + k / 2.0
                tt = dt.datetime.combine(DATES[i], dt.time(int(t), int((t % 1) * 60)), NZ)
                h = east_tide_level(tt)
                q = (1 - abs(h - TGT[o['tide']]) * 2.2 if o['tide'] != 'all' else 1) - 0.06 * ((t - w0) if pi == 0 else 0)
                if best is None or q > best[0]:
                    best = (q, t)
            r.append(s)
            inf.append([round(hb, 2), ws, t12(int(best[1]), int(round((best[1] % 1) * 60)))])
        rows.append(r); info.append(inf)
    SC['SURF'][o['n']] = rows; SINFO[o['n']] = info

# ---------------------------------------------------------------- day summaries
FIRTH_F = SP['firth_fetch']

def rng(a, b, nd=1):
    if round(a, nd) == round(b, nd):
        return ('%.' + str(nd) + 'f') % a
    return (('%.' + str(nd) + 'f') % a) + '–' + (('%.' + str(nd) + 'f') % b)

def sky_for(i):
    d = DATES[i]
    pr = sum(wv('T', 'precipitation', d, h) or 0 for h in range(7, 19))
    cl = mean(vals(lambda h: wv('T', 'cloud_cover', d, h), range(8, 18)), 50)
    if pr >= 8: return '🌧', 'heavy rain' if pr >= 15 else 'rain'
    if pr >= 1: return '🌦', 'showers'
    if pr >= 0.3: return '🌦', 'a few showers'
    if cl < 30: return '☀️', 'sunny'
    if cl < 70: return '⛅', 'some sun'
    return '☁️', 'cloudy'

def wind_phrase(a, b, dr):
    hi = max(a, b); dn = CW[C8(dr)]
    if hi < 5: return 'Glassy, barely a breath of wind'
    if hi < 9: return 'Light winds'
    if hi < 14:
        return 'A %s %d–%d kn' % (dn, min(a, b), hi) if abs(a - b) <= 3 else ('A %s building to %d kn after lunch' % (dn, b) if b > a else 'A %s easing to %d kn by the afternoon' % (dn, b))
    if hi < 20: return 'A fresh %s, %d kn by the %s' % (dn, hi, 'afternoon' if b >= a else 'morning')
    if hi < 28: return 'Near-gale %s, %d kn' % (dn, hi)
    return 'Gale-force %s, %d kn' % (dn, hi)

def fish_window(i):
    d = DATES[i]; sr, ss = SUN[i]
    h0 = max(5, sr.hour); h1 = min(21, ss.hour + 1)
    good = []
    for h in range(h0, h1):
        w = wv('W0', 'wind_speed_10m', d, h); g = wv('W0', 'wind_gusts_10m', d, h) or (w or 0) * 1.4
        good.append(w is not None and w < 10 and g < 25)
    best = (0, None, None); cur = None
    for k, ok in enumerate(good + [False]):
        if ok and cur is None: cur = k
        if not ok and cur is not None:
            if k - cur > best[0]: best = (k - cur, cur, k)
            cur = None
    if best[0] >= 2:
        a = h0 + best[1]; b = h0 + best[2]
        start = 'Dawn' if a <= sr.hour + 1 else t12(a)
        end = 'dusk' if b >= ss.hour else t12(b)
        txt = '%s–%s' % (start, end) if not (start == 'Dawn' and end == 'dusk') else 'All day'
        return txt, (max(a, sr.hour + sr.minute / 60.0) + i * 24, min(b, ss.hour + ss.minute / 60.0) + i * 24)
    e, _ = daylight_wind('E5', i)
    if e and min(e) < 10 and max(daylight_wind('W0', i)[0] or [0]) < 22:
        return 'East coast', None
    if max(daylight_wind('W0', i)[0] or [0]) >= 20:
        return 'Stay home', None
    return 'Sheltered spots', None

def label(am, pm, storm_):
    if storm_ and max(am, pm) <= 2: return 'Stay home'
    if max(am, pm) <= 2: return 'Marginal'
    if am >= pm + 2: return 'Morning'
    if pm >= am + 2: return 'Afternoon'
    return 'All day'

def best_of(g, i):
    best = None
    for o in SP[g]:
        for pi in (0, 1):
            v = SC[g][o['n']][i][pi]
            if best is None or v > best[0]:
                best = (v, o, pi)
    return best

def short(n):
    return n.replace(' (east)', '')

def lineup(i):
    sr, ss = SUN[i]; ev = tides_on(DATES[i], 4, 22)
    for b in MOON[i]['bites']:
        for t, _, k in ev:
            if abs((b - t).total_seconds()) <= 50 * 60:
                tw = 'low-tide' if k == 'L' else 'high-tide'
                if abs((b - sr).total_seconds()) <= 75 * 60:
                    return 'First light, %s turn and moon bite at %s' % (tw, t12d(b)), 1
                if abs((b - ss).total_seconds()) <= 75 * 60:
                    return 'Sunset, %s turn and moon bite at %s' % (tw, t12d(b)), 1
                if 5 <= b.hour < 21:
                    return '%s moon bite on the %s turn' % (t12d(b), tw), 1
    q = MOON[i]['quarter']
    if q:
        return q, 0
    bt = ' and '.join(t12d(b) for b in MOON[i]['bites'])
    return ('Moon bites %s' % bt) if bt else 'No moon bite today', 0

DAYS = []; MW = []; TIDE_E = []; SWX = []; WINS = []
for i, d in enumerate(DATES):
    n = WD[d.weekday()]
    fa, fb = WIN['W0'][i][0]['w'], WIN['W0'][i][1]['w']
    ea, eb = WIN['E5'][i][0]['w'], WIN['E5'][i][1]['w']
    sp, fdir = daylight_wind('W0', i); esp, edir = daylight_wind('E5', i)
    chops = [chop(w, FIRTH_F[fidx(wv('W0', 'wind_direction_10m', d, h) or fdir)]) for h, w in zip(range(6, 19), sp)] or [0.2]
    sws = vals(lambda h: mv('M5', 'wave_height', d, h), range(6, 19)) or [0.5]
    temp = vals(lambda h: wv('T', 'temperature_2m', d, h), range(6, 20)) or [18]
    sky, skyw = sky_for(i)
    hws = [t for t, _, k in tides_on(d, 5, 21) if k == 'H'] or [t for t, _, k in tides_on(d, 0, 24) if k == 'H']
    fs = best_of('FISH', i); ds = best_of('DIVE', i); ss_ = best_of('SWIM', i); us = best_of('SURF', i)
    st_day = DAYSTORM[i]
    w_txt, win = fish_window(i)
    if win: WINS.append([round(win[0], 2), round(win[1], 2)])
    if fs[0] <= 3 and st_day: w_txt = 'Stay home'
    lu, flag = lineup(i)
    wp = wind_phrase(round(fa), round(fb), fdir)
    mood = '%s, %s. %s' % (wp, skyw, lu) if not (st_day and fs[0] <= 3) else '%s and %s. Stay off the water' % (wp, skyw)
    am_d = WIN['E5'][i]; m5 = MAR['M5'][i]
    swell_txt = '%.1f m %s at %d s' % (m5[0]['h'], C16(m5[0]['d']), round(m5[0]['T']))
    rain_note = ''
    if REG[i] == 4:
        rain_note = ' Recent rain has clouded water near rivers and beaches, so the islands are the safer bet.'
    elif REG[i] == 3:
        rain_note = ' Heavy rain will cloud the water near rivers for a couple of days.'
    # dive
    dl = label(SC['DIVE'][ds[1]['n']][i][0], SC['DIVE'][ds[1]['n']][i][1], st_day)
    if REG[i] in (3, 4) and dl not in ('Stay home',): dl = 'Islands' if ds[0] > 2 else dl
    dm = ('%s on the east coast, %s swell.' % (wind_phrase(round(ea), round(eb), edir), rng(min(sws), max(sws)) + ' m')) + \
         (' Best early, before the wind builds.' if eb > ea + 4 else ' Better in the afternoon as it eases.' if ea > eb + 4 else '') + \
         (' Top pick: %s (%s).' % (short(ds[1]['n']), 'am' if ds[2] == 0 else 'pm') if ds[0] >= 4 else '') + rain_note
    if dl == 'Stay home': dm = 'Too rough to dive: %s.' % wind_phrase(round(ea), round(eb), edir).lower()
    # swim
    sw_side = 'East coast' if ss_[1]['E'] else 'West coast'
    wl = 'Stay home' if (st_day and ss_[0] <= 1) else ('Islands' if REG[i] in (3, 4) and ss_[0] > 2 else sw_side if ss_[0] > 2 else 'Marginal')
    lee = 'west-coast bays (Coromandel side) stay calm' if C8(fdir) in ('NE', 'E', 'SE') else \
          'east-coast coves stay calm' if C8(fdir) in ('W', 'SW', 'NW') else 'south-facing coves are the most sheltered' if C8(fdir) == 'N' else 'north-facing coves are the most sheltered'
    wm = '%s, %s. With that wind, %s. Top pick: %s.' % (wp, skyw, lee, short(ss_[1]['n'])) + rain_note
    if wl == 'Stay home': wm = '%s and %s.' % (wp, skyw)
    # surf
    ul = label(SC['SURF'][us[1]['n']][i][0], SC['SURF'][us[1]['n']][i][1], st_day)
    hb_best = SINFO[us[1]['n']][i][us[2]][0]
    if not st_day and hb_best < 0.3 and us[0] <= 4: ul = 'Flat'
    elif not st_day and hb_best < 0.5 and us[0] <= 4: ul = 'Small'
    elif us[0] <= 3 and not st_day:
        onsh = sum(1 for o in SP['SURF'] if 'onshore' in SINFO[o['n']][i][0][1])
        if onsh >= len(SP['SURF']) / 2: ul = 'Onshore'
    if ul == 'Morning' and SINFO[us[1]['n']][i][0][2] in ('6am', '6:30am', '7am'): ul = 'Dawn'
    inf = SINFO[us[1]['n']][i][us[2]]
    um = 'Swell %s. Best bet %s: ~%.1f m, wind %s, go about %s.' % (swell_txt, short(us[1]['n']), inf[0], inf[1], inf[2])
    if ul == 'Stay home': um = 'Storm surf: %s. Messy and dangerous.' % wind_phrase(round(ea), round(eb), edir).lower()
    elif ul == 'Flat': um = 'Swell %s: too small for most breaks.' % swell_txt
    elif ul == 'Small': um = 'Small: swell %s. %s gets ~%.1f m with the wind %s. Learner and longboard day; go about %s.' % (swell_txt, short(us[1]['n']), inf[0], inf[1], inf[2])
    DAYS.append(dict(n=n, dt=str(d.day), s=fs[0], w=w_txt, am=int(round(fa)), pm=int(round(fb)), dir=int(round(fdir)),
                     chop=rng(min(chops), max(chops)), sky=sky, t=int(round(max(temp))), hi=t12d(hws[0]) if hws else '–',
                     mood=mood, eam=int(round(ea)), epm=int(round(eb)), edir=int(round(edir)), sw=rng(min(sws), max(sws)),
                     dw=dl, dm=dm, ww=wl, wm=wm, uw=ul, um=um))
    mo = MOON[i]
    tide_txt = ' · '.join('%s %s' % ('High' if k == 'H' else 'Low', t12d(t)) for t, _, k in tides_on(d, 4, 22))
    MW.append([n, round(mo['illum'], 2), mo['name'], mo['rate'][0], mo['rate'][1],
               t12d(mo['bites'][0]) if mo['bites'] else '–', t12d(mo['bites'][1]) if len(mo['bites']) > 1 else '–',
               tide_txt, lu, flag, 'waxing' if mo['waxing'] else 'waning'])
    TIDE_E.append(' · '.join('%s %s' % ('HW' if k == 'H' else 'LW', t12d(t)) for t, _, k in tides_on(d, 4, 22, east=True)))
    SWX.append([[round(m5[p]['h'], 1), C16(m5[p]['d']), int(round(m5[p]['T']))] for p in (0, 1)])

# hero line
FULL = dict(zip(WD, WDF))
# later in the day, today only counts for what's left of it
HS = [d['s'] for d in DAYS]
if NOW.hour >= 12:
    HS[0] = max(SC['FISH'][o['n']][0][1] for o in SP['FISH'])
if NOW.hour >= 17:
    HS[0] = -1
order = sorted(range(5), key=lambda i: (-HS[i], i))
b0 = order[0]
def dname(i, start=True):
    n = ('This afternoon' if NOW.hour >= 12 else 'Today') if i == 0 else 'Tomorrow' if i == 1 else FULL[DAYS[i]['n']]
    return n if start or i > 1 else n.lower()
if HS[b0] <= 3:
    hero = 'Tough few days on the water. %s is the best of a bad bunch.' % dname(b0)
else:
    hero = ('%s is the pick.' if b0 == 0 and NOW.hour >= 12 else '%s is the day.') % dname(b0)
    close = sorted([i for i in order[1:] if HS[i] >= HS[b0] - 1][:2])
    if close:
        bits = []
        for i in close:
            w = DAYS[i]['w']
            extra = ' dawn' if w.startswith('Dawn') and not (i == 0 and NOW.hour >= 8) else ' east coast' if w == 'East coast' else ''
            bits.append(dname(i, False) + extra)
        tail = ' & '.join(bits)
        hero += ' %s close behind.' % (tail[0].upper() + tail[1:])

# rain note for the safety chips
rn = ''
for i in range(5):
    if REG[i] == 4:
        rn = FULL[DAYS[i]['n']]; break
    if REG[i] == 3 and i + 1 < 5:
        rn = FULL[DAYS[i + 1]['n']]; break

# strip data: hourly Firth wind, Thames tide turning points, best windows, sun
strip_wind = []
for i, d in enumerate(DATES + [D0 + dt.timedelta(days=5)]):
    for h in range(0, 24, 1):
        w = wv('W0', 'wind_speed_10m', d, h)
        if w is not None and i * 24 + h <= 121:
            strip_wind.append([i * 24 + h, round(w, 1)])
strip_windE = []
for i, d in enumerate(DATES + [D0 + dt.timedelta(days=5)]):
    for h in range(0, 24):
        w = wv('E5', 'wind_speed_10m', d, h)
        if w is not None and i * 24 + h <= 121:
            strip_windE.append([i * 24 + h, round(w, 1)])
strip_tides = [[round(hrs(t), 3), round(h, 2)] for t, h, k in TIDES if -6 <= hrs(t) <= 128]
sst = [mean(vals(lambda h: mv(z, 'sea_surface_temperature', D0, h), range(0, 24)), None) for z in ('MF', 'M5')]

data = dict(
    v=1, gen=NOW.isoformat(timespec='minutes'), d0=D0.isoformat(),
    pulled='%s %d %s, %s' % (WD[NOW.weekday()], NOW.day, MON[NOW.month - 1], t12(NOW.hour)),
    hero=hero, days=DAYS, sc=SC, si=SINFO, SWX=SWX, TIDE_E=TIDE_E, reg=REG, MW=MW,
    strip=dict(wind=strip_wind, windE=strip_windE, tides=strip_tides, wins=WINS,
               sun=[[round(r.hour + r.minute / 60, 2), round(s.hour + s.minute / 60, 2)] for r, s in SUN]),
    rain=rn, sst=[round(x, 1) if x is not None else None for x in sst], src=DIAG)

# sanity checks before writing
assert len(DAYS) == 5 and all(len(v) == 5 for g in SC.values() for v in g.values())
assert len(strip_wind) > 100 and len(strip_tides) > 12
tmp = OUT + '.tmp'
with open(tmp, 'w', encoding='utf-8') as f:
    json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
os.replace(tmp, OUT)
print('wrote', OUT, '| hero:', hero, '| tides:', DIAG.get('tide_src'), DIAG.get('tide_match_min'))
for d_ in DAYS:
    print(d_['n'], d_['dt'], 's', d_['s'], d_['w'], '|', d_['am'], d_['pm'], C8(d_['dir']), '|', d_['mood'])
