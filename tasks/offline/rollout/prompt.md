The release team's planner currently lists jobs in manifest order. Replace its
scheduling logic so it predicts a parallel deployment. Work offline in the current
directory using Python 3.12 and the standard library. Keep the existing CLI
(`python rollout.py MANIFEST.json TARGET [TARGET ...]`) and its JSON format.

* Schedule the named targets and **all** transitive dependencies exactly once.
  Each entry in `jobs` has positive integer `duration`, optional `needs` (job
  names, possibly repeated), and optional `locks` (exclusive resource names).
  `workers` is a positive integer. No other validation is needed.
* At time zero, then whenever jobs finish, release all finished workers and
  locks. While workers are free, start the lexicographically smallest eligible
  pending job, using the lowest-numbered idle worker (1-based). Eligible means
  every prerequisite finished and every requested lock is free. Skip blocked
  jobs. A running job holds all its locks until its end time. Never preempt.
* Return JSON with `makespan` (last end time) and `runs` (in dispatch order).
  Each run has exactly `job`, `worker`, `start`, `end`. Two independent jobs "a"
  and "b" of duration 2 with two workers both start at 0 and end at 2.
* Reject a missing target or dependency with exit 2, empty stdout and stderr
  `unknown job: NAME` (smallest missing name). If any reachable dependency cycle
  exists, use the same error behavior with `dependency cycle`. Missing names take
  priority. Ignore defects outside the requested closure. Never emit a partial plan.

Use `release.json` to investigate. This is a simulation, so never sleep for job
durations. Try your implementation on other manifests, including failure cases.
