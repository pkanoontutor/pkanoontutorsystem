"""คลิปติวย้อนหลัง: students sign in with the parent's phone number, confirm,
and the first view of a lesson deducts 1 session from their regular course.
Clips are YouTube links (same player as the class-video replay pages).
"""
from __future__ import annotations

import re
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .models import Attendance, Enrollment, ReplayLesson, ReplayView, SessionAdjustment, Student, TutoringClass

SESSION_KEY = "replay_student_ids"
PHONE_KEY = "replay_phone"


def _digits(s: str) -> str:
    d = re.sub(r"\D", "", s or "")
    if d.startswith("66") and len(d) == 11:
        d = "0" + d[2:]
    return d


def students_for_phone(phone: str):
    d = _digits(phone)
    if len(d) < 9:
        return []
    tail = d[-9:]
    out = []
    for s in Student.objects.exclude(parent_phone="").only("id", "full_name", "nickname", "parent_phone", "student_code"):
        for part in re.split(r"[,/;\s]+(?=\+?\d)", s.parent_phone or ""):
            if _digits(part)[-9:] == tail:
                out.append(s)
                break
    return out


def usable_enrollments(student, lesson=None):
    ens = [e for e in Enrollment.objects.filter(student=student, is_active=True).select_related("tutoring_class").order_by("-created_at")
           if e.completion_remaining > 0]
    if lesson and lesson.tutoring_class_id:
        ens.sort(key=lambda e: e.tutoring_class_id != lesson.tutoring_class_id)
    return ens


def _signed_in(request):
    ids = request.session.get(SESSION_KEY) or []
    return list(Student.objects.filter(id__in=ids))


def _current_student(request):
    sid = request.session.get("replay_student")
    ids = request.session.get(SESSION_KEY) or []
    if sid and sid in ids:
        return Student.objects.filter(id=sid).first()
    return None


# ---------------------------------------------------------------- student side
def replay_login(request: HttpRequest) -> HttpResponse:
    ctx = {}
    if request.method == "POST":
        phone = request.POST.get("phone", "")
        found = students_for_phone(phone)
        if not found:
            ctx = {"error": "ไม่พบเบอร์นี้ในระบบ กรุณากรอกเบอร์ผู้ปกครองที่ให้ไว้ตอนสมัครเรียน หรือติดต่อแอดมิน", "phone": phone}
        else:
            request.session[SESSION_KEY] = [s.id for s in found]
            request.session[PHONE_KEY] = _digits(phone)
            request.session["replay_student"] = found[0].id if len(found) == 1 else None
            return redirect("core:replay_home")
    return render(request, "core/replay_login.html", ctx)


def replay_logout(request: HttpRequest) -> HttpResponse:
    for k in (SESSION_KEY, PHONE_KEY, "replay_student"):
        request.session.pop(k, None)
    return redirect("core:replay_login")


def replay_home(request: HttpRequest) -> HttpResponse:
    students = _signed_in(request)
    if not students:
        return redirect("core:replay_login")
    if request.GET.get("student"):
        sid = int(request.GET["student"]) if request.GET["student"].isdigit() else 0
        if sid in [s.id for s in students]:
            request.session["replay_student"] = sid
    student = _current_student(request)
    if not student:
        return render(request, "core/replay_home.html", {"students": students, "pick": True})
    seen = {v.lesson_id: v for v in ReplayView.objects.filter(student=student)}
    lessons = list(ReplayLesson.objects.filter(is_active=True).select_related("tutoring_class"))
    my_classes = set(Enrollment.objects.filter(student=student).values_list("tutoring_class_id", flat=True))
    lessons.sort(key=lambda l: (l.tutoring_class_id is not None and l.tutoring_class_id not in my_classes,))
    rows = [{"lesson": l, "seen": seen.get(l.id), "mine": l.tutoring_class_id in my_classes} for l in lessons if l.videos()]
    ens = usable_enrollments(student)
    return render(request, "core/replay_home.html", {
        "students": students, "student": student, "rows": rows,
        "remaining": sum((e.remaining_sessions for e in ens), Decimal(0)), "enrollments": ens,
    })


