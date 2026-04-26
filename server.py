"""
GDELT единый сервер: FastAPI + pipeline в одном процессе.
Запуск: python3 server.py
"""

import asyncio
import io
import json
import uuid
import zipfile
from pathlib import Path
from typing import Optional

import duckdb
import httpx
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# ─── НАСТРОЙКИ ────────────────────────────────────────────────────────────────

DB_PATH       = Path(__file__).parent.parent / "gdelt.duckdb"
PROFILES_PATH = Path(__file__).parent / "profiles.json"
POLL_INTERVAL = 15 * 60
LASTUPDATE_URL = "http://data.gdeltproject.org/gdeltv2/lastupdate.txt"

# ─── СХЕМЫ КОЛОНОК ────────────────────────────────────────────────────────────

EVENT_COLS = [
    "GlobalEventID","Day","MonthYear","Year","FractionDate",
    "Actor1Code","Actor1Name","Actor1CountryCode","Actor1KnownGroupCode",
    "Actor1EthnicCode","Actor1Religion1Code","Actor1Religion2Code",
    "Actor1Type1Code","Actor1Type2Code","Actor1Type3Code",
    "Actor2Code","Actor2Name","Actor2CountryCode","Actor2KnownGroupCode",
    "Actor2EthnicCode","Actor2Religion1Code","Actor2Religion2Code",
    "Actor2Type1Code","Actor2Type2Code","Actor2Type3Code",
    "IsRootEvent","EventCode","EventBaseCode","EventRootCode",
    "QuadClass","GoldsteinScale","NumMentions","NumSources","NumArticles","AvgTone",
    "Actor1Geo_Type","Actor1Geo_FullName","Actor1Geo_CountryCode",
    "Actor1Geo_ADM1Code","Actor1Geo_ADM2Code","Actor1Geo_Lat","Actor1Geo_Long","Actor1Geo_FeatureID",
    "Actor2Geo_Type","Actor2Geo_FullName","Actor2Geo_CountryCode",
    "Actor2Geo_ADM1Code","Actor2Geo_ADM2Code","Actor2Geo_Lat","Actor2Geo_Long","Actor2Geo_FeatureID",
    "ActionGeo_Type","ActionGeo_FullName","ActionGeo_CountryCode",
    "ActionGeo_ADM1Code","ActionGeo_ADM2Code","ActionGeo_Lat","ActionGeo_Long","ActionGeo_FeatureID",
    "DateAdded","SourceURL",
]

GKG_COLS = [
    "GKGRecordID","DATE","SourceCollectionIdentifier","SourceCommonName",
    "DocumentIdentifier","V1Counts","V2Counts","V1Themes","V2Themes",
    "V1Locations","V2Locations","V1Persons","V2Persons",
    "V1Organizations","V2Organizations","V1Tone",
    "V21Dates","V2GCAM","SharingImage","RelatedImages",
    "SocialImageEmbeds","SocialVideoEmbeds","Quotations",
    "AllNames","Amounts","TranslationInfo","Extras",
]

EVENT_TEXT_COLS = [
    "Actor1Name","Actor1CountryCode","Actor2Name","Actor2CountryCode",
    "Actor1Geo_FullName","Actor2Geo_FullName","ActionGeo_FullName","SourceURL",
]

# ─── СОСТОЯНИЕ ────────────────────────────────────────────────────────────────

con: duckdb.DuckDBPyConnection = None
db_lock = asyncio.Lock()
pipeline_status = {"last_run": None, "last_file": None, "running": False, "error": None}

# ─── APP ──────────────────────────────────────────────────────────────────────

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# ─── DB INIT ──────────────────────────────────────────────────────────────────

def init_db():
    global con
    con = duckdb.connect(str(DB_PATH))

    ev_defs  = ", ".join(f'"{c}" VARCHAR' for c in EVENT_COLS)
    gkg_defs = ", ".join(f'"{c}" VARCHAR' for c in GKG_COLS)

    con.execute(f"CREATE TABLE IF NOT EXISTS events ({ev_defs}, _file VARCHAR)")
    con.execute(f"CREATE TABLE IF NOT EXISTS gkg    ({gkg_defs}, _file VARCHAR)")
    con.execute("""
        CREATE TABLE IF NOT EXISTS loaded_files (
            filename VARCHAR PRIMARY KEY,
            loaded_at TIMESTAMP DEFAULT now()
        )
    """)

# ─── PIPELINE HELPERS ─────────────────────────────────────────────────────────

async def fetch_zip(url: str) -> bytes | None:
    async with httpx.AsyncClient(timeout=60) as client:
        try:
            r = await client.get(url)
            r.raise_for_status()
            return r.content
        except Exception as e:
            print(f"  [fetch] ОШИБКА {url.split('/')[-1]}: {e}")
            return None


