---
name: debugging
description: A disciplined loop for finding root causes.
---

# debugging

1. Reproduce: get a failing command or test with the exact error output.
2. Hypothesise one cause at a time and test it with the smallest experiment (a print, a focused test).
3. Fix the root cause, not the symptom; keep the reproduction as a regression test.
4. Re-run the full relevant test suite.
Record what the cause was in your summary; it becomes a lesson for future tasks.
