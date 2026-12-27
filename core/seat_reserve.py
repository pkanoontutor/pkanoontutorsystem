"""จองที่นั่งล่วงหน้า (public): parents pick a grade, then one of the open
courses / time slots for that grade, and leave their details. Each reservation
is a SeatBooking (seat while seats last, then the waiting list), so staff
manage it on /seat-bookings/, and courses tied to a class show up there as
รอคิว on the dashboard and admin tool."""
from __future__ import annotations

import re

from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from .models import AdmissionInquiry, SeatBooking, SeatCourse

HOLDS_SEAT = (SeatBooking.Status.BOOKED, SeatBooking.Status.ENROLLED)


def _clean(request, key, limit):
    return " ".join((request.POST.get(key) or "").split())[:limit]


def _public_courses():
    rows = []
    for c in SeatCourse.objects.filter(is_open=True, is_public=True).exclude(grade_level="").exclude(time_slot=""):
        taken = c.bookings.filter(status__in=HOLDS_SEAT).count()
        rows.append({
            "id": c.id, "title": c.title, "grade": c.grade_level, "slot": c.time_slot,
            "slot_label": c.get_time_slot_display(), "schedule": c.schedule, "note": c.note,
            "start": c.start_date.strftime("%d/%m/%Y") if c.start_date else "",
            "left": max(c.seats - taken, 0),
        })
    order = {v: i for i, v in enumerate(AdmissionInquiry.PreferredTimeSlot.values)}
    rows.sort(key=lambda r: (order.get(r["slot"], 99), r["title"]))
    return rows


def reserve(request: HttpRequest) -> HttpResponse:
    courses = _public_courses()
    grades = [(v, l) for v, l in AdmissionInquiry.GradeLevel.choices if any(c["grade"] == v for c in courses)]
    errors, done, values = [], None, {}
    if request.method == "POST":
        values = {k: _clean(request, k, 300) for k in ("nickname", "first_name", "last_name", "phone", "school", "note", "grade", "course")}
        nick = re.sub(r"^น้อง\s*", "", values["nickname"]).strip() or values["nickname"]
        digits = re.sub(r"\D", "", values["phone"])
        if not nick:
            errors.append("กรุณากรอกชื่อเล่นนักเรียน")
        if not values["first_name"]:
            errors.append("กรุณากรอกชื่อจริงนักเรียน")
        if len(digits) < 9:
            errors.append("กรุณากรอกเบอร์ติดต่อให้ถูกต้อง")
        cid = values["course"]
        with transaction.atomic():
            course = (SeatCourse.objects.select_for_update()
                      .filter(pk=int(cid), is_open=True, is_public=True).first()) if cid.isdigit() else None
            if not course:
                errors.append("กรุณาเลือกระดับชั้นและรอบเวลาที่ต้องการจอง")
            if not errors:
                dup = course.bookings.exclude(status=SeatBooking.Status.CANCELLED).filter(name__iexact=nick, phone__contains=digits[-9:]).first()
                if dup:
                    done = {"course": course, "status": dup.get_status_display(), "name": nick, "dup": True}
                else:
                    full = course.bookings.filter(status__in=HOLDS_SEAT).count() >= course.seats
                    b = SeatBooking.objects.create(
                        course=course, name=nick[:200], phone=values["phone"][:100],
                        full_name=f'{values["first_name"]} {values["last_name"]}'.strip()[:300],
                        school=re.sub(r"^(?:โรงเรียน|รร\.?)\s*", "", values["school"])[:255],
                        note=values["note"][:300], source="online",
                        status=SeatBooking.Status.WAITING if full else SeatBooking.Status.BOOKED,
                    )
                    done = {"course": course, "status": b.get_status_display(), "name": nick, "waiting": full}
    return render(request, "core/seat_reserve.html", {
        "courses": courses, "grades": grades, "errors": errors, "done": done, "v": values,
    })