def extract_csv(data: bytes) -> bytes | None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            return zf.read(zf.namelist()[0])
    except Exception as e:
        print(f"  [zip] ОШИБКА: {e}")
        return None


def load_csv(csv_bytes: bytes, table: str, cols: list, filename: str) -> int:
    tmp = Path(f"/tmp/gdelt_{filename}.csv")
    tmp.write_bytes(csv_bytes)
    col_names  = ", ".join(f'"{c}"' for c in cols)
    col_schema = ", ".join(f'"{c}": "VARCHAR"' for c in cols)
    try:
        con.execute(f"""
            INSERT INTO {table} ({col_names}, _file)
            SELECT {col_names}, '{filename}'
            FROM read_csv('{tmp}', delim='\t', header=false,
                          columns={{{col_schema}}}, ignore_errors=true)
        """)
        return con.execute(f"SELECT count(*) FROM {table} WHERE _file=?", [filename]).fetchone()[0]
    except Exception as e:
        print(f"  [load] ОШИБКА {table}: {e}")
        return 0
    finally:
        tmp.unlink(missing_ok=True)


def is_loaded(filename: str) -> bool:
    return con.execute("SELECT 1 FROM loaded_files WHERE filename=?", [filename]).fetchone() is not None


def mark_loaded(filename: str):
    con.execute("INSERT OR IGNORE INTO loaded_files VALUES (?, now())", [filename])


async def get_latest_urls() -> dict:
    async with httpx.AsyncClient(timeout=10) as client:
        try:
            r = await client.get(LASTUPDATE_URL)
            r.raise_for_status()
            urls = {}
            for line in r.text.strip().splitlines():
                parts = line.split()
                if len(parts) >= 3:
                    if "export.CSV.zip" in parts[2]:
                        urls["export"] = parts[2]
                    elif "gkg.csv.zip" in parts[2]:
                        urls["gkg"] = parts[2]
            return urls
        except Exception as e:
            print(f"  [lastupdate] ОШИБКА: {e}")
            return {}

# ─── PIPELINE LOOP ────────────────────────────────────────────────────────────

async def pipeline_loop():
    await asyncio.sleep(2)  # дать серверу запуститься
    while True:
        pipeline_status["running"] = True
        pipeline_status["error"] = None
        print(f"\n── Pipeline poll ──────────────────────")
        try:
            urls = await get_latest_urls()
            for kind, table, cols in [
                ("export", "events", EVENT_COLS),
                ("gkg",    "gkg",    GKG_COLS),
            ]:
                url = urls.get(kind)
                if not url:
                    continue
                fname = url.split("/")[-1]
                async with db_lock:
                    already = is_loaded(fname)
                if already:
                    print(f"  {kind}: уже загружен {fname}")
                    continue

                print(f"  {kind}: скачиваю {fname}...", end=" ", flush=True)
                data = await fetch_zip(url)
                if not data:
                    continue
                csv = extract_csv(data)
                if not csv:
                    continue

                async with db_lock:
                    n = load_csv(csv, table, cols, fname)
                    mark_loaded(fname)

                pipeline_status["last_file"] = fname
                print(f"{n} записей")

        except Exception as e:
            pipeline_status["error"] = str(e)
            print(f"  [pipeline] ОШИБКА: {e}")
        finally:
            pipeline_status["running"] = False
            from datetime import datetime
            pipeline_status["last_run"] = datetime.now().isoformat()

        print(f"  следующий опрос через {POLL_INTERVAL // 60} мин")
        await asyncio.sleep(POLL_INTERVAL)


@app.on_event("startup")
async def startup():
    init_db()
    asyncio.create_task(pipeline_loop())

# ─── PROFILES API ─────────────────────────────────────────────────────────────

class Profile(BaseModel):
    id: Optional[str] = None
    name: str
    keywords: list[str]
    active: bool = True


def load_profiles() -> list:
    if not PROFILES_PATH.exists():
        return []
    return json.loads(PROFILES_PATH.read_text())


def save_profiles(profiles: list):
    PROFILES_PATH.write_text(json.dumps(profiles, ensure_ascii=False, indent=2))


@app.get("/profiles")
def list_profiles():
    return load_profiles()


@app.post("/profiles")
def create_profile(p: Profile):
    profiles = load_profiles()
    p.id = str(uuid.uuid4())[:8]
    profiles.append(p.model_dump())
    save_profiles(profiles)
    return p


@app.put("/profiles/{pid}")
def update_profile(pid: str, p: Profile):
    profiles = load_profiles()
    for i, ex in enumerate(profiles):
        if ex["id"] == pid:
            p.id = pid
            profiles[i] = p.model_dump()
            save_profiles(profiles)
            return p
    raise HTTPException(404)


