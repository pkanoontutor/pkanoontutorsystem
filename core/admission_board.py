"""Admission requests shown outside the admission report.

* Trial and enrol requests close on their own once the first-lesson date the
  parent gave has passed. Seat reservations (จองที่นั่งล่วงหน้า) never close by
  date: they wait as รอคิว until staff close them.
* Requests with a class assigned appear in that class on the dashboard
  (จองเรียน / รอคิว), and the admin tool lists seats, bookings and queues per
  class, plus students likely not to renew.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from django.utils import timezone

from .models import AdmissionInquiry, Attendance, Enrollment, SeatBooking, TutoringClass

QUEUE = AdmissionInquiry.RequestType.QUEUE
LEAVES = ("excused", "excused_half")
RISK_LEAVE_SHARE = Decimal("0.3")
RISK_REMAINING_MAX = Decimal("3")


def auto_close_past() -> int:
    """Close trial/enrol requests whose first-lesson date is before today."""
    return (AdmissionInquiry.objects
            .filter(is_completed=False, first_lesson_date__lt=timezone.localdate())
            .exclude(request_type=QUEUE)
            .update(is_completed=True, completed_at=timezone.now(), updated_at=timezone.now()))


def _row(inq):
    return {
        "id": inq.id,
        "nickname": inq.nickname or inq.first_name,
        "full_name": f"{inq.first_name} {inq.last_name}".strip(),
        "kind": "queue" if inq.request_type == QUEUE else "booked",
        "label": "รอคิว" if inq.request_type == QUEUE else "จองเรียน",
        "type_label": inq.get_request_type_display(),
        "grade": inq.get_grade_level_display(),
        "date": inq.first_lesson_date,
        "phone": inq.contact_phone,
        "school": inq.school_name,
    }


def bookings_by_class() -> dict[int, list[dict]]:
    """Open requests with a class assigned, keyed by class id."""
    out: dict[int, list[dict]] = defaultdict(list)
    for inq in (AdmissionInquiry.objects.filter(is_completed=False, target_class__isnull=False)
                .order_by("first_lesson_date", "created_at")):
        out[inq.target_class_id].append(_row(inq))
    # Advance reservations (/reserve/, /seat-bookings/) in courses tied to a class.
    for b in (SeatBooking.objects.select_related("course")
              .filter(course__is_open=True, course__tutoring_class__isnull=False,
                      status__in=(SeatBooking.Status.BOOKED, SeatBooking.Status.WAITING))):
        out[b.course.tutoring_class_id].append(_seat_row(b))
    return dict(out)


def _seat_row(b):
    waiting = b.status == SeatBooking.Status.WAITING
    return {
        "id": b.id, "source": "seat", "course_id": b.course_id,
        "nickname": b.name, "full_name": b.full_name or b.name,
        "kind": "queue", "label": "คิวสำรอง" if waiting else "รอคิว",
        "type_label": f"จองล่วงหน้า · {b.course.title}" + (" (คิวสำรอง)" if waiting else ""),
        "grade": b.course.get_grade_level_display() if b.course.grade_level else "",
        "date": b.course.start_date, "phone": b.phone, "school": b.school,
    }


def _enrolled_counts() -> dict[int, int]:
    counts: dict[int, int] = defaultdict(int)
    for cid in Enrollment.objects.filter(is_active=True, student__is_active=True,
                                         tutoring_class__is_active=True).values_list("tutoring_class_id", flat=True):
        counts[cid] += 1
    return counts


def at_risk_students() -> list[dict]:
    """Active enrollments with leave above 30% of their sessions so far and
    at most 3 sessions left: likely not to renew."""
    enrs = list(Enrollment.objects.select_related("student", "tutoring_class")
                .filter(is_active=True, student__is_active=True, tutoring_class__is_active=True))
    stats: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    for eid, status in (Attendance.objects.filter(enrollment__in=enrs, extra_reason="")
                        .values_list("enrollment_id", "status")):
        stats[eid][0] += 1
        if status in LEAVES:
            stats[eid][1] += 1
    rows = []
    for e in enrs:
        total, leaves = stats.get(e.id, (0, 0))
        if not total or Decimal(leaves) <= RISK_LEAVE_SHARE * total:
            continue
        left = e.completion_remaining
        if left > RISK_REMAINING_MAX:
            continue
        rows.append({
            "enrollment_id": e.id,
            "student_id": e.student_id,
            "nickname": e.student.nickname or e.student.full_name,
            "class_name": e.tutoring_class.name,
            "sessions": total,
            "leaves": leaves,
            "percent": round(leaves * 100 / total),
            "left": f"{float(left):g}",
        })
    rows.sort(key=lambda r: (-r["percent"], r["class_name"]))
    return rows


def class_seat_overview() -> dict:
    """Per active class: seats, enrolled, free, booked and waiting lists."""
    booked = bookings_by_class()
    enrolled = _enrolled_counts()
    rows = []
    for cls in TutoringClass.objects.filter(is_active=True).order_by("time_slot", "name"):
        items = booked.get(cls.id, [])
        seats = cls.total_seats or 0
        n = enrolled.get(cls.id, 0)
        b = [i for i in items if i["kind"] == "booked"]
        q = [i for i in items if i["kind"] == "queue"]
        rows.append({
            "id": cls.id, "name": cls.name, "slot": cls.get_time_slot_display(),
            "seats": seats, "enrolled": n, "free": max(seats - n, 0),
            "free_after": max(seats - n - len(b), 0),
            "booked": b, "queue": q,
        })
    unassigned = [_row(i) for i in AdmissionInquiry.objects.filter(
        is_completed=False, request_type=QUEUE, target_class__isnull=True).order_by("created_at")]
    return {
        "rows": rows,
        "unassigned_queue": unassigned,
        "booked_total": sum(len(r["booked"]) for r in rows),
        "queue_total": sum(len(r["queue"]) for r in rows) + len(unassigned),
        "free_total": sum(r["free"] for r in rows),
    }


def class_save(request):
    """Edit (or add) a class from the admin tool's seat overview."""
    from django.contrib import messages
    from django.http import HttpResponseForbidden
    from django.shortcuts import redirect
    if request.method != "POST" or not (request.user.is_authenticated and request.user.is_staff):
        return HttpResponseForbidden("staff only")
    back = redirect("/pkanoon-admin-tool/#seatOverview")
    raw = (request.POST.get("id") or "").strip()
    cls = TutoringClass.objects.filter(pk=int(raw)).first() if raw.isdigit() else TutoringClass()
    if cls is None:
        messages.error(request, "ไม่พบห้องนี้")
        return back
    name = " ".join((request.POST.get("name") or "").split())[:100]
    slot = request.POST.get("time_slot") or ""
    try:
        seats = int(request.POST.get("total_seats") or 0)
        price = Decimal(request.POST.get("course_price") or "0")
        hours = Decimal(request.POST.get("hours_per_session") or "0")
    except Exception:
        messages.error(request, "ตัวเลขไม่ถูกต้อง")
        return back
    if not name or slot not in TutoringClass.TimeSlot.values or not 0 <= seats <= 1000 \
            or price < 0 or price >= Decimal("100000000") or not Decimal("0") < hours < Decimal("100"):
        messages.error(request, "กรุณากรอกชื่อห้อง รอบเวลา ที่นั่ง 0–1000 และชั่วโมงต่อครั้งให้ถูกต้อง")
        return back
    if TutoringClass.objects.filter(name=name).exclude(pk=cls.pk).exists():
        messages.error(request, f"มีห้องชื่อ {name} อยู่แล้ว")
        return back
    cls.name, cls.time_slot, cls.total_seats = name, slot, seats
    cls.course_price, cls.hours_per_session = price, hours
    cls.is_active = bool(request.POST.get("is_active")) if cls.pk else True
    cls.save()
    messages.success(request, f"บันทึกห้อง {name} แล้ว" + ("" if cls.is_active else " (ปิดห้องแล้ว ไม่แสดงในรายการ)"))
    return back
