"""คลิปติวย้อนหลัง: students sign in with the parent's phone number, confirm,
and the first view of a lesson deducts its `deduct_sessions` from their regular
course, once for the whole set. Staff add clips one at a time; clips added later
are free for students who already confirmed.
Clips are YouTube links (same player as the class-video replay pages).
"""
from __future__ import annotations

import re
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .models import Attendance, ClassVideoClip, Enrollment, ReplayClip, ReplayLesson, ReplayView, SessionAdjustment, Student, TutoringClass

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
           if e.completion_remaining >= (lesson.deduct_sessions if lesson else Decimal("0.5"))]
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
    lessons = list(ReplayLesson.objects.filter(is_active=True).select_related("tutoring_class").prefetch_related("clips"))
    my_classes = set(Enrollment.objects.filter(student=student).values_list("tutoring_class_id", flat=True))
    lessons.sort(key=lambda l: (l.tutoring_class_id is not None and l.tutoring_class_id not in my_classes,))
    rows = []
    for l in lessons:
        ready = len(l.videos())
        if not ready:
            continue
        v = seen.get(l.id)
        rows.append({
            "lesson": l, "seen": v, "ready": ready, "total": l.total_clips,
            "new": bool(v and any(c.created_at > v.last_seen_at for c in l.clips.all())),
        })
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
    if not lesson.videos():  # nothing to watch yet: never deduct for it
        return redirect("core:replay_home")
    ens = usable_enrollments(student, lesson)
    error = ""
    if request.method == "POST":
        if not request.POST.get("ack"):
            error = "กรุณาติ๊กยืนยันรับทราบก่อนเข้าดู"
        elif request.POST.get("deduct") != str(lesson.deduct_sessions):
            error = "จำนวนครั้งที่หักมีการเปลี่ยนแปลง กรุณาตรวจสอบและยืนยันอีกครั้ง"
        else:
            en = next((e for e in ens if str(e.id) == request.POST.get("enrollment")), None)
            if not en:
                error = "กรุณาเลือกคอร์สที่จะหักชั่วโมงเรียน"
            elif _deduct(request, lesson, student, en):
                return redirect("core:replay_watch", pk=pk)
            else:
                error = "ชั่วโมงเรียนคงเหลือไม่พอ กรุณาติดต่อแอดมิน"
                ens = usable_enrollments(student, lesson)
    return render(request, "core/replay_confirm.html", {
        "lesson": lesson, "student": student, "enrollments": ens, "error": error,
        "ready": len(lesson.videos()), "total": lesson.total_clips,
    })


@transaction.atomic
def _deduct(request, lesson, student, en) -> bool:
    """Deduct lesson.deduct_sessions once. True = the student may watch."""
    # Locking the student serialises double clicks and two open devices.
    Student.objects.select_for_update().get(pk=student.pk)
    if ReplayView.objects.filter(lesson=lesson, student=student).exists():
        return True
    en = Enrollment.objects.get(pk=en.pk)
    n = Decimal(lesson.deduct_sessions)
    if en.completion_remaining < n:
        return False
    before = en.remaining_sessions
    view = ReplayView(lesson=lesson, student=student, enrollment=en,
                      sessions_deducted=lesson.deduct_sessions, phone=request.session.get(PHONE_KEY, ""))
    # One session goes in as today's attendance (so it earns revenue); one
    # attendance per day is the limit, so the rest is a negative adjustment.
    today = timezone.localdate()
    rest = n
    if not Attendance.objects.filter(student=student, enrollment=en, attendance_date=today).exists():
        view.attendance = Attendance.objects.create(student=student, enrollment=en, attendance_date=today, status=Attendance.Status.PRESENT)
        rest -= 1
    if rest > 0:
        view.adjustment = SessionAdjustment.objects.create(
            enrollment=en, delta=-rest, reason=f"ดูคลิปย้อนหลัง: {lesson.title}",
            remaining_before=before - (n - rest), remaining_after=before - n,
        )
    view.save()
    return True


