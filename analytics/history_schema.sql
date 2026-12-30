-- Separate append-only warehouse for observed public schedule snapshots.
-- No table from the phase-one mart is modified.
CREATE TABLE IF NOT EXISTS dim_capture (
    snapshot_date TEXT PRIMARY KEY,
    build_id TEXT NOT NULL,
    schedule_sha256 TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL,
    course_count INTEGER NOT NULL CHECK (course_count > 0),
    term_count INTEGER NOT NULL CHECK (term_count > 0),
    offering_count INTEGER NOT NULL CHECK (offering_count > 0)
);

-- Snapshot-specific attributes preserve the classification seen on each date.
-- Only courses actually offered in that capture are stored.
CREATE TABLE IF NOT EXISTS dim_course_capture (
    snapshot_date TEXT NOT NULL REFERENCES dim_capture(snapshot_date),
    course_id TEXT NOT NULL,
    subject_code TEXT NOT NULL,
    course_number TEXT NOT NULL,
    level_band TEXT NOT NULL CHECK (level_band IN ('lower','upper','grad','unknown')),
    title TEXT,
    catalog_status TEXT NOT NULL CHECK (catalog_status IN ('catalog','noncatalog','not_in_export')),
    direct_dependents INTEGER CHECK (direct_dependents >= 0),
    transitive_dependents INTEGER CHECK (transitive_dependents >= direct_dependents),
    PRIMARY KEY (snapshot_date, course_id)
);

CREATE TABLE IF NOT EXISTS dim_term_capture (
    snapshot_date TEXT NOT NULL REFERENCES dim_capture(snapshot_date),
    quarter_code TEXT NOT NULL,
    calendar_year INTEGER NOT NULL,
    quarter_number INTEGER NOT NULL CHECK (quarter_number BETWEEN 1 AND 4),
    quarter_label TEXT NOT NULL,
    PRIMARY KEY (snapshot_date, quarter_code)
);

CREATE TABLE IF NOT EXISTS fact_capacity_capture (
    snapshot_date TEXT NOT NULL REFERENCES dim_capture(snapshot_date),
    course_id TEXT NOT NULL,
    quarter_code TEXT NOT NULL,
    lecture_count INTEGER NOT NULL CHECK (lecture_count > 0),
    enrolled_total INTEGER NOT NULL CHECK (enrolled_total >= 0),
    reported_seats INTEGER NOT NULL CHECK (reported_seats >= 0),
    enrolled_with_capacity INTEGER NOT NULL CHECK (enrolled_with_capacity BETWEEN 0 AND enrolled_total),
    zero_capacity_lectures INTEGER NOT NULL CHECK (zero_capacity_lectures BETWEEN 0 AND lecture_count),
    over_capacity_lectures INTEGER NOT NULL CHECK (over_capacity_lectures BETWEEN 0 AND lecture_count),
    closed_lectures INTEGER NOT NULL CHECK (closed_lectures BETWEEN 0 AND lecture_count),
    full_or_closed_lectures INTEGER NOT NULL CHECK (full_or_closed_lectures BETWEEN 0 AND lecture_count),
    open_reported_seats INTEGER NOT NULL CHECK (open_reported_seats BETWEEN 0 AND reported_seats),
    all_full_or_closed INTEGER NOT NULL CHECK (all_full_or_closed IN (0,1)),
    PRIMARY KEY (snapshot_date, course_id, quarter_code),
    FOREIGN KEY (snapshot_date, course_id) REFERENCES dim_course_capture(snapshot_date, course_id),
    FOREIGN KEY (snapshot_date, quarter_code) REFERENCES dim_term_capture(snapshot_date, quarter_code),
    CHECK (all_full_or_closed = CASE WHEN full_or_closed_lectures = lecture_count THEN 1 ELSE 0 END)
);

CREATE INDEX IF NOT EXISTS ix_capture_course_term ON fact_capacity_capture(course_id, quarter_code, snapshot_date);
CREATE INDEX IF NOT EXISTS ix_capture_term_date ON fact_capacity_capture(quarter_code, snapshot_date);
CREATE INDEX IF NOT EXISTS ix_capture_subject ON dim_course_capture(subject_code, snapshot_date);

CREATE VIEW v_daily_term_capacity AS
SELECT f.snapshot_date, f.quarter_code, t.quarter_label,
       COUNT(*) AS course_offerings, SUM(f.lecture_count) AS lectures,
       SUM(f.enrolled_total) AS enrollments, SUM(f.reported_seats) AS reported_seats,
       SUM(f.enrolled_with_capacity) AS comparable_enrollments,
       1.0 * SUM(f.enrolled_with_capacity) / NULLIF(SUM(f.reported_seats), 0) AS weighted_fill_rate,
       SUM(f.all_full_or_closed) AS fully_blocked_offerings,
       SUM(f.open_reported_seats) AS open_reported_seats,
       SUM(f.zero_capacity_lectures) AS zero_capacity_lectures,
       SUM(f.over_capacity_lectures) AS over_capacity_lectures
FROM fact_capacity_capture f JOIN dim_term_capture t USING (snapshot_date, quarter_code)
GROUP BY f.snapshot_date, f.quarter_code, t.quarter_label;

CREATE VIEW v_daily_subject_capacity AS
SELECT f.snapshot_date, f.quarter_code, c.subject_code, c.level_band,
       COUNT(*) AS course_offerings, SUM(f.lecture_count) AS lectures,
       SUM(f.enrolled_total) AS enrollments, SUM(f.reported_seats) AS reported_seats,
       SUM(f.enrolled_with_capacity) AS comparable_enrollments,
       1.0 * SUM(f.enrolled_with_capacity) / NULLIF(SUM(f.reported_seats), 0) AS weighted_fill_rate,
       SUM(f.all_full_or_closed) AS fully_blocked_offerings,
       SUM(f.open_reported_seats) AS open_reported_seats,
       SUM(f.zero_capacity_lectures) AS zero_capacity_lectures,
       SUM(f.over_capacity_lectures) AS over_capacity_lectures
FROM fact_capacity_capture f JOIN dim_course_capture c USING (snapshot_date, course_id)
GROUP BY f.snapshot_date, f.quarter_code, c.subject_code, c.level_band;

-- Previous OBSERVATION of this course in the SAME term, not necessarily yesterday.
-- A missing course on another capture is not a zero. First observation deltas are NULL.
CREATE VIEW v_course_observation_changes AS
WITH obs AS (
    SELECT f.snapshot_date, f.course_id, f.quarter_code, c.subject_code, c.level_band,
           f.enrolled_total, f.reported_seats, f.enrolled_with_capacity,
           1.0 * f.enrolled_with_capacity / NULLIF(f.reported_seats, 0) AS weighted_fill_rate,
           f.all_full_or_closed,
           LAG(f.snapshot_date) OVER w AS previous_observed_date,
           LAG(f.enrolled_total) OVER w AS previous_enrollments,
           LAG(f.reported_seats) OVER w AS previous_reported_seats,
           LAG(1.0 * f.enrolled_with_capacity / NULLIF(f.reported_seats, 0)) OVER w AS previous_fill_rate
    FROM fact_capacity_capture f JOIN dim_course_capture c USING (snapshot_date, course_id)
    WINDOW w AS (PARTITION BY f.course_id, f.quarter_code ORDER BY f.snapshot_date)
)
SELECT *, enrolled_total - previous_enrollments AS enrollment_change,
          reported_seats - previous_reported_seats AS capacity_change,
          100.0 * (weighted_fill_rate - previous_fill_rate) AS fill_change_percentage_points
FROM obs;
