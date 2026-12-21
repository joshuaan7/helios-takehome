# Time log

Times are EST. Claude adds an entry whenever Joshua says he's starting, stopping or taking a break.

| Date | Start | End | Minutes | What |
|---|---|---|---|---|
| 2026-12-20 | ~14:50 | 16:04 | 74 | Read the brief and DATA.md, profiled the data, quick model to size the plate effect, date-of-birth research, glossary and ADRs, architecture, build plan (to 15:55); step 0 scaffold (15:55 to 16:04). Start estimated from the first scratch file, 14:54 |
| 2026-12-20 | 21:14 | 22:07 | 53 | Steps 1 and 2 (landing; ingest, storage, identity wall). Ended at a context handoff, no break |
| 2026-12-20 | 22:11 | 23:37 | 86 | Steps 3 and 4 (age model, v2 and backfill; clinic API), architecture review and 50M-row measurement. Ended at a context handoff, no break |
| 2026-12-20 | 23:39 | 23:50 | 11 | Step 5 (write-up: README.md, DESIGN.md), resumed after a context handoff. Row closed at the step-5 commit; extend it if work continues |
| 2026-12-20/21 | 23:50 | 00:45 | 55 | Step 6: code review (two reviewers, brief and our documents), all fixes, the saturation guard; grilling on the four must-pass areas (10 questions) and the lab-correction fix it found. No break; open-ended, extend if work continues |
| 2026-12-21 | 10:40 | 11:03 | 23 | Step 6 round 2: grilling on the interview topics (deletion requests, migrations under load, the lab's bucket) and DESIGN.md |
| 2026-12-21 | 11:03 | 11:23 | 20 | Demo prep: verified `docker compose up --build` end to end after the day's changes, tested every demo command, wrote notes/DEMO.md (local) |
| 2026-12-21 | 15:51 | 17:02 | 71 | Back from a break (11:23 to 15:51): demo cheat sheet moved to PowerShell, a paced demo script (local); final check against the brief by a reviewer; fixes it found (raw clinic file reads logged and done once per version, the demo keeps sweeping, wording); 50 tests; demo re-verified |

**Total logged:** 393 minutes (6h33m) from start to stop, but some breaks inside those rows weren't called out at the time. **Working time, Joshua's own estimate: about 4.5 hours.**
