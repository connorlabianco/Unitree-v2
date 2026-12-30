-- Portable SQL: SQLite and PostgreSQL. Only for a dedicated analytics namespace.
CREATE TABLE IF NOT EXISTS dim_course (
    course_id TEXT PRIMARY KEY,
    subject_code TEXT NOT NULL,
    course_number TEXT NOT NULL,
    level_band TEXT NOT NULL CHECK (level_band IN ('lower','upper','grad','unknown')),
    title TEXT,
    catalog_status TEXT NOT NULL CHECK (catalog_status IN ('catalog','noncatalog','not_in_export')),
    direct_dependents INTEGER CHECK (direct_dependents >= 0),
    transitive_dependents INTEGER CHECK (transitive_dependents >= direct_dependents)
);

CREATE TABLE IF NOT EXISTS dim_term (
    quarter_code TEXT PRIMARY KEY,
    calendar_year INTEGER NOT NULL,
    quarter_number INTEGER NOT NULL CHECK (quarter_number BETWEEN 1 AND 4),
    quarter_label TEXT NOT NULL
);

-- One row per course/term, for the one current snapshot.
CREATE TABLE IF NOT EXISTS fact_capacity (
    course_id TEXT NOT NULL REFERENCES dim_course(course_id),
    quarter_code TEXT NOT NULL REFERENCES dim_term(quarter_code),
    snapshot_date TEXT NOT NULL,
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
    PRIMARY KEY (course_id, quarter_code),
    CHECK (all_full_or_closed = CASE WHEN full_or_closed_lectures = lecture_count THEN 1 ELSE 0 END)
);

-- Historical summary, NOT course/term rows. Do not join to a quarterly dimension.
CREATE TABLE IF NOT EXISTS fact_fill_history (
    course_id TEXT PRIMARY KEY REFERENCES dim_course(course_id),
    snapshot_date TEXT NOT NULL,
    full_quarters INTEGER NOT NULL CHECK (full_quarters >= 0),
    observed_quarters INTEGER NOT NULL CHECK (observed_quarters > 0 AND full_quarters <= observed_quarters),
    median_fill_rate DOUBLE PRECISION NOT NULL CHECK (median_fill_rate BETWEEN 0 AND 1.2),
    usually_full INTEGER NOT NULL CHECK (usually_full IN (0,1)),
    CHECK (usually_full = CASE WHEN observed_quarters >= 2 AND full_quarters * 3 >= observed_quarters * 2 THEN 1 ELSE 0 END)
);

CREATE INDEX IF NOT EXISTS ix_capacity_quarter ON fact_capacity(quarter_code);
CREATE INDEX IF NOT EXISTS ix_course_subject ON dim_course(subject_code);

CREATE VIEW v_capacity_by_subject AS
SELECT f.quarter_code, c.subject_code, c.level_band,
       COUNT(*) AS course_offerings,
       SUM(f.lecture_count) AS lectures,
       SUM(f.enrolled_total) AS enrollments,
       SUM(f.enrolled_with_capacity) AS enrollments_with_capacity,
       SUM(f.reported_seats) AS reported_seats,
       1.0 * SUM(f.enrolled_with_capacity) / NULLIF(SUM(f.reported_seats), 0) AS weighted_fill_rate,
       SUM(f.open_reported_seats) AS open_reported_seats,
       SUM(f.all_full_or_closed) AS fully_blocked_offerings,
       SUM(f.zero_capacity_lectures) AS zero_capacity_lectures,
       SUM(f.over_capacity_lectures) AS over_capacity_lectures,
       SUM(CASE WHEN f.zero_capacity_lectures > 0 THEN 1 ELSE 0 END) AS offerings_with_zero_capacity
FROM fact_capacity f JOIN dim_course c USING (course_id)
GROUP BY f.quarter_code, c.subject_code, c.level_band;

CREATE VIEW v_course_pressure AS
SELECT f.quarter_code, f.course_id, c.title, c.subject_code, c.level_band,
       f.enrolled_total, f.enrolled_with_capacity, f.reported_seats,
       1.0 * f.enrolled_with_capacity / NULLIF(f.reported_seats, 0) AS weighted_fill_rate,
       f.open_reported_seats, f.all_full_or_closed, f.zero_capacity_lectures,
       h.full_quarters, h.observed_quarters, h.median_fill_rate, h.usually_full,
       c.direct_dependents, c.transitive_dependents
FROM fact_capacity f JOIN dim_course c USING (course_id)
LEFT JOIN fact_fill_history h USING (course_id);

CREATE VIEW v_history_by_subject AS
SELECT c.subject_code, c.level_band, COUNT(*) AS courses_with_history,
       SUM(h.observed_quarters) AS observed_course_quarters,
       SUM(h.full_quarters) AS full_course_quarters,
       1.0 * SUM(h.full_quarters) / NULLIF(SUM(h.observed_quarters), 0) AS historical_full_share,
       SUM(h.usually_full) AS usually_full_courses
FROM fact_fill_history h JOIN dim_course c USING (course_id)
GROUP BY c.subject_code, c.level_band;
