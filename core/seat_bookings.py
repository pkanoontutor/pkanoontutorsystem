"""จองที่นั่งคอร์สใหม่: staff note down who asked for a seat in a course that is
about to open, and see how many seats are left. Overflow goes to a waiting list."""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from .models import Enrollment, SeatBooking, SeatCourse, Student

BOOKED, WAITING, CANCELLED = SeatBooking.Status.BOOKED, SeatBooking.Status.WAITING, SeatBooking.Status.CANCELLED


def _text(request, key, limit):
    return " ".join((request.POST.get(key) or "").split())[:limit]


def _pk(raw) -> int:
    raw = str(raw or "")
    return int(raw) if raw.isascii() and raw.isdigit() and len(raw) < 16 else 0


def _taken(course) -> int:
    return course.bookings.filter(status=BOOKED).count()


def _summarise(course):
    rows = list(course.bookings.all())
    course.booked = [b for b in rows if b.status == BOOKED]
    course.waiting = [b for b in rows if b.status == WAITING]
    course.cancelled = [b for b in rows if b.status == CANCELLED]
    course.left = max(course.seats - len(course.booked), 0)
    course.over = max(len(course.booked) - course.seats, 0)
    course.paid = sum(b.is_paid for b in course.booked)
    course.percent = min(100, round(len(course.booked) * 100 / course.seats)) if course.seats else 100
    return course


def _save_course(request):
    title = _text(request, "title", 200)
    seats = _pk(request.POST.get("seats"))
    course = SeatCourse.objects.filter(pk=_pk(request.POST.get("id"))).first() or SeatCourse()
    if not title or not 1 <= seats <= 1000:
        messages.error(request, "กรุณาใส่ชื่อคอร์ส และจำนวนที่นั่ง 1–1000")
        return course if course.pk else None
    course.title, course.seats = title, seats
    course.schedule = _text(request, "schedule", 200)
    course.note = (request.POST.get("note") or "").strip()[:2000]
    if course.pk:
        course.is_open = bool(request.POST.get("is_open"))
    course.save()
    messages.success(request, "บันทึกคอร์สแล้ว")
    return course


def _add(request, course):
    student = Student.objects.filter(pk=_pk(request.POST.get("student"))).first()
    name = (student.nickname or student.full_name) if student else _text(request, "name", 200)
    phone = _text(request, "phone", 100)
    if not name:
        messages.error(request, "กรุณาเลือกนักเรียน หรือพิมพ์ชื่อ")
        return
    same = course.bookings.filter(student=student) if student else course.bookings.filter(
        student=None, name__iexact=name, phone=phone)
    old = same.first()
    if old and old.status != CANCELLED:
        messages.error(request, f"{name} อยู่ในรายชื่อแล้ว ({old.get_status_display()})")
        return
    if old:  # came back after cancelling: joins the end of the list
        old.delete()
    full = _taken(course) >= course.seats
    SeatBooking.objects.create(
        course=course, student=student, name=name, note=_text(request, "note", 300),
        phone=phone or ((student.parent_phone or "")[:100] if student else ""),
        status=WAITING if full else BOOKED, is_paid=bool(request.POST.get("is_paid")),
    )
    if full:
        messages.warning(request, f"ที่นั่งเต็มแล้ว — บันทึก {name} เป็นคิวสำรอง")
    else:
        messages.success(request, f"จองที่นั่งให้ {name} แล้ว เหลือ {course.seats - _taken(course)} ที่")


def _change(request, course, act):
    b = course.bookings.filter(pk=_pk(request.POST.get("booking"))).first()
    if not b:
        messages.error(request, "ไม่พบรายการนี้ อาจถูกลบไปแล้ว")
    elif act == "book":
        if b.status != BOOKED and _taken(course) >= course.seats:
            messages.error(request, "ที่นั่งเต็มแล้ว ต้องมีคนยกเลิกหรือเพิ่มจำนวนที่นั่งก่อน")
            return
        b.status = BOOKED
        b.save(update_fields=["status"])
    elif act == "cancel":
        was_booked = b.status == BOOKED
        b.status = CANCELLED
        b.save(update_fields=["status"])
        first = course.bookings.filter(status=WAITING).first()
        if was_booked and first and _taken(course) < course.seats:
            messages.warning(request, f"ยกเลิก {b.name} แล้ว มีที่ว่าง — คิวสำรองคนแรกคือ {first.name}")
    elif act == "paid":
        b.is_paid = request.POST.get("value") == "1"
        b.save(update_fields=["is_paid"])
    elif act == "edit":
        b.phone, b.note = _text(request, "phone", 100), _text(request, "note", 300)
        b.save(update_fields=["phone", "note"])
    elif act == "remove" and b.status == CANCELLED:
        b.delete()


def _student_options():
    """Every student for the name picker, those currently enrolled first."""
    classes: dict[int, list[str]] = {}
    for sid, name in Enrollment.objects.filter(is_active=True).values_list("student_id", "tutoring_class__name"):
        if name not in classes.setdefault(sid, []):
            classes[sid].append(name)
    students = sorted(Student.objects.only("id", "nickname", "full_name", "grade_level"),
                      key=lambda s: (s.id not in classes, s.nickname or s.full_name or ""))
    return [{"id": s.id, "nick": s.nickname or "", "full": s.full_name or "", "grade": s.grade_level or "",
             "cls": ", ".join(classes.get(s.id, []))} for s in students]


@login_required
def seat_bookings(request: HttpRequest) -> HttpResponse:
    if not request.user.is_staff:
        return HttpResponse(status=403)
    if request.method == "POST":
        act = request.POST.get("act")
        if act == "save_course":
            course = _save_course(request)
            return redirect(f"{request.path}?course={course.pk}" if course else request.path)
        with transaction.atomic():
            # Locked so two people adding at once cannot take the same last seat.
            course = get_object_or_404(SeatCourse.objects.select_for_update(), pk=_pk(request.POST.get("id")))
            if act == "add":
                _add(request, course)
            else:
                _change(request, course, act)
        return redirect(f"{request.path}?course={course.pk}")

    course, courses = None, []
    if request.GET.get("course"):
        course = _summarise(get_object_or_404(
            SeatCourse.objects.prefetch_related("bookings__student"), pk=_pk(request.GET["course"])))
    else:
        courses = [_summarise(c) for c in SeatCourse.objects.prefetch_related("bookings")]
    return render(request, "core/seat_bookings.html", {
        "courses": courses, "course": course, "students": _student_options() if course else [],
    })
