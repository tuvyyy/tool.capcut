from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import URL, create_engine, event, text
from sqlalchemy.orm import sessionmaker

from app.models import Base, Settings
from app.database.storage import migrate_schema


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        migrate_schema(path)
        self.engine = create_engine(URL.create('sqlite', database=str(path)), hide_parameters=True)

        @event.listens_for(self.engine, 'connect')
        def configure(connection, _):
            connection.execute('PRAGMA foreign_keys=ON')
            connection.execute('PRAGMA busy_timeout=3000')

        with self.engine.connect() as connection:
            connection.exec_driver_sql('PRAGMA journal_mode=WAL')
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        with self.write() as session:
            if session.get(Settings, 1) is None:
                session.add(Settings(id=1))

    @contextmanager
    def read(self):
        with self.sessions() as session:
            yield session

    @contextmanager
    def write(self):
        with self.sessions() as session, session.begin():
            session.execute(text('BEGIN IMMEDIATE'))
            yield session
