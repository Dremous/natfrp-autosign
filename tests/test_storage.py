from datetime import datetime, timedelta, timezone

from app.storage import Database


def _add(db: Database, started_at: str, name: str = "tester") -> int:
    return db.add_record(
        account_id=1,
        account_name=name,
        started_at=started_at,
        finished_at=started_at,
        duration_ms=1000,
        trigger="schedule",
        status="success",
        message="ok",
    )


def test_cleanup_records_by_retention_days(tmp_path) -> None:
    db = Database(tmp_path / "a.db", record_retention_days=30, record_max_count=0)
    now = datetime(2026, 12, 26, 12, 0, 0, tzinfo=timezone.utc)
    old_at = "2026-11-01T00:00:00+00:00"
    boundary_at = "2026-11-26T12:00:00+00:00"  # 恰好 30 天前，保留
    fresh_at = "2026-12-25T00:00:00+00:00"
    _add(db, old_at)
    _add(db, boundary_at)
    _add(db, fresh_at)

    assert db.cleanup_records(now=now) == 1
    items, total = db.list_records(limit=10)
    assert total == 2
    assert sorted(row["started_at"] for row in items) == [boundary_at, fresh_at]
    # 再次清理没有可删记录
    assert db.cleanup_records(now=now) == 0
    db.close()


def test_cleanup_records_by_max_count(tmp_path) -> None:
    db = Database(tmp_path / "b.db", record_retention_days=0, record_max_count=3)
    stamp = "2026-12-25T00:00:00+00:00"
    ids = [_add(db, stamp) for _ in range(6)]

    assert db.cleanup_records() == 3
    items, total = db.list_records(limit=10)
    assert total == 3
    assert sorted(row["id"] for row in items) == ids[-3:]
    db.close()


def test_cleanup_records_combines_days_and_count(tmp_path) -> None:
    db = Database(tmp_path / "c.db", record_retention_days=30, record_max_count=2)
    now = datetime(2026, 12, 26, 12, 0, 0, tzinfo=timezone.utc)
    start = now - timedelta(days=5)
    # 2 条超期 + 4 条近期；先删超期，再按数量只留最新 2 条
    old_stamps = [(now - timedelta(days=60)).isoformat(timespec="seconds")] * 2
    recent_ids = [
        _add(db, (start + timedelta(hours=i)).isoformat(timespec="seconds"))
        for i in range(4)
    ]
    for stamp in old_stamps:
        _add(db, stamp)

    assert db.cleanup_records(now=now) == 4
    items, total = db.list_records(limit=10)
    assert total == 2
    assert sorted(row["id"] for row in items) == recent_ids[-2:]
    db.close()


def test_cleanup_records_disabled_when_both_zero(tmp_path) -> None:
    db = Database(tmp_path / "d.db", record_retention_days=0, record_max_count=0)
    for _ in range(5):
        _add(db, "2000-01-01T00:00:00+00:00")
    assert db.cleanup_records() == 0
    assert db.list_records(limit=10)[1] == 5
    # 显式传入参数仍可手动触发清理
    assert db.cleanup_records(retention_days=0, max_count=2) == 3
    assert db.list_records(limit=10)[1] == 2
    db.close()


def test_cleanup_records_triggered_every_50_inserts(tmp_path) -> None:
    db = Database(tmp_path / "e.db", record_retention_days=0, record_max_count=5)
    stamp = "2026-12-25T00:00:00+00:00"
    last_id = 0
    for _ in range(49):
        last_id = _add(db, stamp)
    assert last_id == 49
    assert db.list_records(limit=100)[1] == 49

    last_id = _add(db, stamp)  # 第 50 条触发清理
    assert last_id == 50
    items, total = db.list_records(limit=100)
    assert total == 5
    assert max(row["id"] for row in items) == 50
    assert sorted(row["id"] for row in items) == [46, 47, 48, 49, 50]
    db.close()