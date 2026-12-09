# Committed benchmark reports

A file in this directory is the report of one executed run of `python -m benchmarks.chaos`, written by that command and
not edited afterwards (the `.json` and the `.md` come from the same run). Nothing is written here by hand.

A report is committed only if its provenance says `dirty: false` and its `commit` exists in the repository history.
`tests/benchmarks/test_report.py::test_p4_45_every_committed_report_is_valid_clean_and_in_history` checks every `.json`
file here: the schema, the provenance fields, the clean flag, the commit, and that the totals are the sums of the
instances. `docs/PHASE_4_ACCEPTANCE.md` quotes numbers only from a report in this directory.

A report describes the scenarios that ran, on the OS, Python, SQLite and commit it records. It is not a proof, a score
or an exactly-once claim, and it says nothing about another platform. Read `docs/benchmark.md` before quoting it.