def replay_watch(request: HttpRequest, pk: int) -> HttpResponse:
    student = _current_student(request)
    if not student:
        return redirect("core:replay_home")
    lesson = get_object_or_404(ReplayLesson, pk=pk)
    view = ReplayView.objects.filter(lesson=lesson, student=student).first()
    if not view:
        return redirect("core:replay_confirm", pk=pk)
    ReplayView.objects.filter(pk=view.pk).update(last_seen_at=timezone.now(), open_count=view.open_count + 1)
    return render(request, "core/replay_watch.html", {
        "lesson": lesson, "student": student, "view": view, "clips": lesson.videos(), "total": lesson.total_clips,
    })


# ---------------------------------------------------------------- staff side
def _staff(request):
    return request.user.is_authenticated and request.user.is_staff


def _int(raw, default, lo, hi):
    try:
        return max(lo, min(hi, int(raw)))
    except (TypeError, ValueError):
        return default


@login_required
def replay_admin(request: HttpRequest) -> HttpResponse:
    if not _staff(request):
        return HttpResponse(status=403)
    clip_error, bad = "", None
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
            lesson.planned_clips = _int(request.POST.get("planned_clips"), lesson.planned_clips, 1, 50)
            lesson.deduct_sessions = _int(request.POST.get("deduct_sessions"), lesson.deduct_sessions, 1, 20)
            lesson.save()
            return redirect(f"/replays/admin/?edit={lesson.id}")
        if act in ("save_clip", "remove_clip"):
            lesson = get_object_or_404(ReplayLesson, pk=request.POST.get("id"))
            pos = _int(request.POST.get("position"), 0, 0, 50)
            clip = ReplayClip.objects.filter(lesson=lesson, position=pos).first()
            if act == "remove_clip":
                if clip:
                    clip.delete()
                return redirect(f"/replays/admin/?edit={lesson.id}#clips")
            title = (request.POST.get("title") or "").strip()[:120]
            url = (request.POST.get("url") or "").strip()
            if not 1 <= pos <= lesson.total_clips:
                clip_error = "ไม่พบช่องคลิปนี้"
            elif len(url) > 255 or not ClassVideoClip(video_url=url).youtube_id:
                clip_error = f"คลิปที่ {pos}: ลิงก์ YouTube ไม่ถูกต้อง ยังไม่ได้บันทึก"
                bad = {"i": pos, "title": title, "url": url}
            else:
                clip = clip or ReplayClip(lesson=lesson, position=pos)
                if clip.url != url:
                    clip.created_at = timezone.now()
                clip.title, clip.url = title, url
                clip.save()
                return redirect(f"/replays/admin/?edit={lesson.id}#clips")
    edit = None
    edit_id = request.POST.get("id") if clip_error else request.GET.get("edit")
    if (edit_id or "").isdigit():
        edit = ReplayLesson.objects.filter(pk=int(edit_id)).first()
    slots = []
    if edit:
        have = {c.position: c for c in edit.clips.all()}
        for i in range(1, edit.total_clips + 1):
            c = have.get(i)
            row = {"i": i, "clip": c, "title": c.title if c else "", "url": c.url if c else ""}
            if bad and bad["i"] == i:
                row.update(bad)
            slots.append(row)
    lessons = ReplayLesson.objects.select_related("tutoring_class").prefetch_related("clips").annotate(
        n_views=Count("views")).order_by("-class_date", "-created_at")
    views = ReplayView.objects.select_related("lesson", "student", "enrollment__tutoring_class")[:200]
    return render(request, "core/replay_admin.html", {
        "lessons": lessons, "edit": edit, "slots": slots, "clip_error": clip_error,
        "classes": TutoringClass.objects.order_by("name"), "views": views,
        "new": request.GET.get("new") == "1",
    })
