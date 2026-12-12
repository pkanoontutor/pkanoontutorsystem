"""คลิปติวย้อนหลัง: students sign in with the parent's phone number, confirm,
and the first view of a lesson deducts 1 session from their regular course.

Videos are uploaded in chunks by staff and stored OUTSIDE MEDIA_ROOT (which
is served publicly at /media/), then streamed through a session-gated view
with HTTP Range support so the player can seek.
"""
from __future__ import annotations

import mimetypes
import os
import re
import uuid
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import Attendance, Enrollment, ReplayLesson, ReplayView, SessionAdjustment, Student, TutoringClass

SESSION_KEY = "replay_student_ids"
PHONE_KEY = "replay_phone"
VIDEO_EXT = {".mp4", ".m4v", ".webm", ".mov"}
CHUNK_MAX = 12 * 1024 * 1024
TOTAL_MAX = 6 * 1024 * 1024 * 1024
_ID_RE = re.compile(r"^[0-9a-f]{16,64}$")


def private_root() -> str:
    # Inside MEDIA_ROOT so it sits on the persistent disk; /media/ refuses
    # to serve anything under "_private" (see config/urls.media_serve).
    root = os.getenv("REPLAY_ROOT") or os.path.join(settings.MEDIA_ROOT, "_private")
    path = os.path.join(root, "replays")
    os.makedirs(path, exist_ok=True)
    return path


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


def replay_video(request: HttpRequest, pk: int, slot: int) -> HttpResponse:
    lesson = get_object_or_404(ReplayLesson, pk=pk)
    allowed = request.user.is_authenticated and request.user.is_staff
    if not allowed:
        student = _current_student(request)
        allowed = bool(student and ReplayView.objects.filter(lesson=lesson, student=student).exists())
    if not allowed or slot not in (1, 2, 3):
        raise Http404
    name = getattr(lesson, f"video{slot}")
    path = os.path.join(private_root(), os.path.basename(name or ""))
    if not name or not os.path.isfile(path):
        raise Http404
    return _range_response(request, path)


def _range_response(request, path):
    size = os.path.getsize(path)
    ctype = mimetypes.guess_type(path)[0] or "video/mp4"
    start, end = 0, size - 1
    m = re.match(r"bytes=(\d*)-(\d*)", request.headers.get("Range", ""))
    partial = bool(m)
    if m:
        if m.group(1):
            start = int(m.group(1))
            if m.group(2):
                end = min(int(m.group(2)), size - 1)
        elif m.group(2):
            start = max(0, size - int(m.group(2)))
        if start > end or start >= size:
            r = HttpResponse(status=416)
            r["Content-Range"] = f"bytes */{size}"
            return r
    length = end - start + 1

    def stream():
        with open(path, "rb") as fh:
            fh.seek(start)
            left = length
            while left > 0:
                data = fh.read(min(1024 * 512, left))
                if not data:
                    break
                left -= len(data)
                yield data

    resp = StreamingHttpResponse(stream(), status=206 if partial else 200, content_type=ctype)
    resp["Content-Length"] = str(length)
    resp["Accept-Ranges"] = "bytes"
    resp["Cache-Control"] = "private, no-store"
    resp["Content-Disposition"] = "inline"
    if partial:
        resp["Content-Range"] = f"bytes {start}-{end}/{size}"
    return resp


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
            lesson.save()
            return redirect(f"/replays/admin/?edit={lesson.id}")
        if act == "remove_video":
            lesson = get_object_or_404(ReplayLesson, pk=request.POST.get("id"))
            slot = int(request.POST.get("slot") or 0)
            if slot in (1, 2, 3):
                _delete_file(getattr(lesson, f"video{slot}"))
                setattr(lesson, f"video{slot}", "")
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
    slots = []
    if edit:
        for i in (1, 2, 3):
            f = getattr(edit, f"video{i}")
            p = os.path.join(private_root(), f) if f else ""
            slots.append({"i": i, "file": f, "label": getattr(edit, f"video{i}_label"),
                          "mb": round(os.path.getsize(p) / 1048576, 1) if p and os.path.isfile(p) else None})
    return render(request, "core/replay_admin.html", {
        "lessons": [(l, counts.get(l.id, 0)) for l in lessons], "edit": edit, "slots": slots,
        "classes": TutoringClass.objects.order_by("name"), "views": views,
        "new": request.GET.get("new") == "1",
    })


def _delete_file(name):
    if name:
        p = os.path.join(private_root(), os.path.basename(name))
        try:
            os.remove(p)
        except OSError:
            pass


@require_POST
@login_required
def replay_upload_chunk(request: HttpRequest) -> JsonResponse:
    """Offset-checked chunk append (same protocol as the sheet uploader):
    the server answers with the offset it really holds so retries never
    corrupt the file. On the last chunk the file is attached to the slot."""
    if not _staff(request):
        return JsonResponse({"ok": False, "message": "forbidden"}, status=403)
    uid = (request.POST.get("upload_id") or "").lower()
    if not _ID_RE.match(uid):
        return JsonResponse({"ok": False, "message": "upload_id ไม่ถูกต้อง"}, status=400)
    ext = os.path.splitext(request.POST.get("filename") or "")[1].lower()
    if ext not in VIDEO_EXT:
        return JsonResponse({"ok": False, "message": "รองรับไฟล์ .mp4 .m4v .webm .mov"}, status=400)
    try:
        offset, total = int(request.POST.get("offset")), int(request.POST.get("total_size"))
        slot = int(request.POST.get("slot"))
    except (TypeError, ValueError):
        return JsonResponse({"ok": False, "message": "ข้อมูลไม่ครบ"}, status=400)
    if slot not in (1, 2, 3) or total <= 0 or total > TOTAL_MAX:
        return JsonResponse({"ok": False, "message": "ขนาดไฟล์/ช่องไม่ถูกต้อง"}, status=400)
    lesson = get_object_or_404(ReplayLesson, pk=request.POST.get("lesson"))
    chunk = request.FILES.get("chunk")
    if not chunk or chunk.size > CHUNK_MAX:
        return JsonResponse({"ok": False, "message": "ส่วนของไฟล์ไม่ถูกต้อง"}, status=400)
    part = os.path.join(private_root(), f"{uid}.part")
    cur = os.path.getsize(part) if os.path.exists(part) else 0
    if offset != cur:
        return JsonResponse({"ok": False, "resync": True, "offset": cur}, status=409)
    if cur + chunk.size > total:
        return JsonResponse({"ok": False, "message": "ข้อมูลเกินขนาดไฟล์"}, status=400)
    with open(part, "ab") as fh:
        for piece in chunk.chunks():
            fh.write(piece)
    new = os.path.getsize(part)
    if new < total:
        return JsonResponse({"ok": True, "offset": new, "done": False})
    final = f"lesson{lesson.id}_v{slot}_{uuid.uuid4().hex[:10]}{ext}"
    os.replace(part, os.path.join(private_root(), final))
    _delete_file(getattr(lesson, f"video{slot}"))
    setattr(lesson, f"video{slot}", final)
    lesson.save(update_fields=[f"video{slot}"])
    return JsonResponse({"ok": True, "offset": new, "done": True, "file": final})
