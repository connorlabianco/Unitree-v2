-- UniTree v2 schema. Rebuilt idempotently by `python -m unitree.etl.load`.
DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;

CREATE TABLE subjects (
  subject_code TEXT PRIMARY KEY,           -- 'CMPSC', 'CH E'
  name         TEXT                        -- 'Computer Science'
);
CREATE TABLE courses (
  course_id    TEXT PRIMARY KEY,           -- canonical 'CMPSC 130A'
  subject_code TEXT NOT NULL REFERENCES subjects(subject_code),
  number       TEXT NOT NULL,
  level_band   TEXT NOT NULL,              -- lower | upper | grad | unknown
  title        TEXT,
  description  TEXT,
  units_min    NUMERIC, units_max NUMERIC,
  in_catalog   BOOLEAN NOT NULL DEFAULT TRUE   -- FALSE: seen only in grades/API (e.g. retired course)
);
CREATE TABLE instructors (
  instructor_id SERIAL PRIMARY KEY,
  name_key      TEXT UNIQUE NOT NULL       -- 'DEAN C W' as written by the registrar
);
CREATE TABLE quarters (
  quarter_code TEXT PRIMARY KEY,           -- '20261'
  year INT NOT NULL, q INT NOT NULL, name TEXT NOT NULL, idx INT NOT NULL
);
CREATE TABLE course_offerings (            -- course x quarter
  course_id    TEXT NOT NULL REFERENCES courses(course_id),
  quarter_code TEXT NOT NULL REFERENCES quarters(quarter_code),
  in_grades    BOOLEAN NOT NULL DEFAULT FALSE,
  in_api       BOOLEAN NOT NULL DEFAULT FALSE,
  n_sections   INT, enrolled INT, capacity INT,
  PRIMARY KEY (course_id, quarter_code)
);
CREATE TABLE sections (
  quarter_code TEXT NOT NULL REFERENCES quarters(quarter_code),
  enroll_code  TEXT NOT NULL,
  course_id    TEXT NOT NULL REFERENCES courses(course_id),
  section      TEXT, is_primary BOOLEAN,
  instructor_id INT REFERENCES instructors(instructor_id),
  days TEXT, begin_time TEXT, end_time TEXT, building TEXT, room TEXT,
  enrolled INT, capacity INT,
  PRIMARY KEY (quarter_code, enroll_code)
);
CREATE TABLE grade_distributions (
  course_id TEXT NOT NULL REFERENCES courses(course_id),
  instructor_id INT NOT NULL REFERENCES instructors(instructor_id),
  quarter_code TEXT NOT NULL REFERENCES quarters(quarter_code),
  a INT, b INT, c INT, d INT, f INT,
  ap INT, am INT, bp INT, bm INT, cp INT, cm INT, dp INT, dm INT,
  n_letter INT NOT NULL, n_pnp INT, avg_gpa NUMERIC,
  PRIMARY KEY (course_id, instructor_id, quarter_code)
);
CREATE TABLE prereq_raw (
  course_id TEXT PRIMARY KEY REFERENCES courses(course_id),
  text TEXT NOT NULL
);
-- Prereq tree: node_type in AND | OR | COURSE | OTHER (non-course condition, e.g. 'consent of instructor').
CREATE TABLE prereq_nodes (
  node_id   BIGINT PRIMARY KEY,
  course_id TEXT NOT NULL REFERENCES courses(course_id),   -- the course this tree gates
  node_type TEXT NOT NULL CHECK (node_type IN ('AND','OR','COURSE','OTHER')),
  ref_course_id TEXT,                      -- COURSE nodes: required course (canonical id)
  min_grade TEXT, concurrent_ok BOOLEAN NOT NULL DEFAULT FALSE,
  or_equivalent BOOLEAN NOT NULL DEFAULT FALSE,
  text TEXT, is_root BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE TABLE prereq_edges (
  parent_id BIGINT NOT NULL REFERENCES prereq_nodes(node_id),
  child_id  BIGINT NOT NULL REFERENCES prereq_nodes(node_id),
  ord INT NOT NULL,
  PRIMARY KEY (parent_id, child_id)
);
CREATE TABLE majors (
  major_id TEXT PRIMARY KEY, name TEXT NOT NULL, college TEXT,
  parse_status TEXT NOT NULL CHECK (parse_status IN ('complete','partial','failed')),
  parse_note TEXT,                         -- why partial/failed (unsupported rule kinds, unresolved ids)
  n_rules INT, n_unsupported INT,
  requirements JSONB                       -- requirement tree consumed by the planner (see etl/majors.py)
);
-- Flattened requirement tree: one row per (rule, course). slot groups alternatives (one of the slot).
CREATE TABLE major_requirements (
  major_id TEXT NOT NULL REFERENCES majors(major_id),
  group_name TEXT NOT NULL,                -- 'PREPARATION FOR THE MAJOR', 'UPPER DIVISION MAJOR', ...
  rule_id TEXT NOT NULL, rule_name TEXT,
  rule_kind TEXT NOT NULL,                 -- all | choose_n | choose_credits | any_of_sets
  need NUMERIC,                            -- choose_n: courses; choose_credits: units
  slot INT NOT NULL,
  course_id TEXT NOT NULL,
  PRIMARY KEY (major_id, rule_id, slot, course_id)
);
CREATE INDEX ON course_offerings (quarter_code);
CREATE INDEX ON grade_distributions (course_id);
CREATE INDEX ON prereq_nodes (course_id);
CREATE INDEX ON prereq_nodes (ref_course_id);

-- Derived grade statistics (written by unitree.stats.grades).
CREATE TABLE grade_stats (
  level TEXT NOT NULL CHECK (level IN ('course','instructor_course')),
  course_id TEXT NOT NULL,
  instructor_id INT,                       -- NULL for course level
  n_students INT NOT NULL, n_quarters INT NOT NULL,
  gpa NUMERIC, gpa_lo NUMERIC, gpa_hi NUMERIC,
  pct_a NUMERIC, pct_a_lo NUMERIC, pct_a_hi NUMERIC,
  gpa_shrunk NUMERIC, gpa_shrunk_lo NUMERIC, gpa_shrunk_hi NUMERIC,
  pct_a_shrunk NUMERIC, pct_a_shrunk_lo NUMERIC, pct_a_shrunk_hi NUMERIC,
  hidden BOOLEAN NOT NULL                  -- TRUE: too few students to display
);
CREATE INDEX ON grade_stats (course_id, level);
