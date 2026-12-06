import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import models as m
from app.services import chat_support
from app.services.chat_support import detect_distress_signal, should_escalate_distress


def test_distress_signal_detects_first_person_academic_pressure_without_storing_text():
    assert detect_distress_signal("I'm feeling overwhelmed by my courses.")
    assert detect_distress_signal("I can't cope with the pressure.")
    assert not detect_distress_signal("What does overwhelmed mean?")
    assert not detect_distress_signal("How do I calculate my CGPA?")


def test_distress_escalates_from_third_weekly_signal_onward():
    assert not should_escalate_distress(1)
    assert not should_escalate_distress(2)
    assert should_escalate_distress(3)
    assert should_escalate_distress(4)


def test_chat_conversation_history_is_resumable_and_expires_after_thirty_days():
    now = m.now_tz()
    conversation = SimpleNamespace(
        messages=[{"role": "user", "content": "Earlier question", "private": "not forwarded"}],
        updated_at=now,
        expires_at=now,
    )

    history = chat_support.conversation_history(conversation)
    chat_support.save_chat_turn(
        conversation,
        "Current question",
        {"answer": "Grounded answer", "confidence": "high"},
        {"workflow": "LangGraph"},
    )

    assert history == [{"role": "user", "content": "Earlier question"}]
    assert conversation.messages[-2]["content"] == "Current question"
    assert conversation.messages[-1]["data"]["answer"] == "Grounded answer"
    assert conversation.expires_at - conversation.updated_at == chat_support.CHAT_RETENTION


def test_chat_history_lists_only_active_user_owned_conversations():
    user_id = uuid.uuid4()
    now = m.now_tz()
    conversation = SimpleNamespace(
        id=uuid.uuid4(),
        user_id=user_id,
        messages=[
            {"role": "user", "content": "  First question about my courses  "},
            {"role": "assistant", "content": "Answer"},
            {"role": "user", "content": "What about my CGPA?"},
        ],
        updated_at=now,
        expires_at=now,
        escalated=False,
        escalation_status=None,
    )

    class FakeDB:
        def scalar(self, statement):
            sql = str(statement)
            params = statement.compile().params.values()
            assert "chat_conversations.user_id" in sql
            assert "chat_conversations.expires_at" in sql
            assert user_id in params
            return 5

        def scalars(self, statement):
            sql = str(statement)
            params = statement.compile().params.values()
            assert "chat_conversations.user_id" in sql
            assert "chat_conversations.expires_at" in sql
            assert "ORDER BY chat_conversations.updated_at DESC" in sql
            assert "LIMIT" in sql
            assert "OFFSET" in sql
            assert 3 in params
            return SimpleNamespace(all=lambda: [conversation])

    result = chat_support.list_chat_conversations(
        FakeDB(),
        SimpleNamespace(id=user_id),
        page=2,
        page_size=3,
    )

    assert result == {
        "conversations": [{
            "conversation_id": str(conversation.id),
            "title": "First question about my courses",
            "preview": "What about my CGPA?",
            "updated_at": now,
            "escalated": False,
            "escalation_status": None,
        }],
        "total": 5,
        "page": 2,
        "page_size": 3,
        "pages": 2,
    }


def test_staff_chat_escalation_is_only_visible_to_admin_or_assigned_staff():
    student_id, staff_id, other_staff_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    conversation = SimpleNamespace(
        id=uuid.uuid4(),
        escalated=True,
        student_id=student_id,
    )
    student = SimpleNamespace(assigned_staff_id=staff_id)

    class FakeDB:
        def get(self, model, _identifier):
            return conversation if model is m.ChatConversation else student

    assigned = SimpleNamespace(id=staff_id, role=m.UserRole.ta)
    assert chat_support.load_staff_chat_escalation(FakeDB(), assigned, conversation.id) is conversation

    other = SimpleNamespace(id=other_staff_id, role=m.UserRole.ta)
    with pytest.raises(HTTPException) as exc_info:
        chat_support.load_staff_chat_escalation(FakeDB(), other, conversation.id)
    assert exc_info.value.status_code == 404


def test_support_request_creates_one_staff_notification_per_day():
    student_id, user_id, staff_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    student = SimpleNamespace(
        id=student_id,
        user_id=user_id,
        assigned_staff_id=staff_id,
        full_name="Test Student",
        student_identifier="S001",
    )
    staff = SimpleNamespace(id=staff_id, is_active=True, role=m.UserRole.ta)

    class FakeDB:
        def __init__(self):
            self.notification_keys = set()
            self.notifications = []

        def scalar(self, statement):
            sql = str(statement).lower()
            if "from students" in sql:
                return student
            if "from notifications" in sql:
                params = statement.compile().params.values()
                key = next((value for value in params if isinstance(value, str) and value.startswith("support_request:")), None)
                return key if key in self.notification_keys else None
            return None

        def get(self, model, _identifier):
            return staff if model is m.User else None

        def add(self, row):
            if isinstance(row, m.Notification):
                self.notifications.append(row)
                self.notification_keys.add(row.dedupe_key)

        def commit(self):
            pass

    db = FakeDB()
    user = SimpleNamespace(id=user_id, role=m.UserRole.student)

    first = chat_support.create_support_request(db, user)
    second = chat_support.create_support_request(db, user)

    assert first == {"ok": True, "already_requested": False}
    assert second == {"ok": True, "already_requested": True}
    assert len(db.notifications) == 1
    assert db.notifications[0].user_id == staff_id
    assert "Test Student" in db.notifications[0].message


def test_repeated_distress_notifications_store_no_chat_text(monkeypatch):
    student_id, user_id, staff_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    student = SimpleNamespace(
        id=student_id,
        user_id=user_id,
        assigned_staff_id=staff_id,
        full_name="Test Student",
        student_identifier="S001",
    )

    class FakeDB:
        def __init__(self):
            self.signals = []
            self.notifications = []
            self.notification_keys = set()

        def scalar(self, statement):
            sql = str(statement).lower()
            if "from students" in sql:
                return student
            if "count(" in sql and "chat_support_signals" in sql:
                return len(self.signals)
            if "from notifications" in sql:
                params = statement.compile().params.values()
                key = next((value for value in params if isinstance(value, str) and value.startswith("distress_escalation:")), None)
                return key if key in self.notification_keys else None
            return None

        def execute(self, _statement):
            pass

        def add(self, row):
            if isinstance(row, m.ChatSupportSignal):
                self.signals.append(row)
            elif isinstance(row, m.Notification):
                self.notifications.append(row)
                self.notification_keys.add(row.dedupe_key)

        def commit(self):
            pass

    db = FakeDB()
    monkeypatch.setattr(chat_support.records, "load_students", lambda *_args: [{"id": str(student_id)}])
    monkeypatch.setattr(chat_support.records, "reference", lambda *_args: {})
    monkeypatch.setattr(chat_support.records, "current_rules", lambda *_args: {})
    monkeypatch.setattr(chat_support.academics, "risk_with", lambda *_args: {"level": "none"})
    monkeypatch.setattr(chat_support, "_staff_recipients", lambda *_args: [staff_id])
    user = SimpleNamespace(id=user_id, role=m.UserRole.student)

    results = [
        chat_support.record_chat_signals(db, user, "I feel overwhelmed")
        for _ in range(3)
    ]

    assert [result["distress_count"] for result in results] == [1, 2, 3]
    assert results[-1]["distress_escalated"]
    assert len(db.notifications) == 1
    assert "I feel overwhelmed" not in db.notifications[0].message
    assert all(not hasattr(signal, "message") for signal in db.signals)
