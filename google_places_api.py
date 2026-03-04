#!/usr/bin/env python3
import asyncio
import json
import os
import sqlite3
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import AsyncGenerator, Dict, List, Optional

import googlemaps
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

load_dotenv()  # reads .env from cwd — place your .env next to this file on the server

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "places.db")
GOOGLE_PAGE_LIMIT = 3
GOOGLE_PAGE_DELAY_SEC = 2.0

LA_SUB_AREAS: List[str] = [
    "Downtown Los Angeles", "Hollywood, Los Angeles", "Santa Monica", "Venice, Los Angeles",
    "Koreatown, Los Angeles", "Silver Lake, Los Angeles", "Echo Park, Los Angeles",
    "Westwood, Los Angeles", "Culver City", "Pasadena", "Long Beach", "Glendale",
    "Burbank", "Inglewood", "Torrance", "Redondo Beach", "Manhattan Beach", "El Segundo",
    "Marina del Rey", "Westchester, Los Angeles", "Hawthorne", "Gardena", "Lawndale",
    "Lynwood", "South Gate", "Huntington Park", "Boyle Heights, Los Angeles", "East Los Angeles",
    "Monterey Park", "Alhambra", "San Gabriel", "Arcadia", "South Pasadena", "San Marino",
    "North Hollywood", "Studio City", "Sherman Oaks", "Encino", "Tarzana", "Woodland Hills",
    "Canoga Park", "Reseda", "Van Nuys", "Panorama City", "Northridge", "Chatsworth",
    "Sylmar", "Pacoima", "Sun Valley", "Granada Hills", "Mission Hills", "San Fernando",
    "Compton", "Carson", "Lakewood", "Bellflower", "Norwalk", "Downey", "Whittier",
    "La Mirada", "Cerritos", "Artesia", "Bell Gardens", "Commerce", "Montebello",
    "Pico Rivera", "Santa Fe Springs", "La Habra", "Fullerton", "Brea", "Placentia",
    "Anaheim", "Garden Grove", "Westminster", "Fountain Valley", "Huntington Beach",
    "Newport Beach", "Irvine", "Costa Mesa", "Santa Ana", "Orange", "Tustin",
]
LA_SUB_AREAS.extend([f"{z}" for z in range(90001, 90100)])
LA_SUB_AREAS.extend([f"{z}" for z in range(90101, 90190)])
LA_SUB_AREAS.extend([f"{z}" for z in range(90210, 90300)])
LA_SUB_AREAS.extend([f"{z}" for z in range(90301, 90314)])
LA_SUB_AREAS.extend([f"{z}" for z in range(90401, 90406)])
LA_SUB_AREAS.extend([f"{z}" for z in range(90501, 90511)])
LA_SUB_AREAS.extend([f"{z}" for z in range(90601, 90611)])
LA_SUB_AREAS.extend([f"{z}" for z in range(90701, 90724)])
LA_SUB_AREAS.extend([f"{z}" for z in range(90801, 90816)])
LA_SUB_AREAS.extend([f"{z}" for z in range(91001, 91190)])
LA_SUB_AREAS.extend([f"{z}" for z in range(91201, 91215)])
LA_SUB_AREAS.extend([f"{z}" for z in range(91301, 91395)])
LA_SUB_AREAS.extend([f"{z}" for z in range(91401, 91610)])
LA_SUB_AREAS.extend([f"{z}" for z in range(91701, 91712)])
LA_SUB_AREAS.extend([f"{z}" for z in range(91801, 91900)])


def _is_los_angeles(location: str) -> bool:
    n = location.strip().lower()
    return n in ("los angeles", "la", "los angeles, ca", "los angeles ca", "la, ca")


def _get_search_areas(location: str, max_results: int) -> List[str]:
    if max_results <= 60:
        return [location]
    if _is_los_angeles(location):
        return LA_SUB_AREAS
    return [location]


def fetch_places(
    gmaps_client: googlemaps.Client, location_query: str, max_results: int
) -> List[Dict]:
    results: List[Dict] = []
    page_count = 0
    response = gmaps_client.places(query=f"restaurants in {location_query}")

    while response and page_count < GOOGLE_PAGE_LIMIT and len(results) < max_results:
        for place in response.get("results", []):
            results.append(place)
            if len(results) >= max_results:
                break

        next_token = response.get("next_page_token")
        if not next_token or len(results) >= max_results:
            break

        page_count += 1
        time.sleep(GOOGLE_PAGE_DELAY_SEC)
        response = gmaps_client.places(
            query=f"restaurants in {location_query}", page_token=next_token
        )

    return results[:max_results]


