#!/usr/bin/env python3
import asyncio
import json
import os
import time
from pathlib import Path
from typing import AsyncGenerator, Dict, List, Optional

import googlemaps
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

load_dotenv(dotenv_path=Path(__file__).parent.parent / "grangou" / ".env")

app = FastAPI(title="Google Places Scraper API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://localhost:3000"],
    allow_methods=["*"],
    allow_headers=["*"],
)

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


def _event(payload: dict) -> str:
    return f"data: {json.dumps(payload)}\n\n"


class ScrapeRequest(BaseModel):
    location: str = "Los Angeles, CA"
    max_results: int = 60


async def scrape_stream(location: str, max_results: int) -> AsyncGenerator[str, None]:
    gmaps_key = os.getenv("GOOGLE_MAPS_API_KEY")
    if not gmaps_key:
        yield _event({"type": "error", "message": "Missing GOOGLE_MAPS_API_KEY in environment."})
        return

    try:
        gmaps_client = googlemaps.Client(key=gmaps_key)
        areas = _get_search_areas(location, max_results)

        # --- Phase 1: collect place IDs ---
        if len(areas) == 1:
            yield _event({"type": "status", "message": f"Searching for restaurants in {location}..."})
            places = await asyncio.to_thread(fetch_places, gmaps_client, areas[0], max_results)
            yield _event({"type": "status", "message": f"Found {len(places)} places. Starting detail fetch..."})
        else:
            # Multi-area: stream per-area progress
            seen_place_ids: set = set()
            places: List[Dict] = []
            for i, area in enumerate(areas, 1):
                if len(places) >= max_results:
                    break
                yield _event({
                    "type": "status",
                    "message": f"Searching area {i}/{len(areas)}: {area}  ({len(places)} found so far)",
                })
                batch = await asyncio.to_thread(fetch_places, gmaps_client, area, 60)
                for place in batch:
                    pid = place.get("place_id")
                    if pid and pid not in seen_place_ids:
                        seen_place_ids.add(pid)
                        places.append(place)
                        if len(places) >= max_results:
                            break
            places = places[:max_results]
            yield _event({"type": "status", "message": f"Collected {len(places)} unique places. Fetching details..."})

        # --- Phase 2: fetch details for each place ---
        total = len(places)
        for i, place in enumerate(places, 1):
            place_id = place.get("place_id")
            if not place_id:
                continue
            details = await asyncio.to_thread(fetch_place_details, gmaps_client, place_id)
            yield _event({"type": "place", "data": details})
            yield _event({
                "type": "progress",
                "current": i,
                "total": total,
                "message": f"Fetched details {i} / {total}",
            })

        yield _event({"type": "done", "total": total})

    except Exception as exc:
        yield _event({"type": "error", "message": str(exc)})


@app.post("/scrape")
async def scrape(req: ScrapeRequest) -> StreamingResponse:
    return StreamingResponse(
        scrape_stream(req.location, req.max_results),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("google_places_api:app", host="0.0.0.0", port=8000, reload=True)
