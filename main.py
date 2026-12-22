
import asyncio
import json
import math

import sqlite3
import time

from datetime import datetime, timezone
from pathlib import Path

import httpx

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field


# ============================================================
# APPLICATION CONFIGURATION
# ============================================================

app = FastAPI(
    title="RoutePilot",
    description="Smart Journey Planner",
    version="3.0.0"
)

templates = Jinja2Templates(directory="templates")

BASE_DIR = Path(__file__).resolve().parent
DATABASE_PATH = BASE_DIR / "routepilot.db"

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
VALHALLA_URL = "https://valhalla1.openstreetmap.de/route"
WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"

USER_AGENT = "RoutePilot/3.0 (personal journey planner)"



geocode_cache = {}
suggestion_cache = {}

geocode_lock = asyncio.Lock()
last_geocode_request = 0.0


# ============================================================
# DATABASE
# ============================================================

def get_db_connection():
    connection = sqlite3.connect(
        DATABASE_PATH,
        timeout=15
    )

    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")

    return connection


def initialize_database():

    connection = get_db_connection()
            # Migrate existing completed_trips table to allow
        # NULL actual metrics for manually completed journeys.

    table_info = connection.execute(
            "PRAGMA table_info(completed_trips)"
        ).fetchall()

    columns = {
            row["name"]: row
            for row in table_info
        }

    needs_migration = bool(columns) and (
    columns.get("actual_distance_km", {"notnull": 0})["notnull"] == 1
    or columns.get("actual_duration_min", {"notnull": 0})["notnull"] == 1
)
    if needs_migration:

            connection.execute("PRAGMA foreign_keys = OFF")
            connection.execute("BEGIN IMMEDIATE")

            try:

                connection.execute("""
                    ALTER TABLE completed_trips
                    RENAME TO completed_trips_old
                """)

                connection.execute("""
                    CREATE TABLE completed_trips (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        journey_id INTEGER,
                        origin TEXT NOT NULL,
                        destination TEXT NOT NULL,
                        planned_distance_km REAL,
                        actual_distance_km REAL,
                        planned_duration_min REAL,
                        actual_duration_min REAL,
                        route_option INTEGER DEFAULT 1,
                        completed_at TEXT NOT NULL,
                        FOREIGN KEY(journey_id)
                            REFERENCES journeys(id)
                            ON DELETE SET NULL
                    )
                """)

                connection.execute("""
                    INSERT INTO completed_trips (
                        id,
                        journey_id,
                        origin,
                        destination,
                        planned_distance_km,
                        actual_distance_km,
                        planned_duration_min,
                        actual_duration_min,
                        route_option,
                        completed_at
                    )
                    SELECT
                        id,
                        journey_id,
                        origin,
                        destination,
                        planned_distance_km,
                        actual_distance_km,
                        planned_duration_min,
                        actual_duration_min,
                        route_option,
                        completed_at
                    FROM completed_trips_old
                """)

                connection.execute(
                    "DROP TABLE completed_trips_old"
                )

                connection.commit()

            except Exception:
                connection.rollback()
                raise

            finally:
                connection.execute("PRAGMA foreign_keys = ON")

    try:

        connection.execute("""
            CREATE TABLE IF NOT EXISTS journeys (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                origin TEXT NOT NULL,
                destination TEXT NOT NULL,
                distance_km REAL NOT NULL,
                duration_min REAL NOT NULL,
                route_option INTEGER DEFAULT 1,
                geometry TEXT,
                created_at TEXT NOT NULL
            )
        """)

        connection.execute("""
    CREATE TABLE IF NOT EXISTS completed_trips (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        journey_id INTEGER,
        origin TEXT NOT NULL,
        destination TEXT NOT NULL,
        planned_distance_km REAL,
        actual_distance_km REAL,
        planned_duration_min REAL,
        actual_duration_min REAL,
        route_option INTEGER DEFAULT 1,
        completed_at TEXT NOT NULL,
        FOREIGN KEY(journey_id)
            REFERENCES journeys(id)
            ON DELETE SET NULL
    )
""")
        connection.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_completed_trips_date
            ON completed_trips(completed_at)
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_journeys_created
            ON journeys(created_at)
        """)

        connection.commit()

    finally:
        connection.close()


@app.on_event("startup")
async def startup_event():
    initialize_database()


def current_timestamp():

    return datetime.now(timezone.utc).isoformat()





# ============================================================
# PAGE ROUTES
# ============================================================

@app.get("/", response_class=HTMLResponse)
async def home(request: Request):

    return templates.TemplateResponse(
        request=request,
        name="index.html"
    )


@app.get("/saved-journeys", response_class=HTMLResponse)
async def saved_journeys_page(request: Request):

    return templates.TemplateResponse(
        request=request,
        name="saved_journeys.html"
    )


@app.get("/travel-analytics", response_class=HTMLResponse)
async def travel_analytics_page(request: Request):

    return templates.TemplateResponse(
        request=request,
        name="travel_analytics.html"
    )


@app.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request):

    return templates.TemplateResponse(
        request=request,
        name="settings.html"
    )


# ============================================================
# LOCATION GEOCODING
# ============================================================

async def geocode_location(place: str):

    global last_geocode_request

    place = place.strip()

    if not place:
        raise HTTPException(
            status_code=400,
            detail="Please enter a location."
        )

    cache_key = place.lower()

    if cache_key in geocode_cache:
        return geocode_cache[cache_key]

    async with geocode_lock:

        if cache_key in geocode_cache:
            return geocode_cache[cache_key]

        wait_time = 1.1 - (
            time.monotonic() - last_geocode_request
        )

        if wait_time > 0:
            await asyncio.sleep(wait_time)

        try:

            async with httpx.AsyncClient(timeout=20) as client:

                response = await client.get(
                    NOMINATIM_URL,
                    params={
                        "q": place,
                        "format": "jsonv2",
                        "limit": 1
                    },
                    headers={"User-Agent": USER_AGENT}
                )

                last_geocode_request = time.monotonic()

                response.raise_for_status()
                results = response.json()

        except httpx.HTTPError:

            raise HTTPException(
                status_code=502,
                detail="Location search service is unavailable."
            )

        if not results:

            raise HTTPException(
                status_code=404,
                detail=f"Location not found: {place}"
            )

        location = {
            "name": results[0]["display_name"],
            "lat": float(results[0]["lat"]),
            "lon": float(results[0]["lon"])
        }

        geocode_cache[cache_key] = location

        return location


# ============================================================
# LOCATION AUTOCOMPLETE
# ============================================================

@app.get("/api/suggestions")
async def location_suggestions(q: str):

    query = q.strip()

    if len(query) < 2:
        return {"suggestions": []}

    cache_key = query.lower()

    if cache_key in suggestion_cache:

        return {
            "suggestions": suggestion_cache[cache_key]
        }

    try:

        async with httpx.AsyncClient(timeout=8) as client:

            response = await client.get(
                GEOCODING_URL,
                params={
                    "name": query,
                    "count": 8,
                    "language": "en",
                    "format": "json"
                }
            )

            response.raise_for_status()
            data = response.json()

    except httpx.HTTPError:

        raise HTTPException(
            status_code=502,
            detail="Location search service is temporarily unavailable."
        )

    suggestions = []
    seen = set()

    for place in data.get("results", []):

        name = place.get("name")

        if not name:
            continue

        parts = []

        for value in [
            name,
            place.get("admin2"),
            place.get("admin1"),
            place.get("country")
        ]:

            if value and value not in parts:
                parts.append(value)

        label = ", ".join(parts)

        if label.lower() in seen:
            continue

        seen.add(label.lower())

        suggestions.append({
            "name": name,
            "label": label,
            "lat": place.get("latitude"),
            "lon": place.get("longitude")
        })

    suggestion_cache[cache_key] = suggestions

    return {"suggestions": suggestions}


# ============================================================
# LOCATION SEARCH
# ============================================================

@app.get("/api/geocode")
async def search_location(q: str):

    return await geocode_location(q)



# ============================================================
# ROUTE CALCULATION
# ============================================================
AVERAGE_SPEED_KMH = 45
@app.get("/api/route")

async def calculate_route(origin: str, destination: str):

    start = await geocode_location(origin)
    end = await geocode_location(destination)

    locations = [
        {"lat": start["lat"], "lon": start["lon"]},
        {"lat": end["lat"], "lon": end["lon"]}
    ]

    payload = {
        "locations": locations,
        "costing": "auto",
        "alternates": 3,
        "units": "kilometers",
        "format": "osrm",
        "shape_format": "geojson",
        "directions_type": "none"
    }

    headers = {
        "X-Client-Id": "RoutePilotJourneyPlanner"
    }

    try:
        async with httpx.AsyncClient(timeout=60) as client:

            response = await client.post(
                VALHALLA_URL,
                json=payload,
                headers=headers
            )

            response.raise_for_status()
            data = response.json()

    except httpx.HTTPError:
        raise HTTPException(
            status_code=502,
            detail="Routing service is unavailable."
        )

    candidates = data.get("routes", [])

    routes = []
    seen_routes = set()

    for route in candidates:

        geometry = route.get("geometry")
        distance = route.get("distance")
        duration = route.get("duration")

        if (
            not geometry
            or not geometry.get("coordinates")
            or distance is None
            or duration is None
            or distance <= 0
            or duration <= 0
        ):
            continue

        fingerprint = tuple(
            (round(point[0], 4), round(point[1], 4))
            for point in geometry["coordinates"]
        )

        if fingerprint in seen_routes:
            continue

        seen_routes.add(fingerprint)

        distance_km = distance / 1000
        duration_min = round(
    (distance_km / AVERAGE_SPEED_KMH) * 60
)

        average_speed = distance_km / (duration_min / 60)

        # Reject physically unrealistic ETA calculations.
        if average_speed > 140:
            continue

        routes.append({
            "id": 0,
            "distance_km": round(distance_km, 2),
            "duration_min": round(duration_min),
            "average_speed_kmh": round(average_speed, 1),
            "geometry": geometry
        })

    # Fastest route first.
    routes.sort(
        key=lambda route: (
            route["duration_min"],
            route["distance_km"]
        )
    )

    for index, route in enumerate(routes):
        route["id"] = index + 1

    if not routes:
        raise HTTPException(
            status_code=404,
            detail="No valid driving routes could be found."
        )

    return {
        "origin": start,
        "destination": end,
        "routes": routes
    }

# ============================================================
# DESTINATION WEATHER
# ============================================================

@app.get("/api/weather")
async def get_weather(lat: float, lon: float):

    if (
        not math.isfinite(lat)
        or not math.isfinite(lon)
        or not -90 <= lat <= 90
        or not -180 <= lon <= 180
    ):

        raise HTTPException(
            status_code=400,
            detail="Invalid destination coordinates."
        )

    try:

        async with httpx.AsyncClient(timeout=15) as client:

            response = await client.get(
                WEATHER_URL,
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": (
                        "temperature_2m,"
                        "apparent_temperature,"
                        "relative_humidity_2m,"
                        "precipitation,"
                        "wind_speed_10m,"
                        "weather_code"
                    ),
                    "timezone": "auto"
                }
            )

            response.raise_for_status()
            data = response.json()

            return {
                "weather_available": bool(data.get("current")),
                "weather": data.get("current")
            }

    except httpx.HTTPError:

        raise HTTPException(
            status_code=502,
            detail="Destination weather service is unavailable."
        )


# ============================================================
# SAVED JOURNEYS - REQUEST MODEL
# ============================================================

class SaveJourneyRequest(BaseModel):

    origin: str = Field(min_length=1, max_length=500)
    destination: str = Field(min_length=1, max_length=500)

    distance_km: float = Field(gt=0, le=100000)
    duration_min: float = Field(gt=0, le=100000)

    route_option: int = Field(default=1, ge=1, le=20)

    geometry: dict | None = None

def validate_route_coordinates(coordinates):

    if not isinstance(coordinates, list) or len(coordinates) < 2:
        raise HTTPException(
            status_code=400,
            detail="Invalid route coordinates."
        )

    validated = []

    for point in coordinates:
        if (
            not isinstance(point, (list, tuple))
            or len(point) < 2
        ):
            raise HTTPException(
                status_code=400,
                detail="Invalid coordinate point."
            )

        try:
            longitude = float(point[0])
            latitude = float(point[1])
        except (TypeError, ValueError):
            raise HTTPException(
                status_code=400,
                detail="Coordinates must be numeric."
            )

        if (
            not math.isfinite(longitude)
            or not math.isfinite(latitude)
            or not -180 <= longitude <= 180
            or not -90 <= latitude <= 90
        ):
            raise HTTPException(
                status_code=400,
                detail="Coordinates are out of valid range."
            )

        validated.append([longitude, latitude])

    return validated
def validate_geometry(geometry):

    if geometry is None:
        return None

    if not isinstance(geometry, dict):
        raise HTTPException(
            status_code=400,
            detail="Invalid route geometry."
        )

    if geometry.get("type") != "LineString":
        raise HTTPException(
            status_code=400,
            detail="Route geometry must be a LineString."
        )

    coordinates = validate_route_coordinates(
        geometry.get("coordinates")
    )

    return {
        "type": "LineString",
        "coordinates": coordinates
    }


# ============================================================
# SAVE A JOURNEY
# ============================================================

@app.post("/api/journeys")
async def save_journey(request: SaveJourneyRequest):

    geometry = validate_geometry(request.geometry)

    connection = get_db_connection()

    try:

        cursor = connection.execute(
            """
            INSERT INTO journeys (
                origin,
                destination,
                distance_km,
                duration_min,
                route_option,
                geometry,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                request.origin.strip(),
                request.destination.strip(),
                request.distance_km,
                request.duration_min,
                request.route_option,
                json.dumps(geometry) if geometry else None,
                current_timestamp()
            )
        )

        connection.commit()

        journey_id = cursor.lastrowid

        return {
            "success": True,
            "message": "Journey saved successfully.",
            "journey_id": journey_id
        }

    finally:
        connection.close()