def fetch_place_details(
    gmaps_client: googlemaps.Client, place_id: str
) -> Dict[str, Optional[str]]:
    fields = [
        "name", "formatted_address", "international_phone_number",
        "website", "place_id", "rating", "user_ratings_total",
    ]
    detail = gmaps_client.place(place_id=place_id, fields=fields).get("result", {})
    return {
        "name": detail.get("name"),
        "formatted_address": detail.get("formatted_address"),
        "international_phone_number": detail.get("international_phone_number"),
        "website": detail.get("website"),
        "place_id": detail.get("place_id"),
        "rating": detail.get("rating"),
        "user_ratings_total": detail.get("user_ratings_total"),
    }


# ---- DB ----

def init_db() -> None:
    con = sqlite3.connect(DB_PATH)
    con.executescript("""
        CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY,
            location TEXT,
            max_results INTEGER,
            status TEXT,
            created_at TEXT,
            total INTEGER DEFAULT 0,
            fetched INTEGER DEFAULT 0,
            error_msg TEXT
        );
        CREATE TABLE IF NOT EXISTS places (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT,
            name TEXT,
            formatted_address TEXT,
            international_phone_number TEXT,
            website TEXT,
            place_id TEXT,
            rating REAL,
            user_ratings_total INTEGER
        );
    """)
    con.close()


def _db_get_job(job_id: str) -> Optional[Dict]:
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    try:
        row = con.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None
    finally:
        con.close()


def _db_list_jobs() -> List[Dict]:
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "SELECT id, location, max_results, status, created_at, total, fetched, error_msg "
            "FROM jobs ORDER BY created_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def _db_update_job(job_id: str, **kwargs) -> None:
    sets = ", ".join(f"{k} = ?" for k in kwargs)
    vals = list(kwargs.values()) + [job_id]
    con = sqlite3.connect(DB_PATH)
    try:
        con.execute(f"UPDATE jobs SET {sets} WHERE id = ?", vals)
        con.commit()
    finally:
        con.close()


def _db_insert_place(job_id: str, place: Dict) -> None:
    con = sqlite3.connect(DB_PATH)
    try:
        con.execute(
            "INSERT INTO places "
            "(job_id, name, formatted_address, international_phone_number, "
            "website, place_id, rating, user_ratings_total) VALUES (?,?,?,?,?,?,?,?)",
            (
                job_id,
                place.get("name"),
                place.get("formatted_address"),
                place.get("international_phone_number"),
                place.get("website"),
                place.get("place_id"),
                place.get("rating"),
                place.get("user_ratings_total"),
            ),
        )
        con.execute("UPDATE jobs SET fetched = fetched + 1 WHERE id = ?", (job_id,))
        con.commit()
    finally:
        con.close()


def _db_get_places(job_id: str, offset: int = 0) -> List[Dict]:
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "SELECT name, formatted_address, international_phone_number, website, "
            "place_id, rating, user_ratings_total "
            "FROM places WHERE job_id = ? ORDER BY id LIMIT -1 OFFSET ?",
            (job_id, offset),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


# ---- Worker ----

job_queue: asyncio.Queue = asyncio.Queue()


async def _run_job(job_id: str) -> None:
    await asyncio.to_thread(_db_update_job, job_id, status="running")

    gmaps_key = os.getenv("GOOGLE_MAPS_API_KEY")
    if not gmaps_key:
        await asyncio.to_thread(
            _db_update_job, job_id,
            status="error", error_msg="Missing GOOGLE_MAPS_API_KEY in environment."
        )
        return

    try:
        gmaps_client = googlemaps.Client(key=gmaps_key)
        job = await asyncio.to_thread(_db_get_job, job_id)
        location = job["location"]
        max_results = job["max_results"]
        areas = _get_search_areas(location, max_results)

        # Phase 1: collect place IDs
        if len(areas) == 1:
            places = await asyncio.to_thread(fetch_places, gmaps_client, areas[0], max_results)
        else:
            seen: set = set()
            places: List[Dict] = []
            for area in areas:
                if len(places) >= max_results:
                    break
                batch = await asyncio.to_thread(fetch_places, gmaps_client, area, 60)
                for p in batch:
                    pid = p.get("place_id")
                    if pid and pid not in seen:
                        seen.add(pid)
                        places.append(p)
                        if len(places) >= max_results:
                            break
            places = places[:max_results]

        await asyncio.to_thread(_db_update_job, job_id, total=len(places))

        # Phase 2: fetch details for each place
        for place in places:
            pid = place.get("place_id")
            if not pid:
                continue
            details = await asyncio.to_thread(fetch_place_details, gmaps_client, pid)
            await asyncio.to_thread(_db_insert_place, job_id, details)

        await asyncio.to_thread(_db_update_job, job_id, status="done")

    except Exception as exc:
        await asyncio.to_thread(_db_update_job, job_id, status="error", error_msg=str(exc))


