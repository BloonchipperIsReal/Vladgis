-- Run after the pipeline has created the spatial GiST indexes.
-- The complete before/after comparison is written by:
--   python -m src.analytics.capture_query_plans
-- This SQL is a manual verification query for the real planner.
ANALYZE osm_features;
EXPLAIN (ANALYZE, BUFFERS, VERBOSE)
SELECT id, name,
       ST_Distance(
           point_utm,
           ST_Transform(ST_SetSRID(ST_MakePoint(131.90, 43.12), 4326), 32652)
       ) AS distance_m
FROM osm_features
WHERE layer = 'pharmacies'
  AND ST_DWithin(
      point_utm,
      ST_Transform(ST_SetSRID(ST_MakePoint(131.90, 43.12), 4326), 32652),
      500
  )
ORDER BY point_utm <->
    ST_Transform(ST_SetSRID(ST_MakePoint(131.90, 43.12), 4326), 32652)
LIMIT 10;
