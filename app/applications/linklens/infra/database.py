from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import URL
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    """所有 LinkLens SQLAlchemy ORM 模型的声明基类。"""


class Database:
    """管理 LinkLens 的 SQLAlchemy Engine 和数据库 Session。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)

        self.engine = self._create_engine()
        self.session_factory = sessionmaker(
            bind=self.engine,
            class_=Session,
            autoflush=False,
            expire_on_commit=False,
        )

    def _create_engine(self) -> Engine:
        engine = create_engine(
            URL.create("sqlite", database=str(self.path)),
            connect_args={"check_same_thread": False},
        )
        event.listen(engine, "connect", _configure_sqlite_connection)
        return engine

    @contextmanager
    def session(self) -> Iterator[Session]:
        """提供事务 Session；成功时提交，异常时回滚。"""

        database_session = self.session_factory()
        try:
            yield database_session
            database_session.commit()
        except BaseException:
            database_session.rollback()
            raise
        finally:
            database_session.close()

    def dispose(self) -> None:
        """释放 Engine 持有的连接池资源。"""

        self.engine.dispose()


def _configure_sqlite_connection(
    dbapi_connection: object,
    _connection_record: object,
) -> None:
    """为每个 SQLite 连接启用一致的完整性和并发设置。"""

    cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
    try:
        cursor.execute("PRAGMA foreign_keys = ON")
        cursor.execute("PRAGMA journal_mode = WAL")
        cursor.execute("PRAGMA busy_timeout = 5000")
    finally:
        cursor.close()