@app.delete("/profiles/{pid}")
def delete_profile(pid: str):
    profiles = [p for p in load_profiles() if p["id"] != pid]
    save_profiles(profiles)
    return {"ok": True}

# ─── DB API ───────────────────────────────────────────────────────────────────

@app.get("/db/stats")
async def db_stats():
    async with db_lock:
        try:
            events  = con.execute("SELECT count(*) FROM events").fetchone()[0]
            gkg_cnt = con.execute("SELECT count(*) FROM gkg").fetchone()[0]
            files   = con.execute("SELECT count(*) FROM loaded_files").fetchone()[0]
            latest  = con.execute("SELECT max(DateAdded) FROM events").fetchone()[0]
            return {
                "events": events, "gkg": gkg_cnt,
                "files": files, "latest_update": latest,
                "pipeline": pipeline_status,
            }
        except Exception as e:
            return {"error": str(e)}


def build_keyword_where(profiles_list, profile_id, q, text_cols):
    keywords = []
    if q:
        keywords.append(q.replace("'", "''"))
    if profile_id:
        profile = next((p for p in profiles_list if p["id"] == profile_id), None)
        if profile:
            keywords.extend(kw.replace("'", "''") for kw in profile["keywords"])

    if not keywords:
        return "", keywords

    conds = []
    for kw in keywords:
        checks = " OR ".join(f'"{c}" ILIKE \'%{kw}%\'' for c in text_cols)
        conds.append(f"({checks})")
    return f"WHERE {' OR '.join(conds)}", keywords


@app.get("/db/search")
async def search_events(q: str = "", profile_id: str = "", limit: int = 100, offset: int = 0):
    where, _ = build_keyword_where(load_profiles(), profile_id or None, q, EVENT_TEXT_COLS)
    async with db_lock:
        try:
            total = con.execute(f"SELECT count(*) FROM events {where}").fetchone()[0]
            rows  = con.execute(f"""
                SELECT GlobalEventID, Day, Actor1Name, Actor1CountryCode,
                       Actor2Name, Actor2CountryCode, ActionGeo_FullName,
                       EventCode, GoldsteinScale, AvgTone, NumMentions, SourceURL, _file
                FROM events {where}
                ORDER BY Day DESC, CAST(NumMentions AS INTEGER) DESC
                LIMIT {limit} OFFSET {offset}
            """).fetchall()
        except Exception as e:
            raise HTTPException(500, str(e))

    keys = ["id","day","actor1","actor1_country","actor2","actor2_country",
            "geo","event_code","goldstein","tone","mentions","url","file"]
    return {"total": total, "rows": [dict(zip(keys, r)) for r in rows]}


@app.get("/db/gkg")
async def search_gkg(q: str = "", profile_id: str = "", limit: int = 100, offset: int = 0):
    GKG_TEXT = ["V1Persons", "V2Persons", "DocumentIdentifier"]
    where, _ = build_keyword_where(load_profiles(), profile_id or None, q, GKG_TEXT)
    async with db_lock:
        try:
            total = con.execute(f"SELECT count(*) FROM gkg {where}").fetchone()[0]
            rows  = con.execute(f"""
                SELECT DATE, SourceCommonName, DocumentIdentifier,
                       V1Persons, V2Persons, V1Themes, V1Tone, _file
                FROM gkg {where}
                ORDER BY DATE DESC
                LIMIT {limit} OFFSET {offset}
            """).fetchall()
        except Exception as e:
            raise HTTPException(500, str(e))

    result = []
    for date, source, url, v1p, v2p, themes, tone, file in rows:
        persons = []
        if v2p:
            for entry in v2p.split(";"):
                name = entry.split(",")[0].strip()
                if name:
                    persons.append(name)
        elif v1p:
            persons = [p.strip() for p in v1p.split(";") if p.strip()]

        tone_val = None
        if tone:
            try:
                tone_val = round(float(tone.split(",")[0]), 2)
            except Exception:
                pass

        result.append({
            "date": date, "source": source, "url": url,
            "persons": persons[:10],
            "themes": (themes or "").split(";")[:5],
            "tone": tone_val, "file": file,
        })

    return {"total": total, "rows": result}


@app.get("/db/files")
async def loaded_files_list():
    async with db_lock:
        rows = con.execute(
            "SELECT filename, loaded_at FROM loaded_files ORDER BY loaded_at DESC LIMIT 50"
        ).fetchall()
    return [{"filename": r[0], "loaded_at": str(r[1])} for r in rows]


if __name__ == "__main__":
    uvicorn.run("server:app", host="0.0.0.0", port=8000, reload=False)
