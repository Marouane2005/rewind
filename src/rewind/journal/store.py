"""Single-writer SQLite journal.

Every mutation after lease establishment goes through ``write()``. That method
starts ``BEGIN IMMEDIATE`` and checks the fencing epoch, token, and lock inode
in that same transaction before it yields. Lease adoption is the one write
that installs a new token; it runs only while this process holds the flock.
"""

from __future__ import annotations

import fcntl
import os
import secrets
import shlex
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from rewind.compensation.classify import Classification
from rewind.constants import MCP_PROTOCOL_VERSION
from rewind.contracts.models import Contract
from rewind.errors import (
    FencingError,
    InjectedDDLFailure,
    JournalCorruptionError,
    JournalError,
    LeaseBusyError,
    LeaseError,
    MigrationRequiredError,
    ResolutionRefusedError,
    StateTransitionError,
)
from rewind.journal import compensations
from rewind.journal.comp_report import build_compensation_report
from rewind.journal.compensations import PlannedCompensation, PreparedRun, effective_compensation
from rewind.journal.integrity import (
    LATEST_SCHEMA_VERSION,
    build_reference_connection,
    read_declared_version,
    schema_statements,
    verify_connection,
)
from rewind.journal.invariants import CHECKED as INVARIANTS_CHECKED
from rewind.journal.invariants import data_violations
from rewind.journal.inventory import is_terminal_compensation
from rewind.journal.migrate import MigrationResult, run_migration
from rewind.journal.reconciliation import in_doubt_calls, reconciliation_summary
from rewind.journal.resolutions import require_text, validate_resolution
from rewind.journal.sqlerrors import classify_sqlite_error
from rewind.journal.timeutil import utc_now
from rewind.platform.filesystem import FilesystemReport, validate_database_directory

__all__ = ["Journal", "effective_compensation", "is_terminal_compensation", "utc_now"]

# States a dead lease holder can leave behind (UD-5 includes CANCEL_REQUESTED).
RESTART_PENDING_STATES = ("INTENT_RECORDED", "FORWARDED", "CANCEL_REQUESTED")