async def _worker() -> None:
    while True:
        job_id = await job_queue.get()
        try:
            await _run_job(job_id)
        finally:
            job_queue.task_done()


# ---- Lifespan ----

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    # Orphaned jobs from a previous server run can never complete — mark them as error
    con = sqlite3.connect(DB_PATH)
    try:
        con.execute(
            "UPDATE jobs SET status='error', error_msg='Server restarted' "
            "WHERE status IN ('running', 'queued')"
        )
        con.commit()
    finally:
        con.close()
    task = asyncio.create_task(_worker())
    yield
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


app = FastAPI(title="Google Places Scraper API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---- Endpoints ----

class JobRequest(BaseModel):
    location: str = "Los Angeles, CA"
    max_results: int = 60


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@app.post("/jobs", status_code=201)
async def create_job(req: JobRequest):
    job_id = str(uuid.uuid4())
    created_at = datetime.now(timezone.utc).isoformat()
    con = sqlite3.connect(DB_PATH)
    try:
        con.execute(
            "INSERT INTO jobs (id, location, max_results, status, created_at) VALUES (?,?,?,?,?)",
            (job_id, req.location, req.max_results, "queued", created_at),
        )
        con.commit()
    finally:
        con.close()
    await job_queue.put(job_id)
    return {"job_id": job_id}


@app.get("/jobs")
async def list_jobs():
    return await asyncio.to_thread(_db_list_jobs)


@app.get("/jobs/{job_id}")
async def get_job(job_id: str):
    job = await asyncio.to_thread(_db_get_job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


async def _stream_job(job_id: str) -> AsyncGenerator[str, None]:
    # Replay all stored places so reconnecting clients catch up instantly
    sent = 0
    rows = await asyncio.to_thread(_db_get_places, job_id, 0)
    for row in rows:
        yield _sse("place", row)
        sent += 1

    job = await asyncio.to_thread(_db_get_job, job_id)
    if not job:
        yield _sse("job_error", {"message": "Job not found"})
        return

    # Emit current progress snapshot
    if job["total"] > 0:
        yield _sse("progress", {
            "current": job["fetched"],
            "total": job["total"],
            "message": f"Fetched {job['fetched']} / {job['total']}",
        })

    # Handle terminal states immediately
    if job["status"] == "done":
        yield _sse("done", {"total": job["fetched"]})
        return
    if job["status"] == "error":
        yield _sse("job_error", {"message": job.get("error_msg") or "Unknown error"})
        return

    # Poll for new results until job finishes
    heartbeat = 0
    while True:
        await asyncio.sleep(0.5)
        heartbeat += 1

        new_rows = await asyncio.to_thread(_db_get_places, job_id, sent)
        for row in new_rows:
            yield _sse("place", row)
            sent += 1

        job = await asyncio.to_thread(_db_get_job, job_id)
        if not job:
            break

        if job["total"] > 0:
            yield _sse("progress", {
                "current": job["fetched"],
                "total": job["total"],
                "message": f"Fetched {job['fetched']} / {job['total']}",
            })
        elif heartbeat % 10 == 0:
            # Phase 1 still running — send a heartbeat every ~5s so the client knows we're alive
            yield _sse("progress", {
                "current": 0,
                "total": 0,
                "message": "Searching for places, this may take a while...",
            })

        if job["status"] == "done":
            yield _sse("done", {"total": job["fetched"]})
            break
        if job["status"] == "error":
            yield _sse("job_error", {"message": job.get("error_msg") or "Unknown error"})
            break


@app.get("/jobs/{job_id}/stream")
async def stream_job(job_id: str):
    job = await asyncio.to_thread(_db_get_job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return StreamingResponse(
        _stream_job(job_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/jobs/{job_id}/results")
async def get_results(job_id: str):
    job = await asyncio.to_thread(_db_get_job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return await asyncio.to_thread(_db_get_places, job_id, 0)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("google_places_api:app", host="0.0.0.0", port=8000, reload=True)
