import os
import sys
import logging
from datetime import datetime
import numpy as np
import rasterio
from rasterio.transform import from_bounds

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config

# Import necessary classes from the sentinelhub library
from sentinelhub.api.process import SentinelHubRequest
from sentinelhub.data_collections import DataCollection
from sentinelhub.constants import MimeType
from sentinelhub.config import SHConfig
from sentinelhub.api.catalog import SentinelHubCatalog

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
    """Convert 16-bit satellite data to 8-bit for viewing"""
    if image_data.dtype != np.uint8:
        # Normalize to 0-255 range
        image_min = np.percentile(image_data, 2)  # Remove extreme low values
        image_max = np.percentile(image_data, 98)  # Remove extreme high values
        
        # Scale to 0-255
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
    logging.info(f" The coords are : {config.GAZIANTEP_BBOX}")
    # --- THIS IS THE UPDATED LOOP ---
    for job in config.DATA_ACQUISITION_PLAN:
        key = job["key"]
        collection = job["collection"]
        date_str = job["date_range"]

        logging.info(f"--- Processing job: {key} for {collection.name} ({date_str}) ---")
        
        try:
            start_date, end_date = date_str.split('/')
            time_interval = (datetime.strptime(start_date, "%Y-%m-%d"), datetime.strptime(end_date, "%Y-%m-%d"))

            # Create a filter for cloud cover only if it's Sentinel-2
            cloud_cover_filter = f"eo:cloud_cover < {config.MAX_CLOUD_COVERAGE}" if collection == DataCollection.SENTINEL2_L2A else None

            search_iterator = catalog.search(
                collection,
                bbox=config.GAZIANTEP_BBOX,
                time=time_interval,
                filter=cloud_cover_filter
            )
            
            results = list(search_iterator)
            if not results:
                logging.warning(f"No scenes found. Skipping.")  # noqa: F541
                continue
            
            # Logic to select the best scene
            if collection == DataCollection.SENTINEL2_L2A:
                best_scene = min(results, key=lambda x: x["properties"]["eo:cloud_cover"])
                cloud_cover = best_scene["properties"]["eo:cloud_cover"]
                logging.info(f"Found {len(results)} scenes. Best scene has {cloud_cover:.2f}% cloud cover.")
            else:
                best_scene = results[0] # For Radar, just pick the first available
                logging.info(f"Found {len(results)} scenes. Selecting the first one.")

            best_scene_timestamp = best_scene["properties"]["datetime"]
            best_scene_date_only = best_scene_timestamp[:10]

            # --- LOGIC TO HANDLE BOTH S1 AND S2 ---
            if collection == DataCollection.SENTINEL2_L2A:
                evalscript = evalscript_s2_true_color
                num_bands = 3
                file_prefix = "s2"
            else: # Sentinel-1
                evalscript = evalscript_s1_vv
                num_bands = 1
                file_prefix = "s1"
            
            # image_width, image_height = 2500,2500

            download_request = SentinelHubRequest(
                evalscript=evalscript,
                input_data=[{
                    "type": collection.api_id,
                    "dataFilter": {
                        "timeRange": {
                            "from": best_scene_timestamp,
                            "to": best_scene_timestamp
                        }
                    }
                }],
                responses=[SentinelHubRequest.output_response("default", MimeType.TIFF)],
                bbox=config.GAZIANTEP_BBOX,
                resolution=(10, 10),  # <-- THIS IS THE FIX! Use resolution instead of size.
                config=sh_config
            )

            # After getting the data, get the actual width and height
            image_data = download_request.get_data(show_progress=True)[0]
            image_height, image_width, num_bands = image_data.shape if len(image_data.shape) == 3 else (image_data.shape[0], image_data.shape[1], 1)
            print(image_height, image_width, num_bands)
            
            desired_filename = f"{key}_{file_prefix}_{best_scene_date_only}.tif"
            output_path = os.path.join(config.RAW_DATA_DIR, desired_filename)
            
            logging.info(f"Downloading image to {output_path}...")
            image_data = download_request.get_data(show_progress=True)[0]
            
            bbox = config.GAZIANTEP_BBOX
            profile = {
                'driver': 'GTiff', 'height': image_height, 'width': image_width,
                'count': num_bands, 'dtype': image_data.dtype, 'crs': str(bbox.crs),
                'transform': from_bounds(bbox.min_x, bbox.min_y, bbox.max_x, bbox.max_y, image_width, image_height)
            }

            if num_bands > 1:
                image_data_reshaped = image_data.transpose(2, 0, 1)
            else:
                image_data_reshaped = np.expand_dims(image_data, axis=0)

            # visualizing under 8bit
            # with rasterio.open(output_path, 'w', **profile) as dst:
            #     dst.write(image_data_reshaped)

            # visualizing under 16->8bit
            if num_bands > 1:
                image_data_reshaped = image_data.transpose(2, 0, 1)
                # Normalize each band separately
                for i in range(num_bands):
                    image_data_reshaped[i] = normalize_to_8bit(image_data_reshaped[i])
            else:
                image_data_reshaped = np.expand_dims(normalize_to_8bit(image_data), axis=0)

            # Update profile to use 8-bit
            profile.update(dtype='uint8')

            with rasterio.open(output_path, 'w', **profile) as dst:
                dst.write(image_data_reshaped)

            logging.info("Download complete.")

        except Exception as e:
            logging.error(f"An error occurred: {e}", exc_info=True)

if __name__ == "__main__":
    main()
