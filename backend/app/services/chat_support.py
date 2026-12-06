"""Support requests and privacy-minimal chat support signals."""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .. import models as m
from . import academics, records, risk, staffdata

DISTRESS_WINDOW = timedelta(days=7)
DISTRESS_ESCALATION_COUNT = 3
SIGNAL_RETENTION = timedelta(days=30)
CHAT_RETENTION = timedelta(days=30)
_DISTRESS = re.compile(
    r"\b(?:i(?:'m| am)|i feel|i've been|i have been|feeling)\s+"
    r"(?:(?:so|really|very)\s+)?"
    r"(?:overwhelmed|stressed|anxious|panicked|burned out|burnt out|hopeless)\b"
    r"|\b(?:i can't cope|i cannot cope|i can't handle (?:this|it)|i cannot handle (?:this|it))\b",
    re.IGNORECASE,
)


def _staff_recipients(db: Session, student: m.Student) -> list[uuid.UUID]:
    if student.assigned_staff_id:
        owner = db.get(m.User, student.assigned_staff_id)
        if owner and owner.is_active and owner.role != m.UserRole.student:
            return [owner.id]
    return list(db.scalars(
        select(m.User.id).where(m.User.role == m.UserRole.admin, m.User.is_active)
    ).all())


def _notify_staff(
    db: Session,
    student: m.Student,
    recipients: list[uuid.UUID],
    *,
    title: str,
    message: str,
    severity: m.Severity,
    dedupe_prefix: str,
    at: datetime,
    conversation_id: uuid.UUID | None = None,
) -> tuple[bool, bool]:
    created = False
    notified = False
    for recipient in recipients:
        key = f"{dedupe_prefix}:{student.id}:{recipient}"
        if db.scalar(select(m.Notification.id).where(m.Notification.dedupe_key == key)):
            notified = True
            continue
        note = m.Notification(
            user_id=recipient,
            student_id=student.id,
            conversation_id=conversation_id,
            notification_type=m.NotificationType.general,
            title=title,
            message=message,
            severity=severity,
            dedupe_key=key,
            created_at=at,
        )
        note.deliveries.append(m.NotificationDelivery(
            channel=m.DeliveryChannel.in_app,
            delivery_status=m.DeliveryStatus.sent,
            attempt_count=1,
            sent_at=at,
        ))
        note.deliveries.append(m.NotificationDelivery(
            channel=m.DeliveryChannel.email,
            delivery_status=m.DeliveryStatus.skipped,
            error_message="Email sending is not configured",
        ))
        db.add(note)
        created = True
        notified = True
    return created, notified


def open_chat_conversation(
    db: Session,
    user: m.User,
    conversation_id: uuid.UUID | None,
    initial_history: list[dict[str, str]],
) -> m.ChatConversation:
    now = m.now_tz()
    db.execute(delete(m.ChatConversation).where(m.ChatConversation.expires_at < now))
    if conversation_id:
        conversation = db.scalar(select(m.ChatConversation).where(
            m.ChatConversation.id == conversation_id,
            m.ChatConversation.user_id == user.id,
        ))
        if conversation is None:
            raise HTTPException(404, "Chat conversation not found or expired.")
        return conversation

    student = db.scalar(select(m.Student).where(m.Student.user_id == user.id)) if user.role == m.UserRole.student else None
    conversation = m.ChatConversation(
        user_id=user.id,
        student_id=student.id if student else None,
        messages=[
            {"role": item["role"], "content": item["content"]}
            for item in initial_history[-22:]
            if item.get("role") in ("user", "assistant") and isinstance(item.get("content"), str)
        ],
        expires_at=now + CHAT_RETENTION,
    )
    db.add(conversation)
    db.flush()
    return conversation


def conversation_history(conversation: m.ChatConversation) -> list[dict[str, str]]:
    return [
        {"role": item["role"], "content": item["content"]}
        for item in conversation.messages[-24:]
        if item.get("role") in ("user", "assistant") and isinstance(item.get("content"), str)
    ]


def save_chat_turn(
    conversation: m.ChatConversation,
    question: str,
    response: dict,
    execution: dict,
) -> None:
    messages = list(conversation.messages or [])
    messages.extend([
        {"role": "user", "content": question},
        {
            "role": "assistant",
            "content": response["answer"],
            "data": response,
            "execution": execution,
        },
    ])
    conversation.messages = messages[-24:]
    conversation.updated_at = m.now_tz()
    conversation.expires_at = conversation.updated_at + CHAT_RETENTION


