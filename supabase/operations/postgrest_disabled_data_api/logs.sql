-- Development Studio Logs Explorer (ClickHouse), NOT Postgres SQL Editor.
-- Select the same bounded 24-hour range in Explorer for both queries.
-- Run each SELECT separately. Missing hours are not proof of zero traffic.
SELECT toStartOfHour(timestamp, 'UTC') AS hour_utc, source,
       count() AS rows_seen,
       countIf(position(event_message, 'schema "pg_pgrst_no_exposed_schemas" does not exist') > 0) AS exact_errors,
       countIf(position(event_message, 'pg_pgrst_no_exposed_schemas') > 0) AS mentions_including_errors,
       countIf(positionCaseInsensitive(event_message, 'ready') > 0 OR
               positionCaseInsensitive(event_message, 'readiness') > 0) AS readiness_candidates,
       countIf(position(event_message, 'PGRST002') > 0) AS cache_errors
FROM logs
WHERE source IN ('postgrest_logs','postgres_logs')
GROUP BY hour_utc, source
ORDER BY hour_utc, source
LIMIT 100;

SELECT multiIf(startsWith(log_attributes['request.path'],'/rest/v1'),'REST',
               startsWith(log_attributes['request.path'],'/graphql/v1'),'GraphQL',
               empty(log_attributes['request.path']),'unknown','other') AS route_group,
       count() AS requests,
       countIf(toInt32OrZero(log_attributes['response.status_code']) BETWEEN 200 AND 299) AS http_2xx,
       countIf(toInt32OrZero(log_attributes['response.status_code']) BETWEEN 400 AND 499) AS http_4xx,
       countIf(toInt32OrZero(log_attributes['response.status_code']) >= 500) AS http_5xx
FROM logs
WHERE source='edge_logs'
GROUP BY route_group
ORDER BY route_group
LIMIT 10;
