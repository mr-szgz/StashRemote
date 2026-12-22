# Windows session regression (SZ-437, SZ-438)

From the repository root on a Windows desktop with a system tray, run

```powershell
mise exec -- uv run --locked pytest -q -s tests/test_app.py -k session_resources
```

The test starts a local Stash fixture and a separate Qt process with in-memory settings. It uses one window off screen, exercises the minimize-to-tray path, and never clears output. The parent samples the actual Python interpreter every 100 ms and stops it above 384 MiB private memory, 92% system RAM use, 15 CPU seconds or 35 seconds elapsed. The last `Starting` line identifies the phase even if Qt stops responding.

## Reproduction

After idle warm-up, the worker exercises Queue polling, log refreshes and batches of task messages separately, both visible to Qt and minimized. It restores the window, selects the Videos filter in History and repeatedly selects the same 100 rows with a 150 ms local file lookup delay. Each sweep is followed by 400 ms of rest. This accelerates selection changes relative to server response time. The timer gap measures the longest interval between 20 ms UI heartbeats, including work boundaries. CPU is process time divided by elapsed time, with one busy core at 100%.

Compare three consecutive idle samples with the warmed baseline. The test rejects sustained excess of 12 MiB private memory, 25 CPU percentage points, a heartbeat gap above both 250 ms and five times baseline, or more than six extra outstanding replies. The last check detects a growing request queue before it consumes substantial memory. After six cycles the last file must have loaded and all requests must have drained.

## Observations

Windows x64, CPython 3.12.10. The baseline was v0.41.0 (2130413) with the regression harness added. The fixed run used the same fixture and workload. Values below are from the post-sweep idle intervals.

| Metric | v0.41.0 | With fix |
| --- | --- | --- |
| Outstanding replies after warm-up and cycles 1–3 | 70, 138, 204, 274 | 0, 0, 0, 0 |
| Private memory from warm-up to cycle 3 | 73.30 to 78.88 MiB | 71.32 to 71.32 MiB |
| CPU through cycle 3 | 0–11.5% | 0–3.8% |
| Threads / handles | 11 / 430 | 11 / 427 |
| Peak UI heartbeat gap through cycle 3 | 32 ms | 47 ms |
| System RAM use | 43.2–43.4% | 43.0–43.2% |

The first backlog appeared at 4.06 seconds, during the warm-up sweep. The baseline stopped at cycle 3 after 7.09 seconds. At that point tracemalloc attributed 53 KiB to the reply callback line in `api.py` alone. The application retained queued Qt replies and Python callbacks for selections that had already changed. Checking the selection only when the response arrived allowed all intermediate requests to accumulate.

Details now runs one remote lookup at a time and reads the current selection when a stale response finishes. The fixed run ended at 71.33 MiB, 0% CPU and zero replies after six cycles. The independent polling controls showed no sustained growth. These short runs establish a request backlog under slow service. They did not reproduce host-wide instability or sustained idle CPU saturation.