def escalate_chat_to_staff(db: Session, user: m.User, conversation: m.ChatConversation) -> bool:
    if conversation.escalated or conversation.student_id is None:
        return conversation.escalated
    student = db.get(m.Student, conversation.student_id)
    if student is None:
        return False
    recipients = _staff_recipients(db, student)
    if not recipients:
        return False
    now = m.now_tz()
    _created, notified = _notify_staff(
        db,
        student,
        recipients,
        title="Ask Disha requested a staff review",
        message=f"{student.full_name} ({student.student_identifier})'s Ask Disha conversation needs a staff review. The recent conversation is available in Staff → Notifications.",
        severity=m.Severity.warning,
        dedupe_prefix=f"chat_escalation:{conversation.id}",
        at=now,
        conversation_id=conversation.id,
    )
    if notified:
        conversation.escalated = True
        conversation.escalation_status = "pending"
        staffdata.audit(
            db,
            user,
            "Chat escalation",
            "Ask Disha response was marked low confidence or requested human review; recent chat context retained for staff.",
            student_id=student.id,
            entity_type="chat_conversation",
            entity_id=conversation.id,
            at=now,
        )
    return notified


def load_chat_conversation(db: Session, user: m.User, conversation_id: uuid.UUID) -> m.ChatConversation:
    conversation = db.scalar(select(m.ChatConversation).where(
        m.ChatConversation.id == conversation_id,
        m.ChatConversation.user_id == user.id,
        m.ChatConversation.expires_at >= m.now_tz(),
    ))
    if conversation is None:
        raise HTTPException(404, "Chat conversation not found or expired.")
    return conversation


