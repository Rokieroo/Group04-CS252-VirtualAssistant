"""0045 links old replan proposals to their roadmap so they go with the course (#490)."""

from pathlib import Path

from alembic.config import Config
from sqlalchemy import create_engine

from alembic import command

ROOT = Path(__file__).resolve().parents[1]


def _config(connection):
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    config.attributes["connection"] = connection
    return config


def test_old_replan_proposals_are_linked_to_a_roadmap_that_still_exists(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    with engine.begin() as connection:
        command.upgrade(_config(connection), "0044_llm_usage")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO roadmaps (id, course_id, user_id, title, created_at) "
            "VALUES ('rm1', 'c1', 'u1', 'T', '2026-01-01')"
        )
        for index, (user_id, message) in enumerate(
            [
                ("u1", "Replan proposal for roadmap rm1 generated."),
                ("u1", "Replan proposal for roadmap gone generated."),
                ("u1", "Your schedule has been updated. Review the new plan."),
                ("u2", "Replan proposal for roadmap rm1 generated."),
            ]
        ):
            connection.exec_driver_sql(
                "INSERT INTO notifications (id, created_at, user_id, message, read) "
                f"VALUES ('n{index}', '2026-01-01', '{user_id}', '{message}', 0)"
            )
    with engine.begin() as connection:
        command.upgrade(_config(connection), "head")
    with engine.connect() as connection:
        linked = connection.exec_driver_sql(
            "SELECT id, roadmap_id FROM notifications ORDER BY id"
        ).all()
    assert linked == [("n0", "rm1"), ("n1", None), ("n2", None), ("n3", None)]
    with engine.begin() as connection:
        command.downgrade(_config(connection), "0044_llm_usage")
    with engine.connect() as connection:
        columns = [r[1] for r in connection.exec_driver_sql("PRAGMA table_info(notifications)")]
        kept = connection.exec_driver_sql("SELECT COUNT(*) FROM notifications").scalar()
    assert "roadmap_id" not in columns and kept == 4
