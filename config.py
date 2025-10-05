import os
from dotenv import load_dotenv
from sentinelhub.geometry import BBox
from sentinelhub.data_collections import DataCollection
from sentinelhub.constants import CRS
# import geopandas as gpd

# Load environment variables from .env file
load_dotenv()

# --- Sentinel Hub API Credentials ---
API_CLIENT_ID = os.getenv("SENTINEL_CLIENT_ID")
API_CLIENT_SECRET = os.getenv("SENTINEL_CLIENT_SECRET")

##getting the bbox of gaizantep using GEOJSON
# data_dir = os.path.join(os.path.dirname(__file__), "data")
# geo_path = os.path.join(data_dir, "gaizantep.geojson")
# city_boundary = gpd.read_file(geo_path)

# # Get the total bounds of the entire shape
# bounds = city_boundary.total_bounds

# # The 'bounds' array is [west, south, east, north]
# west, south, east, north = bounds

# print(
#     f'GAZIANTEP_BBOX = {{\n    "west": {west},\n    "south": {south},\n    "east": {east},\n    "north": {north},\n}}'
# )

# gaziantep_coords_wgs84 = (west, south, east, north)


gaziantep_city_coords = (37.28, 37.00, 37.42, 37.10) 
GAZIANTEP_BBOX = BBox(bbox=gaziantep_city_coords, crs=CRS.WGS84)

# --- Date Ranges ---
DATA_ACQUISITION_PLAN = [
    # --- PRE-EVENT (Approx. 1 month window) ---
    {
        "key": "pre_event",
        "collection": DataCollection.SENTINEL2_L2A,
        "date_range": "2023-01-01/2023-02-05",
    },
    # --- IMMEDIATE POST-EVENT (Approx. 1 month window) ---
    {
        "key": "post_event_immediate",
        "collection": DataCollection.SENTINEL2_L2A,
        "date_range": "2023-02-06/2023-03-06",
    },
    # --- FOLLOW-UP DATES (Approx. 1 month windows) ---
    {
        "key": "follow_up_apr", # Centered around April
        "collection": DataCollection.SENTINEL2_L2A,
        "date_range": "2023-03-20/2023-04-20",
    },
    {
        "key": "follow_up_jul", # Centered around July
        "collection": DataCollection.SENTINEL2_L2A,
        "date_range": "2023-07-01/2023-07-31",
    },
]
# --- Data & Processing Settings ---
MAX_CLOUD_COVERAGE = 50  # Percentage (increased from 15 to find more scenes)

# --- Project Folder Structure ---
RAW_DATA_DIR = "data/raw_satellite/"
