LoadSnapshot("dim_course", {
    {"course_id", type text}, {"subject_code", type text}, {"course_number", type text},
    {"level_band", type text}, {"title", type text}, {"catalog_status", type text},
    {"direct_dependents", Int64.Type}, {"transitive_dependents", Int64.Type}
})
