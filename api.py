import json
import subprocess
import sys
from pathlib import Path
from typing import Optional

import duckdb
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

DB_PATH = Path(__file__).parent.parent / "gdelt.duckdb"
PROFILES_PATH = Path(__file__).parent / "profiles.json"

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


def get_con():
    return duckdb.connect(str(DB_PATH), read_only=True)


def load_profiles() -> list:
    if not PROFILES_PATH.exists():
        return []
    return json.loads(PROFILES_PATH.read_text())


def save_profiles(profiles: list):
    PROFILES_PATH.write_text(json.dumps(profiles, ensure_ascii=False, indent=2))


# ─── PROFILES ─────────────────────────────────────────────────────────────────

class Profile(BaseModel):
    id: Optional[str] = None
    name: str
    keywords: list[str]
    active: bool = True


@app.get("/profiles")
def list_profiles():
    return load_profiles()


@app.post("/profiles")
def create_profile(p: Profile):
    profiles = load_profiles()
    import uuid
    p.id = str(uuid.uuid4())[:8]
    profiles.append(p.model_dump())
    save_profiles(profiles)
    return p


@app.put("/profiles/{pid}")
def update_profile(pid: str, p: Profile):
    profiles = load_profiles()
    for i, existing in enumerate(profiles):
        if existing["id"] == pid:
            p.id = pid
            profiles[i] = p.model_dump()
            save_profiles(profiles)
            return p
    raise HTTPException(404, "not found")


@app.delete("/profiles/{pid}")
def delete_profile(pid: str):
    profiles = load_profiles()
    profiles = [p for p in profiles if p["id"] != pid]
    save_profiles(profiles)
    return {"ok": True}


# ─── DATABASE ─────────────────────────────────────────────────────────────────

@app.get("/db/stats")
def db_stats():
    try:
        con = get_con()
        events = con.execute("SELECT count(*) FROM events").fetchone()[0]
        files = con.execute("SELECT count(*) FROM loaded_files").fetchone()[0]
        latest = con.execute("SELECT max(DateAdded) FROM events").fetchone()[0]
        con.close()
        return {"events": events, "files": files, "latest_update": latest}
    except Exception as e:
        return {"events": 0, "files": 0, "latest_update": None, "error": str(e)}


@app.get("/db/search")
def search(
    q: str = "",
    profile_id: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
):
    TEXT_COLS = [
        "Actor1Name", "Actor1CountryCode", "Actor2Name", "Actor2CountryCode",
        "Actor1Geo_FullName", "Actor2Geo_FullName", "ActionGeo_FullName", "SourceURL",
    ]

    conditions = []

    if q:
        col_checks = " OR ".join(f'"{c}" ILIKE \'%{q}%\'' for c in TEXT_COLS)
        conditions.append(f"({col_checks})")

    if profile_id:
        profiles = load_profiles()
        profile = next((p for p in profiles if p["id"] == profile_id), None)
        if profile:
            kw_conditions = []
            for kw in profile["keywords"]:
                kw = kw.replace("'", "''")
                col_checks = " OR ".join(f'"{c}" ILIKE \'%{kw}%\'' for c in TEXT_COLS)
                kw_conditions.append(f"({col_checks})")
            if kw_conditions:
                conditions.append(f"({' OR '.join(kw_conditions)})")

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    try:
        con = get_con()
        total = con.execute(f"SELECT count(*) FROM events {where}").fetchone()[0]
        rows = con.execute(f"""
            SELECT
                GlobalEventID, Day, Actor1Name, Actor1CountryCode,
                Actor2Name, Actor2CountryCode,
                ActionGeo_FullName, EventCode, GoldsteinScale,
                AvgTone, NumMentions, SourceURL, _file
            FROM events
            {where}
            ORDER BY Day DESC, NumMentions DESC
            LIMIT {limit} OFFSET {offset}
        """).fetchall()
        con.close()

        cols = [
            "id", "day", "actor1", "actor1_country",
            "actor2", "actor2_country",
            "geo", "event_code", "goldstein",
            "tone", "mentions", "url", "file",
        ]
        return {
            "total": total,
            "rows": [dict(zip(cols, r)) for r in rows],
        }
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/db/gkg")
def search_gkg(
    q: str = "",
    profile_id: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
):
    conditions = []

    keywords = []
    if q:
        keywords.append(q)
    if profile_id:
        profiles = load_profiles()
        profile = next((p for p in profiles if p["id"] == profile_id), None)
        if profile:
            keywords.extend(profile["keywords"])

    for kw in keywords:
        kw = kw.replace("'", "''")
        conditions.append(
            f'("V1Persons" ILIKE \'%{kw}%\' OR "V2Persons" ILIKE \'%{kw}%\' OR "DocumentIdentifier" ILIKE \'%{kw}%\')'
        )

    where = f"WHERE {' OR '.join(conditions)}" if conditions else ""

    try:
        con = get_con()

        # проверяем что таблица существует
        tables = [r[0] for r in con.execute("SHOW TABLES").fetchall()]
        if "gkg" not in tables:
            return {"total": 0, "rows": []}

        total = con.execute(f"SELECT count(*) FROM gkg {where}").fetchone()[0]
        rows = con.execute(f"""
            SELECT
                DATE, SourceCommonName, DocumentIdentifier,
                V1Persons, V2Persons, V1Themes, V1Tone, _file
            FROM gkg
            {where}
            ORDER BY DATE DESC
            LIMIT {limit} OFFSET {offset}
        """).fetchall()
        con.close()

        result = []
        for r in rows:
            date, source, url, v1p, v2p, themes, tone, file = r
            # Парсим V2Persons: "Name,offset;Name2,offset2" → ["Name", "Name2"]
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
                "date": date,
                "source": source,
                "url": url,
                "persons": persons[:10],
                "themes": (themes or "").split(";")[:5],
                "tone": tone_val,
                "file": file,
            })

        return {"total": total, "rows": result}
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/db/files")
def loaded_files():
    try:
        con = get_con()
        rows = con.execute(
            "SELECT filename, loaded_at FROM loaded_files ORDER BY loaded_at DESC LIMIT 50"
        ).fetchall()
        con.close()
        return [{"filename": r[0], "loaded_at": str(r[1])} for r in rows]
    except Exception as e:
        return []


if __name__ == "__main__":
    uvicorn.run("api:app", host="0.0.0.0", port=8000, reload=True)
