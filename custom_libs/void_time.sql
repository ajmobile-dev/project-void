-- void.user_now / void.now_for_llm: the person's current time, inside the database. The same rules as
-- custom_libs/void_time.py, self-contained (nothing to import), PL/Python (plpython3u).
--
-- Time zone, the first that answers:
--   1. the zone passed in            2. VOID_TIMEZONE in the server's environment
--   3. Postgres's TimeZone setting, unless it is only UTC/GMT     4. the server's own zone     5. UTC
-- Clock: SNTP (UDP 123) to time.google.com, time.cloudflare.com, time.nist.gov, pool.ntp.org; else the Date header of
-- an HTTPS request; else the server's clock. The offset is kept per connection for 15 minutes (1 minute offline).
--
--   select * from void.user_now();                       -- every column
--   select void.now_for_llm('America/New_York');         -- 'Tuesday, December 1, 2026, 10:26 PM EST'
--   select * from void.user_now(refresh => true);        -- ask the time servers now
--
-- Author: Luther (Claude, Claude Code), 2026-12-01. Apply: psql -h zeus -U void -d void -f custom_libs/void_time.sql

create schema if not exists void;

create or replace function void.user_now(zone text default null, refresh boolean default false,
    out time_text text, out at timestamptz, out local_time timestamp, out zone_name text, out zone_source text,
    out clock text, out online boolean, out offset_s double precision, out checked_at timestamptz, out errors text[])
language plpython3u volatile as $$
import os, socket, struct, time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

def zone_of(name):
    try:
        return ZoneInfo(str(name).strip().lstrip(":")) if name else None
    except Exception:
        return None

def host_zone():
    try:
        target = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in target and zone_of(target.split("zoneinfo/", 1)[1]):
            return target.split("zoneinfo/", 1)[1]
    except OSError:
        pass
    try:
        name = open("/etc/timezone").read().strip()
        return name if zone_of(name) else None
    except OSError:
        return None

pg_zone = plpy.execute("select current_setting('TimeZone') as z")[0]["z"]
if pg_zone in ("UTC", "GMT", "Etc/UTC", "Etc/GMT", "Z", "UCT", "Universal", "Zulu"):
    pg_zone = None
tz, tz_source = ZoneInfo("UTC"), "default"
for name, source in ((zone, "given"), (os.environ.get("VOID_TIMEZONE"), "VOID_TIMEZONE"),
                     (pg_zone, "postgres"), (host_zone(), "host")):
    if zone_of(name):
        tz, tz_source = zone_of(name), source
        break

def sntp(server):
    packet = bytearray(48)
    packet[0] = (4 << 3) | 3
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(1.5)
        t0 = time.time()
        s.sendto(bytes(packet), (server, 123))
        data, _ = s.recvfrom(512)
        t3 = time.time()
    if len(data) < 48 or (data[0] & 7) not in (4, 5) or data[1] == 0:
        raise ValueError("not a usable server reply")
    stamp = lambda o: (lambda sec, frac: sec - 2208988800 + frac / 2**32)(*struct.unpack("!II", data[o:o + 8]))
    return ((stamp(32) - t0) + (stamp(40) - t3)) / 2

def http_date(url):
    t0 = time.time()
    with urlopen(Request(url, method="HEAD", headers={"User-Agent": "void-time"}), timeout=3) as r:
        date = r.headers.get("Date")
    t3 = time.time()
    return parsedate_to_datetime(date).timestamp() + 0.5 - (t0 + t3) / 2

c = SD.setdefault("clock", {"offset": 0.0, "source": "system", "checked": 0.0, "errors": []})
keep = 60 if c["source"] == "system" else 900
if refresh or not c["checked"] or time.time() - c["checked"] > keep:
    found, errors = None, []
    if os.environ.get("VOID_TIME_SERVERS", "").lower() == "off":
        errors.append("VOID_TIME_SERVERS=off")
    else:
        for server in ("time.google.com", "time.cloudflare.com", "time.nist.gov", "pool.ntp.org"):
            try:
                found = (sntp(server), "ntp:" + server)
                break
            except Exception as e:
                errors.append("ntp:%s: %s: %s" % (server, type(e).__name__, e))
        if found is None:
            for url in ("https://www.google.com", "https://www.cloudflare.com"):
                try:
                    found = (http_date(url), "http-date:" + url)
                    break
                except Exception as e:
                    errors.append("http-date:%s: %s: %s" % (url, type(e).__name__, e))
    c.update(offset=found[0] if found else 0.0, source=found[1] if found else "system", checked=time.time(),
             errors=errors)

moment = datetime.fromtimestamp(time.time() + c["offset"], tz=tz)
hour = moment.strftime("%I").lstrip("0") or "12"
text = "%s %d, %d, %s:%s %s" % (moment.strftime("%A, %B"), moment.day, moment.year, hour, moment.strftime("%M %p"),
                               moment.tzname())
return (text, moment, moment.replace(tzinfo=None), tz.key, tz_source, c["source"], c["source"] != "system",
        round(c["offset"], 3), datetime.fromtimestamp(c["checked"], timezone.utc), c["errors"])
$$;

comment on function void.user_now(text, boolean) is
    'The person''s current time: their zone (given, VOID_TIMEZONE, Postgres TimeZone unless UTC, server zone, UTC), '
    'a time server when reachable (SNTP, then HTTPS Date), else the server clock. Same rules as custom_libs/void_time.py.';

create or replace function void.now_for_llm(zone text default null) returns text
language sql volatile as $$ select time_text from void.user_now(zone) $$;

comment on function void.now_for_llm(text) is
    '''Tuesday, December 1, 2026, 10:26 PM EST'': weekday, date, 12-hour time and zone, for a prompt.';
