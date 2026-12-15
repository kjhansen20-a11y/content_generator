# Scheduler preview (offline)

From `backend/`, run:

```sh
python -m app.services.scheduler_preview tests/fixtures/scheduler_preview.json --as-of 2026-12-14T08:00:00Z
python -m app.services.scheduler_preview tests/fixtures/scheduler_preview.json --as-of 2026-12-17T08:00:00Z
python -m app.services.scheduler_preview tests/fixtures/scheduler_preview.json --as-of 2026-12-18T08:00:00Z
python -m unittest discover -s tests -p test_scheduler_preview.py -v
```

The example queues a professional LinkedIn post to an example company Page for Thursday 09:00 Copenhagen and a personal post to an example profile for Friday 09:00. Both are upcoming on Monday. Thursday's post becomes due at 08:00 UTC on Thursday and Friday's at 08:00 UTC on Friday. In the Friday run the Thursday post is marked missed because this is an unchanged snapshot, not an actual send.

The CLI only reads the provided JSON file. Use the fixture as the input schema, with account metadata only; never put tokens or credentials in a snapshot. Python must have IANA timezone data available (on Windows, install `tzdata` into the project environment if needed). The 15-minute window is a preview assumption, not a production policy.

The preview does not load the live calendar, check live OAuth permissions, write records, run a timer, or send posts. For a dashboard integration, bind an explicit social account and timezone at queue time, require fresh opt-in for automatic posting, and preserve the preview for review. Before enabling a worker, share one durable claim between manual and automatic sends, block missing expected media, store the provider post ID, and make uncertain sends reviewable rather than retrying them automatically.
