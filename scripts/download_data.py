import os
import sys
import logging
# from datetime import datetime
import numpy as np
import rasterio
from rasterio.transform import from_bounds

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config

from sentinelhub.api.process import SentinelHubRequest
from sentinelhub.data_collections import DataCollection
from sentinelhub.constants import MimeType, CRS  
from sentinelhub.config import SHConfig
from sentinelhub.api.catalog import SentinelHubCatalog
from shapely.geometry import Polygon
logging.basicConfig(level=logging.INFO)

# Evalscript for true-color (RGB) from Sentinel-2
evalscript_s2_true_color = """
    //VERSION=3
    function setup() { return { input: ["B04", "B03", "B02"], output: { bands: 3 } }; }
    function evaluatePixel(sample) { return [2.5 * sample.B04, 2.5 * sample.B03, 2.5 * sample.B02]; }
"""

# Evalscript for VV polarization from Sentinel-1
evalscript_s1_vv = """
    //VERSION=3
    function setup() { return { input: ["VV"], output: { bands: 1, sampleType: "FLOAT32" } }; }
    function evaluatePixel(sample) { return [sample.VV]; }
"""
def normalize_to_8bit(image_data):
    """Convert satellite data to 8-bit for viewing"""
    if image_data.dtype != np.uint8:
        # Normalize to 0-255 range, handling potential division by zero
        image_min = np.percentile(image_data, 2)
        image_max = np.percentile(image_data, 98)
        
        if image_max == image_min:
            return np.zeros_like(image_data, dtype=np.uint8)
            
        normalized = np.clip((image_data - image_min) / (image_max - image_min) * 255, 0, 255)
        return normalized.astype(np.uint8)
    return image_data