# ============================================================
# GET ALL SAVED JOURNEYS
# ============================================================

@app.get("/api/journeys")
async def get_saved_journeys():

    connection = get_db_connection()

    try:

        rows = connection.execute(
            """
            SELECT
                id,
                origin,
                destination,
                distance_km,
                duration_min,
                route_option,
                created_at
            FROM journeys
            ORDER BY created_at DESC
            """
        ).fetchall()

        journeys = [dict(row) for row in rows]

        total_distance = sum(
            item["distance_km"]
            for item in journeys
        )

        average_distance = (
            total_distance / len(journeys)
            if journeys else 0
        )

        return {
            "journeys": journeys,
            "total_saved": len(journeys),
            "total_planned_distance_km": round(
                total_distance, 2
            ),
            "average_distance_km": round(
                average_distance, 2
            )
        }

    finally:
        connection.close()


# ============================================================
# GET A SINGLE SAVED JOURNEY
# ============================================================

@app.get("/api/journeys/{journey_id}")
async def get_saved_journey(journey_id: int):

    connection = get_db_connection()

    try:

        row = connection.execute(
            """
            SELECT *
            FROM journeys
            WHERE id = ?
            """,
            (journey_id,)
        ).fetchone()

        if not row:

            raise HTTPException(
                status_code=404,
                detail="Saved journey not found."
            )

        journey = dict(row)

        if journey.get("geometry"):

            try:
                journey["geometry"] = json.loads(
                    journey["geometry"]
                )

            except (TypeError, json.JSONDecodeError):
                journey["geometry"] = None

        return journey

    finally:
        connection.close()


