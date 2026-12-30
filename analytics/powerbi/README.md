# Build the Power BI report

This handoff includes the M queries, a DAX measure catalog, and a validated dimensional data export. Use Power BI Desktop on Windows. The HTML report is a separate preview, not a Power BI file.

1. From the repo root, run `python -m analytics.refresh`.
2. Open Power BI Desktop, create a blank report, and open Transform data.
3. Create a text parameter named `AnalyticsRoot`, the absolute Windows path to `analytics\output` without a trailing backslash.
4. Create a blank query named `LoadSnapshot`; paste the contents of `LoadSnapshot.pq` into its Advanced Editor. This is a function; it should not be loaded as a table.
5. Create four blank queries with the exact table names below, pasting each matching .pq file into Advanced Editor. Check data types and nulls, then Close & Apply.
6. In Model view, remove any unintended autodetected relationships. Create these active, single-direction one-to-many relationships:

| One (dimension) | Many (fact) | Key |
|---|---|---|
| dim_course | fact_capacity | course_id |
| dim_course | fact_fill_history | course_id (1:1 in current snapshot; keep one-way filtering from course via 1:* cardinality) |
| dim_term | fact_capacity | quarter_code |

There is **no** fact-to-fact relationship or dim_term to history relationship. Use dimension fields for slicers. Sort dim_term[quarter_label] by dim_term[quarter_code]. Hide surrogate/internal fields not needed in the report; set IDs to Don't summarize. Set numeric identifier counts to Don't summarize except where a measure explicitly sums them.

7. Create each measure from `measures.dax` individually and set percentage formatting (one decimal) for the ratio measures. Set integer measures to whole numbers with thousand separators. Avoid implicit averages of fill rate or median.
8. Create two report pages:

**Capacity & bottlenecks**
- Slicers: dim_term[quarter_label], dim_course[subject_code], dim_course[level_band].
- Four cards: Course Offerings, Weighted Seat Fill, Full or Closed Offerings, Reported Open Seats.
- Clustered bar chart: subject, Weighted Seat Fill; show Reported Seats as tooltip; optionally filter by minimum reported seats.
- Table: course ID/title, capacity measures, direct/transitive references; use a visual-level filter Full or Closed Offerings > 0 and Course Offerings > 0; sort descending by transitive references (no known count remains blank). Include Zero Capacity Lectures and Over Capacity Lectures as data-quality context. Use a title "Full or closed courses with downstream references", not "most demanded courses".

**Historical fill pressure**
- Subject/level slicers; no term slicer or quarter trend chart.
- Cards: Courses With History, Observed Course Quarters, Usually Full Courses, Historical Full Share.
- Bar chart: subject by Historical Full Share; use Observed Course Quarters for context.
- Table: course, Full Course Quarters, Observed Course Quarters, median_fill_rate (do not aggregate), Usually Full Courses. Keep rows with history only.

9. Validate against `checks.json` with all slicers clear. For the 2026-12-17 snapshot, the capacity page should show 2,312 offerings, 58.4% weighted fill, 700 full/closed offerings and 60,066 reported open seats. The history page should show 4,315 courses, 15,596 observations, 387 usually-full courses and 20.3% historical full share. Compare the underlying counts as well. Lower + upper division should give 1,519 and 596. Verify a mixed-capacity course, a zero-only course and an over-capacity course against `v_course_pressure.csv`.
10. Refresh after the CLI finishes updating the pointer. Do not rebuild the local export during a Power BI refresh because separate queries could otherwise read different snapshot IDs. Confirm the new snapshot_date in all fact tables. Save as `UniTree_Capacity_Analytics.pbix` locally (or PBIP if desired), then capture screenshots and verify filters.

For implementation reference, see Microsoft's [dimensional-model tutorial](https://learn.microsoft.com/en-us/power-bi/create-reports/desktop-dimensional-model-report), [Csv.Document](https://learn.microsoft.com/en-us/powerquery-m/csv-document) and [Table.TransformColumnTypes](https://learn.microsoft.com/en-us/powerquery-m/table-transformcolumntypes). The Power BI-specific files are authored but not executed in Desktop in the local development environment.

Do not publish the raw tables or a report publicly without confirming the project's campus-data terms; the exported tables deliberately omit sensitive and unneeded fields.
