// Function query named LoadSnapshot. AnalyticsRoot is a Text parameter pointing to analytics/output.
// Refresh all queries only after the build command completes.
(tableName as text, types as list) as table =>
let
    Pointer = Json.Document(File.Contents(AnalyticsRoot & "\latest.json")),
    Path = AnalyticsRoot & "\builds\" & Pointer[build_id] & "\" & tableName & ".csv",
    Source = Csv.Document(File.Contents(Path), [Delimiter=",", Encoding=65001, QuoteStyle=QuoteStyle.Csv]),
    Headers = Table.PromoteHeaders(Source, [PromoteAllScalars=true]),
    Nulls = Table.ReplaceValue(Headers, "", null, Replacer.ReplaceValue, Table.ColumnNames(Headers)),
    Typed = Table.TransformColumnTypes(Nulls, types, "en-US")
in
    Typed