# ============================================================
# DELETE A SAVED JOURNEY
# ============================================================

@app.delete("/api/journeys/{journey_id}")
async def delete_saved_journey(journey_id: int):

    connection = get_db_connection()

    try:

        cursor = connection.execute(
            """
            DELETE FROM journeys
            WHERE id = ?
            """,
            (journey_id,)
        )

        connection.commit()

        if cursor.rowcount == 0:

            raise HTTPException(
                status_code=404,
                detail="Saved journey not found."
            )

        return {
            "success": True,
            "message": "Journey deleted successfully."
        }

    finally:
        connection.close()

# ============================================================
# COMPLETE A SAVED JOURNEY
# ============================================================

@app.post("/api/journeys/{journey_id}/complete")
async def complete_saved_journey(journey_id: int):

    connection = get_db_connection()

    try:

        saved = connection.execute(
            """
            SELECT
                id,
                origin,
                destination,
                distance_km,
                duration_min,
                route_option
            FROM journeys
            WHERE id = ?
            """,
            (journey_id,)
        ).fetchone()

        if not saved:
            raise HTTPException(
                status_code=404,
                detail="Saved journey not found."
            )

        # Start an atomic database transaction.

        connection.execute("BEGIN IMMEDIATE")

        cursor = connection.execute(
            """
            INSERT INTO completed_trips (
                journey_id,
                origin,
                destination,
                planned_distance_km,
                actual_distance_km,
                planned_duration_min,
                actual_duration_min,
                route_option,
                completed_at
            )
            VALUES (?, ?, ?, ?, NULL, ?, NULL, ?, ?)
            """,
            (
                saved["id"],
                saved["origin"],
                saved["destination"],
                saved["distance_km"],
                saved["duration_min"],
                saved["route_option"],
                current_timestamp()
            )
        )

        trip_id = cursor.lastrowid

        # Remove the journey from saved collection.

        connection.execute(
            """
            DELETE FROM journeys
            WHERE id = ?
            """,
            (journey_id,)
        )

        connection.commit()

        return {
            "success": True,
            "message": "Journey marked as completed.",
            "trip_id": trip_id
        }

    except HTTPException:
        connection.rollback()
        raise

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()
# ============================================================
# COMPLETED NAVIGATION - REQUEST MODEL
# ============================================================

