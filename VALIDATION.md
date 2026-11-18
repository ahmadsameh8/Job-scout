# Job Scout validation

## Automated checks

`python3 -m unittest discover -s tests -v` passed all 44 tests on macOS. The upgrade tests cover worldwide remote wording, conflicting country restrictions, ambiguous EMEA, optional office locations, marketing wording about global customers, role relevance, post/listing deduplication, alert eligibility and freshness, and a seed round that stays in Watch. The loopback tests exercise dashboard authentication, static files, API responses and persisted status and notes.

`node --check static/app.js` and Python compilation passed.

## Live run on 17 November 2026

The installed macOS LaunchAgent ran the collector successfully with a 14,400-second interval. The run finished at 16:15 Cairo time. It reached 20 sources. The Plurai careers recheck failed certificate verification, and the announcement remained in Watch. The public LinkedIn index returned zero retained leads. X recent search was skipped because its token was absent.

The digest contained 27 Egypt-eligible openings, four needing confirmation and three watchlist announcements. All Egypt-eligible leads were attributed to verified openings. There were zero immediate alerts and zero manually recorded applications, replies or interviews. The 14-day measurement window is accruing.

| Group | Example | Source evidence |
| --- | --- | --- |
| Apply today | [Supabase · AI Platform Engineer](https://jobs.ashbyhq.com/supabase/3b5d54ca-741b-45ac-bd3f-31605a0d3541) | Remote, Global |
| Apply today | [ElevenLabs · Research Engineer](https://jobs.ashbyhq.com/elevenlabs/3d650946-5ac2-4729-9ae4-129c43fcd0b5) | This role is remote and can be executed globally. |
| Confirm location | [LiveKit · Software Engineer, Agents](https://jobs.ashbyhq.com/livekit/1757f49e-7e19-4c45-85f7-e4637dff66fb) | North America and EMEA, remote |
| Watch | [Plurai seed announcement](https://team8.vc/why-we-invested-in-plurai/) | Investor announcement and a careers link, with no role verified by the scout. |