def list_chat_conversations(db: Session, user: m.User, page: int = 1, page_size: int = 3) -> dict:
    page = max(1, page)
    page_size = max(1, page_size)
    filters = (
        m.ChatConversation.user_id == user.id,
        m.ChatConversation.expires_at >= m.now_tz(),
    )
    total = db.scalar(
        select(func.count())
        .select_from(m.ChatConversation)
        .where(*filters)
    ) or 0
    page_count = max(1, (total + page_size - 1) // page_size)
    page = min(page, page_count)
    conversations = db.scalars(
        select(m.ChatConversation)
        .where(*filters)
        .order_by(m.ChatConversation.updated_at.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    result = []
    for conversation in conversations:
        messages = conversation.messages or []
        user_messages = [
            item.get("content", "").strip()
            for item in messages
            if item.get("role") == "user" and isinstance(item.get("content"), str) and item["content"].strip()
        ]
        if not user_messages:
            continue
        title = " ".join(user_messages[0].split())
        if len(title) > 80:
            title = title[:77].rstrip() + "..."
        preview = " ".join(user_messages[-1].split())
        if len(preview) > 120:
            preview = preview[:117].rstrip() + "..."
        result.append({
            "conversation_id": str(conversation.id),
            "title": title,
            "preview": preview,
            "updated_at": conversation.updated_at,
            "escalated": conversation.escalated,
            "escalation_status": conversation.escalation_status,
        })
    return {
        "conversations": result,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": page_count,
    }


def chat_conversation_out(conversation: m.ChatConversation) -> dict:
    return {
        "conversation_id": str(conversation.id),
        "messages": conversation.messages or [],
        "escalated": conversation.escalated,
        "escalation_status": conversation.escalation_status,
    }


def load_staff_chat_escalation(
    db: Session,
    reviewer: m.User,
    conversation_id: uuid.UUID,
) -> m.ChatConversation:
    conversation = db.get(m.ChatConversation, conversation_id)
    if conversation is None or not conversation.escalated or conversation.student_id is None:
        raise HTTPException(404, "Chat escalation not found.")
    student = db.get(m.Student, conversation.student_id)
    if student is None:
        raise HTTPException(404, "Chat escalation not found.")
    if reviewer.role != m.UserRole.admin and student.assigned_staff_id != reviewer.id:
        raise HTTPException(404, "Chat escalation not found.")
    return conversation


def create_support_request(db: Session, user: m.User) -> dict:
    if user.role != m.UserRole.student:
        raise HTTPException(403, "Only students can request a support check-in.")
    student = db.scalar(select(m.Student).where(m.Student.user_id == user.id))
    if student is None:
        raise HTTPException(404, "Student record not found.")
    at = m.now_tz()
    recipients = _staff_recipients(db, student)
    if not recipients:
        raise HTTPException(503, "No support staff are available to receive this request.")
    created, _notified = _notify_staff(
        db,
        student,
        recipients,
        title="Student requested a support check-in",
        message=f"{student.full_name} ({student.student_identifier}) requested a support check-in through Ask Disha. Review their record and follow up.",
        severity=m.Severity.warning,
        dedupe_prefix=f"support_request:{at.date().isoformat()}",
        at=at,
    )
    staffdata.audit(
        db,
        user,
        "Support request",
        "Student requested a staff check-in through Ask Disha.",
        student_id=student.id,
    )
    db.commit()
    return {"ok": True, "already_requested": not created}


def detect_distress_signal(question: str) -> bool:
    return bool(_DISTRESS.search(question))


def should_escalate_distress(current_count: int) -> bool:
    return current_count >= DISTRESS_ESCALATION_COUNT


def record_chat_signals(db: Session, user: m.User, question: str) -> dict:
    if user.role != m.UserRole.student:
        return {}
    student_row = db.scalar(select(m.Student).where(m.Student.user_id == user.id))
    if student_row is None:
        return {}

    at = m.now_tz()
    data = records.load_students(db, [student_row.id])
    if not data:
        return {}
    student = data[0]
    ref = records.reference(db)
    rules = records.current_rules(db)
    risk_level = academics.risk_with(student, rules, ref)["level"]
    recipients = _staff_recipients(db, student_row)
    high_risk_notified = False
    if risk_level == "high":
        meta = records.load_meta(db, data, rules, ref)[str(student_row.id)]
        high_risk_notified = risk.notify_high_risk(db, student_row.id, student, meta, at)

    distress_detected = detect_distress_signal(question)
    distress_count = 0
    distress_escalated = False
    if distress_detected:
        db.execute(delete(m.ChatSupportSignal).where(
            m.ChatSupportSignal.student_id == student_row.id,
            m.ChatSupportSignal.detected_at < at - SIGNAL_RETENTION,
        ))
        since = at - DISTRESS_WINDOW
        previous_count = db.scalar(select(func.count(m.ChatSupportSignal.id)).where(
            m.ChatSupportSignal.student_id == student_row.id,
            m.ChatSupportSignal.signal_type == "academic_distress",
            m.ChatSupportSignal.detected_at >= since,
        )) or 0
        db.add(m.ChatSupportSignal(
            student_id=student_row.id,
            signal_type="academic_distress",
            detected_at=at,
        ))
        distress_count = previous_count + 1
        should_escalate = should_escalate_distress(distress_count) and bool(recipients)
        if should_escalate:
            day = at.astimezone(timezone.utc).date().isoformat()
            _created, distress_escalated = _notify_staff(
                db,
                student_row,
                recipients,
                title="Student may need a support check-in",
                message=f"Ask Disha detected repeated academic-stress signals for {student_row.full_name} ({student_row.student_identifier}) in the past week. No chat text was included; please check in sensitively.",
                severity=m.Severity.warning,
                dedupe_prefix=f"distress_escalation:{day}",
                at=at,
            )
            staffdata.audit(
                db,
                None,
                "Automated support escalation",
                "Repeated academic-stress signals detected; chat content was not stored or shared.",
                student_id=student_row.id,
                at=at,
            )

    db.commit()
    return {
        "risk_level": risk_level,
        "high_risk_notified": high_risk_notified,
        "distress_detected": distress_detected,
        "distress_count": distress_count,
        "distress_escalated": distress_escalated,
        "staff_notified": high_risk_notified or distress_escalated,
    }


def mark_chat_escalation_reviewed(
    db: Session,
    conversation: m.ChatConversation,
    reviewer: m.User,
) -> None:
    if not conversation.escalated:
        raise HTTPException(409, "This conversation is not awaiting staff review.")
    if conversation.escalation_status == "reviewed":
        return
    conversation.escalation_status = "reviewed"
    conversation.reviewed_by = reviewer.id
    conversation.reviewed_at = m.now_tz()
    staffdata.audit(
        db,
        reviewer,
        "Chat escalation reviewed",
        "Staff reviewed an escalated Ask Disha conversation.",
        student_id=conversation.student_id,
        entity_type="chat_conversation",
        entity_id=conversation.id,
    )
    db.commit()


def support_signal_status(signal: dict) -> dict:
    """Expose only support status to the client; never include question text."""
    return {
        "risk_level": signal.get("risk_level", "unknown"),
        "high_risk_notified": signal.get("high_risk_notified", False),
        "distress_detected": signal.get("distress_detected", False),
        "distress_count": signal.get("distress_count", 0),
        "distress_escalated": signal.get("distress_escalated", False),
        "staff_notified": signal.get("staff_notified", False),
    }
