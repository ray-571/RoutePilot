# RoutePilot – Smart Journey Planner

RoutePilot is an intelligent web-based journey planning application designed to simplify road travel through smart route planning, route comparison, weather insights, fuel cost estimation, and journey management.

## Features

- **Smart Route Planning:** Find routes between source and destination.
- **Route Comparison:** Compare routes based on distance and estimated travel time.
- **Interactive Maps:** Visualize routes using Leaflet and OpenStreetMap.
- **Weather Insights:** Get weather information relevant to your journey.
- **Fuel Cost Estimation:** Estimate fuel expenses for planned journeys.
- **Nearby Places:** Discover useful places along your journey.
- **Saved Journeys:** Save, revisit, and manage planned journeys.
- **Travel Analytics:** Track completed trips, distance, duration, and travel statistics.
- **Personalized Settings:** Customize application appearance and journey preferences.

## Tech Stack

| Category | Technologies |
|---|---|
| Backend | Python, FastAPI |
| Frontend | HTML, CSS, JavaScript |
| Database | SQLite |
| Maps | Leaflet, OpenStreetMap |
| Geocoding | Nominatim, Open-Meteo |
| Routing | Valhalla Routing API |
| Weather | Open-Meteo API |
| Server | Uvicorn |

## Project Structure

    RoutePilot/
    │
    ├── main.py
    ├── requirements.txt
    ├── README.md
    ├── .gitignore
    │
    └── templates/
        ├── index.html
        ├── saved_journeys.html
        ├── travel_analytics.html
        └── settings.html

## Installation and Setup

### Prerequisites
- Python 3.10 or higher
- Git
- Internet connection

### 1. Clone the Repository

    git clone https://github.com/YOUR_USERNAME/RoutePilot.git

### 2. Navigate to the Project Directory

    cd RoutePilot

### 3. Install Dependencies

    pip install -r requirements.txt

### 4. Run the Application

    uvicorn main:app --reload

### 5. Access the Application

Open your browser and visit:

    http://127.0.0.1:8000

The SQLite database and required tables are automatically created when the application starts.

## External Services

- [OpenStreetMap](https://www.openstreetmap.org/) – Map data.
- [Nominatim](https://nominatim.org/) – Location search and geocoding.
- [Open-Meteo](https://open-meteo.com/) – Weather information and geocoding.
- [Valhalla](https://valhalla.github.io/valhalla/) – Route calculation.

An active internet connection is required for external API services.

## Future Scope

- User authentication and personalized accounts.
- Real-time traffic and road disruption intelligence.
- Advanced route recommendations.
- Enhanced journey insights and analytics.

## License

No open-source license has been specified for this project.
