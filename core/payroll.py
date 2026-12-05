"""Tutor / admin pay (2026-12 rework).

- Tutor pay is entered only from the teaching-schedule and online-schedule
  send popups; whatever is sent there is the amount (no re-checking).
- Each tutor's default rate + travel per hour range live on Tutor and are
  edited for everyone on one page (tutor_rates).
- Admin pay is monthly (4 fields) and paid weekly: the month total divided by
  the number of Saturdays in that month. A Mon-Sun pay week belongs to the
  month its Saturday falls in, and admin pay is due every week, even with no
  teaching schedule that week.
- weekly_pay_report: who gets paid what this week, in detail, per person
  (copy/save image per card), with a draggable order.
"""
from __future__ import annotations

import json
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import AdminMonthlyPay, AdminStaff, TeachingTutor, Tutor, TutorPayrollEntry

ZERO = Decimal("0")
_TH_MONTHS = ["", "มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน",
              "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม"]
_TH_ABBR = ["", "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
_TH_DAYS = ["จันทร์", "อังคาร", "พุธ", "พฤหัส", "ศุกร์", "เสาร์", "อาทิตย์"]


def _dec(v, default=ZERO) -> Decimal:
    try:
        s = str(v if v is not None else "").replace(",", "").strip()
        return Decimal(s) if s else default
    except (InvalidOperation, ValueError):
        return default


def _staff(request) -> bool:
    return bool(request.user.is_authenticated and request.user.is_staff)


def _d_label(d: date) -> str:
    return f"{_TH_DAYS[d.weekday()]} {d.day} {_TH_ABBR[d.month]}"


def week_monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def saturdays_in_month(year: int, month: int) -> int:
    days = monthrange(year, month)[1]
    return sum(1 for day in range(1, days + 1) if date(year, month, day).weekday() == 5)


def admin_week_rows(monday: date) -> list[dict]:
    """Admin pay due in the Mon-Sun week starting `monday`."""
    sat = monday + timedelta(days=5)
    month = date(sat.year, sat.month, 1)
    n = saturdays_in_month(sat.year, sat.month)
    rows = []
    for p in AdminMonthlyPay.objects.filter(month=month).select_related("staff", "staff__tutor"):
        parts = [("ค่าจ้างประจำ", p.fixed), ("ค่าจ้างประจำพิเศษ", p.fixed_special),
                 ("ค่าทำรีวิว", p.review), ("ค่าจ้างอื่นพิเศษ", p.other)]
        lines = [{"label": lbl, "month": _dec(v), "week": (_dec(v) / n).quantize(Decimal("0.01"))}
                 for lbl, v in parts if _dec(v)]
        if not lines:
            continue
        rows.append({"staff": p.staff, "n_weeks": n, "month_label": f"{_TH_MONTHS[month.month]} {month.year + 543}",
                     "lines": lines, "total": sum((x["week"] for x in lines), ZERO), "note": p.note})
    return rows


def admin_cost_by_school_week(start: date, end: date) -> dict:
    """Admin pay per pay week keyed by its Saturday (= analytics school week
    start), for weeks whose Saturday is within start..end."""
    out: dict[date, Decimal] = {}
    sat = start + timedelta(days=(5 - start.weekday()) % 7)
    while sat <= end:
        total = sum((r["total"] for r in admin_week_rows(sat - timedelta(days=5))), ZERO)
        if total:
            out[sat] = total
        sat += timedelta(days=7)
    return out


# ---------------------------------------------------------------- rates page
RATE_FIELDS = ("rate_t1", "travel_t1", "rate_t2", "travel_t2", "rate_t3", "travel_t3", "online_rate")


@login_required
def tutor_rates(request: HttpRequest) -> HttpResponse:
    if not _staff(request):
        return HttpResponse(status=403)
    if request.method == "POST":
        with transaction.atomic():
            for t in Tutor.objects.all():
                if f"present_{t.id}" not in request.POST:
                    continue
                for f in RATE_FIELDS:
                    setattr(t, f, max(_dec(request.POST.get(f"{f}_{t.id}"), getattr(t, f)), ZERO))
                t.phone = (request.POST.get(f"phone_{t.id}") or "").strip()
                t.bank_name = (request.POST.get(f"bank_name_{t.id}") or "").strip()
                t.bank_account_no = (request.POST.get(f"bank_account_no_{t.id}") or "").strip()
                t.bank_account_name = (request.POST.get(f"bank_account_name_{t.id}") or "").strip()
                t.is_active = request.POST.get(f"active_{t.id}") == "1"
                t.save()
            for tt in TeachingTutor.objects.all():
                c = (request.POST.get(f"color_tt_{tt.id}") or "").strip()
                if c and c != tt.color:
                    tt.color = c[:20]
                    tt.save(update_fields=["color"])
            new_name = (request.POST.get("new_name") or "").strip()
            if new_name:
                Tutor.objects.get_or_create(name=new_name, defaults={"is_active": True})
        return redirect("/tutor-rates/?saved=1")
    tutors = list(Tutor.objects.order_by("-is_active", "pay_order", "name"))
    colors = {}
    for tt in TeachingTutor.objects.filter(payroll_tutor__isnull=False):
        colors.setdefault(tt.payroll_tutor_id, tt)
    for t in tutors:
        t.teaching = colors.get(t.id)
    return render(request, "core/tutor_rates.html", {"tutors": tutors, "saved": request.GET.get("saved") == "1"})


# ---------------------------------------------------------------- admin pay
@login_required
def admin_pay(request: HttpRequest) -> HttpResponse:
    if not _staff(request):
        return HttpResponse(status=403)
    today = timezone.localdate()
    try:
        y, m = (int(x) for x in (request.GET.get("month") or request.POST.get("month") or "").split("-")[:2])
        month = date(y, m, 1)
    except ValueError:
        month = today.replace(day=1)
    if request.method == "POST":
        action = request.POST.get("action") or "save"
        with transaction.atomic():
            if action == "add_staff":
                tutor = Tutor.objects.filter(id=request.POST.get("tutor_id") or 0).first()
                name = (request.POST.get("name") or "").strip() or (tutor.name if tutor else "")
                if name:
                    AdminStaff.objects.get_or_create(name=name, defaults={"tutor": tutor})
            else:
                for s in AdminStaff.objects.all():
                    if f"present_{s.id}" not in request.POST:
                        continue
                    s.is_active = request.POST.get(f"active_{s.id}") == "1"
                    s.tutor = Tutor.objects.filter(id=request.POST.get(f"tutor_{s.id}") or 0).first()
                    s.save()
                    vals = {f: max(_dec(request.POST.get(f"{f}_{s.id}")), ZERO)
                            for f in ("fixed", "fixed_special", "review", "other")}
                    note = (request.POST.get(f"note_{s.id}") or "").strip()[:255]
                    p = AdminMonthlyPay.objects.filter(staff=s, month=month).first()
                    if p or any(vals.values()) or note:
                        p = p or AdminMonthlyPay(staff=s, month=month)
                        for k, v in vals.items():
                            setattr(p, k, v)
                        p.note = note
                        p.save()
                if request.POST.get("copy_prev") == "1":
                    prev = (month - timedelta(days=1)).replace(day=1)
                    for p in AdminMonthlyPay.objects.filter(month=prev):
                        AdminMonthlyPay.objects.get_or_create(staff=p.staff, month=month, defaults={
                            "fixed": p.fixed, "fixed_special": p.fixed_special, "review": p.review,
                            "other": p.other, "note": p.note})
        return redirect(f"/admin-pay/?month={month:%Y-%m}&saved=1")

    n = saturdays_in_month(month.year, month.month)
    pays = {p.staff_id: p for p in AdminMonthlyPay.objects.filter(month=month)}
    rows = []
    for s in AdminStaff.objects.select_related("tutor").order_by("-is_active", "pay_order", "name"):
        p = pays.get(s.id)
        total = sum((_dec(getattr(p, f, 0)) for f in ("fixed", "fixed_special", "review", "other")), ZERO) if p else ZERO
        rows.append({"s": s, "p": p, "total": total, "week": (total / n).quantize(Decimal("0.01")) if n else ZERO})
    prev = (month - timedelta(days=1)).replace(day=1)
    nxt = (month + timedelta(days=32)).replace(day=1)
    sats = [date(month.year, month.month, d) for d in range(1, monthrange(month.year, month.month)[1] + 1)
            if date(month.year, month.month, d).weekday() == 5]
    return render(request, "core/admin_pay.html", {
        "month": month, "month_label": f"{_TH_MONTHS[month.month]} {month.year + 543}",
        "prev": prev, "next": nxt, "n_weeks": n, "rows": rows,
        "sat_labels": ", ".join(f"{d.day}" for d in sats),
        "tutors": Tutor.objects.filter(is_active=True).order_by("name"),
        "grand_total": sum((r["total"] for r in rows), ZERO),
        "grand_week": sum((r["week"] for r in rows), ZERO),
        "saved": request.GET.get("saved") == "1",
    })


# ---------------------------------------------------------------- weekly report
def _num(v) -> str:
    v = _dec(v)
    return f"{v.normalize():f}" if v == v.to_integral() else f"{v:.2f}".rstrip("0")


def build_week_report(monday: date) -> list[dict]:
    sunday = monday + timedelta(days=6)
    people: dict[str, dict] = {}

    def person(key, name, order):
        return people.setdefault(key, {"key": key, "name": name, "order": order, "days": [],
                                       "admin": [], "teach_total": ZERO, "admin_total": ZERO,
                                       "wht": ZERO, "hours_onsite": ZERO, "hours_online": ZERO,
                                       "bank": ""})

    entries = (TutorPayrollEntry.objects.filter(work_date__range=(monday, sunday))
               .select_related("tutor").order_by("work_date"))
    for e in entries:
        t = e.tutor
        p = person(f"t{t.id}", t.name, t.pay_order)
        p["bank"] = " ".join(x for x in (t.bank_name, t.bank_account_no, t.bank_account_name) if x)
        lines = []
        if _dec(e.teaching_hours):
            lines.append({"label": f"สอน onsite {_num(e.teaching_hours)} ชม. × {_num(e.hourly_rate)}", "amount": _dec(e.teaching_fee)})
        if _dec(e.travel_fee):
            lines.append({"label": "ค่าเดินทาง", "amount": _dec(e.travel_fee)})
        if _dec(e.idle_fee):
            lines.append({"label": "ค่าชม.แหว่ง / อื่นๆ", "amount": _dec(e.idle_fee)})
        if _dec(e.online_teaching_hours):
            lines.append({"label": f"สอนออนไลน์ {_num(e.online_teaching_hours)} ชม. × {_num(e.online_hourly_rate)}", "amount": _dec(e.online_teaching_fee)})
        if not lines:
            continue
        p["days"].append({"date": e.work_date, "label": _d_label(e.work_date), "lines": lines,
                          "total": _dec(e.total_amount), "note": (e.note or "").strip()})
        p["teach_total"] += _dec(e.total_amount)
        p["wht"] += _dec(e.withholding_amount)
        p["hours_onsite"] += _dec(e.teaching_hours)
        p["hours_online"] += _dec(e.online_teaching_hours)

    for r in admin_week_rows(monday):
        s = r["staff"]
        if s.tutor_id:
            p = person(f"t{s.tutor_id}", s.tutor.name, s.tutor.pay_order)
        else:
            p = person(f"a{s.id}", s.name, s.pay_order)
        p["admin"].append(r)
        p["admin_total"] += r["total"]

    out = sorted(people.values(), key=lambda p: (p["order"] or 0, p["name"]))
    for p in out:
        p["gross"] = p["teach_total"] + p["admin_total"]
        p["net"] = p["gross"] - p["wht"]
    return out


@login_required
def weekly_pay_report(request: HttpRequest) -> HttpResponse:
    if not _staff(request):
        return HttpResponse(status=403)
    try:
        d = date.fromisoformat(request.GET.get("week") or "")
    except ValueError:
        d = timezone.localdate()
    monday = week_monday(d)
    sunday = monday + timedelta(days=6)
    people = build_week_report(monday)
    return render(request, "core/weekly_pay_report.html", {
        "monday": monday, "sunday": sunday,
        "range_label": f"{_d_label(monday)} – {_d_label(sunday)} {sunday.year + 543}",
        "prev": monday - timedelta(days=7), "next": monday + timedelta(days=7),
        "people": people,
        "sum_teach": sum((p["teach_total"] for p in people), ZERO),
        "sum_admin": sum((p["admin_total"] for p in people), ZERO),
        "sum_wht": sum((p["wht"] for p in people), ZERO),
        "sum_net": sum((p["net"] for p in people), ZERO),
    })


@require_POST
@login_required
def pay_order_save(request: HttpRequest) -> JsonResponse:
    if not _staff(request):
        return JsonResponse({"ok": False}, status=403)
    try:
        keys = json.loads(request.body.decode("utf-8")).get("keys") or []
    except Exception:
        return JsonResponse({"ok": False}, status=400)
    with transaction.atomic():
        for i, k in enumerate(keys):
            k = str(k)
            n = (i + 1) * 10
            if k.startswith("t") and k[1:].isdigit():
                Tutor.objects.filter(id=int(k[1:])).update(pay_order=n)
            elif k.startswith("a") and k[1:].isdigit():
                AdminStaff.objects.filter(id=int(k[1:])).update(pay_order=n)
    return JsonResponse({"ok": True})
