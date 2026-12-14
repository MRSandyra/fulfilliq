-- Historical events are immutable. Only identical full rows may collapse.
-- A filename or arrival time never resolves contradictory payloads.
CREATE OR REPLACE VIEW fulfilliq.v_order_placed_dedup AS
SELECT DISTINCT * FROM fulfilliq.raw_order_placed;
CREATE OR REPLACE VIEW fulfilliq.v_delivery_outcome_dedup AS
SELECT DISTINCT * FROM fulfilliq.raw_delivery_outcome;
CREATE OR REPLACE VIEW fulfilliq.v_historical_conflicts AS
SELECT 'order_placed' AS event_type, order_id, count(*) AS variants
FROM fulfilliq.v_order_placed_dedup GROUP BY order_id HAVING count(*) > 1
UNION ALL
SELECT 'delivery_outcome' AS event_type, order_id, count(*) AS variants
FROM fulfilliq.v_delivery_outcome_dedup GROUP BY order_id HAVING count(*) > 1;
