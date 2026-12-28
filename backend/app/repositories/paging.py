def fetch_all(build, limit: int | None = None, page: int = 1000) -> list[dict]:
    """Rows of a query that may be longer than the API's per-call row cap.

    PostgREST (Supabase) returns at most 1000 rows per call by default and
    truncates silently, whatever `.limit()` says. `build` returns a fresh,
    deterministically ordered query each time; this walks it in pages of
    `page` rows until a short page comes back or `limit` rows are collected.
    shortcut: assumes the project's max-rows setting is at least `page`
    (default 1000); lower it here if that setting is ever lowered."""
    rows: list[dict] = []
    while limit is None or len(rows) < limit:
        size = page if limit is None else min(page, limit - len(rows))
        batch = build().range(len(rows), len(rows) + size - 1).execute().data
        rows += batch
        if len(batch) < size:
            break
    return rows