def replay_confirm(request: HttpRequest, pk: int) -> HttpResponse:
    student = _current_student(request)
    if not student:
        return redirect("core:replay_home")
    lesson = get_object_or_404(ReplayLesson, pk=pk, is_active=True)
    if ReplayView.objects.filter(lesson=lesson, student=student).exists():
        return redirect("core:replay_watch", pk=pk)
    ens = usable_enrollments(student, lesson)
    error = ""
    if request.method == "POST":
        if not request.POST.get("ack"):
            error = "กรุณาติ๊กยืนยันรับทราบก่อนเข้าดู"
        else:
            en = next((e for e in ens if str(e.id) == request.POST.get("enrollment")), None)
            if not en:
                error = "กรุณาเลือกคอร์สที่จะหักชั่วโมงเรียน"
            else:
                _deduct(request, lesson, student, en)
                return redirect("core:replay_watch", pk=pk)
    return render(request, "core/replay_confirm.html", {"lesson": lesson, "student": student, "enrollments": ens, "error": error})


@transaction.atomic
def _deduct(request, lesson, student, en):
    if ReplayView.objects.select_for_update().filter(lesson=lesson, student=student).exists():
        return
    view = ReplayView(lesson=lesson, student=student, enrollment=en, phone=request.session.get(PHONE_KEY, ""))
    today = timezone.localdate()
    if not Attendance.objects.filter(student=student, enrollment=en, attendance_date=today).exists():
        view.attendance = Attendance.objects.create(student=student, enrollment=en, attendance_date=today, status=Attendance.Status.PRESENT)
    else:
        before = en.remaining_sessions
        view.adjustment = SessionAdjustment.objects.create(
            enrollment=en, delta=Decimal("-1"), reason=f"ดูคลิปย้อนหลัง: {lesson.title}",
            remaining_before=before, remaining_after=before - 1,
        )
    view.save()


def replay_watch(request: HttpRequest, pk: int) -> HttpResponse:
    student = _current_student(request)
    if not student:
        return redirect("core:replay_home")
    lesson = get_object_or_404(ReplayLesson, pk=pk)
    view = ReplayView.objects.filter(lesson=lesson, student=student).first()
    if not view:
        return redirect("core:replay_confirm", pk=pk)
    ReplayView.objects.filter(pk=view.pk).update(last_seen_at=timezone.now(), open_count=view.open_count + 1)
    return render(request, "core/replay_watch.html", {"lesson": lesson, "student": student, "view": view})


# ---------------------------------------------------------------- staff side
def _staff(request):
    return request.user.is_authenticated and request.user.is_staff


@login_required
def replay_admin(request: HttpRequest) -> HttpResponse:
    if not _staff(request):
        return HttpResponse(status=403)
    if request.method == "POST":
        act = request.POST.get("act")
        if act == "save":
            pk = request.POST.get("id")
            lesson = get_object_or_404(ReplayLesson, pk=pk) if pk else ReplayLesson()
            lesson.title = (request.POST.get("title") or "").strip() or "คลิปติวย้อนหลัง"
            lesson.description = request.POST.get("description", "")
            cid = request.POST.get("tutoring_class") or ""
            lesson.tutoring_class_id = int(cid) if cid.isdigit() else None
            lesson.class_date = request.POST.get("class_date") or None
            lesson.is_active = bool(request.POST.get("is_active"))
            for i in (1, 2, 3):
                setattr(lesson, f"video{i}_label", (request.POST.get(f"video{i}_label") or "").strip())
                setattr(lesson, f"video{i}", (request.POST.get(f"video{i}") or "").strip()[:255])
            lesson.save()
            return redirect(f"/replays/admin/?edit={lesson.id}")
    edit = None
    if (request.GET.get("edit") or "").isdigit():
        edit = ReplayLesson.objects.filter(pk=int(request.GET["edit"])).first()
    lessons = ReplayLesson.objects.select_related("tutoring_class").order_by("-class_date", "-created_at")
    counts = {}
    for v in ReplayView.objects.values("lesson_id"):
        counts[v["lesson_id"]] = counts.get(v["lesson_id"], 0) + 1
    views = ReplayView.objects.select_related("lesson", "student", "enrollment__tutoring_class")[:200]
    return render(request, "core/replay_admin.html", {
        "lessons": [(l, counts.get(l.id, 0)) for l in lessons], "edit": edit,
        "classes": TutoringClass.objects.order_by("name"), "views": views,
        "new": request.GET.get("new") == "1",
    })
