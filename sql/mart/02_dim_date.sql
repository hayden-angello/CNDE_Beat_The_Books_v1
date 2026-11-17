-- dim_date: one row per calendar day from the first season to the end of next year.
-- The list of days is seeded by the export step; the attributes are derived here.
CREATE OR REPLACE TABLE mart.dim_date AS
SELECT YEAR(calendar_date) * 10000 + MONTH(calendar_date) * 100 + DAY(calendar_date) AS date_key,
       calendar_date,
       YEAR(calendar_date) AS calendar_year,
       MONTH(calendar_date) AS calendar_month,
       DAYNAME(calendar_date) AS day_name,
       DAYNAME(calendar_date) IN ('Sat', 'Sun') AS is_weekend,
       -- an NFL season runs September to February and is named for the year it starts
       IFF(MONTH(calendar_date) >= 3, YEAR(calendar_date), YEAR(calendar_date) - 1) AS nfl_season
FROM raw.calendar_dates;
