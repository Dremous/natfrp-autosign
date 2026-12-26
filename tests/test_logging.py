import logging

from app.config import ACCESS_LOG_MODES, AppConfig
from app.main import AccessLogFilter, configure_access_log, create_app


def _record(status: int, path: str = "/api/overview", method: str = "GET") -> logging.LogRecord:
    return logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:12345", method, path, "1.1", status),
        None,
    )


def _clear_filters(logger: logging.Logger) -> None:
    for existing in list(logger.filters):
        if isinstance(existing, AccessLogFilter):
            logger.removeFilter(existing)


def test_access_log_filter_errors_mode() -> None:
    flt = AccessLogFilter("errors")
    # 成功的健康检查、轮询接口与静态资源全部静默
    assert flt.filter(_record(200, "/api/health")) is False
    assert flt.filter(_record(200)) is False
    assert flt.filter(_record(200, "/api/logs?limit=200")) is False
    assert flt.filter(_record(204, "/favicon.ico")) is False
    assert flt.filter(_record(304, "/static/style.css")) is False
    # 4xx/5xx 保留用于排查；但 /api/health 无论状态都不记录
    assert flt.filter(_record(404, "/api/nope")) is True
    assert flt.filter(_record(500, "/api/overview")) is True
    assert flt.filter(_record(500, "/api/health")) is False


def test_access_log_filter_keeps_non_http_records() -> None:
    flt = AccessLogFilter("errors")
    ws = logging.LogRecord(
        "uvicorn.access", logging.INFO, __file__, 1, "connection open", (), None
    )
    assert flt.filter(ws) is True


def test_access_log_filter_all_and_off_modes() -> None:
    assert AccessLogFilter("all").filter(_record(200)) is True
    assert AccessLogFilter("all").filter(_record(200, "/api/health")) is True
    assert AccessLogFilter("off").filter(_record(500)) is False
    assert AccessLogFilter("off").filter(_record(200)) is False


def test_configure_access_log_attaches_single_filter() -> None:
    logger = logging.getLogger("uvicorn.access")
    original = list(logger.filters)
    try:
        _clear_filters(logger)
        configure_access_log("errors")
        filters = [f for f in logger.filters if isinstance(f, AccessLogFilter)]
        assert len(filters) == 1
        assert filters[0].mode == "errors"

        # 重复调用不叠加
        configure_access_log("errors")
        assert len([f for f in logger.filters if isinstance(f, AccessLogFilter)]) == 1

        configure_access_log("off")
        filters = [f for f in logger.filters if isinstance(f, AccessLogFilter)]
        assert len(filters) == 1
        assert filters[0].mode == "off"

        configure_access_log("all")
        assert not [f for f in logger.filters if isinstance(f, AccessLogFilter)]
    finally:
        _clear_filters(logger)
        for existing in original:
            if existing not in logger.filters:
                logger.addFilter(existing)


def test_access_log_config_env(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("ACCESS_LOG", raising=False)
    assert AppConfig.from_env().access_log == "errors"

    monkeypatch.setenv("ACCESS_LOG", " ALL ")
    assert AppConfig.from_env().access_log == "all"

    monkeypatch.setenv("ACCESS_LOG", "off")
    assert AppConfig.from_env().access_log == "off"

    monkeypatch.setenv("ACCESS_LOG", "bogus")
    assert AppConfig.from_env().access_log == "errors"
    assert ACCESS_LOG_MODES == ("errors", "all", "off")


def test_create_app_applies_access_log_mode(tmp_path) -> None:
    logger = logging.getLogger("uvicorn.access")
    original = list(logger.filters)
    try:
        _clear_filters(logger)
        app = create_app(
            AppConfig(
                data_dir=tmp_path / "data-a",
                admin_password="admin-secret",
                scheduler_enabled=False,
                access_log="off",
            )
        )
        app.state.db.close()
        filters = [f for f in logger.filters if isinstance(f, AccessLogFilter)]
        assert len(filters) == 1
        assert filters[0].mode == "off"

        app = create_app(
            AppConfig(
                data_dir=tmp_path / "data-b",
                admin_password="admin-secret",
                scheduler_enabled=False,
                access_log="all",
            )
        )
        app.state.db.close()
        assert not [f for f in logger.filters if isinstance(f, AccessLogFilter)]
    finally:
        _clear_filters(logger)
        for existing in original:
            if existing not in logger.filters:
                logger.addFilter(existing)