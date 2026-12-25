import json
from datetime import date, datetime, time
from types import SimpleNamespace

from kosen_bot.config import Config
from kosen_bot.countdown import CountdownService
from kosen_bot.db import Database
from kosen_bot.reminders import ReminderService
from kosen_bot.slack_app import register_handlers
from kosen_bot.timeutil import JST


class FakeApp:
    def __init__(self):
        self.commands = {}
        self.views = {}

    def command(self, name):
        def register(fn):
            self.commands[name] = fn
            return fn
        return register

    def view(self, name):
        def register(fn):
            self.views[name] = fn
            return fn
        return register


def test_reminder_commands_and_modal_are_owner_scoped(tmp_path):
    db = Database(tmp_path / "privacy.db")
    now = datetime.now(JST)
    target = datetime(2099, 1, 1, 12, tzinfo=JST)
    own = db.add_reminder("private synthetic A", target, "C1", "U1", now)
    other = db.add_reminder("private synthetic B", target, "C2", "U2", now)
    app = FakeApp()
    config = SimpleNamespace(reminder_channel_id="C1", admin_user_ids=frozenset())
    register_handlers(app, config, db, CountdownService(db, date(2099, 1, 1), time(7)), ReminderService(db))
    messages, modals, acks = [], [], []
    client = SimpleNamespace(views_open=lambda **kw: modals.append(kw), chat_postEphemeral=lambda **kw: messages.append(kw))

    def command(text, actor="U1"):
        app.commands["/reminder"](lambda: None, {"text": text, "user_id": actor, "channel_id": "C1", "trigger_id": "fake"}, client, messages.append)

    command("list")
    assert "private synthetic A" in messages[-1]
    assert "private synthetic B" not in messages[-1]
    command(f"edit {other}")
    assert not modals
    command(f"delete {other}")
    assert db.get_reminder(other).status == "pending"
    command(f"edit {own}")
    assert len(modals) == 1
    view = modals[-1]["view"]
    view["state"] = {"values": {"title": {"value": {"value": "updated synthetic"}},
                               "date": {"value": {"selected_date": "2099-01-02"}},
                               "time": {"value": {"selected_time": "12:00"}}}}
    app.views["reminder_edit"](lambda **kw: acks.append(kw), {"view": view, "user": {"id": "U2"}}, client)
    assert db.get_reminder(own).title == "private synthetic A"
    forged = dict(view)
    forged_metadata = json.loads(view["private_metadata"])
    forged_metadata["user_id"] = "U2"
    forged["private_metadata"] = json.dumps(forged_metadata)
    app.views["reminder_edit"](lambda **kw: acks.append(kw), {"view": forged, "user": {"id": "U2"}}, client)
    assert db.get_reminder(own).title == "private synthetic A"
    app.views["reminder_edit"](lambda **kw: acks.append(kw), {"view": view, "user": {"id": "U1"}}, client)
    assert db.get_reminder(own).title == "updated synthetic"
    command(f"delete {own}")
    assert db.get_reminder(own).status == "deleted"


def test_sql_owner_scope_on_day_boundaries_and_completed_reminders(tmp_path):
    db = Database(tmp_path / "privacy-boundary.db")
    service = ReminderService(db)
    now = datetime(2099, 1, 1, 0, 0, tzinfo=JST)
    own = db.add_reminder("own midnight", now, "C1", "U1", now)
    other = db.add_reminder("other midnight", now, "C2", "U2", now)
    following = datetime(2099, 1, 2, 0, 0, tzinfo=JST)
    db.add_reminder("next day", following, "C1", "U1", now)
    assert [item.id for item in service.list_for_day(now.date(), user_id="U1")] == [own]
    assert [item.id for item in service.list_for_day(now.date(), user_id="U2")] == [other]
    assert {item.id for item in db.due_reminders(now, now)} == {own, other}
    assert not db.update_reminder(own, "unauthorized", following, user_id="U2")
    assert db.delete_reminder(own, user_id="U2") is None
    db.mark_reminder_notified(own, now)
    assert not db.update_reminder(own, "too late", following, user_id="U1")
    assert db.delete_reminder(own, user_id="U1") is None
    assert db.get_reminder(own).title == "own midnight"
    assert db.get_reminder(own).status == "notified"