def main():
    sh_config = SHConfig()
    if not config.API_CLIENT_ID or not config.API_CLIENT_SECRET:
        logging.error("API credentials not found. Please check your .env file.")
        return
    sh_config.sh_client_id = config.API_CLIENT_ID
    sh_config.sh_client_secret = config.API_CLIENT_SECRET

    if not os.path.exists(config.RAW_DATA_DIR):
        os.makedirs(config.RAW_DATA_DIR)

    catalog = SentinelHubCatalog(config=sh_config)
    logging.info(f"Using BBox (WGS84): {config.GAZIANTEP_BBOX}")
    
    # Get the geometry and area of your BBox for coverage calculation
    bbox_poly = config.GAZIANTEP_BBOX.geometry
    bbox_area = bbox_poly.area

    for job in config.DATA_ACQUISITION_PLAN:
        key = job["key"]
        collection = job["collection"]
        date_str = job["date_range"]

        logging.info(f"--- Processing job: {key} for {collection.name} ({date_str}) ---")
        
        try:
            time_interval = (date_str.split('/')[0], date_str.split('/')[1])
            cloud_cover_filter = f"eo:cloud_cover < {config.MAX_CLOUD_COVERAGE}" if collection == DataCollection.SENTINEL2_L2A else None

            search_iterator = catalog.search(
                collection,
                bbox=config.GAZIANTEP_BBOX,
                time=time_interval,
                filter=cloud_cover_filter
            )
            
            all_scenes = list(search_iterator)
            if not all_scenes:
                logging.warning(f"No scenes found for {key}. Skipping.")
                continue
            
            logging.info(f"Found {len(all_scenes)} potential scenes.")

            # =========== Better coordinate parsing ===========
            high_coverage_scenes = []
            for scene in all_scenes:
                try:
                    # Handle different coordinate nesting structures
                    coords = scene['geometry']['coordinates']
                    
                    # If coordinates are nested deeper (MultiPolygon or complex structure)
                    if isinstance(coords[0][0][0], list):
                        # This is likely a MultiPolygon, take the first polygon
                        polygon_coords = coords[0][0]
                    elif isinstance(coords[0][0], list):
                        # This is a standard Polygon with holes, take the outer ring
                        polygon_coords = coords[0]
                    else:
                        # This is already a simple coordinate list
                        polygon_coords = coords
                    
                    # Ensure we have a list of [lon, lat] pairs
                    if len(polygon_coords) > 0 and len(polygon_coords[0]) == 2:
                        scene_poly = Polygon(polygon_coords)
                        intersection_area = bbox_poly.intersection(scene_poly).area
                        coverage = intersection_area / bbox_area
                        
                        # We only want scenes that cover at least 80% of our BBox (reduced threshold)
                        if coverage > 0.8:
                            scene['properties']['data_coverage'] = coverage
                            high_coverage_scenes.append(scene)
                    else:
                        logging.warning("Invalid coordinate structure for scene, skipping.")
                        
                except Exception as geom_error:
                    logging.warning(f"Failed to parse geometry for scene: {geom_error}")
                    continue
            
            if not high_coverage_scenes:
                logging.warning(f"No scenes found with >80% data coverage for {key}. Using best available scene.")
                # Fallback: just use the scene with lowest cloud cover without coverage check
                if collection == DataCollection.SENTINEL2_L2A:
                    best_scene = min(all_scenes, key=lambda x: x["properties"]["eo:cloud_cover"])
                else:
                    best_scene = all_scenes[0]
            else:
                logging.info(f"Found {len(high_coverage_scenes)} scenes with high data coverage.")
                # Now, from the best-covered scenes, find the one with the lowest cloud cover
                if collection == DataCollection.SENTINEL2_L2A:
                    best_scene = min(high_coverage_scenes, key=lambda x: x["properties"]["eo:cloud_cover"])
                    cloud_cover = best_scene["properties"]["eo:cloud_cover"]
                    coverage = best_scene['properties']['data_coverage']
                    logging.info(f"Selected best scene with {cloud_cover:.2f}% cloud cover and {coverage:.2f} coverage.")
                else:
                    best_scene = high_coverage_scenes[0]
            # =================================================================

            best_scene_timestamp = best_scene["properties"]["datetime"]
            best_scene_date_only = best_scene_timestamp[:10]

            if collection == DataCollection.SENTINEL2_L2A:
                evalscript = evalscript_s2_true_color
            else:
                evalscript = evalscript_s1_vv
            
            bbox_utm = config.GAZIANTEP_BBOX.transform_bounds(CRS("32637"))
            
            download_request = SentinelHubRequest(
                evalscript=evalscript,
                input_data=[{
                    "type": collection.api_id, "dataFilter": {"timeRange": {"from": best_scene_timestamp, "to": best_scene_timestamp}}
                }],
                responses=[SentinelHubRequest.output_response("default", MimeType.TIFF)],
                bbox=bbox_utm,
                resolution=(10, 10),
                config=sh_config
            )
            
            desired_filename = f"{key}_{'s2' if collection == DataCollection.SENTINEL2_L2A else 's1'}_{best_scene_date_only}.tif"
            output_path = os.path.join(config.RAW_DATA_DIR, desired_filename)
            
            logging.info(f"Downloading image to {output_path}...")
            image_data = download_request.get_data(show_progress=True)[0]
            
            image_height, image_width = image_data.shape[:2]
            num_bands = image_data.shape[2] if len(image_data.shape) == 3 else 1

            if num_bands > 1:
                image_data_reshaped = np.zeros((num_bands, image_height, image_width), dtype=np.uint8)
                for i in range(num_bands):
                    image_data_reshaped[i] = normalize_to_8bit(image_data[:, :, i])
            else:
                image_data_reshaped = np.expand_dims(normalize_to_8bit(image_data), axis=0)
            
            profile = {
                'driver': 'GTiff', 'height': image_height, 'width': image_width,
                'count': num_bands, 'dtype': 'uint8', 'crs': bbox_utm.crs.ogc_string(),
                'transform': from_bounds(bbox_utm.min_x, bbox_utm.min_y, bbox_utm.max_x, bbox_utm.max_y, image_width, image_height)
            }

            with rasterio.open(output_path, 'w', **profile) as dst:
                dst.write(image_data_reshaped)

            logging.info(f"Successfully saved {output_path}")

        except Exception as e:
            logging.error(f"An error occurred during job {key}: {e}", exc_info=True)

if __name__ == "__main__":
    main()
