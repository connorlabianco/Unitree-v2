LoadSnapshot("fact_fill_history", {
    {"course_id", type text}, {"snapshot_date", type date}, {"full_quarters", Int64.Type},
    {"observed_quarters", Int64.Type}, {"median_fill_rate", type number}, {"usually_full", Int64.Type}
})
