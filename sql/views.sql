-- Analytics as SQL views. Applied after load and again after prereq trees are loaded.

-- Offering frequency by quarter-of-year: in how many distinct years was the course observed
-- in each quarter, out of the years in which it was observed at all (between first and last year seen).
CREATE OR REPLACE VIEW v_offering_freq_by_qtr AS
WITH span AS (
  SELECT o.course_id, MIN(q.year) AS y0, MAX(q.year) AS y1
  FROM course_offerings o JOIN quarters q USING (quarter_code) GROUP BY o.course_id),
obs AS (
  SELECT o.course_id, q.q, q.name AS quarter_name, COUNT(DISTINCT q.year) AS years_offered
  FROM course_offerings o JOIN quarters q USING (quarter_code) GROUP BY o.course_id, q.q, q.name)
SELECT obs.course_id, obs.q, obs.quarter_name, obs.years_offered,
       (span.y1 - span.y0 + 1) AS years_in_span,
       ROUND(obs.years_offered::numeric / (span.y1 - span.y0 + 1), 3) AS offer_rate
FROM obs JOIN span USING (course_id);

-- Student-weighted GPA per course (all instructors pooled).
CREATE OR REPLACE VIEW v_course_gpa AS
SELECT course_id, SUM(n_letter) AS n_students,
       SUM(avg_gpa * n_letter) / NULLIF(SUM(n_letter), 0) AS gpa,
       SUM(a + ap + am)::numeric / NULLIF(SUM(n_letter), 0) AS pct_a
FROM grade_distributions GROUP BY course_id;

-- Student-weighted GPA per (instructor, course). Raw means; the shrunken estimates used for display
-- are produced by unitree.stats.grades (empirical Bayes) and exposed by the API.
CREATE OR REPLACE VIEW v_instructor_course_gpa AS
SELECT g.course_id, i.instructor_id, i.name_key, COUNT(*) AS n_quarters, SUM(g.n_letter) AS n_students,
       SUM(g.avg_gpa * g.n_letter) / NULLIF(SUM(g.n_letter), 0) AS gpa,
       SUM(g.a + g.ap + g.am)::numeric / NULLIF(SUM(g.n_letter), 0) AS pct_a
FROM grade_distributions g JOIN instructors i USING (instructor_id)
GROUP BY g.course_id, i.instructor_id, i.name_key;

-- Courses ranked by number of distinct courses that (transitively) depend on them.
CREATE OR REPLACE VIEW v_prereq_course_edges AS
SELECT DISTINCT n.course_id AS dependent, n.ref_course_id AS requires
FROM prereq_nodes n WHERE n.node_type = 'COURSE' AND n.ref_course_id IS NOT NULL
  AND n.ref_course_id <> n.course_id;

CREATE OR REPLACE VIEW v_bottleneck_courses AS
WITH RECURSIVE reach(root, dependent) AS (
  SELECT requires, dependent FROM v_prereq_course_edges
  UNION
  SELECT r.root, e.dependent FROM reach r JOIN v_prereq_course_edges e ON e.requires = r.dependent)
SELECT root AS course_id,
       (SELECT COUNT(*) FROM v_prereq_course_edges e WHERE e.requires = root) AS direct_dependents,
       COUNT(DISTINCT dependent) AS transitive_dependents
FROM reach GROUP BY root ORDER BY transitive_dependents DESC;

-- Source coverage / match rate between catalog and grades.
CREATE OR REPLACE VIEW v_source_match AS
SELECT
  (SELECT COUNT(DISTINCT g.course_id) FROM grade_distributions g) AS grade_courses,
  (SELECT COUNT(DISTINCT g.course_id) FROM grade_distributions g
     JOIN courses c USING (course_id) WHERE c.in_catalog) AS grade_courses_in_catalog,
  (SELECT COUNT(*) FROM grade_distributions) AS grade_rows,
  (SELECT COUNT(*) FROM grade_distributions g JOIN courses c USING (course_id) WHERE c.in_catalog) AS grade_rows_in_catalog;

-- Data-quality checks: each returns offending rows; CI asserts every one is empty.
CREATE OR REPLACE VIEW dq_null_course_ids AS
SELECT 'courses' AS tbl FROM courses WHERE course_id IS NULL OR course_id = ''
UNION ALL SELECT 'grade_distributions' FROM grade_distributions WHERE course_id IS NULL
UNION ALL SELECT 'course_offerings' FROM course_offerings WHERE course_id IS NULL;

CREATE OR REPLACE VIEW dq_orphan_prereq_edges AS
SELECT e.* FROM prereq_edges e
  LEFT JOIN prereq_nodes p ON p.node_id = e.parent_id
  LEFT JOIN prereq_nodes c ON c.node_id = e.child_id
WHERE p.node_id IS NULL OR c.node_id IS NULL;

CREATE OR REPLACE VIEW dq_prereq_unknown_course_refs AS
SELECT DISTINCT ref_course_id FROM prereq_nodes n
WHERE node_type = 'COURSE' AND ref_course_id NOT IN (SELECT course_id FROM courses);
