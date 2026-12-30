# UniTree BI · native Power BI project

## Open
1. Extract the complete archive to a **new** folder. Keep UniTreeBI.pbip, UniTreeBI.Report and UniTreeBI.SemanticModel side by side. Do not overwrite your original.
2. Make sure Docker Desktop is running and container `unitree-analytics-db` is started. If needed, run `docker start unitree-analytics-db`.
3. Open UniTreeBI.pbip in Power BI Desktop. The working local PostgreSQL import definitions have been preserved (127.0.0.1:55432, unitree_analytics).
4. Refresh the data. The project intentionally excludes the .pbi caches and machine-specific settings; enter your existing read-only database account again if prompted. No password is embedded.

## Pages
- **Capacity & bottlenecks**: 6 main KPI tiles, 2 capacity-quality indicators, quarter/subject/level slicers, 12 subjects ranked by reported capacity and their fill rate, full/closed course table sorted by downstream references.
- **Historical fill pressure**: 4 KPI tiles, subject/level slicers, 12 subjects ranked by observed course-quarters and their historical full share, course detail table. No term slicer, because historical data is only available in summarized form.

All cards and charts bind to measures, not hardcoded values. Dates are drawn from the snapshot. Blocked table measures return blank for non-blocked courses. In the capacity table combined enrollments, seats and fill are for blocked course-quarters only; downstream references are course-level and may represent alternatives.

## Validate after opening
Open DAX Query View and paste Validate_dashboard.dax. For the frozen 2026-12-17 data, expect:
| Metric | Expected |
|---|---:|
| Offerings | 2312 |
| Registrations | 89751 |
| Reported seats | 153577 |
| Weighted fill | 0.5841890387232463 |
| Blocked | 700 |
| Open seats | 60066 |
| Historical courses | 4315 |
| Observed quarters | 15596 |
| Full quarters | 3164 |
| Usually full | 387 |
| Historical full share | 3164 / 15596 = 0.2028725314 |

Check MATH 3B (324/324, 811 downstream references) and MATH 2B (145/145, 793 references). Subject/level slicers must update both table and charts on each page. Power BI Desktop should display the two report tabs and the dynamically calculated KPI cards.

## Verification boundary
This project was edited in PBIR/TMDL, preserving the source model and relinking visuals to its actual fields. Static layout, bindings, JSON syntax and original connection/relationship definitions were checked. Power BI Desktop is Windows-only and unavailable in the development environment, so visual rendering and evaluation of the additional DAX measures must be confirmed locally. If Desktop raises a load or visual error, keep your original project intact and send the exact message or screenshot.

No deployment, publishing, new external data or credentials are included.
