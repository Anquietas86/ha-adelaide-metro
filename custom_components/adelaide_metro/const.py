DOMAIN = "adelaide_metro"
PLATFORMS = ["binary_sensor", "sensor", "device_tracker"]

CONF_ROUTES = "routes"
CONF_STOPS = "stops"
CONF_ROUTE_FILTERS = "route_filters"  # kept for backward compat; aliased to CONF_ROUTES
CONF_MAX_DEPARTURES = "max_departures"
CONF_REFRESH_INTERVAL = "refresh_interval"
CONF_EXPOSE_TO_ASSISTANTS = "expose_to_assistants"

CONF_STATIC_GTFS_REFRESH_HOURS = "static_gtfs_refresh_hours"
CONF_ALERT_GRACE_MINUTES = "alert_grace_minutes"

DEFAULT_REFRESH_INTERVAL = 60
DEFAULT_MAX_DEPARTURES = 5
DEFAULT_EXPOSE_TO_ASSISTANTS = True
DEFAULT_STATIC_GTFS_REFRESH_HOURS = 24
DEFAULT_ALERT_GRACE_MINUTES = 30

# Leaving stops blank monitors at most this many stops per entry
MAX_AUTO_DISCOVERED_STOPS = 40

# Stop sensor unique IDs are f"{STOP_UNIQUE_ID_PREFIX}{stop_id}{suffix}"
STOP_UNIQUE_ID_PREFIX = "adelaide_metro_"
NEXT_DEPARTURE_SUFFIX = "_next_departure"

REALTIME_BASE_URL = "https://gtfs.adelaidemetro.com.au/v1/realtime"
STATIC_GTFS_URL = "https://gtfs.adelaidemetro.com.au/v1/static/latest/google_transit.zip"
TRIP_UPDATES_URL = f"{REALTIME_BASE_URL}/trip_updates"
SERVICE_ALERTS_URL = f"{REALTIME_BASE_URL}/service_alerts"
VEHICLE_POSITIONS_URL = f"{REALTIME_BASE_URL}/vehicle_positions"
