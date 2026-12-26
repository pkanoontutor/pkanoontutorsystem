"""ใช้ดาว: use up stars for an activity (e.g. Christmas). Everyone checked in
as present on the activity day (optionally only some classes) has all their
unused homework stars marked used. Stars are never deleted, so a spend can
be undone."""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone

from .models import Attendance, HomeworkStar, StarSpend, TutoringClass


def _date(raw) -> date:
    try:
        return date.fromisoformat(raw or "")
    except ValueError:
        return timezone.localdate()


def _class_ids(values) -> list[int]:
    return sorted({int(v) for v in values if str(v).isdigit()})


def candidates(day: date, class_ids: list[int]) -> list[dict]:
    """Students present on `day` (in the chosen classes) with their unused stars."""
    att = Attendance.objects.filter(attendance_date=day, status=Attendance.Status.PRESENT)
    if class_ids:
        att = att.filter(enrollment__tutoring_class_id__in=class_ids)
    people: dict[int, dict] = {}
    for a in att.select_related("student", "enrollment__tutoring_class"):
        p = people.setdefault(a.student_id, {"student_id": a.student_id,
                                             "nickname": a.student.nickname or a.student.full_name,
                                             "full_name": a.student.full_name, "classes": []})
        name = a.enrollment.tutoring_class.name if a.enrollment_id else ""
        if name and name not in p["classes"]:
            p["classes"].append(name)
    stars = dict(HomeworkStar.objects.filter(student_id__in=people, redeemed_at__isnull=True)
                 .values("student_id").annotate(n=Count("id")).values_list("student_id", "n"))
    rows = []
    for sid, p in people.items():
        p["stars"] = stars.get(sid, 0)
        p["classes"] = ", ".join(p["classes"])
        rows.append(p)
    rows.sort(key=lambda r: (r["classes"], -r["stars"], r["nickname"] or ""))
    return rows


@login_required
def spend_page(request: HttpRequest) -> HttpResponse:
    if not request.user.is_staff:
        return HttpResponse(status=403)
    if request.method == "POST":
        act = request.POST.get("action")
        if act == "undo":
            sp = StarSpend.objects.filter(pk=int(request.POST.get("id") or 0), undone_at__isnull=True).first() \
                if (request.POST.get("id") or "").isdigit() else None
            if sp:
                with transaction.atomic():
                    n = HomeworkStar.objects.filter(spend=sp).update(redeemed_at=None, spend=None)
                    sp.undone_at = timezone.now()
                    sp.save(update_fields=["undone_at"])
                messages.success(request, f"ยกเลิก “{sp.title}” แล้ว คืนดาว {n} ดวง")
            return redirect("core:star_spend")
        title = " ".join((request.POST.get("title") or "").split())[:200]
        day = _date(request.POST.get("date"))
        cids = _class_ids(request.POST.getlist("classes"))
        picked = {int(v) for v in request.POST.getlist("students") if v.isdigit()}
        if not title:
            messages.error(request, "กรุณาใส่ชื่อกิจกรรม")
            return redirect(f"{request.path}?date={day.isoformat()}")
        allowed = {r["student_id"] for r in candidates(day, cids)}
        ids = picked & allowed
        with transaction.atomic():
            sp = StarSpend.objects.create(title=title, spend_date=day, class_ids=",".join(map(str, cids)),
                                          created_by=request.user)
            qs = HomeworkStar.objects.select_for_update().filter(student_id__in=ids, redeemed_at__isnull=True)
            n = qs.update(redeemed_at=timezone.now(), spend=sp)
            sp.student_count = HomeworkStar.objects.filter(spend=sp).values("student_id").distinct().count()
            sp.star_count = n
            sp.save(update_fields=["student_count", "star_count"])
        messages.success(request, f"ใช้ดาวใน “{title}” แล้ว: {sp.student_count} คน รวม {n} ดวง")
        return redirect("core:star_spend")

    day = _date(request.GET.get("date"))
    cids = _class_ids(request.GET.getlist("classes"))
    rows = candidates(day, cids)
    spends = list(StarSpend.objects.select_related("created_by")[:30])
    by_spend = defaultdict(list)
    for sid, nick, n in (HomeworkStar.objects.filter(spend__in=spends).values("spend_id", "student__nickname")
                         .annotate(n=Count("id")).values_list("spend_id", "student__nickname", "n")):
        by_spend[sid].append(f"{nick} {n}")
    for s in spends:
        s.people = by_spend.get(s.id, [])
    return render(request, "core/star_spend.html", {
        "day": day, "rows": rows, "class_ids": cids,
        "classes": TutoringClass.objects.filter(is_active=True).order_by("time_slot", "name"),
        "total_stars": sum(r["stars"] for r in rows),
        "with_stars": sum(1 for r in rows if r["stars"]),
        "spends": spends,
    })
