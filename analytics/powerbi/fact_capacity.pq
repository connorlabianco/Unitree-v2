LoadSnapshot("fact_capacity", {
    {"course_id", type text}, {"quarter_code", type text}, {"snapshot_date", type date},
    {"lecture_count", Int64.Type}, {"enrolled_total", Int64.Type}, {"reported_seats", Int64.Type},
    {"enrolled_with_capacity", Int64.Type}, {"zero_capacity_lectures", Int64.Type},
    {"over_capacity_lectures", Int64.Type}, {"closed_lectures", Int64.Type},
    {"full_or_closed_lectures", Int64.Type}, {"open_reported_seats", Int64.Type},
    {"all_full_or_closed", Int64.Type}
})