class Journal:
    def __init__(self) -> None:
        self.db_path: Path | None = None
        self.filesystem: FilesystemReport | None = None
        self.epoch: int | None = None
        self.token: str | None = None
        self.lock_dev: int | None = None
        self.lock_ino: int | None = None
        self._conn: sqlite3.Connection | None = None
        self._lock_fd: int | None = None
        self._lock_path: Path | None = None
        self._injected_mutation_error: BaseException | None = None
        self._injected_mutation_skip = 0
        self._owns_lock = True
        self.after_fence: Any = None
        self.schema_version: int | None = None
        self.migration: MigrationResult | None = None
        self.compensations_classified = 0  # set by classify_orphans on schema version 4 and later

    @classmethod
    def open(
        cls,
        db_path: Path | str,
        *,
        allow_tmpfs: bool = False,
        create: bool = True,
        ddl_failure_at: int | None = None,
        check_same_thread: bool = True,
        allow_older: bool = False,
        migrate: bool = False,
        quick_check: bool = False,
    ) -> Journal:
        """Open the journal and take the single-writer lease.

        A journal at an older supported schema version is refused with
        ``MigrationRequiredError`` unless ``allow_older`` is set (diagnostic
        commands only) or ``migrate`` is set, which runs the one-way migration
        and leaves its outcome in ``journal.migration``.

        ``quick_check`` runs ``PRAGMA quick_check`` inside the adoption
        transaction (``rewind journal verify`` and ``rewind proxy``). It reads
        the whole database, so its cost grows with the database size.

        Every ``sqlite3.Error`` raised while opening is classified (spec
        P2-R25): corruption, operational failure, or unclassified.
        """

        path = Path(db_path)
        if path.exists() and not path.is_file():
            raise JournalError("database path exists and is not a file")
        report = validate_database_directory(path, allow_tmpfs=allow_tmpfs)
        if not path.parent.is_dir():
            raise JournalError(f"database directory does not exist: {path.parent}")
        if not create and not path.exists():
            raise JournalError("database does not exist")
        journal = cls()
        journal.db_path = path
        journal.filesystem = report
        journal._lock_path = Path(str(path) + ".lock")
        try:
            journal._open_locked(
                create=create,
                ddl_failure_at=ddl_failure_at,
                check_same_thread=check_same_thread,
                allow_older=allow_older,
                migrate=migrate,
                quick_check=quick_check,
            )
        except JournalError:
            journal.close()
            raise
        except OSError as exc:
            journal.close()
            detail = exc.strerror or str(exc)
            target = exc.filename or path
            raise JournalError(f"cannot open journal file {target}: {detail}") from exc
        except sqlite3.Error as exc:
            journal.close()
            raise classify_sqlite_error(exc) from exc
        except BaseException:
            journal.close()
            raise
        return journal

    def close(self) -> None:
        connection = self._conn
        lock_fd = self._lock_fd
        self._conn = None
        self._lock_fd = None
        self.token = None
        if connection is not None:
            connection.close()
        if lock_fd is not None and self._owns_lock:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            finally:
                os.close(lock_fd)

    def __enter__(self) -> Journal:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    @property
    def connection(self) -> sqlite3.Connection:
        if self._conn is None:
            raise LeaseError("journal is closed")
        return self._conn

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        """Run a fenced write transaction. The body must not commit or roll back."""

        conn = self.connection
        self._assert_lock_inode()
        if conn.in_transaction:
            raise FencingError("nested write transactions are not supported")
        conn.execute("BEGIN IMMEDIATE")
        try:
            self._assert_fence_row(conn)
            if self.after_fence is not None:
                self.after_fence()
            injected = self._injected_mutation_error
            if injected is not None:
                if self._injected_mutation_skip > 0:
                    self._injected_mutation_skip -= 1
                else:
                    self._injected_mutation_error = None
                    self._injected_mutation_skip = 0
                    raise injected
            yield conn
            conn.execute("COMMIT")
        except Exception:
            _rollback(conn)
            raise

    def fail_next_mutation(self, exc: BaseException, *, after: int = 0) -> None:
        """Fail one fenced write after the epoch check, before any change.

        ``after`` lets that many later writes commit first. The failed
        transaction rolls back. Tests use this to inject disk, busy, and
        constraint failures without a sleep.
        """

        if after < 0:
            raise ValueError("after must be zero or positive")
        self._injected_mutation_error = exc
        self._injected_mutation_skip = after

    def sibling_writer(self) -> Journal:
        """Open a second connection on this process's lease.

        The sibling does not take another flock and does not release the lease
        when it is closed. Two connections are what a conditional transition
        race needs; threads cannot share one SQLite connection's transaction.
        """

        if self._conn is None or self.db_path is None or self._lock_fd is None:
            raise LeaseError("journal is closed")
        sibling = Journal()
        sibling.db_path = self.db_path
        sibling.filesystem = self.filesystem
        sibling.epoch = self.epoch
        sibling.token = self.token
        sibling.lock_dev = self.lock_dev
        sibling.lock_ino = self.lock_ino
        sibling._lock_path = self._lock_path
        sibling._lock_fd = self._lock_fd
        sibling._owns_lock = False
        sibling._conn = sqlite3.connect(
            self.db_path,
            isolation_level=None,
            check_same_thread=False,
        )
        _configure_connection(sibling._conn)
        return sibling

    def record_proxy_session(self, *, session_id: str, tx_id: str) -> None:
        now = utc_now()
        with self.write() as conn:
            conn.execute(
                """
                INSERT INTO transactions (tx_id, session_id, state, created_at)
                VALUES (?, ?, 'OPEN', ?)
                """,
                (tx_id, session_id, now),
            )
            conn.execute(
                """
                INSERT INTO proxy_sessions (session_id, tx_id, started_at, pid)
                VALUES (?, ?, ?, ?)
                """,
                (session_id, tx_id, now, os.getpid()),
            )

    def record_tool_intent(
        self,
        *,
        call_id: str,
        tx_id: str,
        jsonrpc_id: str,
        tool_name: str,
        business_key: str | None,
        business_key_trust: str | None,
        arguments_sha256: str | None,
        parent_call_id: str | None = None,
    ) -> None:
        now = utc_now()
        with self.write() as conn:
            conn.execute(
                """
                INSERT INTO tool_calls (
                    call_id, tx_id, parent_call_id, jsonrpc_id, tool_name, state,
                    business_key, business_key_trust, arguments_sha256, created_at
                ) VALUES (?, ?, ?, ?, ?, 'INTENT_RECORDED', ?, ?, ?, ?)
                """,
                (
                    call_id,
                    tx_id,
                    parent_call_id,
                    jsonrpc_id,
                    tool_name,
                    business_key,
                    business_key_trust,
                    arguments_sha256,
                    now,
                ),
            )
            _append_event(conn, call_id, tx_id, "INTENT_RECORDED", None, arguments_sha256)

    def mark_tool_state(
        self,
        *,
        call_id: str,
        tx_id: str,
        state: str,
        event_type: str,
        evidence_kind: str | None = None,
        payload_sha256: str | None = None,
        only_from: str | tuple[str, ...] | None = None,
    ) -> None:
        """Change state and append the event in one fenced transaction.

        ``only_from`` is the state, or states, the row must still have. The
        conditional update and the event insert commit together. If the
        expected state does not match, nothing is written and
        ``StateTransitionError`` is raised.
        """

        with self.write() as conn:
            sql = "UPDATE tool_calls SET state = ? WHERE call_id = ? AND tx_id = ?"
            params: list[Any] = [state, call_id, tx_id]
            if isinstance(only_from, str):
                sql += " AND state = ?"
                params.append(only_from)
            elif only_from is not None:
                marks = ", ".join("?" for _ in only_from)
                sql += f" AND state IN ({marks})"
                params.extend(only_from)
            updated = conn.execute(sql, params)
            if updated.rowcount != 1:
                exists = conn.execute(
                    "SELECT state FROM tool_calls WHERE call_id = ? AND tx_id = ?",
                    (call_id, tx_id),
                ).fetchone()
                if exists is None:
                    raise JournalError("tool call row is missing")
                raise StateTransitionError(f"refusing transition to {state}; current state is {exists[0]}")
            _append_event(conn, call_id, tx_id, event_type, evidence_kind, payload_sha256)

    def classify_orphans(self) -> int:
        """Relabel rows a previous lease holder left pending as ``IN_DOUBT`` (spec S3, P2-R16).

        One fenced transaction. Every ``tool_calls`` row in ``INTENT_RECORDED``,
        ``FORWARDED`` or ``CANCEL_REQUESTED`` moves to ``IN_DOUBT`` with exactly
        one appended ``RESTART_IN_DOUBT`` event (no evidence, no payload hash).
        Nothing else changes: no upstream contact, no re-send, no resolution.
        It is safe only before this process records its own session, because it
        treats every pending row as orphaned (the caller holds the lease and has
        just installed a new fencing token). Returns the number of rows moved.
        """

        with self.write() as conn:
            pending = conn.execute(
                "SELECT call_id, tx_id FROM tool_calls WHERE state IN (?, ?, ?) ORDER BY rowid",
                RESTART_PENDING_STATES,
            ).fetchall()
            for call_id, tx_id in pending:
                moved = conn.execute(
                    "UPDATE tool_calls SET state = 'IN_DOUBT' WHERE call_id = ? AND tx_id = ? AND state IN (?, ?, ?)",
                    (call_id, tx_id, *RESTART_PENDING_STATES),
                )
                if moved.rowcount != 1:
                    raise StateTransitionError("a pending row changed state during classification")
                _append_event(conn, call_id, tx_id, "RESTART_IN_DOUBT", None, None)
            if self.schema_version is not None and self.schema_version >= 4:
                self.compensations_classified = compensations.classify_orphans(conn)
        return len(pending)

    def compensation_report(self, *, call_id: str | None = None, tx_id: str | None = None) -> dict[str, Any]:
        """Per-compensation data for the reports (P5-R16). Read only; derives statuses, stores none."""

        return build_compensation_report(self.connection, call_id=call_id, tx_id=tx_id)

    def compensation_state(self, compensation_id: str) -> str:
        """The stored state of one compensation (read only)."""

        return str(compensations.state_of(self.connection, compensation_id))

    def compensation_partial_rule_declared(self, contract: Contract, compensation_id: str) -> bool:
        """Whether the contract declares ``partial_rule`` for the tool this compensation belongs to (UD-48)."""

        return compensations.partial_rule_declared(self.connection, contract, compensation_id)

    def classify_compensation_orphans(self) -> int:
        """Relabel dispatched ``PLANNED`` compensations a previous lease holder left as ``IN_DOUBT`` (P5-R12).

        One fenced transaction; one ``COMPENSATION_RESTART_IN_DOUBT`` event per row. Nothing is sent, retried
        or resolved. Returns the number of rows moved. ``classify_orphans`` does the same in its own
        transaction, so a proxy start classifies calls and compensations together.
        """

        with self.write() as conn:
            return compensations.classify_orphans(conn)

    def plan_compensation(
        self,
        contract: Contract,
        *,
        call_id: str,
        tx_id: str,
        source: dict[str, Any],
        attest_output: bool = False,
    ) -> PlannedCompensation:
        """Plan a compensation of an eligible call (P5-R9). One fenced transaction, no upstream contact."""

        with self.write() as conn:
            return compensations.plan(
                conn, contract, call_id=call_id, tx_id=tx_id, source=source, attest_output=attest_output
            )

    def prepare_compensation_run(
        self, contract: Contract, compensation_id: str, source: dict[str, Any], *, attest_output: bool = False
    ) -> PreparedRun:
        """Re-derive and re-check a planned compensation before ``run`` starts an upstream (P5-R10). Reads only."""

        return compensations.prepare_run(
            self.connection, contract, compensation_id, source, attest_output=attest_output
        )

    def record_compensation_intent(self, compensation_id: str, request_sha256: str) -> None:
        """Intent before forward (P5-R10 step 4): ``dispatch_recorded`` and the intent event in one transaction."""

        with self.write() as conn:
            compensations.record_intent(conn, compensation_id, request_sha256)

    def record_compensation_forwarded(self, compensation_id: str) -> None:
        with self.write() as conn:
            compensations.record_forwarded(conn, compensation_id)

    def record_compensation_outcome(
        self, compensation_id: str, classification: Classification, response_sha256: str
    ) -> None:
        """The outcome write (P5-R13): row and event together."""

        with self.write() as conn:
            compensations.record_outcome(conn, compensation_id, classification, response_sha256)

    def record_compensation_transport_lost(self, compensation_id: str) -> None:
        """No observed response means ``COMPENSATION_IN_DOUBT`` (P5-R11)."""

        with self.write() as conn:
            compensations.record_transport_lost(conn, compensation_id)

    def resolve_compensation(
        self,
        compensation_id: str,
        *,
        decision: str,
        evidence: str | None,
        note: str,
        reversed_minor: int | None = None,
        partial_rule_declared: bool = False,
        supersede: bool = False,
    ) -> int:
        """Record an operator's evidence for an in-doubt compensation (P5-R14). Returns the ``resolution_id``."""

        with self.write() as conn:
            return compensations.resolve(
                conn,
                compensation_id,
                decision=decision,
                evidence=evidence,
                note=note,
                reversed_minor=reversed_minor,
                partial_rule_declared=partial_rule_declared,
                supersede=supersede,
            )

    def supplement_compensation(self, compensation_id: str, *, amount_minor: int, evidence: str, note: str) -> int:
        """Record a supplemental reversal after a partial outcome (P5-R15). Returns the ``adjustment_id``."""

        with self.write() as conn:
            return compensations.supplement(
                conn, compensation_id, amount_minor=amount_minor, evidence=evidence, note=note
            )

    def resolve_in_doubt(
        self,
        *,
        call_id: str,
        tx_id: str,
        decision: str,
        evidence: str | None,
        note: str,
        supersede: bool = False,
    ) -> int:
        """Record an operator's resolution of an ``IN_DOUBT`` call (Phase 3 spec P3-R6). Return its ``resolution_id``.

        One fenced transaction appends one ``operator_resolutions`` row and one ``OPERATOR_RESOLVED`` event with
        a single timestamp. ``tool_calls`` is never touched, and nothing here contacts or re-sends to an
        upstream. The arguments are checked before the transaction starts; the call and the existing
        resolutions are read inside it, so two writers cannot both pass the ``supersede`` check.
        """

        validate_resolution(decision, evidence, note)
        require_text("the call id", call_id)
        require_text("the transaction id", tx_id)
        with self.write() as conn:
            row = conn.execute(
                "SELECT state FROM tool_calls WHERE call_id = ? AND tx_id = ?",
                (call_id, tx_id),
            ).fetchone()
            if row is None:
                raise ResolutionRefusedError("the call does not exist in this transaction")
            if row[0] != "IN_DOUBT":
                raise ResolutionRefusedError(
                    f"the call is {row[0]}, not IN_DOUBT; only an IN_DOUBT call can be resolved"
                )
            existing = conn.execute(
                "SELECT COUNT(*) FROM operator_resolutions WHERE call_id = ? AND tx_id = ?",
                (call_id, tx_id),
            ).fetchone()[0]
            if existing and not supersede:
                raise ResolutionRefusedError(
                    f"the call already has {existing} resolution(s); pass --supersede to record a later one"
                )
            created_at = utc_now()
            inserted = conn.execute(
                """
                INSERT INTO operator_resolutions (
                    call_id, tx_id, compensation_id, decision, evidence, note, created_at
                ) VALUES (?, ?, NULL, ?, ?, ?, ?)
                """,
                (call_id, tx_id, decision, evidence, note, created_at),
            )
            resolution_id = inserted.lastrowid
            assert resolution_id is not None
            _append_event(conn, call_id, tx_id, "OPERATOR_RESOLVED", evidence, None, created_at=created_at)
        return int(resolution_id)

    def in_doubt_calls(self, *, include_resolved: bool = False) -> list[dict[str, Any]]:
        """``IN_DOUBT`` calls with their last event, cancel flag and current resolution. Reads only."""

        return in_doubt_calls(self.connection, include_resolved=include_resolved)

    def reconciliation_summary(self) -> dict[str, Any]:
        """Totals, per-transaction totals and the resolution history. Reads only."""

        return reconciliation_summary(self.connection)

    def status(self, *, include_invariants: bool = False) -> dict[str, Any]:
        """Report the journal. ``include_invariants`` adds the read-only data-invariant check (UD-12)."""

        conn = self.connection
        version = conn.execute("SELECT schema_version FROM schema_meta WHERE id = 1").fetchone()
        counts = {"tables": 0, "triggers": 0, "indexes": 0}
        names: dict[str, list[str]] = {"table": [], "trigger": [], "index": []}
        for kind, name, sql in conn.execute(
            """
            SELECT type, name, sql FROM sqlite_master
             WHERE name NOT LIKE 'sqlite_%'
             ORDER BY type, name
            """
        ):
            if kind == "index" and sql is None:
                continue
            names.setdefault(str(kind), []).append(str(name))
            if kind == "table":
                counts["tables"] += 1
            elif kind == "trigger":
                counts["triggers"] += 1
            elif kind == "index":
                counts["indexes"] += 1
        filesystem = self.filesystem
        report: dict[str, Any] = {
            "product": "REWIND",
            "phase": 1,
            "mcp_protocol": MCP_PROTOCOL_VERSION,
            "schema_version": None if version is None else int(version[0]),
            "migration_required": version is not None and int(version[0]) < LATEST_SCHEMA_VERSION,
            "lease_epoch": self.epoch,
            "durability": _durability_section(conn, filesystem),
            "integrity": "ok",
            "counts": counts,
            "total_explicit_objects": sum(counts.values()),
            "tables": names.get("table", []),
            "triggers": names.get("trigger", []),
            "indexes": names.get("index", []),
            "filesystem": None
            if filesystem is None
            else {
                "system": filesystem.system,
                "machine": filesystem.machine,
                "bits": filesystem.bits,
                "fs_type": filesystem.fs_type,
                "mount_point": filesystem.mount_point,
                "allow_tmpfs": filesystem.allow_tmpfs,
            },
            "guarantees": {
                "exactly_once": False,
                "automatic_retry": False,
                "automatic_compensation": False,
                "compensation_execution": "operator-run",
            },
        }
        if include_invariants:
            report["invariants"] = {
                "checked": list(INVARIANTS_CHECKED),
                "violations": [
                    {"invariant": inv, "call_id": call_id, "tx_id": tx_id, "compensation_id": comp or None}
                    for inv, call_id, tx_id, comp in data_violations(conn, schema_version=self.schema_version)
                ],
            }
        return report

    def _open_locked(
        self,
        *,
        create: bool,
        ddl_failure_at: int | None,
        check_same_thread: bool,
        allow_older: bool,
        migrate: bool,
        quick_check: bool,
    ) -> None:
        assert self._lock_path is not None
        assert self.db_path is not None
        previous_umask = os.umask(0o077)
        try:
            self._lock_fd = os.open(self._lock_path, os.O_CREAT | os.O_RDWR, 0o600)
            try:
                fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise LeaseBusyError(f"journal lock is held: {self._lock_path}") from exc
            os.fchmod(self._lock_fd, 0o600)
            self._assert_lock_inode()
            wal_has_content = _refuse_orphan_wal(self.db_path)
            self._conn = sqlite3.connect(
                self.db_path,
                isolation_level=None,
                check_same_thread=check_same_thread,
            )
            os.chmod(self.db_path, 0o600)
        finally:
            os.umask(previous_umask)
        assert self._conn is not None
        _configure_connection(self._conn)
        user_objects = self._conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
        ).fetchone()
        is_new = int(user_objects[0]) == 0
        if is_new and not create:
            raise JournalError("database does not exist")
        if is_new and wal_has_content:
            raise _orphan_wal_error(self.db_path)
        if is_new:
            self._bootstrap_new(ddl_failure_at)
            return
        if ddl_failure_at is not None:
            raise JournalError("DDL failure injection applies only to a new database")
        if migrate:
            self._migrate_existing()
            return
        self._adopt_existing(allow_older=allow_older, quick_check=quick_check)

    def _bootstrap_new(self, ddl_failure_at: int | None) -> None:
        conn = self.connection
        token = secrets.token_hex(32)
        conn.execute("BEGIN IMMEDIATE")
        try:
            statements = schema_statements(LATEST_SCHEMA_VERSION)
            for index, statement in enumerate(statements):
                if ddl_failure_at is not None and index == ddl_failure_at:
                    raise InjectedDDLFailure(index)
                conn.execute(statement)
            if ddl_failure_at is not None and ddl_failure_at == len(statements):
                raise InjectedDDLFailure(ddl_failure_at)
            _seed_metadata(
                conn,
                version=LATEST_SCHEMA_VERSION,
                token=token,
                epoch=1,
                lock_dev=self.lock_dev or 0,
                lock_ino=self.lock_ino or 0,
            )
            reference = build_reference_connection(LATEST_SCHEMA_VERSION)
            try:
                verify_connection(conn, reference, LATEST_SCHEMA_VERSION)
            finally:
                reference.close()
            conn.execute("COMMIT")
        except Exception:
            _rollback(conn)
            raise
        self.epoch = 1
        self.token = token
        self.schema_version = LATEST_SCHEMA_VERSION

    def _migrate_existing(self) -> None:
        """Migrate an older journal, or adopt one that is already current."""

        version = read_declared_version(self.connection)
        if version == LATEST_SCHEMA_VERSION:
            self._adopt_existing(allow_older=False)
            assert self.epoch is not None
            self.migration = MigrationResult(
                from_version=version,
                to_version=version,
                epoch_before=self.epoch - 1,
                epoch_after=self.epoch,
                backup_path=None,
                applied_at=None,
                warnings=(),
                already_current=True,
            )
            return
        self.migration = run_migration(self, version)
        self.schema_version = self.migration.to_version
        self.epoch = self.migration.epoch_after
        self.token = self.migration.fence_token

    def _adopt_existing(self, *, allow_older: bool = False, quick_check: bool = False) -> None:
        """Read the declared version, verify that exact version, install a new fencing token.

        This is the establishment write. Later mutations must use ``write()``,
        which rechecks the token inside ``BEGIN IMMEDIATE``. A refusal (newer
        version, migration required, failed verification) rolls the
        transaction back before the epoch changes. ``quick_check`` (UD-10) runs
        after the structural verification and before the epoch update, so a
        damaged database is refused without being written.
        """

        conn = self.connection
        new_token = secrets.token_hex(32)
        conn.execute("BEGIN IMMEDIATE")
        try:
            version = read_declared_version(conn)
            reference = build_reference_connection(version)
            try:
                verify_connection(conn, reference, version)
            finally:
                reference.close()
            if quick_check:
                _run_quick_check(conn)
            if version < LATEST_SCHEMA_VERSION and not allow_older:
                raise MigrationRequiredError(
                    f"journal is at schema version {version} and must be migrated first: "
                    f"run 'rewind journal migrate --db {shlex.quote(str(self.db_path))}'"
                )
            conn.execute(
                """
                UPDATE proxy_leases
                   SET epoch = epoch + 1,
                       fence_token = ?,
                       lock_dev = ?,
                       lock_ino = ?,
                       holder_pid = ?,
                       acquired_at = ?
                 WHERE id = 1
                """,
                (new_token, self.lock_dev, self.lock_ino, os.getpid(), utc_now()),
            )
            row = conn.execute("SELECT epoch, fence_token FROM proxy_leases WHERE id = 1").fetchone()
            if row is None or row[1] != new_token:
                raise FencingError("failed to install a new fencing token")
            conn.execute("COMMIT")
        except Exception:
            _rollback(conn)
            raise
        self.epoch = int(row[0])
        self.token = str(row[1])
        self.schema_version = version

    def _assert_lock_inode(self) -> None:
        if self._lock_fd is None or self._lock_path is None:
            raise LeaseError("lock is not held")
        descriptor = os.fstat(self._lock_fd)
        try:
            linked = os.stat(self._lock_path)
        except OSError as exc:
            raise LeaseError("lock path no longer exists") from exc
        if (descriptor.st_dev, descriptor.st_ino) != (linked.st_dev, linked.st_ino):
            raise LeaseError("lock file inode does not match the held descriptor")
        self.lock_dev = int(descriptor.st_dev)
        self.lock_ino = int(descriptor.st_ino)

    def _assert_fence_row(self, conn: sqlite3.Connection) -> None:
        row = conn.execute(
            """
            SELECT epoch, fence_token, lock_dev, lock_ino
              FROM proxy_leases
             WHERE id = 1
            """
        ).fetchone()
        if row is None:
            raise FencingError("lease row is missing")
        if (
            int(row[0]) != self.epoch
            or str(row[1]) != self.token
            or int(row[2]) != self.lock_dev
            or int(row[3]) != self.lock_ino
        ):
            raise FencingError("fencing epoch or lock identity does not match this process")


