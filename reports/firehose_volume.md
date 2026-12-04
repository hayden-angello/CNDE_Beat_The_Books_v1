# Timed query over the full Bluesky stream

`sql/analysis/firehose_volume.sql` counts everything the Bluesky network did on December 3, 2026 (UTC), hour by hour. Snowflake reads the day's files in place in Cloud Storage through the external table `RAW.BLUESKY_FIREHOSE`; nothing is copied into the warehouse first.

Measured December 4, 2026, on the `MVM_WH` warehouse (X-Small, Snowflake's smallest), with the result cache off. Query ID `01c8d9a7-010a-5339-0013-73f200076012`.

| Measure | Value |
|---|---|
| Run time | 59.2 s (1.4 s to compile, 57.8 s to run) |
| Events read | 35,251,991 |
| Data read | 5.71 GB compressed, which is 20.26 GB of JSON |
| Files read | 325 of 5,652: the filter on `dt` skipped 94.2% of the stream |
| Speed | 595,664 events a second; 0.34 GB of JSON a second |
| Egress cost of one run | about $0.69 (5.71 GB at about $0.12 a GB) |

## The count ties out with the capture

The capture service writes a manifest beside every part it lands. For the parts opened on December 3 the manifests and the query agree exactly:

| | Capture manifests | Snowflake query |
|---|---|---|
| Files | 325 | 325 |
| Events | 35,251,991 | 35,251,991 |
| Compressed bytes | 5,714,840,076 | 5,714,840,076 |

## The result

| Hour (UTC) | Events | Posts | Likes | Reposts | Follows | Deletions | Account events | Active accounts (estimate) | Events a second |
|---|---|---|---|---|---|---|---|---|---|
| 00 | 1,523,292 | 154,298 | 907,594 | 143,572 | 86,165 | 53,309 | 92,590 | 243,980 | 423 |
| 01 | 1,539,939 | 153,244 | 910,821 | 145,454 | 73,113 | 70,638 | 94,661 | 240,212 | 428 |
| 02 | 1,415,987 | 139,528 | 858,204 | 132,999 | 64,785 | 53,046 | 90,492 | 229,955 | 393 |
| 03 | 1,432,572 | 136,713 | 854,463 | 128,755 | 62,121 | 63,330 | 94,627 | 233,297 | 398 |
| 04 | 1,222,125 | 112,570 | 728,770 | 110,789 | 58,463 | 48,062 | 93,701 | 201,236 | 339 |
| 05 | 1,134,145 | 102,517 | 671,843 | 98,724 | 54,068 | 47,660 | 93,484 | 197,268 | 315 |
| 06 | 1,077,191 | 104,213 | 618,392 | 90,666 | 53,215 | 48,978 | 93,466 | 216,312 | 299 |
| 07 | 1,040,768 | 105,979 | 578,467 | 84,308 | 48,529 | 60,954 | 93,340 | 215,181 | 289 |
| 08 | 995,702 | 112,544 | 550,812 | 84,766 | 50,769 | 41,716 | 93,581 | 213,318 | 277 |
| 09 | 972,857 | 116,935 | 536,211 | 82,249 | 48,613 | 34,544 | 92,920 | 209,364 | 270 |
| 10 | 1,020,903 | 122,187 | 564,018 | 87,903 | 56,756 | 41,894 | 92,582 | 213,533 | 284 |
| 11 | 1,046,734 | 120,946 | 599,188 | 93,959 | 53,917 | 34,974 | 85,013 | 216,086 | 291 |
| 12 | 1,430,127 | 163,999 | 826,003 | 130,011 | 77,997 | 47,027 | 98,672 | 264,692 | 397 |
| 13 | 1,495,060 | 160,157 | 845,946 | 133,045 | 65,648 | 55,120 | 102,110 | 266,660 | 415 |
| 14 | 1,652,581 | 180,453 | 972,361 | 157,299 | 80,113 | 82,673 | 105,200 | 295,736 | 459 |
| 15 | 1,754,797 | 189,940 | 1,066,408 | 170,532 | 82,770 | 75,218 | 99,553 | 292,944 | 487 |
| 16 | 1,759,967 | 180,950 | 1,077,505 | 173,393 | 83,206 | 84,557 | 89,853 | 276,103 | 489 |
| 17 | 1,887,679 | 188,230 | 1,173,227 | 185,111 | 90,485 | 83,025 | 93,282 | 285,121 | 524 |
| 18 | 1,869,625 | 182,578 | 1,170,527 | 185,613 | 97,515 | 66,081 | 92,712 | 281,945 | 519 |
| 19 | 1,746,802 | 171,072 | 1,088,519 | 174,466 | 94,843 | 54,434 | 89,743 | 279,274 | 485 |
| 20 | 1,888,652 | 180,607 | 1,170,510 | 187,054 | 95,967 | 84,822 | 95,507 | 290,356 | 525 |
| 21 | 1,771,339 | 167,940 | 1,107,686 | 172,780 | 91,653 | 68,706 | 91,193 | 275,349 | 492 |
| 22 | 1,768,898 | 167,998 | 1,103,381 | 177,200 | 85,019 | 56,500 | 93,136 | 287,427 | 491 |
| 23 | 1,804,249 | 167,610 | 1,100,309 | 172,591 | 84,933 | 62,182 | 99,554 | 276,031 | 501 |
| **Day** | **35,251,991** | **3,583,208** | **21,081,165** | **3,303,239** | **1,740,663** | **1,419,450** | **2,260,972** | | **408** |

The busiest hour was 20:00 UTC (1,888,652 events) and the quietest 09:00 UTC (972,857). Likes are 60% of all events and posts 10%.

## How to measure it again

Run the three statements in one Snowflake session (a worksheet, or `snow sql -f`). Each run reads the day across clouds again, so it costs the egress above.

```sql
ALTER SESSION SET USE_CACHED_RESULT = FALSE;
-- 1. the query in sql/analysis/firehose_volume.sql
-- 2. files and bytes read
SELECT operator_statistics FROM TABLE(GET_QUERY_OPERATOR_STATS(LAST_QUERY_ID())) WHERE operator_type = 'TableScan';
-- 3. run time, in milliseconds
SELECT total_elapsed_time, compilation_time, execution_time, bytes_scanned, warehouse_size
FROM TABLE(INFORMATION_SCHEMA.QUERY_HISTORY_BY_SESSION()) WHERE query_id = LAST_QUERY_ID(-2);
```
