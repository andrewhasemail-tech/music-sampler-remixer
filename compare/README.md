# Comparing the models that can run the assistant

Gives every Claude model the same six music jobs in the real app, on a new copy of a test project
each time, and checks what the project ended up with. It uses your Claude plan's limits. No sound
is played, the microphone is out of reach, and your own mixes, songs and exports are not touched.

```powershell
.venv\Scripts\python compare\app_job.py fixtures cache\compare\fixtures   # once: makes the test projects
node compare\test-checks.mjs                                             # tests the checks, without a model
node compare\run.mjs                                                     # add --models opus,haiku or --jobs bassline,mix for some jobs only
node compare\blind.mjs                                                   # makes the blind listening page
```

- `music-tasks.mjs`: the jobs and their checks. Keep them the same, or scores can't be compared.
- `app_job.py`: runs the app and its assistant on one job.
- `compare.mjs`: Andrew's shared comparison tool, unchanged. Only its `runComparison` is used here.
- `blind.mjs` and `pick-page.html`: four versions of each piece of music, without names.

Results go to `cache/compare`, which is not in git.
