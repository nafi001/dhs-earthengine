
# --- 2. Configuration ---
# Input shapefile path (the one you already cleaned and joined with admin boundaries)
SHP_FILE_PATH = '/content/BDGE81FL_cleaned_admin2.shp'

# Output file paths
OUTPUT_SHP = '/content/dhs_data_with_predictors_optimized.shp'
OUTPUT_CSV = '/content/dhs_data_with_predictors_optimized.csv'

# DHS Survey Period
START_DATE = '2022-05-01'
END_DATE = '2022-12-31'


# --- 3. Define Earth Engine Datasets (Predictors) ---
# This section defines each environmental variable. This logic remains the same.

print("Preparing Earth Engine image collections...")

# Temperature and Dewpoint from ERA5-Land Monthly
era5_monthly = ee.ImageCollection("ECMWF/ERA5_LAND/MONTHLY_AGGR") \
    .filterDate(START_DATE, END_DATE)

# Calculate mean values over the period and convert from Kelvin to Celsius
mean_temp = era5_monthly.select('temperature_2m').mean().subtract(273.15).rename('mean_temp_c')
max_temp = era5_monthly.select('temperature_2m_max').mean().subtract(273.15).rename('max_temp_c')
min_temp = era5_monthly.select('temperature_2m_min').mean().subtract(273.15).rename('min_temp_c')
mean_dewpoint = era5_monthly.select('dewpoint_temperature_2m').mean().subtract(273.15).rename('mean_dewpoint_c')

# Total Rainfall from CHIRPS Daily
total_rainfall = ee.ImageCollection("UCSB-CHG/CHIRPS/DAILY") \
    .filterDate(START_DATE, END_DATE) \
    .select('precipitation') \
    .sum() \
    .rename('total_rainfall_mm')

# Mean Nighttime Lights
nightlights = ee.ImageCollection("NOAA/VIIRS/DNB/MONTHLY_V1/VCMCFG") \
    .filterDate(START_DATE, END_DATE) \
    .select('avg_rad') \
    .mean() \
    .rename('nighttime_lights')

# Mean PM2.5 Concentration (using the corrected band name)
pm25 = ee.ImageCollection("ECMWF/CAMS/NRT") \
    .filterDate(START_DATE, END_DATE) \
    .select('particulate_matter_d_less_than_25_um_surface') \
    .mean() \
    .rename('pm25')

# Population Density for 2020 from WorldPop
pop_density = ee.ImageCollection("WorldPop/GP/100m/pop") \
    .filterDate('2020-01-01', '2020-12-31') \
    .first() \
    .rename('pop_density_2020')

# Elevation from SRTM
elevation = ee.Image("USGS/SRTMGL1_003").select('elevation').rename('elevation')

# Mean Vegetation Index (NDVI) from MODIS
ndvi = ee.ImageCollection("MODIS/061/MOD13A1") \
    .filterDate(START_DATE, END_DATE) \
    .select('NDVI') \
    .mean() \
    .multiply(0.0001) \
    .rename('ndvi')

# --- 4. Combine Predictors and Prepare for Extraction ---
# Combine all layers into one multi-band image for efficient extraction.
composite_image = ee.Image.cat([
    mean_temp,
    max_temp,
    min_temp,
    mean_dewpoint,
    total_rainfall,
    nightlights,
    pm25,
    pop_density,
    elevation,
    ndvi
])

band_names = composite_image.bandNames().getInfo()
print(f"Predictors to be extracted: {band_names}")


# --- Helper function for progress indicator ---
# Global variable to signal the spinner thread to stop
done = False

def spinner():
    """A simple spinner to show that a process is running."""
    while not done:
        for c in ['|', '/', '-', '\\']:
            if done:
                break
            # Write to the same line in the console
            sys.stdout.write(f'\rProcessing on Google Earth Engine servers... {c}')
            sys.stdout.flush()
            time.sleep(0.1)
    # Clear the spinner line
    sys.stdout.write('\rDone!                                          \n')


# --- 5. Perform Server-Side Data Extraction ---
# This is the new, optimized section.

print(f"\nLoading shapefile: {SHP_FILE_PATH}")
gdf = gpd.read_file(SHP_FILE_PATH)
gdf = gdf.to_crs("EPSG:4326")

# Convert the GeoDataFrame to an ee.FeatureCollection for server-side processing.
ee_dhs_points = geemap.geopandas_to_ee(gdf)

print(f"Submitting server-side request for {len(gdf)} points. Please wait...")
print("This may take a few minutes, but is much faster than the previous method.")

# Use reduceRegions to extract the data for all points in a single, efficient request.
# The result is an ee.FeatureCollection where each feature has the new data as properties.
extracted_features = composite_image.reduceRegions(
    collection=ee_dhs_points,
    reducer=ee.Reducer.first(),
    scale=1000,  # The resolution in meters to sample the data.
    tileScale=4  # Helps prevent memory errors on large jobs by splitting the task.
)

# Start the spinner in a separate thread
spinner_thread = Thread(target=spinner)
spinner_thread.start()

# Convert the results from an ee.FeatureCollection back to a GeoDataFrame.
# THIS IS THE LONG-RUNNING, BLOCKING CALL
try:
    result_gdf = geemap.ee_to_gdf(extracted_features)
finally:
    # Stop the spinner once the main task is done or if an error occurs
    done = True
    spinner_thread.join()


print("\nData extraction complete.")

# --- 6. Save Results ---
# The result_gdf now contains all original columns plus the new predictor columns.
# Drop system columns that Earth Engine adds automatically.
result_gdf = result_gdf.drop(columns=['system:index'], errors='ignore')

# Save to Shapefile
try:
    result_gdf.to_file(OUTPUT_SHP, driver='ESRI Shapefile')
    print(f"✅ Successfully saved enriched data to Shapefile: {OUTPUT_SHP}")
except Exception as e:
    print(f"Error saving shapefile: {e}")

# Save to CSV
try:
    # Create a version without the geometry for a clean CSV, but add lon/lat columns
    df_csv = result_gdf.drop(columns='geometry', errors='ignore')
    # Some shapefiles might load with different geometry column names
    if 'geom' in df_csv.columns:
        df_csv = df_csv.drop(columns='geom')
    df_csv['longitude'] = result_gdf.geometry.x
    df_csv['latitude'] = result_gdf.geometry.y
    df_csv.to_csv(OUTPUT_CSV, index=False)
    print(f"✅ Successfully saved enriched data to CSV: {OUTPUT_CSV}")
except Exception as e:
    print(f"Error saving CSV file: {e}")

print("\n--- Process Finished ---")