def _configure_pragmas(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    journal_mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
    synchronous = int(conn.execute("PRAGMA synchronous").fetchone()[0])
    foreign_keys = int(conn.execute("PRAGMA foreign_keys").fetchone()[0])
    busy_timeout = int(conn.execute("PRAGMA busy_timeout").fetchone()[0])
    if journal_mode != "wal" or synchronous != 2 or foreign_keys != 1 or busy_timeout != 5000:
        raise JournalError(
            "refusing connection with "
            f"journal_mode={journal_mode} synchronous={synchronous} "
            f"foreign_keys={foreign_keys} busy_timeout={busy_timeout}"
        )


def _fullfsync_required() -> bool:
    """macOS ``fsync`` does not reach stable storage; SQLite needs ``fullfsync`` there (UD-9)."""

    return sys.platform == "darwin"


def _configure_connection(conn: sqlite3.Connection) -> None:
    """Configure a journal connection: the Phase 1 PRAGMAs, then Darwin ``fullfsync``.

    Runs before any schema or journal transaction. A read-back that differs
    from the requested value refuses the connection (fail closed). On Linux
    ``fullfsync`` has no effect and is neither set nor required (spec P2-R23).
    ``checkpoint_fullfsync`` is irrelevant once ``fullfsync`` is on, so it is
    not set.
    """

    _configure_pragmas(conn)
    if _fullfsync_required():
        conn.execute("PRAGMA fullfsync=ON")
        fullfsync = int(conn.execute("PRAGMA fullfsync").fetchone()[0])
        if fullfsync != 1:
            raise JournalError(f"refusing connection with fullfsync={fullfsync}: F_FULLFSYNC is required on macOS")


def _run_quick_check(conn: sqlite3.Connection) -> None:
    """Refuse the journal unless ``PRAGMA quick_check`` returns exactly one ``ok`` row (UD-10)."""

    rows = [" ".join(str(row[0]).split()) for row in conn.execute("PRAGMA quick_check")]
    if rows == ["ok"]:
        return
    shown = "; ".join(rows[:3]) or "no result"
    more = f" (+{len(rows) - 3} more)" if len(rows) > 3 else ""
    raise JournalCorruptionError(f"journal corruption: PRAGMA quick_check reported: {shown}{more}")


def _orphan_wal_error(db_path: Path | None) -> JournalCorruptionError:
    return JournalCorruptionError(
        f"journal corruption: orphan write-ahead log {db_path}-wal without a journal database; "
        "refusing to create a new journal next to it, because it may hold the only copy of committed "
        "records. Restore the database file or move the -wal file away deliberately"
    )


def _refuse_orphan_wal(db_path: Path | None) -> bool:
    """Spec P2-R27, first half: look before SQLite does.

    Opening a missing or zero-length database next to a ``-wal`` file makes
    SQLite delete that WAL, so the check must happen before ``connect``.
    Returns whether a non-empty WAL exists, for the second check after the
    connection finds no schema objects.
    """

    assert db_path is not None
    wal = Path(str(db_path) + "-wal")
    try:
        has_content = wal.stat().st_size > 0
    except FileNotFoundError:
        return False
    if not has_content:
        return False
    try:
        database_size = db_path.stat().st_size
    except FileNotFoundError:
        database_size = 0
    if database_size == 0:
        raise _orphan_wal_error(db_path)
    return True


def _durability_section(conn: sqlite3.Connection, filesystem: FilesystemReport | None) -> dict[str, Any]:
    """Effective durability settings for the report (UD-22). Reads values; claims nothing beyond spec 6."""

    synchronous = int(conn.execute("PRAGMA synchronous").fetchone()[0])
    tmpfs = filesystem is not None and filesystem.fs_type == "tmpfs"
    return {
        "journal_mode": str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower(),
        "synchronous": synchronous,
        "synchronous_name": {0: "OFF", 1: "NORMAL", 2: "FULL", 3: "EXTRA"}.get(synchronous, "UNKNOWN"),
        "foreign_keys": int(conn.execute("PRAGMA foreign_keys").fetchone()[0]),
        "busy_timeout": int(conn.execute("PRAGMA busy_timeout").fetchone()[0]),
        "fullfsync": int(conn.execute("PRAGMA fullfsync").fetchone()[0]),
        "fullfsync_required": _fullfsync_required(),
        "sqlite_version": sqlite3.sqlite_version,
        "allow_tmpfs": False if filesystem is None else filesystem.allow_tmpfs,
        "tmpfs": tmpfs,
        # False when the database is on tmpfs. Otherwise REWIND cannot know whether the storage
        # stack honors flushes (spec section 6.2 item 3), so it reports None, never True.
        "power_loss_durable": False if tmpfs else None,
    }


def _seed_metadata(
    conn: sqlite3.Connection,
    *,
    version: int,
    token: str,
    epoch: int,
    lock_dev: int,
    lock_ino: int,
) -> None:
    now = utc_now()
    conn.execute(
        "INSERT INTO schema_meta (id, schema_version, applied_at) VALUES (1, ?, ?)",
        (version, now),
    )
    conn.execute(
        """
        INSERT INTO proxy_leases (
            id, epoch, fence_token, lock_dev, lock_ino, holder_pid, acquired_at
        ) VALUES (1, ?, ?, ?, ?, ?, ?)
        """,
        (epoch, token, lock_dev, lock_ino, os.getpid(), now),
    )


def _append_event(
    conn: sqlite3.Connection,
    call_id: str,
    tx_id: str,
    event_type: str,
    evidence_kind: str | None,
    payload_sha256: str | None,
    *,
    created_at: str | None = None,
) -> None:
    seq = conn.execute(
        """
        SELECT COALESCE(MAX(seq), 0) + 1
          FROM journal_events
         WHERE call_id = ? AND tx_id = ?
        """,
        (call_id, tx_id),
    ).fetchone()[0]
    conn.execute(
        """
        INSERT INTO journal_events (
            call_id, tx_id, seq, event_type, evidence_kind, payload_sha256, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (call_id, tx_id, int(seq), event_type, evidence_kind, payload_sha256, created_at or utc_now()),
    )


def _rollback(conn: sqlite3.Connection) -> None:
    if conn.in_transaction:
        conn.execute("ROLLBACK")