class CompleteNavigationRequest(BaseModel):

    journey_id: int | None = Field(default=None, ge=1)

    origin: str = Field(min_length=1, max_length=500)
    destination: str = Field(min_length=1, max_length=500)

    actual_distance_km: float = Field(ge=0, le=100000)
    actual_duration_min: float = Field(gt=0, le=100000)

    planned_distance_km: float | None = Field(
        default=None,
        gt=0,
        le=100000
    )

    planned_duration_min: float | None = Field(
        default=None,
        gt=0,
        le=100000
    )

    route_option: int = Field(default=1, ge=1, le=20)


# ============================================================
# RECORD COMPLETED NAVIGATION
# ============================================================

@app.post("/api/navigation/complete")
async def complete_navigation(
    request: CompleteNavigationRequest
):

    connection = get_db_connection()

    try:

        journey_id = request.journey_id

        # Verify that a supplied saved journey exists.

        if journey_id is not None:

            saved = connection.execute(
                """
                SELECT id
                FROM journeys
                WHERE id = ?
                """,
                (journey_id,)
            ).fetchone()

            if not saved:
                journey_id = None

        cursor = connection.execute(
            """
            INSERT INTO completed_trips (
                journey_id,
                origin,
                destination,
                planned_distance_km,
                actual_distance_km,
                planned_duration_min,
                actual_duration_min,
                route_option,
                completed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                journey_id,
                request.origin.strip(),
                request.destination.strip(),
                request.planned_distance_km,
                request.actual_distance_km,
                request.planned_duration_min,
                request.actual_duration_min,
                request.route_option,
                current_timestamp()
            )
        )

        connection.commit()

        return {
            "success": True,
            "message": "Completed journey recorded successfully.",
            "trip_id": cursor.lastrowid
        }

    finally:
        connection.close()


# ============================================================
# TRAVEL ANALYTICS
# ============================================================

@app.get("/api/analytics")
async def get_travel_analytics():

    connection = get_db_connection()

    try:

        # Overall completed-trip statistics.

        summary = connection.execute(
            """
            SELECT
                COUNT(*) AS completed_trips,
                COALESCE(SUM(actual_distance_km), 0)
                    AS total_distance_km,
                COALESCE(SUM(actual_duration_min), 0)
                    AS total_duration_min,
                COALESCE(AVG(actual_distance_km), 0)
                    AS average_distance_km
            FROM completed_trips
            """
        ).fetchone()

        # Monthly completed journey activity.

        monthly_rows = connection.execute(
            """
            SELECT
                strftime('%Y-%m', completed_at) AS month,
                COUNT(*) AS trips,
                SUM(actual_distance_km) AS distance_km,
                SUM(actual_duration_min) AS duration_min
            FROM completed_trips
            GROUP BY strftime('%Y-%m', completed_at)
            ORDER BY month ASC
            """
        ).fetchall()

        monthly_activity = [
            {
                "month": row["month"],
                "trips": row["trips"],
                "distance_km": round(
                    row["distance_km"] or 0, 2
                ),
                "duration_min": round(
                    row["duration_min"] or 0, 2
                )
            }
            for row in monthly_rows
        ]

        # Most frequently visited destinations.

        destination_rows = connection.execute(
            """
            SELECT
                destination,
                COUNT(*) AS visits,
                SUM(actual_distance_km) AS distance_km
            FROM completed_trips
            GROUP BY LOWER(TRIM(destination))
            ORDER BY visits DESC, distance_km DESC
            LIMIT 10
            """
        ).fetchall()

        destinations = [
            {
                "destination": row["destination"],
                "visits": row["visits"],
                "distance_km": round(
                    row["distance_km"] or 0, 2
                )
            }
            for row in destination_rows
        ]

        # Recent completed journeys.

        history_rows = connection.execute(
            """
            SELECT
                id,
                journey_id,
                origin,
                destination,
                planned_distance_km,
                actual_distance_km,
                planned_duration_min,
                actual_duration_min,
                route_option,
                completed_at
            FROM completed_trips
            ORDER BY completed_at DESC
            LIMIT 50
            """
        ).fetchall()

        history = [
            dict(row)
            for row in history_rows
        ]

        # Saved journeys are reported separately.
        # They are never included in completed trip statistics.

        saved_summary = connection.execute(
            """
            SELECT
                COUNT(*) AS saved_journeys,
                COALESCE(SUM(distance_km), 0)
                    AS planned_distance_km
            FROM journeys
            """
        ).fetchone()

        return {
            "summary": {
                "completed_trips": summary["completed_trips"],
                "total_distance_km": round(
                    summary["total_distance_km"], 2
                ),
                "total_duration_min": round(
                    summary["total_duration_min"], 2
                ),
                "average_distance_km": round(
                    summary["average_distance_km"], 2
                )
            },
            "monthly_activity": monthly_activity,
            "top_destinations": destinations,
            "history": history,
            "saved_summary": {
                "saved_journeys": saved_summary["saved_journeys"],
                "planned_distance_km": round(
                    saved_summary["planned_distance_km"], 2
                )
            }
        }

    finally:
        connection.close()

# ============================================================
# DELETE A COMPLETED JOURNEY
# ============================================================

@app.delete("/api/completed-trips/{trip_id}")
async def delete_completed_trip(trip_id: int):

    connection = get_db_connection()

    try:

        cursor = connection.execute(
            """
            DELETE FROM completed_trips
            WHERE id = ?
            """,
            (trip_id,)
        )

        connection.commit()

        if cursor.rowcount == 0:
            raise HTTPException(
                status_code=404,
                detail="Completed journey not found."
            )

        return {
            "success": True,
            "message": "Completed journey deleted successfully."
        }

    finally:
        connection.close()




# ============================================================
# HEALTH CHECK
# ============================================================

@app.get("/health")
async def health():

    return {
        "status": "running",
        "application": "RoutePilot",
        "version": "3.0.0",
        "database": "SQLite",
        "database_configured": DATABASE_PATH.exists()
    }
