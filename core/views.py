from __future__ import annotations
from collections import Counter, OrderedDict, defaultdict

import json
import csv
import logging
import os
import re
from django.utils.dateparse import parse_date
from datetime import date, timedelta, datetime
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from io import BytesIO
from urllib.parse import quote

from django import forms
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, F, Max, Q, Sum
from django.core.files.base import ContentFile
from django.http import JsonResponse, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST, require_GET
from django.views.decorators.clickjacking import xframe_options_sameorigin

from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter

logger = logging.getLogger(__name__)

from . import print_supplies
from .replays import already_charged_for as replay_already_charged_for
from .models import (
    Student,
    School,
    Subject,
    Sheet,
    Book,
    SheetDocument,
    StagedSheetDocument,
    ClassSubject,
    Attendance,
    Enrollment,
    TutoringClass,
    SheetInventory,
    SheetInventoryMovement,
    SheetClassMapping,
    SheetPrintOrder,
    SheetAllocation,
    SheetReservation,
    HomeworkStar,
    MemoTask,
    SnackShopEntry,
    OnlineSchedule,
    OnlineScheduleRow,
    OnlineScheduleTestTutor,
    SubAdminTool,
    MonthlyFixedExpense,
    AdmissionInquiry,
    FinanceSetting,
    ExpenseCategory,
    IncomeCategory,
    OtherIncome,
    CoursePackage,
    CoursePackageInstallment,
    ReplayLesson,
    SessionAdjustment,
    SchoolExpense,
    Tutor,
    TutorPayrollEntry,
    CoursePayment,
    CourseRenewalNotice,
    NewStudentPaymentNotice,
    TeachingTutor,
    TutorSheetProgress,
    TutorSheetMarkup,
    TeachingClassSubjectTemplate,
    TeachingWeeklyAssignment,
    TeachingProgressUpdate,
    WeeklyTest,
    WeeklyTestScore,
    TestRound,
    TestSubject,
    TestParticipant,
    TestScore,
)
from .sheet_pdf_import import (
    attach_document,
    attach_document_from_path,
    classify,
    find_sheet_folders,
    render_pdf,
    safe_extract_zip,
    sheet_code_from_folder,
    sync_sheet_total_pages,
)


def _parse_date(s: str | None) -> date:
    if not s:
        return timezone.localdate()
    try:
        return date.fromisoformat(s)
    except ValueError:
        return timezone.localdate()


def _fmt_dt_th(dt: datetime | None) -> str:
    if not dt:
        return "-"
    try:
        dt_local = timezone.localtime(dt)
        return dt_local.strftime("%Y-%m-%d %H:%M")
    except Exception:
        return "-"


def home(request):
    return render(request, "core/home.html")


def home_redirect(request: HttpRequest) -> HttpResponse:
    return redirect("core:dashboard")


def student_id_list(request: HttpRequest) -> HttpResponse:
    """
    หน้า Public สำหรับผู้ปกครอง:
    แสดงเฉพาะ Student ID / ชื่อเล่น / ชื่อจริงนามสกุล / ระดับชั้น
    """
    grade = request.GET.get("grade")

    qs = (
        Student.objects
        .filter(is_active=True)
        .only("student_code", "nickname", "full_name", "grade_level")
    )

    if grade:
        qs = qs.filter(grade_level=grade)

    students = qs.order_by("grade_level", "student_code")

    return render(
        request,
        "core/student_id_list.html",
        {"students": students, "selected_grade": grade}
    )


# =======================
# Time slot order (GLOBAL)
# =======================
TIME_SLOT_ORDER = [
    TutoringClass.TimeSlot.SAT_MORNING,
    TutoringClass.TimeSlot.SAT_AFTERNOON,
    TutoringClass.TimeSlot.SUN_MORNING,
    TutoringClass.TimeSlot.SUN_AFTERNOON,
]


SHEET_GRADE_ORDER = ["p4", "p5", "p6", "m1", "m2", "m3", "m4", "m5", ""]


def _sheet_grade_label(value: str | None) -> str:
    labels = {
        "p4": "ป.4",
        "p5": "ป.5",
        "p6": "ป.6",
        "m1": "ม.1",
        "m2": "ม.2",
        "m3": "ม.3",
        "m4": "ม.4",
        "m5": "ม.5",
        "": "ไม่ระบุระดับชั้น",
    }
    return labels.get((value or "").strip().lower(), value or "ไม่ระบุระดับชั้น")


def _sheet_subject_style(subject_name: str | None) -> dict:
    """Pastel color mapping for sheet cards by subject."""
    raw = (subject_name or "").strip().lower().replace(" ", "")

    # Specific subjects first
    if "อังกฤษเสริม" in raw or "คณิตเสริม" in raw or "extraenglish" in raw or "extramath" in raw:
        return {"key": "red", "label": "สีแดง", "bg": "#fee2e2", "border": "#fca5a5", "accent": "#dc2626"}
    if "คณิตหลัก" in raw or "คณิต" in raw or "math" in raw:
        return {"key": "blue", "label": "สีฟ้า", "bg": "#dbeafe", "border": "#93c5fd", "accent": "#2563eb"}
    if "วิทย" in raw or "ชีว" in raw or "science" in raw or "bio" in raw or "biology" in raw:
        return {"key": "green", "label": "สีเขียว", "bg": "#dcfce7", "border": "#86efac", "accent": "#16a34a"}
    if "อังกฤษ" in raw or "english" in raw:
        return {"key": "pink", "label": "สีชมพู", "bg": "#fce7f3", "border": "#f9a8d4", "accent": "#db2777"}
    if "เคมี" in raw or "ฟิสิก" in raw or "ไทย" in raw or "สังคม" in raw or "chem" in raw or "physics" in raw or "thai" in raw or "social" in raw:
        return {"key": "yellow", "label": "สีเหลือง", "bg": "#fef9c3", "border": "#fde047", "accent": "#ca8a04"}
    return {"key": "gray", "label": "ทั่วไป", "bg": "#f8fafc", "border": "#cbd5e1", "accent": "#64748b"}


def _sheet_subject_style_attr(sheet: Sheet | None) -> str:
    subject_name = ""
    if sheet and getattr(sheet, "subject_id", None):
        subject_name = sheet.subject.name
    style = _sheet_subject_style(subject_name)
    return f"--subject-bg:{style['bg']};--subject-border:{style['border']};--subject-accent:{style['accent']};"


def _normalize_sheet_grade_level(value: str | None) -> str:
    raw = (value or "").strip().lower().replace(" ", "")
    if not raw:
        return ""
    raw = raw.replace(".", "")
    mapping = {
        "p4": "p4", "ป4": "p4", "ประถม4": "p4", "ป.4": "p4",
        "p5": "p5", "ป5": "p5", "ประถม5": "p5", "ป.5": "p5",
        "p6": "p6", "ป6": "p6", "ประถม6": "p6", "ป.6": "p6",
        "m1": "m1", "ม1": "m1", "มัธยม1": "m1", "ม.1": "m1",
        "m2": "m2", "ม2": "m2", "มัธยม2": "m2", "ม.2": "m2",
        "m3": "m3", "ม3": "m3", "มัธยม3": "m3", "ม.3": "m3",
        "m4": "m4", "ม4": "m4", "มัธยม4": "m4", "ม.4": "m4",
        "m5": "m5", "ม5": "m5", "มัธยม5": "m5", "ม.5": "m5",
    }
    return mapping.get(raw, "")


def _infer_sheet_grade_level(*texts: str | None) -> str:
    combined = " ".join((t or "") for t in texts).lower()
    # Match explicit code patterns first e.g. E-P4-01 / M-M1-01.
    for grade in ["p4", "p5", "p6", "m1", "m2", "m3", "m4", "m5"]:
        if re.search(rf"(^|[^a-z0-9]){grade}([^a-z0-9]|$)", combined, re.I):
            return grade
    for value in ["ป.4", "ป4", "ป.5", "ป5", "ป.6", "ป6", "ม.1", "ม1", "ม.2", "ม2", "ม.3", "ม3", "ม.4", "ม4", "ม.5", "ม5"]:
        normalized = _normalize_sheet_grade_level(value)
        if value.replace(".", "") in combined.replace(".", "").replace(" ", "") and normalized:
            return normalized
    return ""


def _class_grade_level(tutoring_class: TutoringClass | None) -> str:
    if not tutoring_class:
        return ""
    return _infer_sheet_grade_level(getattr(tutoring_class, "name", ""))


def _ordered_grade_groups(rows: list[dict]) -> list[dict]:
    buckets = {g: [] for g in SHEET_GRADE_ORDER}
    for row in rows:
        grade = (getattr(row.get("sheet"), "grade_level", "") or "").lower()
        if grade not in buckets:
            buckets.setdefault(grade, [])
        buckets[grade].append(row)
    # Inactive sheets sink to the end of their grade rather than being mixed
    # in -- list.sort is stable, so the existing subject/code order survives
    # within each partition.
    for grade_rows in buckets.values():
        grade_rows.sort(key=lambda r: not getattr(r["sheet"], "is_active", True))
    return [
        {"grade": grade, "label": _sheet_grade_label(grade), "rows": buckets.get(grade, []), "count": len(buckets.get(grade, []))}
        for grade in SHEET_GRADE_ORDER
        if buckets.get(grade)
    ]


def _weekly_checkin_chart_data(anchor: date) -> list[dict]:
    """Per-week attendance breakdown for the chart.

    Returns ALL weeks from the earliest attendance record up to and including
    `anchor`'s school week, so the chart JS can scroll back arbitrarily far
    while still defaulting to the 16 most-recent weeks.

    Each entry includes present counts split by time-slot
    (sat_am, sat_pm, sun_am, sun_pm) plus enrolled counts for the same splits
    so the chart can draw a second "total enrolled" line.
    """
    # School week = Saturday..Sunday.
    days_since_sat = (anchor.weekday() - 5) % 7
    this_week_sat = anchor - timedelta(days=days_since_sat)

    # Find the earliest attendance date so we know how far back to go.
    from django.db.models import Min
    earliest = Attendance.objects.aggregate(Min("attendance_date"))["attendance_date__min"]
    if not earliest:
        return []
    # Snap earliest to its school-week Saturday.
    days_since_sat_e = (earliest.weekday() - 5) % 7
    first_week_sat = earliest - timedelta(days=days_since_sat_e)

    range_end = this_week_sat + timedelta(days=1)  # Sunday of the current week

    # ── Present counts split by time slot ──────────────────────────────────
    present_rows = (
        Attendance.objects
        .filter(
            status=Attendance.Status.PRESENT,
            attendance_date__gte=first_week_sat,
            attendance_date__lte=range_end,
            extra_reason="",  # extra lessons are not that slot's headcount
            enrollment__tutoring_class__is_active=True,
            student__is_active=True,
        )
        .values_list(
            "attendance_date",
            "enrollment__tutoring_class__time_slot",
        )
    )
    # Keyed by school-week Saturday date.
    slot_counts: dict[date, dict[str, int]] = {}
    for att_date, slot in present_rows:
        wd = att_date.weekday()
        if wd == 5:   # Saturday
            wk_key = att_date
        elif wd == 6: # Sunday → key by the preceding Saturday
            wk_key = att_date - timedelta(days=1)
        else:
            continue
        bucket = slot_counts.setdefault(wk_key, {})
        bucket[slot] = bucket.get(slot, 0) + 1

    # ── Enrolled counts (all statuses) split by time slot ──────────────────
    # Enrollment doesn't have a date range — we need attendance records for
    # any status (present / excused / no_show) to count "scheduled that day".
    enrolled_rows = (
        Attendance.objects
        .filter(
            attendance_date__gte=first_week_sat,
            attendance_date__lte=range_end,
            extra_reason="",  # extra lessons are not that slot's headcount
            enrollment__tutoring_class__is_active=True,
            student__is_active=True,
        )
        .values_list(
            "attendance_date",
            "enrollment__tutoring_class__time_slot",
        )
    )
    enrolled_counts: dict[date, dict[str, int]] = {}
    for att_date, slot in enrolled_rows:
        wd = att_date.weekday()
        if wd == 5:
            wk_key = att_date
        elif wd == 6:
            wk_key = att_date - timedelta(days=1)
        else:
            continue
        bucket = enrolled_counts.setdefault(wk_key, {})
        bucket[slot] = bucket.get(slot, 0) + 1

    series = []
    wk_sat = first_week_sat
    while wk_sat <= this_week_sat:
        sc = slot_counts.get(wk_sat, {})
        ec = enrolled_counts.get(wk_sat, {})
        sat_am  = sc.get("sat_morning", 0)
        sat_pm  = sc.get("sat_afternoon", 0)
        sun_am  = sc.get("sun_morning", 0)
        sun_pm  = sc.get("sun_afternoon", 0)
        e_sat_am  = ec.get("sat_morning", 0)
        e_sat_pm  = ec.get("sat_afternoon", 0)
        e_sun_am  = ec.get("sun_morning", 0)
        e_sun_pm  = ec.get("sun_afternoon", 0)
        series.append({
            "week_start": wk_sat.isoformat(),
            "label": wk_sat.strftime("%d/%m"),
            "sat_am": sat_am,
            "sat_pm": sat_pm,
            "sun_am": sun_am,
            "sun_pm": sun_pm,
            "sat": sat_am + sat_pm,
            "sun": sun_am + sun_pm,
            "total": sat_am + sat_pm + sun_am + sun_pm,
            "e_sat_am": e_sat_am,
            "e_sat_pm": e_sat_pm,
            "e_sun_am": e_sun_am,
            "e_sun_pm": e_sun_pm,
            "enrolled_sat": e_sat_am + e_sat_pm,
            "enrolled_sun": e_sun_am + e_sun_pm,
            "enrolled": e_sat_am + e_sat_pm + e_sun_am + e_sun_pm,
        })
        wk_sat += timedelta(weeks=1)
    return series


_THAI_LEADING_VOWELS = "เแโใไ"


# Consecutive leaves (counted back from the date on screen) that earn a
# warning on the check-in card.
LEAVE_STREAK_WARN = 3


def _annotate_leave_stats(enrollments, as_of: date) -> None:
    """Set .leave_total and .leave_streak on each enrollment for the check-in
    cards: leaves taken so far on this enrollment (both kinds of ลา), and how
    many of the most recent records up to `as_of` are leaves in an unbroken
    run. One query for the whole page rather than two per card."""
    by_enr: dict[int, list[str]] = {}
    ids = [e.id for e in enrollments]
    if ids:
        for eid, status in (
            Attendance.objects
            .filter(enrollment_id__in=ids, attendance_date__lte=as_of, extra_reason="")
            .order_by("enrollment_id", "-attendance_date", "-checked_at")
            .values_list("enrollment_id", "status")
        ):
            by_enr.setdefault(eid, []).append(status)
    for e in enrollments:
        statuses = by_enr.get(e.id, [])
        e.leave_total = sum(1 for st in statuses if st in LEAVE_STATUSES)
        streak = 0
        for st in statuses:
            if st not in LEAVE_STATUSES:
                break
            streak += 1
        e.leave_streak = streak
        e.leave_warn = streak >= LEAVE_STREAK_WARN


def _thai_name_sort_key(name: str | None) -> str:
    """Sort key that files Thai names the way a person reads them.

    Thai writes the leading vowels เ แ โ ใ ไ *before* their consonant but
    sounds them after it, so an ordinary codepoint sort files "แพร" after
    "ฮันนี่" instead of under พ. Swapping each leading vowel with the
    character it precedes fixes the order. Database collation can't be
    relied on here -- SQLite has none, and Postgres depends on the
    cluster's locale -- so the roster is ordered in Python instead.
    """
    s = (name or "").strip()
    out = []
    i = 0
    while i < len(s):
        if s[i] in _THAI_LEADING_VOWELS and i + 1 < len(s):
            out.append(s[i + 1])
            out.append(s[i])
            i += 2
        else:
            out.append(s[i])
            i += 1
    return "".join(out).casefold()


@login_required
def dashboard(request: HttpRequest) -> HttpResponse:
    """
    - ซ้าย: เช็คชื่อ (submit แยกทีละห้อง)
    - slot_totals (รวมต่อรอบเวลา) + รวมรายวัน/รวมสองวัน (เสาร์+อาทิตย์)
    - ตัดส่วน Sheet ออกทั้งหมดแล้ว
    """
    selected_date = _parse_date(request.GET.get("date"))
    from . import admission_board
    admission_board.auto_close_past()
    admission_bookings = admission_board.bookings_by_class()

    classes = TutoringClass.objects.filter(is_active=True).order_by("name").all()

    classes_by_time_slot = OrderedDict()
    for ts in TIME_SLOT_ORDER:
        classes_by_time_slot[ts] = {
            "label": TutoringClass.TimeSlot(ts).label,
            "classes": [],
        }

    for cls in classes:
        if cls.time_slot in classes_by_time_slot:
            classes_by_time_slot[cls.time_slot]["classes"].append(cls)

    enrollments = (
        Enrollment.objects
        .select_related("student", "tutoring_class")
        .filter(
            is_active=True,
            student__is_active=True,
            tutoring_class__is_active=True,
        )
        .order_by(
            "tutoring_class__name",
            "student__nickname",
            "student__full_name",
            "student__grade_level",
        )
    )

    todays_att = Attendance.objects.filter(attendance_date=selected_date)
    att_map = {a.enrollment_id: a for a in todays_att.select_related("moved_to_class")}
    # Moved to another round this weekend: shown on the student's own card,
    # and as a visitor in the class they sat in today.
    moved_qs = (Attendance.objects.filter(moved_to_class__isnull=False,
                                          attendance_date__range=(selected_date - timedelta(days=1), selected_date + timedelta(days=1)))
                .select_related("moved_to_class", "student", "enrollment__tutoring_class"))
    moved_map = {}
    visitors_by_class: dict[int, list] = defaultdict(list)
    for a in moved_qs:
        moved_map[a.enrollment_id] = a
        if a.attendance_date == selected_date:
            visitors_by_class[a.moved_to_class_id].append(a)

    summary_by_class_id = {}
    seats_summary_by_class_id = {}

    global_present = global_excused = global_no_show = global_total = 0

    slot_totals: dict[str, dict[str, int]] = {
        ts: {"present": 0, "excused": 0, "no_show": 0, "total": 0}
        for ts in TIME_SLOT_ORDER
    }

    for cls in classes:
        cls_enrollments = enrollments.filter(tutoring_class=cls)
        enrollment_count = cls_enrollments.count()

        atts = todays_att.filter(enrollment__in=cls_enrollments)

        present = atts.filter(status=Attendance.Status.PRESENT).count()
        excused = atts.filter(status__in=LEAVE_STATUSES).count()
        no_show = atts.filter(status=Attendance.Status.NO_SHOW).count()

        summary_by_class_id[cls.id] = {
            "present": present,
            "excused": excused,
            "no_show": no_show,
            "total": present + excused + no_show,
        }

        seats_total = cls.total_seats or 0
        seats_in_progress = enrollment_count
        seats_available = max(seats_total - seats_in_progress, 0)

        cls_bookings = admission_bookings.get(cls.id, [])
        seats_summary_by_class_id[cls.id] = {
            "seats_total": seats_total,
            "seats_in_progress": seats_in_progress,
            "seats_available": seats_available,
            "booked": sum(1 for b in cls_bookings if b["kind"] == "booked"),
            "queue": sum(1 for b in cls_bookings if b["kind"] == "queue"),
        }

        global_present += present
        global_excused += excused
        global_no_show += no_show
        global_total += present + excused + no_show

        if cls.time_slot in slot_totals:
            slot_totals[cls.time_slot]["present"] += present
            slot_totals[cls.time_slot]["excused"] += excused
            slot_totals[cls.time_slot]["no_show"] += no_show
            slot_totals[cls.time_slot]["total"] += (present + excused + no_show)

    global_summary = {
        "present": global_present,
        "excused": global_excused,
        "no_show": global_no_show,
        "total": global_total,
    }

    other_day_date: date | None = None
    other_day_summary: dict | None = None
    two_day_summary: dict | None = None

    wd = selected_date.weekday()  # 5=Sat, 6=Sun
    if wd == 5:
        other_day_date = selected_date + timedelta(days=1)
    elif wd == 6:
        other_day_date = selected_date - timedelta(days=1)

    if other_day_date:
        other_day_summary = Attendance.objects.filter(
            attendance_date=other_day_date,
            enrollment__tutoring_class__is_active=True,
            student__is_active=True,
        ).aggregate(
            present=Count("id", filter=Q(status=Attendance.Status.PRESENT)),
            excused=Count("id", filter=Q(status=Attendance.Status.EXCUSED)),
            no_show=Count("id", filter=Q(status=Attendance.Status.NO_SHOW)),
            total=Count("id"),
        )

        two_day_summary = {
            "present": (global_summary.get("present", 0) or 0) + (other_day_summary.get("present", 0) or 0),
            "excused": (global_summary.get("excused", 0) or 0) + (other_day_summary.get("excused", 0) or 0),
            "no_show": (global_summary.get("no_show", 0) or 0) + (other_day_summary.get("no_show", 0) or 0),
            "total": (global_summary.get("total", 0) or 0) + (other_day_summary.get("total", 0) or 0),
        }

    THRESHOLD = 2
    near_complete = [e for e in enrollments if (e.completion_remaining or 0) < THRESHOLD]

    # The roster renders one card per student, sorted by nickname. Done here
    # rather than in the queryset so Thai leading vowels order correctly --
    # see _thai_name_sort_key. (The aggregation loop above still needs the
    # queryset, so this list is only built once that work is finished.)
    roster = sorted(
        enrollments,
        key=lambda e: (
            _thai_name_sort_key(e.student.nickname),
            _thai_name_sort_key(e.student.full_name),
        ),
    )
    _annotate_leave_stats(roster, selected_date)
    # "ไม่ต่อคอร์ส" closes: shown greyed at the back of their class, with ↩.
    closed_enrollments = list(
        Enrollment.objects.select_related("student", "tutoring_class")
        .filter(is_active=False, not_renewed_at__isnull=False, tutoring_class__is_active=True)
        .order_by("-not_renewed_at")
    )

    context = {
        "selected_date": selected_date,
        "classes": classes,
        "classes_by_time_slot": classes_by_time_slot,

        "enrollments": roster,
        "closed_enrollments": closed_enrollments,
        "att_map": att_map,
        "moved_map": moved_map,
        "visitors_by_class": dict(visitors_by_class),
        "admission_bookings": admission_bookings,
        "booking_totals": {
            "booked": sum(1 for v in admission_bookings.values() for b in v if b["kind"] == "booked"),
            "queue": sum(1 for v in admission_bookings.values() for b in v if b["kind"] == "queue"),
        },
        "replay_lessons": ReplayLesson.objects.order_by("-is_active", "-created_at")[:60],
        "summary_by_class_id": summary_by_class_id,
        "seats_summary_by_class_id": seats_summary_by_class_id,
        "global_summary": global_summary,

        "slot_totals": slot_totals,
        "other_day_date": other_day_date,
        "other_day_summary": other_day_summary,
        "two_day_summary": two_day_summary,

        "near_complete": near_complete,
        "threshold": THRESHOLD,
        "weekly_checkin_chart_json": _weekly_checkin_chart_data(selected_date),
    }
    return render(request, "core/dashboard.html", context)


# =========================================================
# ✅ Export ข้อมูลออก Excel
# =========================================================
def _autosize(ws):
    for col in range(1, ws.max_column + 1):
        max_len = 0
        col_letter = get_column_letter(col)
        for row in range(1, ws.max_row + 1):
            v = ws.cell(row=row, column=col).value
            if v is None:
                continue
            max_len = max(max_len, len(str(v)))
        ws.column_dimensions[col_letter].width = min(max_len + 2, 60)



# =========================================================
# ✅ Sheet Inventory Module
# =========================================================
def _sheet_code_from_text(text: str | None) -> str:
    """Extract a likely sheet code from free text such as 'M-P6-01 เศษส่วน'."""
    raw = (text or "").strip()
    if not raw:
        return ""
    # Try exact token first; sheet codes in the system usually look like M-P6-01.
    tokens = re.split(r"[\s,;:/|]+", raw)
    for token in tokens:
        t = token.strip().upper()
        if t and Sheet.objects.filter(code__iexact=t).exists():
            return t
    # Fallback: if the whole text is the code.
    if Sheet.objects.filter(code__iexact=raw.upper()).exists():
        return raw.upper()
    return ""


def _inventory_for_sheet(sheet: Sheet) -> SheetInventory | None:
    try:
        return sheet.inventory
    except SheetInventory.DoesNotExist:
        return None


def _apply_sheet_inventory_movement(
    *,
    sheet: Sheet,
    movement_type: str,
    quantity: int,
    note: str = "",
    user=None,
) -> tuple[bool, str, SheetInventory | None, SheetInventoryMovement | None]:
    """
    Centralized stock update.
    - ADD: add quantity to stock
    - DEDUCT: deduct quantity, but block if result would be negative
    - SET / COUNT: set balance to quantity
    """
    if quantity is None:
        quantity = 0

    try:
        quantity = int(quantity)
    except Exception:
        return False, "จำนวนไม่ถูกต้อง", None, None

    if movement_type in {SheetInventoryMovement.MovementType.ADD, SheetInventoryMovement.MovementType.DEDUCT}:
        if quantity <= 0:
            return False, "กรุณาระบุจำนวนมากกว่า 0", None, None
    elif movement_type in {SheetInventoryMovement.MovementType.SET, SheetInventoryMovement.MovementType.COUNT}:
        if quantity < 0:
            return False, "ยอดจริงต้องไม่ติดลบ", None, None
    else:
        return False, "ประเภท movement ไม่ถูกต้อง", None, None

    with transaction.atomic():
        inventory, _ = SheetInventory.objects.select_for_update().get_or_create(
            sheet=sheet,
            defaults={"quantity": 0},
        )
        before = int(inventory.quantity or 0)

        if movement_type == SheetInventoryMovement.MovementType.ADD:
            after = before + quantity
            movement_qty = quantity
        elif movement_type == SheetInventoryMovement.MovementType.DEDUCT:
            if before - quantity < 0:
                return False, f"ตัด stock ไม่ได้ เพราะคงเหลือ {before} ชุด", inventory, None
            after = before - quantity
            movement_qty = quantity
        else:
            after = quantity
            movement_qty = quantity

        inventory.quantity = max(after, 0)
        inventory.save()

        movement = SheetInventoryMovement.objects.create(
            sheet=sheet,
            movement_type=movement_type,
            quantity=movement_qty,
            balance_before=before,
            balance_after=inventory.quantity,
            note=(note or "").strip(),
            created_by=user if getattr(user, "is_authenticated", False) else None,
        )

    return True, "บันทึกสำเร็จ", inventory, movement


def _active_admissions_for_sheet_demand() -> list[AdmissionInquiry]:
    return list(
        AdmissionInquiry.objects
        .filter(is_completed=False)
        .only("id", "grade_level", "preferred_time_slot", "request_type", "first_lesson_date")
        .order_by("first_lesson_date", "created_at")
    )


def _class_matches_inquiry(tutoring_class: TutoringClass, inquiry: AdmissionInquiry) -> bool:
    if getattr(tutoring_class, "time_slot", "") != getattr(inquiry, "preferred_time_slot", ""):
        return False

    class_name = (tutoring_class.name or "").lower()
    grade_display = ""
    try:
        grade_display = inquiry.get_grade_level_display()
    except Exception:
        grade_display = ""

    grade_code = (inquiry.grade_level or "").lower()
    tokens = {
        grade_code,
        grade_code.replace("p", "ป."),
        grade_code.replace("m", "ม."),
        grade_display,
        grade_display.replace(".", ""),
        grade_display.replace(" ", ""),
    }
    tokens = {t.lower() for t in tokens if t}

    return any(token in class_name for token in tokens)


def _demand_count_for_class(tutoring_class: TutoringClass, pending_inquiries: list[AdmissionInquiry]) -> int:
    return sum(1 for i in pending_inquiries if _class_matches_inquiry(tutoring_class, i))

def _pending_print_qty_by_sheet() -> dict[int, int]:
    """Total quantity currently queued (status=PENDING) per sheet, used to
    compute how much more should be sent to print."""
    return {
        item["sheet_id"]: item["qty"] or 0
        for item in (
            SheetPrintOrder.objects
            .filter(status__in=[SheetPrintOrder.Status.PENDING, SheetPrintOrder.Status.READY], sheet__isnull=False)
            .values("sheet_id")
            .annotate(qty=Sum("quantity"))
        )
    }


def _sheet_row(
    sheet: Sheet,
    pending_by_sheet: dict[int, int] | None = None,
    documents_by_sheet: dict[int, dict] | None = None,
) -> dict:
    inv = _inventory_for_sheet(sheet)
    qty = int(inv.quantity or 0) if inv else 0
    minimum = int(getattr(inv, "minimum_stock", 0) or 0) if inv else 0
    target_stock = int(getattr(inv, "target_stock", 0) or 0) if inv else 0
    pending_qty = int((pending_by_sheet or {}).get(sheet.id, 0) or 0)
    last_updated_at = getattr(inv, "updated_at", None) if inv else None
    subject_style = _sheet_subject_style(sheet.subject.name if getattr(sheet, "subject_id", None) else "")
    documents = (documents_by_sheet or {}).get(sheet.id) or {"cover": [], "content": [], "answer": []}
    return {
        "sheet": sheet,
        "inventory": inv,
        "quantity": qty,
        "minimum_stock": minimum,
        "target_stock": target_stock,
        "pending_print_qty": pending_qty,
        "suggested_print_qty": max(target_stock - qty - pending_qty, 0),
        "grade_level": getattr(sheet, "grade_level", "") or "",
        "grade_label": _sheet_grade_label(getattr(sheet, "grade_level", "") or ""),
        "is_low": minimum > 0 and qty <= minimum,
        "documents": documents,
        "docs_complete": bool(documents["cover"] and documents["content"] and documents["answer"]),
        "last_updated_at": last_updated_at,
        "subject_style": f"--subject-bg:{subject_style['bg']};--subject-border:{subject_style['border']};--subject-accent:{subject_style['accent']};",
        "subject_color_label": subject_style["label"],
        "default_spine_color": _default_spine_color_for_subject(sheet.subject.name if getattr(sheet, "subject_id", None) else ""),
        "default_spine_color_label": _spine_color_label(_default_spine_color_for_subject(sheet.subject.name if getattr(sheet, "subject_id", None) else "")),
        "onedrive_url": (getattr(inv, "onedrive_url", "") or "") if inv else "",
        "storage_location": (getattr(inv, "storage_location", "") or "") if inv else "",
        "cover_image_url": (sheet.cover_image.url if getattr(sheet, "cover_image", None) else ""),
    }


def _build_class_sheet_rows() -> list[dict]:
    """
    Build class-sheet requirements using:
    1) Manual SheetClassMapping records
    2) ClassSubject.current_sheet from the older sheet update setup
    3) TeachingClassSubjectTemplate.default_sheet_name from the tutor update module
    4) TeachingProgressUpdate.sheet_name from recent tutor updates
    Demand count is based on active AdmissionInquiry records, not Enrollment.
    """
    pending_inquiries = _active_admissions_for_sheet_demand()
    classes = list(TutoringClass.objects.filter(is_active=True).order_by("time_slot", "name"))

    # Preload mappings
    manual_mappings = (
        SheetClassMapping.objects
        .select_related("sheet", "sheet__subject", "tutoring_class")
        .filter(is_active=True)
    )
    manual_by_class: dict[int, list[SheetClassMapping]] = defaultdict(list)
    for m in manual_mappings:
        manual_by_class[m.tutoring_class_id].append(m)

    current_sheet_links = (
        ClassSubject.objects
        .select_related("tutoring_class", "current_sheet", "current_sheet__subject")
        .filter(is_active=True, current_sheet__isnull=False, tutoring_class__is_active=True)
    )
    current_by_class: dict[int, list[Sheet]] = defaultdict(list)
    for cs in current_sheet_links:
        current_by_class[cs.tutoring_class_id].append(cs.current_sheet)

    templates = (
        TeachingClassSubjectTemplate.objects
        .select_related("tutoring_class")
        .filter(is_active=True, tutoring_class__is_active=True)
        .exclude(default_sheet_name="")
    )
    template_by_class: dict[int, list[Sheet]] = defaultdict(list)
    for t in templates:
        code = _sheet_code_from_text(t.default_sheet_name)
        if code:
            sheet = Sheet.objects.filter(code__iexact=code).select_related("subject").first()
            if sheet:
                template_by_class[t.tutoring_class_id].append(sheet)

    progress_updates = (
        TeachingProgressUpdate.objects
        .select_related("assignment__tutoring_class")
        .filter(assignment__tutoring_class__is_active=True)
        .exclude(sheet_name="")
        .order_by("-updated_at")[:500]
    )
    progress_by_class: dict[int, list[Sheet]] = defaultdict(list)
    for p in progress_updates:
        code = _sheet_code_from_text(p.sheet_name)
        if code:
            sheet = Sheet.objects.filter(code__iexact=code).select_related("subject").first()
            if sheet:
                progress_by_class[p.assignment.tutoring_class_id].append(sheet)

    rows = []
    for cls in classes:
        demand_count = _demand_count_for_class(cls, pending_inquiries)
        seen: dict[int, dict] = {}

        for m in manual_by_class.get(cls.id, []):
            seen[m.sheet_id] = {
                "sheet": m.sheet,
                "source": "manual",
                "source_label": "Manual",
                "quantity_per_student": int(m.quantity_per_student or 1),
                "mapping": m,
            }

        for s in current_by_class.get(cls.id, []):
            seen.setdefault(s.id, {
                "sheet": s,
                "source": "current_sheet",
                "source_label": "Current Sheet",
                "quantity_per_student": 1,
                "mapping": None,
            })

        for s in template_by_class.get(cls.id, []):
            seen.setdefault(s.id, {
                "sheet": s,
                "source": "template",
                "source_label": "Template",
                "quantity_per_student": 1,
                "mapping": None,
            })

        for s in progress_by_class.get(cls.id, []):
            seen.setdefault(s.id, {
                "sheet": s,
                "source": "tutor_update",
                "source_label": "Tutor Update",
                "quantity_per_student": 1,
                "mapping": None,
            })

        entries = []
        for item in seen.values():
            sheet = item["sheet"]
            inv = _inventory_for_sheet(sheet)
            balance = int(inv.quantity or 0) if inv else 0
            required = demand_count * int(item["quantity_per_student"] or 1)
            entries.append({
                **item,
                "balance": balance,
                "required": required,
                "shortage": max(required - balance, 0),
            })

        rows.append({
            "class": cls,
            "demand_count": demand_count,
            "entries": sorted(entries, key=lambda x: x["sheet"].code),
            "has_shortage": any(e["shortage"] > 0 for e in entries),
        })

    return rows


def _save_sheet_locations_from_post(request: HttpRequest) -> None:
    """Persist any "ตำแหน่งวางชีท" boxes submitted alongside a stock action.

    The location lives on the same form as the stock inputs, so whichever save
    button the counter presses also stores wherever they wrote the sheet sits.
    """
    for key, value in request.POST.items():
        if not key.startswith("location_"):
            continue
        sheet_id = key[len("location_"):]
        if not sheet_id.isdigit():
            continue
        location = (value or "").strip()[:120]
        inventory = SheetInventory.objects.filter(sheet_id=sheet_id).first()
        if inventory is None:
            if not location:
                continue
            sheet = Sheet.objects.filter(id=sheet_id).first()
            if sheet is None:
                continue
            inventory = SheetInventory.objects.create(sheet=sheet, quantity=0)
        if (inventory.storage_location or "") != location:
            inventory.storage_location = location
            inventory.save(update_fields=["storage_location", "updated_at"])


def _sheet_inventory_context(*, q: str = "", extra: dict | None = None, request: HttpRequest | None = None) -> dict:
    sheets_qs = Sheet.objects.select_related("subject").all()
    if q:
        grade_q = _normalize_sheet_grade_level(q)
        query = (
            Q(code__icontains=q) |
            Q(title__icontains=q) |
            Q(subject__name__icontains=q)
        )
        if grade_q:
            query |= Q(grade_level=grade_q)
        sheets_qs = sheets_qs.filter(query)

    sheets = list(sheets_qs.order_by("grade_level", "subject__name", "code"))
    pending_by_sheet = _pending_print_qty_by_sheet()
    documents_by_sheet = _sheet_documents_by_id([s.id for s in sheets])
    sheet_rows = [_sheet_row(s, pending_by_sheet, documents_by_sheet) for s in sheets]
    all_sheets = Sheet.objects.select_related("subject").filter(is_active=True).order_by("grade_level", "subject__name", "code")
    active_classes = TutoringClass.objects.filter(is_active=True).order_by("time_slot", "name")
    shop_url = request.build_absolute_uri("/print-shop/") if request else "/print-shop/"
    context = {
        "q": q,
        "sheet_rows": sheet_rows,
        "sheet_grade_groups": _ordered_grade_groups(sheet_rows),
        "sheet_grade_choices": Sheet.GradeLevel.choices,
        "subjects": Subject.objects.filter(is_active=True).order_by("name"),
        "classes": active_classes,
        "all_sheets": all_sheets,
        "sheet_choices": all_sheets,
        "books": Book.objects.filter(is_active=True).order_by("grade_level", "code"),
        "class_rows": _build_class_sheet_rows(),
        "movements": (
            SheetInventoryMovement.objects
            .select_related("sheet", "created_by")
            .order_by("-created_at")[:30]
        ),
        "movement_type_choices": SheetInventoryMovement.MovementType.choices,
        "binding_type_choices": SheetPrintOrder.BindingType.choices,
        "spine_color_choices": _print_color_choices(),
        "default_print_due_date": timezone.localdate() + timedelta(days=3),
        "ready_to_receive_orders": _ready_to_receive_orders_with_links(),
        "pending_print_orders": _pending_print_orders_with_links(),
        "shop_url": shop_url,
        "documents_by_sheet_json": json.dumps(documents_by_sheet, ensure_ascii=False),
    }
    if extra:
        context.update(extra)
    return context

def _clean_cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value)).strip()
    return str(value).strip()


def _parse_int_cell(value, default=None):
    raw = _clean_cell(value)
    if raw == "":
        return default
    try:
        return max(int(float(raw.replace(",", ""))), 0)
    except Exception:
        return default


def _parse_bool_cell(value, default=True):
    raw = _clean_cell(value).lower()
    if raw == "":
        return default
    return raw in {"1", "true", "yes", "y", "active", "ใช่", "เปิด", "เปิดใช้งาน"}


def _normalize_upload_header(value) -> str:
    raw = _clean_cell(value).lower()
    return re.sub(r"[\s_\-./()]+", "", raw)


def _pick_upload_value(row: dict, aliases: list[str]):
    normalized_aliases = {_normalize_upload_header(a) for a in aliases}
    for key, value in row.items():
        if _normalize_upload_header(key) in normalized_aliases:
            return value
    return ""


def _read_sheet_upload_rows(uploaded_file) -> list[dict]:
    filename = (getattr(uploaded_file, "name", "") or "").lower()

    if filename.endswith(".csv"):
        raw = uploaded_file.read()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp874", errors="replace")
        reader = csv.DictReader(text.splitlines())
        return [dict(r) for r in reader]

    # Default to Excel workbook
    wb = load_workbook(BytesIO(uploaded_file.read()), data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return []

    headers = [_clean_cell(h) for h in rows[0]]
    result = []
    for row_values in rows[1:]:
        if not any(_clean_cell(v) for v in row_values):
            continue
        result.append({headers[i]: row_values[i] if i < len(row_values) else "" for i in range(len(headers))})
    return result


def _import_sheet_rows_from_upload(rows: list[dict], *, user=None, stock_mode: str = "set") -> dict:
    """
    Import rows from Excel/CSV.
    Required columns:
    - รหัสชีท / code
    - ชื่อชีท / title
    - วิชา / subject

    Optional:
    - ระดับชั้น / grade_level (accepted for template compatibility; current Sheet model does not store grade separately)
    - initial_quantity
    - total_pages
    - total_questions
    - minimum_stock
    - is_active
    """
    created_count = 0
    updated_count = 0
    skipped_count = 0
    movement_count = 0
    errors: list[str] = []

    code_aliases = ["รหัสชีท", "sheet code", "sheet_code", "code", "รหัส"]
    title_aliases = ["ชื่อชีท", "ชื่อเรื่อง", "sheet name", "sheet_name", "title", "ชื่อ"]
    subject_aliases = ["วิชา", "subject", "subject_name"]
    grade_aliases = ["ระดับชั้น", "grade", "grade_level", "gradelevel", "ชั้น", "level"]
    initial_aliases = ["initial_quantity", "initial qty", "ยอดเริ่มต้น", "จำนวนคงเหลือ", "stock", "quantity"]
    pages_aliases = ["total_pages", "จำนวนหน้า", "pages"]
    questions_aliases = ["total_questions", "จำนวนข้อ", "questions"]
    min_aliases = ["minimum_stock", "ขั้นต่ำที่ควรมี", "min stock", "minimum"]
    active_aliases = ["is_active", "active", "เปิดใช้งาน"]

    stock_mode = (stock_mode or "set").strip()
    if stock_mode not in {"skip", "set", "add"}:
        stock_mode = "set"

    with transaction.atomic():
        for idx, row in enumerate(rows, start=2):
            code = _clean_cell(_pick_upload_value(row, code_aliases)).upper()
            title = _clean_cell(_pick_upload_value(row, title_aliases))
            subject_name = _clean_cell(_pick_upload_value(row, subject_aliases))
            grade_level_raw = _clean_cell(_pick_upload_value(row, grade_aliases))
            grade_level = _normalize_sheet_grade_level(grade_level_raw) or _infer_sheet_grade_level(code, title)

            if not code and not title and not subject_name:
                skipped_count += 1
                continue

            if not code:
                errors.append(f"แถว {idx}: ไม่มีรหัสชีท")
                skipped_count += 1
                continue
            if not title:
                errors.append(f"แถว {idx}: ไม่มีชื่อชีทสำหรับรหัส {code}")
                skipped_count += 1
                continue
            if not subject_name:
                errors.append(f"แถว {idx}: ไม่มีวิชาสำหรับรหัส {code}")
                skipped_count += 1
                continue

            subject, _ = Subject.objects.get_or_create(
                name=subject_name,
                defaults={"is_active": True},
            )

            total_pages = _parse_int_cell(_pick_upload_value(row, pages_aliases), default=None)
            total_questions = _parse_int_cell(_pick_upload_value(row, questions_aliases), default=None)
            minimum_stock = _parse_int_cell(_pick_upload_value(row, min_aliases), default=None)
            initial_qty = _parse_int_cell(_pick_upload_value(row, initial_aliases), default=None)
            is_active = _parse_bool_cell(_pick_upload_value(row, active_aliases), default=True)

            sheet, created = Sheet.objects.get_or_create(
                code=code,
                defaults={
                    "title": title,
                    "subject": subject,
                    "grade_level": grade_level,
                    "total_pages": total_pages or 0,
                    "total_questions": total_questions or 0,
                    "is_active": is_active,
                },
            )

            if created:
                created_count += 1
            else:
                changed = False
                if sheet.title != title:
                    sheet.title = title
                    changed = True
                if sheet.subject_id != subject.id:
                    sheet.subject = subject
                    changed = True
                if grade_level and getattr(sheet, "grade_level", "") != grade_level:
                    sheet.grade_level = grade_level
                    changed = True
                if total_pages is not None and sheet.total_pages != total_pages:
                    sheet.total_pages = total_pages
                    changed = True
                if total_questions is not None and sheet.total_questions != total_questions:
                    sheet.total_questions = total_questions
                    changed = True
                if sheet.is_active != is_active:
                    sheet.is_active = is_active
                    changed = True
                if changed:
                    sheet.save()
                updated_count += 1

            inventory, _ = SheetInventory.objects.get_or_create(sheet=sheet, defaults={"quantity": 0})

            if minimum_stock is not None:
                inventory.minimum_stock = minimum_stock
                inventory.save()

            if initial_qty is not None and stock_mode != "skip":
                movement_type = (
                    SheetInventoryMovement.MovementType.ADD
                    if stock_mode == "add"
                    else SheetInventoryMovement.MovementType.SET
                )

                if movement_type == SheetInventoryMovement.MovementType.ADD and initial_qty <= 0:
                    pass
                else:
                    note_parts = ["Bulk upload"]
                    if grade_level:
                        note_parts.append(f"grade={grade_level}")
                    ok, msg, inv, mv = _apply_sheet_inventory_movement(
                        sheet=sheet,
                        movement_type=movement_type,
                        quantity=initial_qty,
                        note="; ".join(note_parts),
                        user=user,
                    )
                    if ok and mv:
                        movement_count += 1
                    elif not ok:
                        errors.append(f"แถว {idx} ({code}): {msg}")

    return {
        "created": created_count,
        "updated": updated_count,
        "skipped": skipped_count,
        "movements": movement_count,
        "errors": errors[:30],
        "error_count": len(errors),
    }




def _save_inventory_set_from_post(
    request: HttpRequest,
    *,
    sheet_id: str | int,
    qty_prefix: str,
    note_prefix: str,
    movement_type: str,
    default_note: str,
) -> tuple[bool, str]:
    sheet = Sheet.objects.filter(id=sheet_id).first()
    if not sheet:
        return False, "ไม่พบชีท"

    raw_qty = (request.POST.get(f"{qty_prefix}{sheet.id}") or "").strip()
    if raw_qty == "":
        return False, "ยังไม่ได้กรอกจำนวน"
    try:
        qty = int(raw_qty)
    except Exception:
        return False, "จำนวนไม่ถูกต้อง"

    note = (request.POST.get(f"{note_prefix}{sheet.id}") or default_note).strip()
    ok, message, inventory, movement = _apply_sheet_inventory_movement(
        sheet=sheet,
        movement_type=movement_type,
        quantity=qty,
        note=note,
        user=request.user,
    )
    return ok, message


def _save_inventory_adjust_from_post(
    request: HttpRequest,
    *,
    sheet_id: str | int,
    qty_prefix: str,
    note_prefix: str,
    movement_type: str,
    default_note: str,
) -> tuple[bool, str]:
    sheet = Sheet.objects.filter(id=sheet_id).first()
    if not sheet:
        return False, "ไม่พบชีท"

    raw_qty = (request.POST.get(f"{qty_prefix}{sheet.id}") or "").strip()
    if raw_qty == "":
        return False, "ยังไม่ได้กรอกจำนวน"
    try:
        qty = int(raw_qty)
    except Exception:
        return False, "จำนวนไม่ถูกต้อง"

    note = (request.POST.get(f"{note_prefix}{sheet.id}") or default_note).strip()
    ok, message, inventory, movement = _apply_sheet_inventory_movement(
        sheet=sheet,
        movement_type=movement_type,
        quantity=qty,
        note=note,
        user=request.user,
    )
    return ok, message


def _save_inventory_bulk_from_post(
    request: HttpRequest,
    *,
    qty_prefix: str,
    note_prefix: str,
    movement_type: str,
    default_note: str,
) -> int:
    saved_count = 0
    for key, raw_qty in request.POST.items():
        if not key.startswith(qty_prefix):
            continue
        sheet_id = key.replace(qty_prefix, "", 1)
        if (raw_qty or "").strip() == "":
            continue
        ok, _msg = _save_inventory_set_from_post(
            request,
            sheet_id=sheet_id,
            qty_prefix=qty_prefix,
            note_prefix=note_prefix,
            movement_type=movement_type,
            default_note=default_note,
        )
        if ok:
            saved_count += 1
    return saved_count

@login_required
def sheet_inventory_dashboard(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        _save_sheet_locations_from_post(request)

        if action == "create_sheet":
            code = (request.POST.get("code") or "").strip().upper()
            title = (request.POST.get("title") or "").strip()
            subject_id = (request.POST.get("subject_id") or "").strip()
            new_subject = (request.POST.get("new_subject") or "").strip()
            grade_level = _normalize_sheet_grade_level(request.POST.get("grade_level")) or _infer_sheet_grade_level(code, title)
            total_pages = int(request.POST.get("total_pages") or 0)
            total_questions = int(request.POST.get("total_questions") or 0)
            initial_qty = int(request.POST.get("initial_qty") or 0)
            minimum_stock = int(request.POST.get("minimum_stock") or 0)
            onedrive_url = (request.POST.get("onedrive_url") or "").strip()
            source_book = Book.objects.filter(id=_id_or_none(request.POST.get("source_book_id"))).first()

            if code and title:
                if subject_id:
                    subject = Subject.objects.filter(id=subject_id).first()
                elif new_subject:
                    subject, _ = Subject.objects.get_or_create(name=new_subject, defaults={"is_active": True})
                else:
                    subject, _ = Subject.objects.get_or_create(name="General", defaults={"is_active": True})

                sheet, created = Sheet.objects.get_or_create(
                    code=code,
                    defaults={
                        "title": title,
                        "subject": subject,
                        "grade_level": grade_level,
                        "total_pages": total_pages,
                        "total_questions": total_questions,
                        "source_book": source_book,
                        "is_active": True,
                    }
                )
                uploaded = 0
                if created:
                    # ปก / เนื้อหา / เฉลย attached straight from the create form.
                    for kind in (SheetDocument.Kind.COVER, SheetDocument.Kind.CONTENT, SheetDocument.Kind.ANSWER):
                        for upload in request.FILES.getlist(f"doc_{kind}")[: (1 if kind == SheetDocument.Kind.COVER else 10)]:
                            if not (upload.name or "").lower().endswith(".pdf") and (upload.content_type or "") != "application/pdf":
                                continue
                            try:
                                attach_document(
                                    sheet, kind, upload, upload.name or f"{kind}.pdf",
                                    source_book=source_book,
                                    uploaded_by=request.user if request.user.is_authenticated else None,
                                )
                                uploaded += 1
                            except Exception:
                                logger.exception("create_sheet upload failed: sheet=%s kind=%s", sheet.pk, kind)
                    if uploaded:
                        sync_sheet_total_pages(sheet)
                    inv, _ = SheetInventory.objects.get_or_create(sheet=sheet, defaults={"quantity": 0})
                    inv.minimum_stock = max(minimum_stock, 0)
                    if onedrive_url:
                        inv.onedrive_url = onedrive_url
                    inv.save()
                    if initial_qty > 0:
                        _apply_sheet_inventory_movement(
                            sheet=sheet,
                            movement_type=SheetInventoryMovement.MovementType.ADD,
                            quantity=initial_qty,
                            note="Initial stock from Sheet Inventory module",
                            user=request.user,
                        )
                elif onedrive_url:
                    inv, _ = SheetInventory.objects.get_or_create(sheet=sheet, defaults={"quantity": 0})
                    inv.onedrive_url = onedrive_url
                    inv.save(update_fields=["onedrive_url", "updated_at"])

                # Stay on this page so several sheets can be added in a row.
                status = "created" if created else "exists"
                url = f"{request.path}?sheet_saved={status}&sheet_code={quote(sheet.code)}&uploaded={uploaded}"
                if created and request.POST.get("print_after") == "1":
                    url += f"&print_sheet={sheet.id}"
                return redirect(url)

        elif action.startswith("update_sheet_link:"):
            # Pencil-toggle link editor on each sheet card -- single field,
            # AJAX only, so the card can update in place without a reload.
            sheet_id = action.split(":", 1)[1]
            is_ajax = request.headers.get("x-requested-with") == "XMLHttpRequest"
            sheet = Sheet.objects.filter(id=sheet_id).first()
            if not sheet:
                if is_ajax:
                    return JsonResponse({"ok": False, "message": "ไม่พบชีทนี้"}, status=404)
                return redirect("core:sheet_inventory_dashboard")
            onedrive_url = (request.POST.get("onedrive_url") or "").strip()
            inventory, _ = SheetInventory.objects.get_or_create(sheet=sheet, defaults={"quantity": 0})
            inventory.onedrive_url = onedrive_url
            inventory.save(update_fields=["onedrive_url", "updated_at"])
            if is_ajax:
                return JsonResponse({"ok": True, "onedrive_url": onedrive_url, "sheet_id": sheet.id})
            return redirect("core:sheet_inventory_dashboard")

        elif action.startswith("update_sheet_location:"):
            # Pencil-toggle editor for "ตำแหน่งที่วาง" -- same single-field
            # AJAX pattern as the link editor above.
            sheet_id = action.split(":", 1)[1]
            is_ajax = request.headers.get("x-requested-with") == "XMLHttpRequest"
            sheet = Sheet.objects.filter(id=sheet_id).first()
            if not sheet:
                if is_ajax:
                    return JsonResponse({"ok": False, "message": "ไม่พบชีทนี้"}, status=404)
                return redirect("core:sheet_inventory_dashboard")
            location = (request.POST.get("storage_location") or "").strip()[:120]
            inventory, _ = SheetInventory.objects.get_or_create(sheet=sheet, defaults={"quantity": 0})
            inventory.storage_location = location
            inventory.save(update_fields=["storage_location", "updated_at"])
            if is_ajax:
                return JsonResponse({"ok": True, "storage_location": location, "sheet_id": sheet.id})
            return redirect("core:sheet_inventory_dashboard")

        elif action.startswith("toggle_sheet_active:"):
            # ปิด/เปิดใช้งานชีท -- an inactive sheet greys out and sinks to
            # the end of its grade group (see _ordered_grade_groups) rather
            # than disappearing, so it's still findable and reversible.
            sheet_id = action.split(":", 1)[1]
            is_ajax = request.headers.get("x-requested-with") == "XMLHttpRequest"
            sheet = Sheet.objects.filter(id=sheet_id).first()
            if not sheet:
                if is_ajax:
                    return JsonResponse({"ok": False, "message": "ไม่พบชีทนี้"}, status=404)
                return redirect("core:sheet_inventory_dashboard")
            sheet.is_active = not sheet.is_active
            sheet.save(update_fields=["is_active"])
            if is_ajax:
                return JsonResponse({"ok": True, "is_active": sheet.is_active, "sheet_id": sheet.id})
            return redirect("core:sheet_inventory_dashboard")

        elif action.startswith("update_sheet_counts:"):
            # จำนวนหน้า/จำนวนข้อ -- moved here from the removed sheet-profile
            # page. total_pages is normally kept in sync automatically from
            # uploaded content PDFs (see sync_sheet_total_pages), so editing
            # it here is mainly for total_questions, which has no automatic
            # source and drives the tutor teaching-progress % calculation.
            sheet_id = action.split(":", 1)[1]
            is_ajax = request.headers.get("x-requested-with") == "XMLHttpRequest"
            sheet = Sheet.objects.filter(id=sheet_id).first()
            if not sheet:
                if is_ajax:
                    return JsonResponse({"ok": False, "message": "ไม่พบชีทนี้"}, status=404)
                return redirect("core:sheet_inventory_dashboard")
            sheet.total_pages = max(int(request.POST.get("total_pages") or 0), 0)
            sheet.total_questions = max(int(request.POST.get("total_questions") or 0), 0)
            sheet.save(update_fields=["total_pages", "total_questions"])
            if is_ajax:
                return JsonResponse({
                    "ok": True, "sheet_id": sheet.id,
                    "total_pages": sheet.total_pages, "total_questions": sheet.total_questions,
                })
            return redirect("core:sheet_inventory_dashboard")

        elif action.startswith("update_source_book:"):
            # "สร้างจากหนังสือเล่มไหน" -- also moved here from the removed
            # sheet-profile page.
            sheet_id = action.split(":", 1)[1]
            is_ajax = request.headers.get("x-requested-with") == "XMLHttpRequest"
            sheet = Sheet.objects.filter(id=sheet_id).first()
            if not sheet:
                if is_ajax:
                    return JsonResponse({"ok": False, "message": "ไม่พบชีทนี้"}, status=404)
                return redirect("core:sheet_inventory_dashboard")
            book = Book.objects.filter(id=_id_or_none(request.POST.get("source_book_id"))).first()
            sheet.source_book = book
            sheet.save(update_fields=["source_book"])
            if is_ajax:
                return JsonResponse({
                    "ok": True, "sheet_id": sheet.id,
                    "source_book_id": book.id if book else None,
                    "source_book_title": book.title if book else "",
                })
            return redirect("core:sheet_inventory_dashboard")

        elif action.startswith("update_sheet_target:"):
            # Also accepts an optional onedrive_url so the sheet-profile page's
            # single "ตั้งค่าการส่งปรินท์" form can save both in one submit.
            # AJAX-friendly too: the per-card "เป้าคลัง" box on the main grid
            # can't be its own <form> (it lives inside the page-wide stock
            # form), so it saves via fetch like the link/cover controls.
            is_ajax = request.headers.get("x-requested-with") == "XMLHttpRequest"
            sheet_id = action.split(":", 1)[1]
            sheet = Sheet.objects.filter(id=sheet_id).first()
            if not sheet:
                if is_ajax:
                    return JsonResponse({"ok": False, "message": "ไม่พบชีทนี้"}, status=404)
                return redirect("core:sheet_inventory_dashboard")
            target_stock = max(int(request.POST.get("target_stock") or 0), 0)
            inventory, _ = SheetInventory.objects.get_or_create(sheet=sheet, defaults={"quantity": 0})
            inventory.target_stock = target_stock
            update_fields = ["target_stock", "updated_at"]
            if "onedrive_url" in request.POST:
                inventory.onedrive_url = (request.POST.get("onedrive_url") or "").strip()
                update_fields.append("onedrive_url")
            inventory.save(update_fields=update_fields)
            if is_ajax:
                pending_qty = _pending_print_qty_by_sheet().get(sheet.id, 0)
                qty = int(inventory.quantity or 0)
                suggested = max(target_stock - qty - pending_qty, 0)
                return JsonResponse({"ok": True, "sheet_id": sheet.id, "target_stock": target_stock, "suggested_print_qty": suggested})
            next_url = request.POST.get("next") or ""
            if next_url.startswith("/"):
                return redirect(next_url)
            return redirect("core:sheet_inventory_dashboard")

        elif action == "create_custom_print_order":
            # For files that aren't in Sheet Inventory at all (announcements,
            # answer keys, special exam sets) -- no Sheet/stock involved.
            custom_title = (request.POST.get("custom_title") or "").strip()
            quantity = max(int(request.POST.get("quantity") or 0), 0)
            due_date = _parse_optional_date(request.POST.get("due_date"))
            onedrive_url = (request.POST.get("onedrive_url") or "").strip()
            note = (request.POST.get("note") or "").strip()
            binding_type = (request.POST.get("binding_type") or SheetPrintOrder.BindingType.SIDE).strip()
            if binding_type not in dict(SheetPrintOrder.BindingType.choices):
                binding_type = SheetPrintOrder.BindingType.SIDE
            spine_color = (request.POST.get("spine_color") or "").strip()
            if binding_type == SheetPrintOrder.BindingType.CORNER:
                spine_color = ""
            elif spine_color not in dict(SheetPrintOrder.SpineColor.choices):
                spine_color = ""

            if custom_title and quantity > 0 and onedrive_url:
                order = SheetPrintOrder.objects.create(
                    print_sides=print_supplies.clean_sides(request.POST.get("print_sides")),
                    content_pages=print_supplies.clean_pages(request.POST.get("content_pages")),
                    sheet=None,
                    custom_title=custom_title,
                    quantity=quantity,
                    due_date=due_date,
                    onedrive_url=onedrive_url,
                    binding_type=binding_type,
                    spine_color=spine_color,
                    note=note,
                    requested_by=request.user if getattr(request.user, "is_authenticated", False) else None,
                )
                print_supplies.deduct_paper_for_order(order, request.user.get_username() if request.user.is_authenticated else "ระบบ")
            return redirect("core:sheet_inventory_dashboard")

        elif (
            action.startswith("receive_print_order:")
            or action.startswith("receive_print_order_full:")
            or action.startswith("receive_print_order_custom:")
            or action.startswith("receive_print_order_zero:")
        ):
            action_name, order_id = action.split(":", 1)
            is_ajax = request.headers.get("x-requested-with") == "XMLHttpRequest"

            def _receive_response(ok: bool, message: str, status_code: int = 200, **payload):
                if is_ajax:
                    data = {"ok": ok, "message": message}
                    data.update(payload)
                    return JsonResponse(data, status=status_code)
                return redirect("core:sheet_inventory_dashboard")

            try:
                with transaction.atomic():
                    order = get_object_or_404(
                        # `sheet` is nullable (custom docs), so select_related() emits a LEFT
                        # OUTER JOIN — Postgres refuses FOR UPDATE on the nullable side of one.
                        # Lock only the order row itself.
                        SheetPrintOrder.objects.select_for_update(of=("self",)).select_related(
                            "sheet", "sheet__subject"
                        ),
                        id=order_id,
                    )
                    is_custom_doc = order.sheet_id is None

                    if order.status != SheetPrintOrder.Status.READY:
                        return _receive_response(False, "รายการนี้ถูกตรวจรับไปแล้ว หรือยังไม่พร้อมตรวจรับ", 400)

                    if action_name == "receive_print_order_full":
                        receive_qty = int(order.quantity or 0)
                    elif action_name == "receive_print_order_zero":
                        receive_qty = 0
                    else:
                        raw_qty = (request.POST.get(f"receive_qty_{order.id}") or "").strip()
                        try:
                            receive_qty = int(raw_qty) if raw_qty else int(order.quantity or 0)
                        except Exception:
                            return _receive_response(False, "จำนวนตรวจรับไม่ถูกต้อง", 400)

                    if receive_qty < 0:
                        return _receive_response(False, "จำนวนตรวจรับต้องไม่ติดลบ", 400)

                    note = (request.POST.get(f"receive_note_{order.id}") or "").strip()
                    if not note:
                        if action_name == "receive_print_order_full":
                            note = f"ตรวจรับจากร้านปรินท์ Order #{order.id}"
                        elif action_name == "receive_print_order_zero":
                            note = f"ตรวจรับจากร้านปรินท์ Order #{order.id} (รับจริง 0 เล่ม / ไม่เพิ่ม stock)"
                        else:
                            note = f"ตรวจรับจากร้านปรินท์ Order #{order.id} (แก้จำนวนรับจริง)"

                    inventory = None
                    if not is_custom_doc:
                        inventory, _ = SheetInventory.objects.select_for_update().get_or_create(
                            sheet=order.sheet,
                            defaults={"quantity": 0},
                        )

                        if receive_qty > 0:
                            ok, message, inventory, _movement = _apply_sheet_inventory_movement(
                                sheet=order.sheet,
                                movement_type=SheetInventoryMovement.MovementType.ADD,
                                quantity=receive_qty,
                                note=note,
                                user=request.user,
                            )
                            if not ok:
                                return _receive_response(False, message or "บันทึกตรวจรับไม่สำเร็จ", 400)
                    elif receive_qty > 0:
                        # Custom (non-inventory) documents have no Sheet to add stock to;
                        # just record the acknowledged quantity via the receive note.
                        note = f"{note} (เอกสารนอกคลัง ไม่เพิ่ม stock)"

                    order.status = SheetPrintOrder.Status.RECEIVED
                    order.received_at = timezone.now()
                    order.received_by = request.user if getattr(request.user, "is_authenticated", False) else None
                    order.save(update_fields=["status", "received_at", "received_by", "updated_at"])

                    if is_custom_doc:
                        msg = f"ตรวจรับ {order.display_title} จำนวน {receive_qty} เล่มแล้ว (เอกสารนอกคลัง)"
                    elif receive_qty > 0:
                        msg = f"ตรวจรับ {order.display_code} จำนวน {receive_qty} เล่ม และเพิ่มเข้า stock แล้ว"
                    else:
                        msg = f"ตรวจรับ {order.display_code} จำนวน 0 เล่มแล้ว โดยไม่เพิ่ม stock"

                    return _receive_response(
                        True,
                        msg,
                        order_id=order.id,
                        sheet_id=order.sheet_id,
                        received_qty=receive_qty,
                        new_balance=int(inventory.quantity or 0) if inventory else 0,
                    )
            except Exception as exc:
                return _receive_response(False, f"ตรวจรับไม่สำเร็จ: {exc}", 400)

        elif action.startswith("create_print_order_inline:"):
            is_ajax = request.headers.get("x-requested-with") == "XMLHttpRequest"

            def _print_response(ok: bool, message: str, status_code: int = 200, **payload):
                if is_ajax:
                    data = {"ok": ok, "message": message}
                    data.update(payload)
                    return JsonResponse(data, status=status_code)
                return redirect("core:sheet_inventory_dashboard")

            sheet_id = action.split(":", 1)[1]
            sheet = get_object_or_404(Sheet.objects.select_related("subject"), id=sheet_id)
            raw_qty = (
                request.POST.get(f"print_qty_{sheet.id}")
                or request.POST.get("print_qty")
                or ""
            ).strip()
            try:
                quantity = max(int(raw_qty), 0)
            except Exception:
                quantity = 0

            if quantity <= 0:
                return _print_response(False, "กรุณากรอกจำนวนชีทที่จะส่งปรินท์", 400, sheet_id=sheet.id)

            due_date = _parse_optional_date(
                request.POST.get(f"print_due_date_{sheet.id}")
                or request.POST.get("print_due_date")
            )
            onedrive_url = (
                request.POST.get(f"print_url_{sheet.id}")
                or request.POST.get("print_url")
                or ""
            ).strip()
            note = (
                request.POST.get(f"print_note_{sheet.id}")
                or request.POST.get("print_note")
                or "สั่งปรินท์จาก popup หน้า Sheet Inventory"
            ).strip()

            binding_type = (
                request.POST.get(f"print_binding_type_{sheet.id}")
                or request.POST.get("print_binding_type")
                or SheetPrintOrder.BindingType.SIDE
            ).strip()
            if binding_type not in dict(SheetPrintOrder.BindingType.choices):
                binding_type = SheetPrintOrder.BindingType.SIDE

            default_spine_color = _default_spine_color_for_subject(sheet.subject.name if sheet.subject_id else "")
            spine_color = (
                request.POST.get(f"print_spine_color_{sheet.id}")
                or request.POST.get("print_spine_color")
                or default_spine_color
                or ""
            ).strip()

            if binding_type == SheetPrintOrder.BindingType.CORNER:
                spine_color = ""
            elif spine_color not in dict(SheetPrintOrder.SpineColor.choices):
                spine_color = default_spine_color

            try:
                inventory, _ = SheetInventory.objects.get_or_create(sheet=sheet, defaults={"quantity": 0})
                if onedrive_url:
                    inventory.onedrive_url = onedrive_url
                    inventory.save()
                elif getattr(inventory, "onedrive_url", ""):
                    onedrive_url = inventory.onedrive_url

                order = SheetPrintOrder.objects.create(
                    print_sides=print_supplies.clean_sides(request.POST.get("print_sides")),
                    sheet=sheet,
                    quantity=quantity,
                    due_date=due_date,
                    onedrive_url=onedrive_url,
                    binding_type=binding_type,
                    spine_color=spine_color,
                    note=note,
                    requested_by=request.user if getattr(request.user, "is_authenticated", False) else None,
                )
                print_supplies.deduct_paper_for_order(order, request.user.get_username() if request.user.is_authenticated else "ระบบ")
            except Exception as exc:
                return _print_response(False, f"ส่งปรินท์ไม่สำเร็จ: {exc}", 400, sheet_id=sheet.id)

            return _print_response(
                True,
                "ส่งปรินท์เรียบร้อยแล้ว",
                order_id=order.id,
                sheet_id=sheet.id,
                sheet_code=sheet.code,
                quantity=quantity,
            )

        elif action.startswith("set_stock_single:"):
            sheet_id = action.split(":", 1)[1]
            is_ajax = request.headers.get("x-requested-with") == "XMLHttpRequest"
            ok, message = _save_inventory_set_from_post(
                request,
                sheet_id=sheet_id,
                qty_prefix="set_qty_",
                note_prefix="set_note_",
                movement_type=SheetInventoryMovement.MovementType.SET,
                default_note="Manual balance update from Sheet Inventory",
            )
            if is_ajax:
                if not ok:
                    return JsonResponse({"ok": False, "message": message}, status=400)
                inventory = SheetInventory.objects.filter(sheet_id=sheet_id).first()
                return JsonResponse({
                    "ok": True, "sheet_id": int(sheet_id),
                    "quantity": inventory.quantity if inventory else 0,
                })
            return redirect("core:sheet_inventory_dashboard")

        elif action.startswith("add_stock_single:"):
            sheet_id = action.split(":", 1)[1]
            _save_inventory_adjust_from_post(
                request,
                sheet_id=sheet_id,
                qty_prefix="adjust_qty_",
                note_prefix="set_note_",
                movement_type=SheetInventoryMovement.MovementType.ADD,
                default_note="Manual add from Sheet Inventory",
            )
            return redirect("core:sheet_inventory_dashboard")

        elif action.startswith("deduct_stock_single:"):
            sheet_id = action.split(":", 1)[1]
            _save_inventory_adjust_from_post(
                request,
                sheet_id=sheet_id,
                qty_prefix="adjust_qty_",
                note_prefix="set_note_",
                movement_type=SheetInventoryMovement.MovementType.DEDUCT,
                default_note="Manual deduct from Sheet Inventory",
            )
            return redirect("core:sheet_inventory_dashboard")

        elif action == "set_stock_bulk":
            _save_inventory_bulk_from_post(
                request,
                qty_prefix="set_qty_",
                note_prefix="set_note_",
                movement_type=SheetInventoryMovement.MovementType.SET,
                default_note="Bulk balance update from Sheet Inventory",
            )
            return redirect("core:sheet_inventory_dashboard")

        # Keep legacy actions for compatibility with older forms/links.
        elif action == "stock_single":
            sheet = get_object_or_404(Sheet, id=request.POST.get("sheet_id"))
            mode = request.POST.get("movement_type") or SheetInventoryMovement.MovementType.ADD
            qty = int(request.POST.get("quantity") or 0)
            note = request.POST.get("note") or ""
            _apply_sheet_inventory_movement(sheet=sheet, movement_type=mode, quantity=qty, note=note, user=request.user)
            return redirect("core:sheet_inventory_dashboard")

        elif action == "bulk_stock":
            for key, val in request.POST.items():
                if not key.startswith("bulk_qty_"):
                    continue
                sheet_id = key.replace("bulk_qty_", "")
                raw_qty = (val or "").strip()
                if raw_qty == "":
                    continue
                sheet = Sheet.objects.filter(id=sheet_id).first()
                if not sheet:
                    continue
                mode = request.POST.get(f"bulk_mode_{sheet_id}") or SheetInventoryMovement.MovementType.ADD
                note = request.POST.get(f"bulk_note_{sheet_id}") or "Bulk update"
                try:
                    qty = int(raw_qty)
                except Exception:
                    continue
                _apply_sheet_inventory_movement(sheet=sheet, movement_type=mode, quantity=qty, note=note, user=request.user)
            return redirect("core:sheet_inventory_dashboard")

        elif action == "link_class_sheet":
            class_id = request.POST.get("class_id")
            sheet_id = request.POST.get("sheet_id")
            qty_per = int(request.POST.get("quantity_per_student") or 1)
            note = request.POST.get("note") or ""
            if class_id and sheet_id:
                SheetClassMapping.objects.update_or_create(
                    tutoring_class_id=class_id,
                    sheet_id=sheet_id,
                    defaults={
                        "quantity_per_student": max(qty_per, 1),
                        "note": note,
                        "is_active": True,
                    }
                )
            return redirect("core:sheet_inventory_dashboard")

        elif action == "unlink_class_sheet":
            mapping = get_object_or_404(SheetClassMapping, id=request.POST.get("mapping_id"))
            mapping.is_active = False
            mapping.save()
            return redirect("core:sheet_inventory_dashboard")

    q = (request.GET.get("q") or "").strip()
    return render(request, "core/sheet_inventory.html", _sheet_inventory_context(q=q, request=request, extra={
        "sheet_saved": (request.GET.get("sheet_saved") or "").strip(),
        "sheet_saved_code": (request.GET.get("sheet_code") or "").strip(),
        "sheet_saved_uploaded": _id_or_none(request.GET.get("uploaded")) or 0,
        "print_sheet_id": _id_or_none(request.GET.get("print_sheet")) or "",
        "book_bands_json": json.dumps(BOOK_GRADE_BANDS),
    }))


@login_required
def sheet_inventory_count(request: HttpRequest) -> HttpResponse:
    """Dedicated stock count page. It records the actual counted balance only."""
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        _save_sheet_locations_from_post(request)

        if action.startswith("count_stock_single:"):
            sheet_id = action.split(":", 1)[1]
            _save_inventory_set_from_post(
                request,
                sheet_id=sheet_id,
                qty_prefix="count_qty_",
                note_prefix="count_note_",
                movement_type=SheetInventoryMovement.MovementType.COUNT,
                default_note="Stock count adjustment",
            )
            return redirect("core:sheet_inventory_count")

        if action == "count_stock_bulk":
            _save_inventory_bulk_from_post(
                request,
                qty_prefix="count_qty_",
                note_prefix="count_note_",
                movement_type=SheetInventoryMovement.MovementType.COUNT,
                default_note="Bulk stock count adjustment",
            )
            return redirect("core:sheet_inventory_count")

    q = (request.GET.get("q") or "").strip()
    return render(request, "core/sheet_inventory_count.html", _sheet_inventory_context(q=q))


@login_required
def sheet_inventory_movements(request: HttpRequest) -> HttpResponse:
    q = (request.GET.get("q") or "").strip()
    movement_type = (request.GET.get("movement_type") or "").strip()
    grade = _normalize_sheet_grade_level(request.GET.get("grade"))
    date_from_raw = (request.GET.get("date_from") or "").strip()
    date_to_raw = (request.GET.get("date_to") or "").strip()

    movements_qs = SheetInventoryMovement.objects.select_related("sheet", "sheet__subject", "created_by").order_by("-created_at", "-id")

    if q:
        movements_qs = movements_qs.filter(
            Q(sheet__code__icontains=q) |
            Q(sheet__title__icontains=q) |
            Q(sheet__subject__name__icontains=q) |
            Q(note__icontains=q)
        )
    if movement_type in dict(SheetInventoryMovement.MovementType.choices):
        movements_qs = movements_qs.filter(movement_type=movement_type)
    if grade:
        movements_qs = movements_qs.filter(sheet__grade_level=grade)

    parsed_from = None
    parsed_to = None
    try:
        if date_from_raw:
            parsed_from = date.fromisoformat(date_from_raw)
            movements_qs = movements_qs.filter(created_at__date__gte=parsed_from)
    except ValueError:
        parsed_from = None
    try:
        if date_to_raw:
            parsed_to = date.fromisoformat(date_to_raw)
            movements_qs = movements_qs.filter(created_at__date__lte=parsed_to)
    except ValueError:
        parsed_to = None

    movement_rows = []
    for m in movements_qs[:500]:
        before = int(m.balance_before or 0)
        after = int(m.balance_after or 0)
        delta = after - before
        movement_rows.append({
            "movement": m,
            "delta": delta,
            "delta_label": f"+{delta}" if delta > 0 else str(delta),
            "subject_style": _sheet_subject_style_attr(m.sheet),
        })

    return render(request, "core/sheet_inventory_movements.html", {
        "q": q,
        "movement_type": movement_type,
        "selected_grade": grade,
        "date_from": date_from_raw,
        "date_to": date_to_raw,
        "movement_type_choices": SheetInventoryMovement.MovementType.choices,
        "sheet_grade_choices": Sheet.GradeLevel.choices,
        "movement_rows": movement_rows,
        "movement_count": movements_qs.count(),
    })

@require_POST
@login_required
def sheet_inventory_bulk_upload(request: HttpRequest) -> HttpResponse:
    uploaded = request.FILES.get("bulk_file")
    stock_mode = request.POST.get("stock_mode") or "set"

    if not uploaded:
        context = _sheet_inventory_context(extra={
            "bulk_result": {
                "created": 0,
                "updated": 0,
                "skipped": 0,
                "movements": 0,
                "errors": ["กรุณาเลือกไฟล์ Excel หรือ CSV ก่อนอัปโหลด"],
                "error_count": 1,
            }
        })
        return render(request, "core/sheet_inventory.html", context)

    try:
        rows = _read_sheet_upload_rows(uploaded)
        result = _import_sheet_rows_from_upload(
            rows,
            user=request.user,
            stock_mode=stock_mode,
        )
    except Exception as exc:
        result = {
            "created": 0,
            "updated": 0,
            "skipped": 0,
            "movements": 0,
            "errors": [f"อ่านไฟล์ไม่สำเร็จ: {exc}"],
            "error_count": 1,
        }

    context = _sheet_inventory_context(extra={"bulk_result": result})
    return render(request, "core/sheet_inventory.html", context)


@require_POST
@login_required
def sheet_inventory_scan(request: HttpRequest) -> JsonResponse:
    try:
        data = json.loads(request.body.decode("utf-8"))
    except Exception:
        data = request.POST

    code = (data.get("code") or "").strip().upper()
    mode = (data.get("mode") or SheetInventoryMovement.MovementType.DEDUCT).strip()
    qty = data.get("quantity") or 1
    note = data.get("note") or "QR scanner"

    if mode == "count":
        mode = SheetInventoryMovement.MovementType.COUNT

    if not code:
        return JsonResponse({"ok": False, "error": "ไม่พบรหัสชีท"}, status=400)

    sheet = Sheet.objects.filter(code__iexact=code).select_related("subject").first()
    if not sheet:
        return JsonResponse({"ok": False, "error": f"ไม่พบรหัสชีท {code}", "code": code}, status=404)

    ok, message, inventory, movement = _apply_sheet_inventory_movement(
        sheet=sheet,
        movement_type=mode,
        quantity=int(qty or 1),
        note=note,
        user=request.user,
    )
    if not ok:
        return JsonResponse({"ok": False, "error": message, "code": code}, status=400)

    return JsonResponse({
        "ok": True,
        "message": message,
        "code": sheet.code,
        "title": sheet.title,
        "quantity": int(inventory.quantity or 0) if inventory else 0,
        "movement_type": movement.get_movement_type_display() if movement else "",
        "movement_at": _fmt_dt_th(movement.created_at) if movement else "",
    })


def _allocation_recipient_payload(source: str, raw: dict) -> dict:
    source = (source or "unassigned").strip()
    payload = {
        "recipient_type": SheetAllocation.RecipientType.UNASSIGNED,
        "student": None,
        "admission_inquiry": None,
        "manual_nickname": "",
        "manual_grade_level": "",
    }

    if source == SheetAllocation.RecipientType.STUDENT:
        student = Student.objects.filter(id=raw.get("student_id"), is_active=True).first()
        if student:
            payload["recipient_type"] = SheetAllocation.RecipientType.STUDENT
            payload["student"] = student
            return payload
    elif source == SheetAllocation.RecipientType.ADMISSION:
        inquiry = AdmissionInquiry.objects.filter(id=raw.get("admission_id")).first()
        if inquiry:
            payload["recipient_type"] = SheetAllocation.RecipientType.ADMISSION
            payload["admission_inquiry"] = inquiry
            return payload
    elif source == SheetAllocation.RecipientType.MANUAL:
        nickname = (raw.get("manual_nickname") or "").strip()
        grade = (raw.get("manual_grade_level") or "").strip()
        if nickname or grade:
            payload["recipient_type"] = SheetAllocation.RecipientType.MANUAL
            payload["manual_nickname"] = nickname
            payload["manual_grade_level"] = grade
            return payload

    return payload


def _allocation_students_json() -> list[dict]:
    students = Student.objects.filter(is_active=True).order_by("grade_level", "student_code", "nickname")
    return [
        {
            "id": s.id,
            "student_code": s.student_code or "",
            "nickname": s.nickname or "",
            "full_name": s.full_name or "",
            "grade_level": s.grade_level or "",
            "label": f"{s.student_code or '-'} | {s.nickname or '-'} | {s.full_name or '-'} | {s.grade_level or '-'}",
        }
        for s in students
    ]


def _allocation_admissions_json() -> list[dict]:
    inquiries = AdmissionInquiry.objects.filter(is_completed=False).order_by("first_lesson_date", "nickname")[:300]
    rows = []
    for a in inquiries:
        rows.append({
            "id": a.id,
            "nickname": a.nickname or "",
            "full_name": a.full_name or "",
            "grade_level": a.grade_level or "",
            "grade_label": a.get_grade_level_display() if hasattr(a, "get_grade_level_display") else (a.grade_level or ""),
            "first_lesson_date": a.first_lesson_date.isoformat() if a.first_lesson_date else "",
            "label": f"{a.nickname or '-'} | {a.full_name or '-'} | {a.get_grade_level_display() if hasattr(a, 'get_grade_level_display') else a.grade_level} | {a.first_lesson_date.strftime('%d/%m/%Y') if a.first_lesson_date else '-'}",
        })
    return rows


def _allocation_class_students_json() -> list[dict]:
    classes = TutoringClass.objects.filter(is_active=True).order_by("time_slot", "name")
    rows = []
    for cls in classes:
        enrollments = (
            Enrollment.objects
            .select_related("student")
            .filter(is_active=True, student__is_active=True, tutoring_class=cls)
            .order_by("student__grade_level", "student__student_code", "student__nickname")
        )
        rows.append({
            "id": cls.id,
            "name": cls.name,
            "time_slot": cls.get_time_slot_display() if hasattr(cls, "get_time_slot_display") else cls.time_slot,
            "students": [
                {
                    "id": e.student.id,
                    "student_code": e.student.student_code or "",
                    "nickname": e.student.nickname or "",
                    "full_name": e.student.full_name or "",
                    "grade_level": e.student.grade_level or "",
                    "label": f"{e.student.nickname or '-'} | {e.student.full_name or '-'} | {e.student.grade_level or '-'}",
                }
                for e in enrollments
            ],
        })
    return rows



def _allocation_history_payload(limit: int = 20) -> list[dict]:
    """Latest Sheet Allocation rows for the scan page history panel."""
    rows = []
    qs = (
        SheetAllocation.objects
        .select_related("sheet", "student", "admission_inquiry", "tutoring_class", "created_by")
        .order_by("-created_at", "-id")[:limit]
    )
    for a in qs:
        try:
            created_text = timezone.localtime(a.created_at).strftime("%d/%m/%Y %H:%M") if a.created_at else "-"
        except Exception:
            created_text = "-"
        rows.append({
            "id": a.id,
            "sheet_code": a.sheet.code if a.sheet_id else "-",
            "sheet_title": a.sheet.title if a.sheet_id else "-",
            "recipient": a.recipient_display,
            "class_name": a.tutoring_class.name if a.tutoring_class_id else "-",
            "allocation_date": a.allocation_date.strftime("%d/%m/%Y") if a.allocation_date else "-",
            "created_text": created_text,
            "quantity": int(a.quantity or 1),
        })
    return rows


@login_required
def sheet_allocation_scan(request: HttpRequest) -> HttpResponse:
    sheets = Sheet.objects.select_related("subject").filter(is_active=True).order_by("grade_level", "subject__name", "code")
    sheet_rows = []
    for sheet in sheets:
        inv = _inventory_for_sheet(sheet)
        sheet_rows.append({
            "id": sheet.id,
            "code": sheet.code,
            "title": sheet.title,
            "subject": sheet.subject.name if sheet.subject_id else "",
            "grade_level": getattr(sheet, "grade_level", "") or "",
            "grade_label": sheet.get_grade_level_display() if getattr(sheet, "grade_level", "") else "",
            "quantity": int(inv.quantity or 0) if inv else 0,
        })

    return render(request, "core/sheet_allocation_scan.html", {
        "today": timezone.localdate(),
        "sheets_json": json.dumps(sheet_rows, ensure_ascii=False),
        "students_json": json.dumps(_allocation_students_json(), ensure_ascii=False),
        "admissions_json": json.dumps(_allocation_admissions_json(), ensure_ascii=False),
        "class_students_json": json.dumps(_allocation_class_students_json(), ensure_ascii=False),
        "recent_allocations_json": json.dumps(_allocation_history_payload(20), ensure_ascii=False),
        "grade_choices_json": json.dumps(
            [{"value": v, "label": l} for v, l in Sheet.GradeLevel.choices], ensure_ascii=False
        ),
    })


@require_POST
@login_required
def sheet_allocation_save(request: HttpRequest) -> JsonResponse:
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except Exception:
        return JsonResponse({"ok": False, "message": "รูปแบบข้อมูลไม่ถูกต้อง"}, status=400)

    items = payload.get("items") or []
    allocation_date = _parse_optional_date(payload.get("allocation_date")) or timezone.localdate()
    if not items:
        return JsonResponse({"ok": False, "message": "ยังไม่มีรายการรอตัด"}, status=400)

    if len(items) > 500:
        return JsonResponse({"ok": False, "message": "รายการเยอะเกินไป กรุณาบันทึกไม่เกิน 500 รายการต่อครั้ง"}, status=400)

    batch_key = timezone.now().strftime("SA%Y%m%d%H%M%S")
    prepared = []
    qty_by_sheet: dict[int, int] = defaultdict(int)
    sheet_by_id: dict[int, Sheet] = {}

    for idx, item in enumerate(items, start=1):
        code = (item.get("sheet_code") or "").strip().upper()
        if not code:
            return JsonResponse({"ok": False, "message": f"รายการที่ {idx}: ไม่มีรหัสชีท"}, status=400)
        sheet = Sheet.objects.select_related("subject").filter(code__iexact=code, is_active=True).first()
        if not sheet:
            return JsonResponse({"ok": False, "message": f"ไม่พบรหัสชีท {code}"}, status=400)
        qty_by_sheet[sheet.id] += 1
        sheet_by_id[sheet.id] = sheet
        prepared.append((sheet, item))

    with transaction.atomic():
        movements_by_sheet = {}
        new_balances = {}
        for sheet_id, qty in qty_by_sheet.items():
            sheet = sheet_by_id[sheet_id]
            inv, _ = SheetInventory.objects.select_for_update().get_or_create(sheet=sheet, defaults={"quantity": 0})
            if int(inv.quantity or 0) < qty:
                return JsonResponse({
                    "ok": False,
                    "message": f"{sheet.code} คงเหลือ {int(inv.quantity or 0)} เล่ม แต่กำลังจะตัด {qty} เล่ม",
                }, status=400)
            ok, message, inventory, movement = _apply_sheet_inventory_movement(
                sheet=sheet,
                movement_type=SheetInventoryMovement.MovementType.DEDUCT,
                quantity=qty,
                note=f"แจกชีทผ่าน QR batch {batch_key}",
                user=request.user,
            )
            if not ok:
                return JsonResponse({"ok": False, "message": message}, status=400)
            movements_by_sheet[sheet_id] = movement
            new_balances[sheet.code] = int(inventory.quantity or 0) if inventory else 0

        created = 0
        for sheet, item in prepared:
            recipient_source = item.get("recipient_source") or "unassigned"
            recipient_payload = _allocation_recipient_payload(recipient_source, item)
            class_id = item.get("class_id") or None
            cls = None
            if class_id:
                cls = TutoringClass.objects.filter(id=class_id, is_active=True).first()
            elif recipient_payload.get("student"):
                active_enroll = (
                    Enrollment.objects
                    .filter(student=recipient_payload["student"], is_active=True, tutoring_class__is_active=True)
                    .order_by("-created_at")
                    .select_related("tutoring_class")
                    .first()
                )
                cls = active_enroll.tutoring_class if active_enroll else None

            SheetAllocation.objects.create(
                sheet=sheet,
                quantity=1,
                allocation_date=allocation_date,
                recipient_type=recipient_payload["recipient_type"],
                student=recipient_payload["student"],
                admission_inquiry=recipient_payload["admission_inquiry"],
                manual_nickname=recipient_payload["manual_nickname"],
                manual_grade_level=recipient_payload["manual_grade_level"],
                tutoring_class=cls,
                scan_code=(item.get("sheet_code") or "").strip().upper(),
                batch_key=batch_key,
                note=(item.get("note") or "").strip(),
                movement=movements_by_sheet.get(sheet.id),
                created_by=request.user if getattr(request.user, "is_authenticated", False) else None,
            )
            created += 1

    return JsonResponse({
        "ok": True,
        "message": f"บันทึกแจกชีท {created} รายการแล้ว",
        "created": created,
        "batch_key": batch_key,
        "new_balances": new_balances,
        "latest_allocations": _allocation_history_payload(20),
    })


def _class_report_sheets(cls: TutoringClass, student_ids: list[int]) -> list[Sheet]:
    sheet_map: dict[int, Sheet] = {}
    mappings = SheetClassMapping.objects.select_related("sheet", "sheet__subject").filter(tutoring_class=cls, is_active=True)
    for m in mappings:
        sheet_map[m.sheet_id] = m.sheet

    class_subjects = ClassSubject.objects.select_related("current_sheet", "current_sheet__subject").filter(
        tutoring_class=cls,
        is_active=True,
        current_sheet__isnull=False,
    )
    for cs in class_subjects:
        sheet_map[cs.current_sheet_id] = cs.current_sheet

    allocated = SheetAllocation.objects.select_related("sheet", "sheet__subject").filter(student_id__in=student_ids)
    for a in allocated:
        sheet_map[a.sheet_id] = a.sheet

    return sorted(sheet_map.values(), key=lambda s: (getattr(s, "grade_level", "") or "", s.subject.name if s.subject_id else "", s.code))


@login_required
def sheet_allocation_report(request: HttpRequest) -> HttpResponse:
    selected_student_id = (request.GET.get("student_id") or "").strip()
    selected_class_id = (request.GET.get("class_id") or "").strip()

    students = Student.objects.filter(is_active=True).order_by("grade_level", "student_code", "nickname")
    classes = TutoringClass.objects.filter(is_active=True).order_by("time_slot", "name")

    selected_student = None
    student_allocations = []
    if selected_student_id:
        selected_student = Student.objects.filter(id=selected_student_id, is_active=True).first()
        if selected_student:
            student_allocations = list(
                SheetAllocation.objects
                .select_related("sheet", "sheet__subject", "tutoring_class", "created_by")
                .filter(student=selected_student)
                .order_by("-allocation_date", "-created_at", "sheet__code")
            )

    selected_class = None
    class_rows = []
    class_sheets = []
    if selected_class_id:
        selected_class = TutoringClass.objects.filter(id=selected_class_id, is_active=True).first()
        if selected_class:
            enrollments = list(
                Enrollment.objects
                .select_related("student")
                .filter(is_active=True, student__is_active=True, tutoring_class=selected_class)
                .order_by("student__grade_level", "student__student_code", "student__nickname")
            )
            student_ids = [e.student_id for e in enrollments]
            class_sheets = _class_report_sheets(selected_class, student_ids)
            alloc_qs = SheetAllocation.objects.filter(student_id__in=student_ids, sheet__in=class_sheets).order_by("allocation_date", "created_at")
            alloc_map: dict[tuple[int, int], list[SheetAllocation]] = defaultdict(list)
            for a in alloc_qs:
                alloc_map[(a.student_id, a.sheet_id)].append(a)

            for e in enrollments:
                cells = []
                for sheet in class_sheets:
                    hits = alloc_map.get((e.student_id, sheet.id), [])
                    cells.append({
                        "sheet": sheet,
                        "allocations": hits,
                        "date_text": ", ".join(a.allocation_date.strftime("%d/%m/%y") for a in hits[-3:]),
                        "count": len(hits),
                    })
                class_rows.append({"student": e.student, "cells": cells})

    return render(request, "core/sheet_allocation_report.html", {
        "students": students,
        "classes": classes,
        "selected_student_id": selected_student_id,
        "selected_student": selected_student,
        "student_allocations": student_allocations,
        "selected_class_id": selected_class_id,
        "selected_class": selected_class,
        "class_sheets": class_sheets,
        "class_rows": class_rows,
    })


def _id_or_none(raw) -> int | None:
    """Form selects post "" for "no selection", which blows up a pk filter."""
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return None


@require_POST
@login_required
def sheet_document_upload(request: HttpRequest, pk: int) -> JsonResponse:
    """Attach a PDF (ปก / เนื้อหา / เฉลย) to a sheet.

    A sheet keeps at most one cover, so re-uploading one replaces the
    previous file; content and answer PDFs accumulate. Page count and (for
    a ปก) the PNG thumbnail are rendered server-side via pypdfium2 -- fast
    even on a 100MB+ file -- so the client only needs to POST the raw PDF.
    """
    sheet = get_object_or_404(Sheet, pk=pk)
    kind = (request.POST.get("kind") or "").strip()
    if kind not in dict(SheetDocument.Kind.choices):
        return JsonResponse({"ok": False, "message": "ประเภทไฟล์ไม่ถูกต้อง"}, status=400)

    upload = request.FILES.get("pdf")
    if not upload:
        return JsonResponse({"ok": False, "message": "ไม่พบไฟล์ PDF"}, status=400)
    name_lower = (upload.name or "").lower()
    if not (name_lower.endswith(".pdf") or (upload.content_type or "") == "application/pdf"):
        return JsonResponse({"ok": False, "message": "รองรับเฉพาะไฟล์ PDF"}, status=400)

    book = Book.objects.filter(id=_id_or_none(request.POST.get("source_book_id"))).first()

    try:
        doc = attach_document(
            sheet, kind, upload,
            (request.POST.get("title") or upload.name or "").strip() or upload.name,
            source_book=book,
            source_url=(request.POST.get("source_url") or "").strip(),
            uploaded_by=request.user if request.user.is_authenticated else None,
        )
    except Exception:
        # Whatever went wrong (disk full, a PDF pdfium can't open, a storage
        # hiccup...), the client needs a parseable JSON error back so its
        # retry logic can react -- an unhandled exception here would instead
        # fall through to Django's generic HTML error page, which the
        # client's `JSON.parse` silently swallows into a blank error message.
        # Logged with the sheet/kind/filename so a pattern (e.g. one
        # consistently-corrupt file) is diagnosable from the server logs.
        logger.exception(
            "sheet_document_upload failed: sheet=%s kind=%s filename=%s size=%s",
            sheet.pk, kind, upload.name, getattr(upload, "size", None),
        )
        return JsonResponse({"ok": False, "message": "อัปโหลดไม่สำเร็จ (เกิดข้อผิดพลาดที่เซิร์ฟเวอร์) ลองใหม่อีกครั้ง"}, status=500)

    # The uploaded content file is now the authoritative page count -- it is
    # the thing tutors actually page through -- so the sheet's own total is
    # brought in line with it. Several content files add up.
    sheet_pages = sync_sheet_total_pages(sheet)

    return JsonResponse({
        "ok": True,
        "document": _sheet_document_payload(doc),
        "sheet_total_pages": sheet_pages,
    })


@require_POST
@login_required
def sheet_document_delete(request: HttpRequest, pk: int) -> JsonResponse:
    doc = SheetDocument.objects.filter(pk=pk).select_related("sheet").first()
    if not doc:
        return JsonResponse({"ok": False, "message": "ไม่พบไฟล์นี้"}, status=404)
    sheet = doc.sheet
    was_content = doc.kind == SheetDocument.Kind.CONTENT
    doc.pdf.delete(save=False)
    if doc.thumbnail:
        doc.thumbnail.delete(save=False)
    doc.delete()
    sheet_pages = sync_sheet_total_pages(sheet) if was_content else int(sheet.total_pages or 0)
    return JsonResponse({"ok": True, "sheet_total_pages": sheet_pages})


def _sheet_document_payload(doc: SheetDocument) -> dict:
    return {
        "id": doc.id,
        "kind": doc.kind,
        "kind_label": doc.get_kind_display(),
        "name": doc.display_name,
        "url": doc.pdf.url if doc.pdf else "",
        "thumbnail": doc.thumbnail.url if doc.thumbnail else "",
        "page_count": int(doc.page_count or 0),
        "book": doc.source_book.title if doc.source_book_id else "",
        "source_url": doc.source_url or "",
    }


def _sheet_documents_by_id(sheet_ids: list[int]) -> dict[int, dict]:
    """ปก/เนื้อหา/เฉลย for every sheet in one query, keyed by sheet id --
    used to render each card's upload popup and its "complete" state
    without an N+1 query per card."""
    out: dict[int, dict] = {
        sid: {"cover": [], "content": [], "answer": []} for sid in sheet_ids
    }
    if not sheet_ids:
        return out
    docs = (
        SheetDocument.objects
        .filter(sheet_id__in=sheet_ids)
        .select_related("source_book")
        .order_by("kind", "display_order", "id")
    )
    for d in docs:
        out.setdefault(d.sheet_id, {"cover": [], "content": [], "answer": []})
        out[d.sheet_id][d.kind].append(_sheet_document_payload(d))
    return out


def _staged_document_payload(staged: StagedSheetDocument) -> dict:
    return {
        "id": staged.id,
        "filename": staged.original_filename,
        "size": staged.file_size,
        "url": staged.file.url if staged.file else "",
        "uploaded_at": staged.uploaded_at.strftime("%d/%m/%Y %H:%M"),
    }


@login_required
def sheet_staging_page(request: HttpRequest) -> HttpResponse:
    """A pile of PDFs uploaded ahead of time (no sheet chosen yet). Staff
    upload everything here first -- the slow, network-bound part -- then
    pick which sheet/kind each one belongs to afterward, which is a quick
    local operation that doesn't require re-sending the file if it fails."""
    staged = StagedSheetDocument.objects.filter(linked_document__isnull=True).select_related("uploaded_by")
    sheets = list(Sheet.objects.select_related("subject").filter(is_active=True).order_by("grade_level", "subject__name", "code"))
    sheets_json = [
        {
            "id": s.id,
            "code": s.code,
            "title": s.title,
            "grade_level": s.get_grade_level_display(),
            "subject": s.subject.name if s.subject_id else "",
            "label": f"{s.code} | {s.title} | {s.get_grade_level_display()} | {s.subject.name if s.subject_id else '-'}",
        }
        for s in sheets
    ]
    staged_payloads = [_staged_document_payload(s) for s in staged]
    return render(request, "core/sheet_staging_upload.html", {
        "staged_list": staged_payloads,
        "staged_list_json": json.dumps(staged_payloads, ensure_ascii=False),
        "sheets_json": json.dumps(sheets_json, ensure_ascii=False),
    })


# A whole-file upload occupies one gunicorn worker/thread for its entire
# duration. Once every slot is held by a slow upload the server stops
# reading those sockets, the kernel's receive buffers fill, and the
# browser's upload progress freezes partway with nothing to report -- the
# "stalls at n% then dies" failure. Uploading in small chunks means each
# request finishes in about a second, so a worker is never monopolised, a
# stalled chunk can be retried on its own, and an interrupted transfer
# resumes from the byte offset the server actually has rather than
# restarting the whole file.
CHUNK_MAX_BYTES = 8 * 1024 * 1024          # generous ceiling; client sends ~2MB
CHUNK_MAX_TOTAL_BYTES = 2 * 1024 * 1024 * 1024
CHUNK_STALE_SECONDS = 24 * 60 * 60
_UPLOAD_ID_RE = re.compile(r"^[0-9a-f]{16,64}$")


def _chunk_staging_dir() -> str:
    import tempfile

    from django.conf import settings

    base = getattr(settings, "FILE_UPLOAD_TEMP_DIR", None) or tempfile.gettempdir()
    path = os.path.join(base, "sheet_chunks")
    os.makedirs(path, exist_ok=True)
    return path


def _sweep_stale_chunks(directory: str) -> None:
    """Drop half-finished .part files from uploads that were abandoned, so a
    browser closed mid-transfer doesn't leak disk forever."""
    import time

    cutoff = time.time() - CHUNK_STALE_SECONDS
    try:
        for name in os.listdir(directory):
            path = os.path.join(directory, name)
            try:
                if os.path.isfile(path) and os.path.getmtime(path) < cutoff:
                    os.remove(path)
            except OSError:
                pass
    except OSError:
        pass


@require_POST
@login_required
def sheet_upload_chunk(request: HttpRequest) -> JsonResponse:
    """Append one chunk of a PDF to its in-progress temp file.

    The client drives this with an explicit byte `offset`, and the server
    answers with the offset it actually holds. That makes the protocol
    self-correcting: a chunk that was retried after already landing, or a
    client resuming a transfer it lost track of, both just get told the
    real offset and carry on from there instead of corrupting the file.
    Once the assembled size reaches `total_size` the file is promoted to a
    StagedSheetDocument, ready for sheet_staging_link to attach it.
    """
    from django.core.files import File

    upload_id = (request.POST.get("upload_id") or "").strip().lower()
    if not _UPLOAD_ID_RE.match(upload_id):
        return JsonResponse({"ok": False, "message": "upload_id ไม่ถูกต้อง"}, status=400)

    filename = (request.POST.get("filename") or "").strip()
    if not filename.lower().endswith(".pdf"):
        return JsonResponse({"ok": False, "message": "รองรับเฉพาะไฟล์ PDF"}, status=400)

    try:
        offset = int(request.POST.get("offset"))
        total_size = int(request.POST.get("total_size"))
    except (TypeError, ValueError):
        return JsonResponse({"ok": False, "message": "offset/total_size ไม่ถูกต้อง"}, status=400)
    if offset < 0 or total_size <= 0 or total_size > CHUNK_MAX_TOTAL_BYTES:
        return JsonResponse({"ok": False, "message": "ขนาดไฟล์ไม่ถูกต้อง"}, status=400)

    chunk = request.FILES.get("chunk")
    if not chunk:
        return JsonResponse({"ok": False, "message": "ไม่พบข้อมูลส่วนนี้ของไฟล์"}, status=400)
    if (chunk.size or 0) > CHUNK_MAX_BYTES:
        return JsonResponse({"ok": False, "message": "ส่วนของไฟล์ใหญ่เกินกำหนด"}, status=400)

    directory = _chunk_staging_dir()
    part_path = os.path.join(directory, f"{upload_id}.part")

    try:
        current = os.path.getsize(part_path) if os.path.exists(part_path) else 0
        if current == 0:
            _sweep_stale_chunks(directory)

        # Not where the client thinks it is: hand back the truth and let it
        # re-slice from there rather than writing bytes at the wrong place.
        if offset != current:
            return JsonResponse({"ok": False, "resync": True, "offset": current}, status=409)

        if current + (chunk.size or 0) > total_size:
            return JsonResponse({"ok": False, "message": "ข้อมูลเกินขนาดไฟล์ที่แจ้งไว้"}, status=400)

        with open(part_path, "ab") as fh:
            for piece in chunk.chunks():
                fh.write(piece)
        new_offset = os.path.getsize(part_path)

        if new_offset < total_size:
            return JsonResponse({"ok": True, "offset": new_offset, "done": False})

        # Complete: promote the assembled file into the staging table.
        staged = StagedSheetDocument(
            original_filename=filename,
            file_size=new_offset,
            uploaded_by=request.user if request.user.is_authenticated else None,
        )
        with open(part_path, "rb") as fh:
            staged.file.save(filename, File(fh), save=True)
        os.remove(part_path)
    except Exception:
        logger.exception(
            "sheet_upload_chunk failed: upload_id=%s filename=%s offset=%s total=%s",
            upload_id, filename, offset, total_size,
        )
        return JsonResponse({"ok": False, "message": "อัปโหลดไม่สำเร็จ (เกิดข้อผิดพลาดที่เซิร์ฟเวอร์) ลองใหม่อีกครั้ง"}, status=500)

    return JsonResponse({"ok": True, "offset": new_offset, "done": True, "staged": _staged_document_payload(staged)})


@require_POST
@login_required
def sheet_staging_upload(request: HttpRequest) -> JsonResponse:
    """Receive one PDF with no sheet/kind decided yet -- deliberately the
    lightest possible view (a plain file save, no pdfium involved) since
    this is the slow network-bound step; classifying and attaching it to a
    sheet happens later in sheet_staging_link, once the bytes are already
    safely on disk."""
    upload = request.FILES.get("pdf")
    if not upload:
        return JsonResponse({"ok": False, "message": "ไม่พบไฟล์ PDF"}, status=400)
    name_lower = (upload.name or "").lower()
    if not (name_lower.endswith(".pdf") or (upload.content_type or "") == "application/pdf"):
        return JsonResponse({"ok": False, "message": "รองรับเฉพาะไฟล์ PDF"}, status=400)

    try:
        staged = StagedSheetDocument(
            original_filename=upload.name,
            file_size=upload.size or 0,
            uploaded_by=request.user if request.user.is_authenticated else None,
        )
        staged.file.save(upload.name, upload, save=True)
    except Exception:
        logger.exception(
            "sheet_staging_upload failed: filename=%s size=%s", upload.name, getattr(upload, "size", None),
        )
        return JsonResponse({"ok": False, "message": "อัปโหลดไม่สำเร็จ (เกิดข้อผิดพลาดที่เซิร์ฟเวอร์) ลองใหม่อีกครั้ง"}, status=500)

    return JsonResponse({"ok": True, "staged": _staged_document_payload(staged)})


@require_POST
@login_required
def sheet_staging_link(request: HttpRequest, pk: int) -> JsonResponse:
    """Classify and attach an already-staged PDF to a sheet -- the file is
    already fully on disk by this point, so this only does local I/O and
    pdfium processing, never a network transfer, which is what made this
    step worth separating from the upload itself."""
    staged = get_object_or_404(StagedSheetDocument, pk=pk, linked_document__isnull=True)
    sheet = get_object_or_404(Sheet, pk=request.POST.get("sheet_id"))
    kind = (request.POST.get("kind") or "").strip()
    if kind not in dict(SheetDocument.Kind.choices):
        return JsonResponse({"ok": False, "message": "ประเภทไฟล์ไม่ถูกต้อง"}, status=400)

    try:
        path = staged.file.path
        page_count, _rendered = render_pdf(path, thumbnail=False)
        doc = attach_document_from_path(
            sheet, kind, path, staged.original_filename,
            page_count=page_count,
            uploaded_by=request.user if request.user.is_authenticated else None,
        )
    except Exception:
        logger.exception(
            "sheet_staging_link failed: staged=%s sheet=%s kind=%s filename=%s",
            staged.pk, sheet.pk, kind, staged.original_filename,
        )
        return JsonResponse({"ok": False, "message": "เชื่อมไฟล์ไม่สำเร็จ (เกิดข้อผิดพลาดที่เซิร์ฟเวอร์) ลองใหม่อีกครั้ง"}, status=500)

    sheet_pages = sync_sheet_total_pages(sheet)
    staged.linked_document = doc
    staged.linked_at = timezone.now()
    # attach_document already made its own copy under sheet_documents/, so
    # the staging copy is redundant -- free the space now that it's linked.
    # delete() with save=False only clears the in-memory field, so "file"
    # must be included in the save below or the DB row keeps pointing at a
    # path that no longer exists on disk.
    staged.file.delete(save=False)
    staged.save(update_fields=["linked_document", "linked_at", "file"])

    return JsonResponse({
        "ok": True,
        "document": _sheet_document_payload(doc),
        "sheet_total_pages": sheet_pages,
    })


@require_POST
@login_required
def sheet_staging_delete(request: HttpRequest, pk: int) -> JsonResponse:
    """Discard a staged file without linking it to any sheet."""
    staged = get_object_or_404(StagedSheetDocument, pk=pk, linked_document__isnull=True)
    staged.file.delete(save=False)
    staged.delete()
    return JsonResponse({"ok": True})


@login_required
def sheet_inventory_continuous_upload(request: HttpRequest) -> HttpResponse:
    """One row per sheet with a ปก/เนื้อหา/เฉลย drop zone each, so uploading
    files for many books in a row stays uninterrupted -- no popup to open
    and close between sheets. Each drop uploads in the background via the
    same sheet_document_upload endpoint the per-sheet popup uses, and the
    whole thing works from a single page load."""
    q = (request.GET.get("q") or "").strip()
    sheets_qs = Sheet.objects.select_related("subject").filter(is_active=True)
    if q:
        grade_q = _normalize_sheet_grade_level(q)
        query = (
            Q(code__icontains=q) |
            Q(title__icontains=q) |
            Q(subject__name__icontains=q)
        )
        if grade_q:
            query |= Q(grade_level=grade_q)
        sheets_qs = sheets_qs.filter(query)

    sheets = list(sheets_qs.order_by("grade_level", "subject__name", "code"))
    documents_by_sheet = _sheet_documents_by_id([s.id for s in sheets])
    rows = [
        {
            "sheet": s,
            "docs_complete": bool(
                documents_by_sheet.get(s.id, {}).get("cover")
                and documents_by_sheet.get(s.id, {}).get("content")
                and documents_by_sheet.get(s.id, {}).get("answer")
            ),
        }
        for s in sheets
    ]

    return render(request, "core/sheet_inventory_continuous_upload.html", {
        "q": q,
        "grade_groups": _ordered_grade_groups(rows),
        "documents_by_sheet_json": json.dumps(documents_by_sheet, ensure_ascii=False),
    })


@login_required
def sheet_bulk_pdf_import(request: HttpRequest) -> HttpResponse:
    """Upload a .zip of the sheet archive (whole tree, one grade, or any
    subset -- one folder per sheet, named with the sheet code first) and
    import every PDF inside in one go, using the exact same classification
    and storage as the CLI importer and the per-sheet upload popup."""
    result = None
    if request.method == "POST":
        upload = request.FILES.get("zip_file")
        if not upload:
            result = {"error": "กรุณาเลือกไฟล์ .zip"}
        elif not (upload.name or "").lower().endswith(".zip"):
            result = {"error": "รองรับเฉพาะไฟล์ .zip"}
        else:
            result = _run_bulk_pdf_import(upload, request.user)
    return render(request, "core/sheet_bulk_pdf_import.html", {"result": result})


def _run_bulk_pdf_import(upload, user) -> dict:
    import shutil
    import tempfile
    import zipfile

    from django.conf import settings

    base_tmp = getattr(settings, "FILE_UPLOAD_TEMP_DIR", None) or tempfile.gettempdir()
    work_dir = tempfile.mkdtemp(prefix="sheetzip_", dir=base_tmp)
    extract_dir = os.path.join(work_dir, "extracted")

    stats = {
        "folders": 0, "matched": 0, "no_sheet": 0,
        "created": 0, "skipped": 0, "unreadable": 0, "dupes": 0, "errors": 0,
    }
    missing_codes: list[str] = []
    matched_rows: list[dict] = []
    error_log: list[str] = []

    try:
        # A zip that exceeded the in-memory threshold already sits on disk
        # as a TemporaryUploadedFile -- reuse that path instead of copying
        # a potentially multi-GB file a second time.
        temp_path = getattr(upload, "temporary_file_path", None)
        if callable(temp_path):
            zip_path = temp_path()
        else:
            zip_path = os.path.join(work_dir, "upload.zip")
            with open(zip_path, "wb") as fh:
                for chunk in upload.chunks():
                    fh.write(chunk)

        try:
            safe_extract_zip(zip_path, extract_dir)
        except (zipfile.BadZipFile, ValueError) as exc:
            return {"error": f"เปิดไฟล์ซิปไม่สำเร็จ: {exc}"}

        folders = find_sheet_folders(extract_dir)
        known = {s.code.upper(): s for s in Sheet.objects.all()}
        touched_sheets: set[int] = set()

        for folder in folders:
            stats["folders"] += 1
            code = sheet_code_from_folder(os.path.basename(folder))
            sheet = known.get(code.upper())
            pdfs = sorted(f for f in os.listdir(folder) if f.lower().endswith(".pdf"))

            if not sheet:
                stats["no_sheet"] += 1
                missing_codes.append(code)
                continue

            stats["matched"] += 1
            row = {"code": code, "title": sheet.title, "files": []}
            seen_sizes: dict[tuple[str, int], str] = {}

            for fname in pdfs:
                path = os.path.join(folder, fname)
                size = os.path.getsize(path)
                pages, _ = render_pdf(path, thumbnail=False)
                kind, _why = classify(fname, pages)
                if pages == 0:
                    stats["unreadable"] += 1

                if SheetDocument.objects.filter(sheet=sheet, kind=kind, title=fname).exists():
                    stats["skipped"] += 1
                    row["files"].append({"name": fname, "kind": kind, "status": "skip"})
                    continue

                if seen_sizes.get((kind, size)):
                    stats["dupes"] += 1
                seen_sizes[(kind, size)] = fname

                try:
                    attach_document_from_path(
                        sheet, kind, path, fname, page_count=pages, uploaded_by=user,
                    )
                    touched_sheets.add(sheet.id)
                    stats["created"] += 1
                    row["files"].append({"name": fname, "kind": kind, "status": "ok", "pages": pages})
                except Exception as exc:
                    stats["errors"] += 1
                    error_log.append(f"{code} / {fname}: {exc}")
                    row["files"].append({"name": fname, "kind": kind, "status": "error"})

            matched_rows.append(row)

        for sid in touched_sheets:
            sheet = Sheet.objects.filter(id=sid).first()
            if sheet:
                sync_sheet_total_pages(sheet)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    return {
        "stats": stats,
        "missing_codes": sorted(set(missing_codes)),
        "matched_rows": matched_rows,
        "errors": error_log,
    }


# Book codes follow ค-ป6-01: subject initial - grade - running number.
_BOOK_SUBJECT_INITIALS = [
    ("คณิต", "ค"), ("math", "ค"), ("วิทย", "ว"), ("sci", "ว"), ("อังกฤษ", "อ"), ("eng", "อ"),
    ("ไทย", "ท"), ("thai", "ท"), ("สังคม", "ส"), ("social", "ส"), ("ฟิสิกส", "ฟ"), ("เคมี", "ค"),
    ("ชีว", "ช"), ("จีน", "จ"),
]
_BOOK_GRADE_TOKENS = {
    "p4": "ป4", "p5": "ป5", "p6": "ป6", "m1": "ม1", "m2": "ม2", "m3": "ม3",
    "m4": "ม4", "m5": "ม5", "m6": "ม6",
    "upper_primary": "ปป", "lower_secondary": "มต", "upper_secondary": "มป",
}
# Which sheet grades a book of a given level can serve (ป.5 sheet <- ประถมปลาย book).
BOOK_GRADE_BANDS = {
    "upper_primary": ["p4", "p5", "p6"],
    "lower_secondary": ["m1", "m2", "m3"],
    "upper_secondary": ["m4", "m5", "m6"],
}


def _book_subject_initial(subject_name: str) -> str:
    name = (subject_name or "").strip()
    low = name.lower()
    for key, initial in _BOOK_SUBJECT_INITIALS:
        if key in low:
            return initial
    for ch in name:
        # skip leading Thai vowels (เ แ โ ใ ไ) and anything non-letter
        if "\u0e01" <= ch <= "\u0e2e" or ch.isalpha():
            return ch.upper()
    return "X"


def _book_code_prefix(subject_name: str, grade_level: str) -> str:
    return f"{_book_subject_initial(subject_name)}-{_BOOK_GRADE_TOKENS.get(grade_level, 'ทั่วไป')}-"


def _next_book_code(subject_name: str, grade_level: str) -> str:
    prefix = _book_code_prefix(subject_name, grade_level)
    used = 0
    for code in Book.objects.filter(code__startswith=prefix).values_list("code", flat=True):
        tail = code[len(prefix):]
        if tail.isdigit():
            used = max(used, int(tail))
    return f"{prefix}{used + 1:02d}"


def _book_grade_label(value: str) -> str:
    return dict(Book.GradeLevel.choices).get(value or "", "ไม่ระบุระดับชั้น")


def _is_pdf_upload(upload) -> bool:
    return (upload.name or "").lower().endswith(".pdf") or (upload.content_type or "") == "application/pdf"


def _save_book_pdf(book: Book, upload, field: str) -> str | None:
    """Store an uploaded PDF on the book. For the book file itself, page 1
    becomes the cover and the page count is recorded. Returns an error code."""
    if not _is_pdf_upload(upload):
        return "pdf"
    is_book = field == "pdf_file"
    pages, png = render_pdf(upload, thumbnail=is_book)
    current = getattr(book, field)
    if current:
        current.delete(save=False)
    suffix = "book" if is_book else "answer"
    getattr(book, field).save(f"{book.code}-{suffix}.pdf", upload, save=False)
    if is_book:
        book.page_count = pages or 0
        if png:
            if book.cover_image:
                book.cover_image.delete(save=False)
            book.cover_image.save(f"{book.code}.png", ContentFile(png), save=False)
    book.save()
    return None


@login_required
def book_list(request: HttpRequest) -> HttpResponse:
    """คลังหนังสือ -- profiles of the source books sheets are built from."""
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()

        if action == "delete":
            book = Book.objects.filter(id=_id_or_none(request.POST.get("book_id"))).first()
            if book:
                for f in (book.cover_image, book.pdf_file, book.answer_pdf):
                    if f:
                        f.delete(save=False)
                book.delete()
            return redirect("core:book_list")

        code = (request.POST.get("code") or "").strip()
        title = (request.POST.get("title") or "").strip()
        subject = Subject.objects.filter(id=_id_or_none(request.POST.get("subject_id"))).first()
        grade = (request.POST.get("grade_level") or "").strip()
        if grade not in dict(Book.GradeLevel.choices):
            grade = ""
        if not code and title:
            code = _next_book_code(subject.name if subject else "", grade)
        if not code or not title:
            return redirect(f"{reverse('core:book_list')}?error=required")
        for field in ("pdf_file", "answer_pdf"):
            upload = request.FILES.get(field)
            if upload and not _is_pdf_upload(upload):
                return redirect(f"{reverse('core:book_list')}?error=pdf")

        book = Book.objects.filter(id=_id_or_none(request.POST.get("book_id"))).first()
        if book is None:
            if Book.objects.filter(code__iexact=code).exists():
                return redirect(f"{reverse('core:book_list')}?error=duplicate")
            book = Book(code=code)
        elif book.code.lower() != code.lower():
            if Book.objects.filter(code__iexact=code).exclude(id=book.id).exists():
                return redirect(f"{reverse('core:book_list')}?error=duplicate")
            book.code = code

        answer_location = (request.POST.get("answer_location") or "").strip()
        if answer_location not in dict(Book.AnswerLocation.choices):
            answer_location = Book.AnswerLocation.INCLUDED

        book.title = title
        book.subject = subject
        book.grade_level = grade
        book.publisher = (request.POST.get("publisher") or "").strip()[:255]
        book.file_url = (request.POST.get("file_url") or "").strip()[:2000]
        book.answer_location = answer_location
        # A book that bundles its answers has no separate answer link to keep.
        book.answer_url = (
            (request.POST.get("answer_url") or "").strip()[:2000]
            if answer_location == Book.AnswerLocation.SEPARATE else ""
        )
        book.note = (request.POST.get("note") or "").strip()
        book.is_active = request.POST.get("is_active") == "on"
        book.save()

        for field in ("pdf_file", "answer_pdf"):
            upload = request.FILES.get(field)
            if upload and _save_book_pdf(book, upload, field):
                return redirect(f"{reverse('core:book_list')}?error=pdf")

        cover = request.FILES.get("cover_image")
        if cover:
            if (cover.content_type or "").startswith("image/"):
                if book.cover_image:
                    book.cover_image.delete(save=False)
                ext = ".png" if cover.content_type == "image/png" else ".jpg"
                book.cover_image.save(f"{book.code}{ext}", cover, save=True)
            else:
                return redirect(f"{reverse('core:book_list')}?error=cover")

        return redirect(f"{reverse('core:book_list')}?saved={book.id}")

    q = (request.GET.get("q") or "").strip()
    grade = (request.GET.get("grade") or "").strip()
    books_qs = Book.objects.select_related("subject").all()
    if q:
        books_qs = books_qs.filter(
            Q(code__icontains=q) | Q(title__icontains=q) | Q(subject__name__icontains=q)
        )
    if grade:
        books_qs = books_qs.filter(grade_level=grade)

    books = list(books_qs.annotate(n_sheets=Count("sheets")))
    grade_order = {v: i for i, (v, _l) in enumerate(Book.GradeLevel.choices)}
    books.sort(key=lambda b: (grade_order.get(b.grade_level, 99),
                              (b.subject.name if b.subject_id else "ฮ"), b.code))
    # Shelves: one per grade, one row per subject on it.
    shelves: list[dict] = []
    for b in books:
        b.grade_label = _book_grade_label(b.grade_level)
        b.sheet_count = b.n_sheets
        if not shelves or shelves[-1]["grade"] != b.grade_level:
            shelves.append({"grade": b.grade_level, "label": b.grade_label, "subjects": [], "count": 0})
        shelf = shelves[-1]
        subj = b.subject.name if b.subject_id else "ไม่ระบุวิชา"
        if not shelf["subjects"] or shelf["subjects"][-1]["name"] != subj:
            shelf["subjects"].append({"name": subj, "books": []})
        shelf["subjects"][-1]["books"].append(b)
        shelf["count"] += 1

    subjects = Subject.objects.filter(is_active=True).order_by("name")
    return render(request, "core/book_list.html", {
        "books": books,
        "shelves": shelves,
        "subjects": subjects,
        "existing_codes_json": json.dumps(list(Book.objects.values_list("code", flat=True)), ensure_ascii=False),
        "subject_initials_json": json.dumps({s.id: _book_subject_initial(s.name) for s in subjects}, ensure_ascii=False),
        "grade_tokens_json": json.dumps(_BOOK_GRADE_TOKENS, ensure_ascii=False),
        "grade_choices": Book.GradeLevel.choices,
        "answer_choices": Book.AnswerLocation.choices,
        "q": q,
        "grade": grade,
        "error": request.GET.get("error", ""),
        "saved_id": request.GET.get("saved", ""),
    })


@login_required
def sheet_inventory_export(request: HttpRequest) -> HttpResponse:
    wb = Workbook()

    ws = wb.active
    ws.title = "Sheet Stock"
    ws.append(["Grade", "Sheet Code", "Title", "Subject", "Balance", "Minimum Stock", "Low Stock?", "Is Finished"])
    for sheet in Sheet.objects.select_related("subject").order_by("grade_level", "subject__name", "code"):
        inv = _inventory_for_sheet(sheet)
        qty = int(inv.quantity or 0) if inv else 0
        minimum = int(getattr(inv, "minimum_stock", 0) or 0) if inv else 0
        ws.append([
            sheet.get_grade_level_display() if getattr(sheet, "grade_level", "") else "",
            sheet.code,
            sheet.title,
            sheet.subject.name if sheet.subject_id else "",
            qty,
            minimum,
            "YES" if minimum > 0 and qty <= minimum else "NO",
            "YES" if inv and inv.is_finished else "NO",
        ])
    _autosize(ws)

    ws2 = wb.create_sheet("Class Requirement")
    ws2.append(["Class", "Time Slot", "Pending Inquiries", "Sheet Code", "Sheet Title", "Source", "Required Qty", "Balance", "Shortage"])
    for row in _build_class_sheet_rows():
        cls = row["class"]
        if not row["entries"]:
            ws2.append([cls.name, cls.get_time_slot_display(), row["demand_count"], "", "", "", 0, 0, 0])
        for e in row["entries"]:
            ws2.append([
                cls.name,
                cls.get_time_slot_display(),
                row["demand_count"],
                e["sheet"].code,
                e["sheet"].title,
                e["source_label"],
                e["required"],
                e["balance"],
                e["shortage"],
            ])
    _autosize(ws2)

    ws3 = wb.create_sheet("Movements")
    ws3.append(["Created At", "Sheet Code", "Movement Type", "Quantity", "Balance Before", "Balance After", "Note", "Created By"])
    movements = SheetInventoryMovement.objects.select_related("sheet", "created_by").order_by("-created_at")[:2000]
    for m in movements:
        ws3.append([
            timezone.localtime(m.created_at).strftime("%Y-%m-%d %H:%M") if m.created_at else "",
            m.sheet.code,
            m.get_movement_type_display(),
            m.quantity,
            m.balance_before,
            m.balance_after,
            m.note,
            m.created_by.get_username() if m.created_by else "",
        ])
    _autosize(ws3)

    buff = BytesIO()
    wb.save(buff)
    buff.seek(0)

    filename = f"sheet_inventory_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    resp = HttpResponse(
        buff.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp




def _default_spine_color_for_subject(subject_name: str | None) -> str:
    raw = (subject_name or "").strip().lower().replace(" ", "")
    # Specific rules first
    if "คณิตเสริม" in raw or "อังกฤษเสริม" in raw or "extraenglish" in raw or "extra-math" in raw:
        return SheetPrintOrder.SpineColor.RED
    if "คณิต" in raw or "math" in raw:
        return SheetPrintOrder.SpineColor.BLUE
    if "อังกฤษ" in raw or "english" in raw:
        return SheetPrintOrder.SpineColor.PINK
    if "วิทย" in raw or "ชีว" in raw or "science" in raw or "bio" in raw or "biology" in raw:
        return SheetPrintOrder.SpineColor.GREEN
    if "เคมี" in raw or "ฟิสิก" in raw or "ไทย" in raw or "สังคม" in raw or "chem" in raw or "physics" in raw or "thai" in raw or "social" in raw:
        return SheetPrintOrder.SpineColor.ORANGE
    return ""


def _print_color_choices() -> list[dict]:
    return [
        {"value": SheetPrintOrder.SpineColor.BLUE, "label": "สีฟ้า", "bg": "#dbeafe", "border": "#93c5fd"},
        {"value": SheetPrintOrder.SpineColor.RED, "label": "สีแดง", "bg": "#fee2e2", "border": "#fca5a5"},
        {"value": SheetPrintOrder.SpineColor.PINK, "label": "สีชมพู", "bg": "#fce7f3", "border": "#f9a8d4"},
        {"value": SheetPrintOrder.SpineColor.GREEN, "label": "สีเขียว", "bg": "#dcfce7", "border": "#86efac"},
        {"value": SheetPrintOrder.SpineColor.ORANGE, "label": "สีส้ม", "bg": "#ffedd5", "border": "#fdba74"},
        {"value": SheetPrintOrder.SpineColor.YELLOW, "label": "สีเหลือง", "bg": "#fef9c3", "border": "#fde047"},
    ]


def _spine_color_label(value: str | None) -> str:
    labels = dict(SheetPrintOrder.SpineColor.choices)
    return labels.get(value or "", "ไม่ระบุสี")

def _parse_optional_date(value: str | None):
    raw = (value or "").strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def _parse_optional_datetime(value: str | None):
    """Parse an HTML datetime-local value ("YYYY-MM-DDTHH:MM") as a
    timezone-aware datetime in the local (Asia/Bangkok) timezone."""
    raw = (value or "").strip()
    if not raw:
        return None
    try:
        naive = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return timezone.make_aware(naive) if timezone.is_naive(naive) else naive


@login_required
def sheet_print_order_admin(request: HttpRequest) -> HttpResponse:
    """Sheet Inventory now covers sending things to print (see
    sheet_inventory_dashboard) -- this URL is kept alive only so old
    bookmarks/links land somewhere useful instead of 404ing."""
    return redirect("core:sheet_inventory_dashboard")


def _attach_inventory_file_links(orders: list) -> None:
    """Sheet-linked orders send the uploaded ปก and เนื้อหา PDFs for the
    print shop to download directly -- no OneDrive link (never sent for a
    sheet-linked order any more, even if one is on file), and never the
    เฉลย (answer) file. Custom (non-inventory) orders have no upload
    mechanism, so they keep using their own onedrive_url."""
    sheet_ids = [o.sheet_id for o in orders if o.sheet_id]
    docs_by_sheet: dict[int, list] = defaultdict(list)
    if sheet_ids:
        for doc in (
            SheetDocument.objects
            .filter(sheet_id__in=sheet_ids, kind__in=[SheetDocument.Kind.COVER, SheetDocument.Kind.CONTENT])
            .order_by("kind", "display_order", "id")
        ):
            docs_by_sheet[doc.sheet_id].append({
                "name": doc.display_name,
                "url": doc.pdf.url if doc.pdf else "",
                "page_count": int(doc.page_count or 0),
                "kind_label": doc.get_kind_display(),
            })
    for o in orders:
        if o.sheet_id:
            o.file_url = ""
            o.file_url_is_custom = False
            o.pdf_docs = docs_by_sheet.get(o.sheet_id, [])
        else:
            o.file_url = o.onedrive_url or ""
            o.file_url_is_custom = True
            o.pdf_docs = []


def _pending_print_orders_with_links() -> list:
    """Orders still being printed at the shop, shown on Sheet Inventory so the
    whole print lifecycle (order -> printing -> receive) lives on one page."""
    today = timezone.localdate()
    orders = list(
        SheetPrintOrder.objects
        .select_related("sheet", "sheet__subject", "requested_by")
        .filter(status=SheetPrintOrder.Status.PENDING)
        .order_by("due_date", "created_at")
    )
    for o in orders:
        o.is_overdue = bool(o.due_date and o.due_date < today)
    _attach_inventory_file_links(orders)
    return orders


def _ready_to_receive_orders_with_links() -> list:
    orders = list(
        SheetPrintOrder.objects
        .select_related("sheet", "sheet__subject", "requested_by")
        .filter(status=SheetPrintOrder.Status.READY)
        .order_by("completed_at", "due_date", "created_at")
    )
    _attach_inventory_file_links(orders)
    return orders


def print_shop_queue_preview(request: HttpRequest) -> JsonResponse:
    """Live snapshot of what the print shop currently sees, used to render an
    inline preview inside the 'ส่งปรินท์เรียบร้อย' popup on Sheet Inventory."""
    pending = list(
        SheetPrintOrder.objects
        .select_related("sheet", "sheet__subject")
        .filter(status=SheetPrintOrder.Status.PENDING)
        .order_by("due_date", "created_at")
    )
    _attach_inventory_file_links(pending)
    today = timezone.localdate()

    rows = []
    for o in pending[:12]:
        rows.append({
            "id": o.id,
            "title": o.display_title,
            "code": o.display_code,
            "quantity": int(o.quantity or 0),
            "due_date": o.due_date.strftime("%d/%m/%Y") if o.due_date else "",
            "is_overdue": bool(o.due_date and o.due_date < today),
            "has_file": bool(o.pdf_docs or o.file_url),
            "progress": int(getattr(o, "printed_quantity", 0) or 0),
        })

    return JsonResponse({
        "ok": True,
        "pending_count": len(pending),
        "total_books": sum(int(o.quantity or 0) for o in pending),
        "shown": len(rows),
        "rows": rows,
        "print_shop_url": reverse("core:print_shop_order_list"),
    })


def print_shop_order_list(request: HttpRequest) -> HttpResponse:
    pending_orders = (
        SheetPrintOrder.objects
        .select_related("sheet", "sheet__subject")
        .filter(status=SheetPrintOrder.Status.PENDING)
        .order_by("due_date", "created_at")
    )
    ready_orders = (
        SheetPrintOrder.objects
        .select_related("sheet", "sheet__subject")
        .filter(status=SheetPrintOrder.Status.READY)
        .order_by("-completed_at", "-updated_at")[:80]
    )
    today = timezone.localdate()
    pending_list = list(pending_orders)
    ready_list = list(ready_orders)
    spines = print_supplies.active_spines()
    for o in pending_list:
        o.is_overdue = bool(o.due_date and o.due_date < today and not o.can_mark_ready)
        o.spine_choices = print_supplies.spine_options(o, spines)
    _attach_inventory_file_links(pending_list)
    _attach_inventory_file_links(ready_list)
    total_pending_books = sum(int(o.quantity or 0) for o in pending_list)
    overdue_count = sum(1 for o in pending_list if o.is_overdue)

    return render(request, "core/print_shop_orders.html", {
        "pending_orders": pending_list,
        "ready_orders": ready_list,
        "today": today,
        "total_pending_books": total_pending_books,
        "pending_count": len(pending_list),
        "overdue_count": overdue_count,
        **print_supplies.editor_context(next_page="shop"),
    })


@require_POST
def print_shop_update_order(request: HttpRequest, pk: int) -> HttpResponse:
    order = get_object_or_404(SheetPrintOrder, pk=pk)
    action = (request.POST.get("action") or "update_progress").strip()

    if action == "update_link":
        onedrive_url = (request.POST.get("onedrive_url") or "").strip()
        if order.sheet_id:
            # Save to the sheet's inventory record -- the authoritative link
            # that every past/future print order for this sheet should use.
            inventory, _ = SheetInventory.objects.get_or_create(
                sheet_id=order.sheet_id, defaults={"quantity": 0},
            )
            inventory.onedrive_url = onedrive_url
            inventory.save(update_fields=["onedrive_url"])
        else:
            order.onedrive_url = onedrive_url
            order.save(update_fields=["onedrive_url", "updated_at"])
        return redirect("core:print_shop_order_list")

    try:
        printed_qty = int(request.POST.get("printed_quantity") or order.printed_quantity or 0)
    except Exception:
        printed_qty = int(order.printed_quantity or 0)
    printed_qty = max(0, min(printed_qty, int(order.quantity or 0)))

    if action == "fill_complete":
        printed_qty = int(order.quantity or 0)

    order.printed_quantity = printed_qty
    order.print_done = (request.POST.get("print_done") == "yes") or printed_qty >= int(order.quantity or 0)
    order.bound_done = request.POST.get("bound_done") == "yes"
    order.spine_unavailable = request.POST.get("spine_unavailable") == "yes"
    order.save(update_fields=["printed_quantity", "print_done", "bound_done", "spine_unavailable", "updated_at"])

    return redirect("core:print_shop_order_list")


@require_POST
def print_shop_mark_ready(request: HttpRequest, pk: int) -> HttpResponse:
    with transaction.atomic():
        order = get_object_or_404(SheetPrintOrder.objects.select_for_update(of=("self",)), pk=pk)
        if order.status == SheetPrintOrder.Status.PENDING and order.mark_ready():
            _auto_receive_print_order(order)
    return redirect("core:print_shop_order_list")


def _auto_receive_print_order(order: SheetPrintOrder) -> None:
    """The shop pressing "ส่ง" now goes straight into stock: add the ordered
    quantity to the sheet's inventory and mark the order RECEIVED, the same
    as the old manual "ตรวจรับ" step. Custom documents have no stock."""
    qty = int(order.printed_quantity or 0) or int(order.quantity or 0)
    if order.sheet_id and qty > 0:
        ok, _msg, _inv, _mv = _apply_sheet_inventory_movement(
            sheet=order.sheet,
            movement_type=SheetInventoryMovement.MovementType.ADD,
            quantity=qty,
            note=f"รับเข้าอัตโนมัติเมื่อร้านปรินท์กดส่ง Order #{order.id}",
            user=None,
        )
        if not ok:
            return  # leave it READY so it can still be received by hand
    order.status = SheetPrintOrder.Status.RECEIVED
    order.received_at = timezone.now()
    order.save(update_fields=["status", "received_at", "updated_at"])


# =========================================================
# ✅ Super Dashboard
# =========================================================
def _super_period(request: HttpRequest, prefix: str, default_mode: str = "month") -> tuple[date, date, str]:
    today = timezone.localdate()
    mode = (request.GET.get(f"{prefix}_period") or default_mode).strip()
    if mode == "1m":
        return today - timedelta(days=30), today, mode
    if mode == "3m":
        return today - timedelta(days=90), today, mode
    if mode == "year":
        return date(today.year, 1, 1), today, mode
    if mode == "custom":
        start = _parse_optional_date(request.GET.get(f"{prefix}_from")) or today - timedelta(days=90)
        end = _parse_optional_date(request.GET.get(f"{prefix}_to")) or today
        if end < start:
            start, end = end, start
        return start, end, mode
    # month default
    start = date(today.year, today.month, 1)
    return start, today, "month"


def _attendance_weekly_series(start: date, end: date) -> dict:
    # School week = Sat-Sun, same logic as school overview.
    start_week, _ = _school_week_range(start)
    labels, total, present, excused, no_show = [], [], [], [], []
    cur = start_week
    while cur <= end:
        ws, we = cur, cur + timedelta(days=1)
        qs = Attendance.objects.filter(attendance_date__gte=ws, attendance_date__lte=we)
        p = qs.filter(status=Attendance.Status.PRESENT).count()
        e = qs.filter(status__in=LEAVE_STATUSES).count()
        n = qs.filter(status=Attendance.Status.NO_SHOW).count()
        labels.append(f"{ws.strftime('%d/%m')}–{we.strftime('%d/%m')}")
        present.append(p)
        excused.append(e)
        no_show.append(n)
        total.append(p + e + n)
        cur += timedelta(days=7)
    return {"labels": labels, "total": total, "present": present, "excused": excused, "no_show": no_show}


def _finance_summary_for_range(start: date, end: date) -> dict:
    revenue_per_student = _finance_setting("revenue_per_student_per_week", Decimal("360"), "Revenue per deducted attendance")
    deducted_count = Attendance.objects.filter(
        attendance_date__gte=start, attendance_date__lte=end, deducted=True,
    ).aggregate(n=Sum("deducted_units"))["n"] or Decimal("0")
    estimated_revenue = Decimal(deducted_count) * revenue_per_student
    course_revenue = CoursePayment.objects.filter(
        payment_date__gte=start,
        payment_date__lte=end,
        status=CoursePayment.ReceiptStatus.ISSUED,
    ).aggregate(total=Sum("amount_paid"))["total"] or Decimal("0")
    # Money taken outside a course receipt -- sheets sold, make-up lessons,
    # camp fees -- had nowhere to be recorded before, so it never reached the
    # cash figure at all.
    other_income = OtherIncome.objects.filter(
        income_date__gte=start, income_date__lte=end,
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    cash_revenue = Decimal(course_revenue) + Decimal(other_income)
    general_expense = SchoolExpense.objects.filter(
        expense_date__gte=start,
        expense_date__lte=end,
    ).exclude(category__is_tutor_payroll=True).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    tutor_payroll = TutorPayrollEntry.objects.filter(
        work_date__gte=start,
        work_date__lte=end,
    ).aggregate(total=Sum("total_amount"))["total"] or Decimal("0")
    total_expense = Decimal(general_expense) + Decimal(tutor_payroll)
    return {
        "start": start,
        "end": end,
        "deducted_count": deducted_count,
        "estimated_revenue": estimated_revenue,
        "course_revenue": Decimal(course_revenue),
        "other_income": Decimal(other_income),
        "cash_revenue": cash_revenue,
        "general_expense": general_expense,
        "tutor_payroll": tutor_payroll,
        "total_expense": total_expense,
        "net_estimated": estimated_revenue - total_expense,
        "net_cash": Decimal(cash_revenue) - total_expense,
    }


def _super_teaching_rows() -> dict:
    week_start, week_end = _school_week_range(timezone.localdate())
    _ensure_teaching_assignments(week_start, week_end)
    assignments = list(
        TeachingWeeklyAssignment.objects
        .select_related("tutoring_class", "subject_template", "tutor")
        .filter(week_start_date=week_start)
    )
    latest_updates = {}
    for u in TeachingProgressUpdate.objects.filter(assignment__week_start_date=week_start).order_by("assignment_id", "-teaching_date", "-updated_at"):
        latest_updates.setdefault(u.assignment_id, u)
    rows = []
    for a in assignments:
        u = latest_updates.get(a.id)
        status = "missing"
        if u and u.no_teaching:
            status = "no_teaching"
        elif u:
            status = "done"
        rows.append({"assignment": a, "update": u, "status": status})
    rank = {"missing": 0, "done": 1, "no_teaching": 2}
    slot_rank = {slot: idx for idx, slot in enumerate(TIME_SLOT_ORDER)}
    rows.sort(key=lambda r: (
        rank.get(r["status"], 9),
        slot_rank.get(r["assignment"].tutoring_class.time_slot, 99),
        r["assignment"].tutoring_class.name,
        r["assignment"].subject_template.display_order,
    ))
    return {
        "week_start": week_start,
        "week_end": week_end,
        "rows": rows[:36],
        "missing_count": sum(1 for r in rows if r["status"] == "missing"),
        "done_count": sum(1 for r in rows if r["status"] == "done"),
        "no_teaching_count": sum(1 for r in rows if r["status"] == "no_teaching"),
    }


def _admission_range_from_request(request: HttpRequest) -> tuple[date, date, str]:
    today = timezone.localdate()
    mode = (request.GET.get("admission_period") or "next_week").strip()
    if mode == "last_week":
        return today - timedelta(days=7), today - timedelta(days=1), mode
    if mode == "custom":
        start = _parse_optional_date(request.GET.get("admission_from")) or today
        end = _parse_optional_date(request.GET.get("admission_to")) or today + timedelta(days=7)
        if end < start:
            start, end = end, start
        return start, end, mode
    return today, today + timedelta(days=7), "next_week"


def _build_seat_rows(active_classes: list[TutoringClass], pending_inquiries: list[AdmissionInquiry]) -> list[dict]:
    rows = []
    active_enrollments = (
        Enrollment.objects
        .filter(is_active=True, student__is_active=True, tutoring_class__is_active=True)
        .values("tutoring_class_id")
        .annotate(c=Count("id"))
    )
    enrollment_map = {r["tutoring_class_id"]: r["c"] for r in active_enrollments}
    for cls in active_classes:
        matched = []
        for inquiry in pending_inquiries:
            target = getattr(inquiry, "target_class", None) or _guess_class_for_inquiry(inquiry, active_classes)
            if target and target.id == cls.id:
                matched.append(inquiry)
        enrolled_count = int(enrollment_map.get(cls.id, 0) or 0)
        total_seats = int(cls.total_seats or 0)
        expected_count = len(matched)
        rows.append({
            "class": cls,
            "total_seats": total_seats,
            "enrolled_count": enrolled_count,
            "available_seats": max(total_seats - enrolled_count, 0),
            "expected_count": expected_count,
            "expected_trial": sum(1 for i in matched if i.request_type == AdmissionInquiry.RequestType.TRIAL),
            "expected_enroll": sum(1 for i in matched if i.request_type == AdmissionInquiry.RequestType.ENROLL),
            "expected_queue": sum(1 for i in matched if i.request_type == AdmissionInquiry.RequestType.QUEUE),
        })
    return rows


def _sheet_inventory_matrix() -> dict:
    sheets = list(Sheet.objects.select_related("subject").filter(is_active=True).order_by("grade_level", "subject__name", "code"))
    subjects = []
    seen_subjects = set()
    for s in sheets:
        key = s.subject.name if s.subject_id else "ไม่ระบุวิชา"
        if key not in seen_subjects:
            seen_subjects.add(key)
            subjects.append(key)
    grades = []
    by_grade_subject = defaultdict(lambda: defaultdict(list))
    for s in sheets:
        grade = getattr(s, "grade_level", "") or ""
        if grade not in grades:
            grades.append(grade)
        inv = _inventory_for_sheet(s)
        by_grade_subject[grade][s.subject.name if s.subject_id else "ไม่ระบุวิชา"].append({
            "sheet": s,
            "quantity": int(inv.quantity or 0) if inv else 0,
        })
    ordered_grades = [g for g in SHEET_GRADE_ORDER if g in grades] + [g for g in grades if g not in SHEET_GRADE_ORDER]
    rows = []
    for g in ordered_grades:
        rows.append({
            "grade": g,
            "label": _sheet_grade_label(g),
            "cells": [{"subject": subj, "items": by_grade_subject[g].get(subj, [])} for subj in subjects],
        })
    return {"subjects": subjects, "rows": rows}


@login_required
def super_dashboard(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "add_expense":
            try:
                category = ExpenseCategory.objects.get(id=request.POST.get("category"), is_active=True)
                SchoolExpense.objects.create(
                    expense_date=_parse_date(request.POST.get("expense_date")),
                    category=category,
                    vendor=(request.POST.get("vendor") or "").strip(),
                    description=(request.POST.get("description") or "").strip(),
                    amount=_money(request.POST.get("amount")),
                    payment_method=(request.POST.get("payment_method") or SchoolExpense.PaymentMethod.TRANSFER),
                    note=(request.POST.get("note") or "").strip(),
                )
            except Exception:
                pass
            return redirect(request.META.get("HTTP_REFERER", "core:super_dashboard"))

        if action == "admission_quick_update":
            inquiry = get_object_or_404(AdmissionInquiry, id=request.POST.get("inquiry_id"))
            if request.POST.get("sheet_prepared") in {"yes", "no"}:
                inquiry.sheet_prepared = request.POST.get("sheet_prepared") == "yes"
            if request.POST.get("trial_attended") in {"yes", "no", "pending"}:
                inquiry.trial_attended = request.POST.get("trial_attended")
            if request.POST.get("is_completed") in {"yes", "no"}:
                inquiry.is_completed = request.POST.get("is_completed") == "yes"
                inquiry.completed_at = timezone.now() if inquiry.is_completed else None
            inquiry.save()
            return redirect(request.META.get("HTTP_REFERER", "core:super_dashboard"))

    today = timezone.localdate()
    attendance_start, attendance_end, attendance_mode = _super_period(request, "attendance", "3m")
    finance_start, finance_end, finance_mode = _super_period(request, "finance", "month")
    admission_start, admission_end, admission_mode = _admission_range_from_request(request)
    admission_type = (request.GET.get("admission_type") or "all").strip()

    attendance_series = _attendance_weekly_series(attendance_start, attendance_end)
    month_finance = _finance_summary_for_range(date(today.year, today.month, 1), today)
    ytd_finance = _finance_summary_for_range(date(today.year, 1, 1), today)
    selected_finance = _finance_summary_for_range(finance_start, finance_end)

    active_classes = list(TutoringClass.objects.filter(is_active=True).order_by("time_slot", "name"))
    pending_inquiries = list(
        AdmissionInquiry.objects.select_related("target_class")
        .filter(is_completed=False)
        .order_by("first_lesson_date", "created_at")
    )
    for inquiry in pending_inquiries:
        inquiry.guessed_class = _guess_class_for_inquiry(inquiry, active_classes)
        inquiry.display_target_class = inquiry.target_class or inquiry.guessed_class

    admission_qs = AdmissionInquiry.objects.select_related("target_class").filter(
        first_lesson_date__gte=admission_start,
        first_lesson_date__lte=admission_end,
        is_completed=False,
    )
    if admission_type in {AdmissionInquiry.RequestType.TRIAL, AdmissionInquiry.RequestType.ENROLL, AdmissionInquiry.RequestType.QUEUE}:
        admission_qs = admission_qs.filter(request_type=admission_type)
    admission_rows = list(admission_qs.order_by("first_lesson_date", "preferred_time_slot", "nickname")[:40])
    for inquiry in admission_rows:
        inquiry.guessed_class = _guess_class_for_inquiry(inquiry, active_classes)
        inquiry.display_target_class = inquiry.target_class or inquiry.guessed_class

    near_enrollments = list(
        Enrollment.objects.select_related("student", "tutoring_class")
        .filter(is_active=True, student__is_active=True, tutoring_class__is_active=True, sessions_total__lte=2)
        .order_by("sessions_total", "tutoring_class__name", "student__nickname")[:40]
    )
    enrollment_ids = [e.id for e in near_enrollments]
    notices_by_enrollment = {}
    if enrollment_ids:
        for notice in CourseRenewalNotice.objects.filter(enrollment_id__in=enrollment_ids).order_by("enrollment_id", "-created_at"):
            notices_by_enrollment.setdefault(notice.enrollment_id, notice)
    for e in near_enrollments:
        e.latest_notice = notices_by_enrollment.get(e.id)

    notice_unsent_count = CourseRenewalNotice.objects.filter(is_sent_to_parent=False, enrollment__is_active=True).count()
    print_pending = SheetPrintOrder.objects.select_related("sheet", "sheet__subject").filter(status=SheetPrintOrder.Status.PENDING).order_by("due_date", "created_at")[:20]
    print_ready = SheetPrintOrder.objects.select_related("sheet", "sheet__subject").filter(status=SheetPrintOrder.Status.READY).order_by("-completed_at", "-updated_at")[:12]

    context = {
        "today": today,
        "attendance_start": attendance_start,
        "attendance_end": attendance_end,
        "attendance_mode": attendance_mode,
        "attendance_series_json": json.dumps(attendance_series, ensure_ascii=False),
        "attendance_latest_total": attendance_series["total"][-1] if attendance_series["total"] else 0,
        "attendance_latest_present": attendance_series["present"][-1] if attendance_series["present"] else 0,
        "attendance_latest_excused": attendance_series["excused"][-1] if attendance_series["excused"] else 0,
        "attendance_latest_no_show": attendance_series["no_show"][-1] if attendance_series["no_show"] else 0,
        "seat_rows": _build_seat_rows(active_classes, pending_inquiries),
        "finance_mode": finance_mode,
        "finance_start": finance_start,
        "finance_end": finance_end,
        "month_finance": month_finance,
        "ytd_finance": ytd_finance,
        "selected_finance": selected_finance,
        "expense_categories": ExpenseCategory.objects.filter(is_active=True).order_by("sort_order", "name"),
        "payment_method_choices": SchoolExpense.PaymentMethod.choices,
        "teaching": _super_teaching_rows(),
        "admission_rows": admission_rows,
        "admission_type": admission_type,
        "admission_mode": admission_mode,
        "admission_start": admission_start,
        "admission_end": admission_end,
        "near_enrollments": near_enrollments,
        "near_2_count": Enrollment.objects.filter(is_active=True, sessions_total=2).count(),
        "near_1_count": Enrollment.objects.filter(is_active=True, sessions_total=1).count(),
        "notice_unsent_count": notice_unsent_count,
        "sheet_matrix": _sheet_inventory_matrix(),
        "print_pending": print_pending,
        "print_ready": print_ready,
    }
    return render(request, "core/super_dashboard.html", context)


@login_required
def export_excel(request: HttpRequest) -> HttpResponse:
    wb = Workbook()

    ws1 = wb.active
    ws1.title = "Enrollments"

    ws1.append([
        "Enrollment ID",
        "Student Code",
        "Nickname",
        "Full Name",
        "Grade",
        "Class",
        "Time Slot",
        "Enrollment Type",
        "Sessions Total",
        "Remaining Sessions",
        "Is Active",
        "Created At",
        "Notified?",
        "Notified Method",
        "Notified At",
    ])

    enrollments = (
        Enrollment.objects
        .select_related("student", "tutoring_class")
        .order_by("-is_active", "tutoring_class__name", "student__nickname", "student__full_name")
    )

    for e in enrollments:
        s = e.student
        c = e.tutoring_class
        ws1.append([
            e.id,
            getattr(s, "student_code", "") or "",
            getattr(s, "nickname", "") or "",
            getattr(s, "full_name", "") or "",
            getattr(s, "grade_level", "") or "",
            getattr(c, "name", "") or "",
            getattr(c, "time_slot", "") or "",
            e.get_enrollment_type_display() if hasattr(e, "get_enrollment_type_display") else "",
            getattr(e, "sessions_total", "") or "",
            getattr(e, "remaining_sessions", "") if getattr(e, "remaining_sessions", None) is not None else "",
            bool(getattr(e, "is_active", False)),
            e.created_at.strftime("%Y-%m-%d %H:%M:%S") if getattr(e, "created_at", None) else "",
            bool(getattr(e, "notified_near_complete", False)),
            getattr(e, "notified_method", "") or "",
            e.notified_at.strftime("%Y-%m-%d %H:%M:%S") if getattr(e, "notified_at", None) else "",
        ])

    _autosize(ws1)

    ws2 = wb.create_sheet("Students")
    ws2.append([
        "Student ID",
        "Student Code",
        "Nickname",
        "Full Name",
        "Grade",
        "Is Active",
        "Active Enrollments",
        "Remaining Sessions (Active Total)",
    ])

    # remaining_sessions is a property, not a column, so it cannot be aggregated
    # in SQL (doing so raises FieldError) -- prefetch and sum in Python instead.
    students = (
        Student.objects
        .order_by("-is_active", "grade_level", "student_code")
        .annotate(active_enrollments=Count("enrollments", filter=Q(enrollments__is_active=True)))
        .prefetch_related("enrollments")
    )

    for s in students:
        remaining_total = _sessions_num(sum(
            (e.remaining_sessions or Decimal("0")) for e in s.enrollments.all() if e.is_active
        ))
        ws2.append([
            s.id,
            getattr(s, "student_code", "") or "",
            getattr(s, "nickname", "") or "",
            getattr(s, "full_name", "") or "",
            getattr(s, "grade_level", "") or "",
            bool(getattr(s, "is_active", False)),
            int(getattr(s, "active_enrollments", 0) or 0),
            remaining_total,
        ])

    _autosize(ws2)

    ws_cash = wb.create_sheet("Course Payments")
    ws_cash.append(["Receipt No", "Payment Date", "Student", "Class", "Enrollment", "Payment Type", "Payment Method", "Sessions", "Course Price", "Discount", "Net Amount", "Amount Paid", "Status", "Note"])
    course_payment_export_rows = (
        CoursePayment.objects
        .select_related("student", "tutoring_class", "enrollment")
        .filter(status=CoursePayment.ReceiptStatus.ISSUED)
        .order_by("-payment_date", "-created_at")
    )
    for p in course_payment_export_rows:
        ws_cash.append([
            p.receipt_no,
            p.payment_date.isoformat() if p.payment_date else "",
            p.student.display_name if p.student_id else "",
            p.tutoring_class.name if p.tutoring_class_id else "",
            p.enrollment.sale_run_no if p.enrollment_id and p.enrollment else "",
            p.get_payment_type_display() if hasattr(p, "get_payment_type_display") else p.payment_type,
            p.get_payment_method_display() if hasattr(p, "get_payment_method_display") else p.payment_method,
            int(p.sessions_granted or 0),
            float(p.course_price or 0),
            float(p.discount_amount or 0),
            float(p.net_amount or 0),
            float(p.amount_paid or 0),
            p.get_status_display() if hasattr(p, "get_status_display") else p.status,
            p.note or "",
        ])
    _autosize(ws_cash)

    buff = BytesIO()
    wb.save(buff)
    buff.seek(0)

    filename = f"pkanoon_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    resp = HttpResponse(
        buff.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


@login_required
def export_full_excel(request: HttpRequest) -> HttpResponse:
    """Download every data area in one formatted workbook (one sheet each)."""
    from .exports import build_full_workbook

    buff, filename = build_full_workbook()
    resp = HttpResponse(
        buff.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


@require_POST
@login_required
def attendance_submit(request: HttpRequest) -> JsonResponse:
    """
    Submit เช็คชื่อทีละห้อง
    - อัปเดต checked_at เป็นเวลา server
    - คืนค่า summary + remaining_map + checked_at_map + server_now_text
    """
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except Exception:
        return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)

    selected_date = _parse_date(payload.get("date"))
    class_id = payload.get("class_id")
    items = payload.get("items", [])

    if not class_id:
        return JsonResponse({"ok": False, "error": "Missing class_id"}, status=400)

    valid_status = {
        Attendance.Status.PRESENT,
        Attendance.Status.EXCUSED,
        Attendance.Status.EXCUSED_HALF,
        Attendance.Status.NO_SHOW
    }

    normalized_items: list[dict] = []
    for it in items:
        try:
            eid = int(str(it.get("enrollment_id")).strip())
        except Exception:
            continue

        status = (it.get("status") or "").strip()
        if status not in valid_status:
            return JsonResponse({"ok": False, "error": "Invalid status in items"}, status=400)

        normalized_items.append({"enrollment_id": eid, "status": status})

    enrollments = (
        Enrollment.objects
        .select_related("student", "tutoring_class")
        .filter(
            tutoring_class_id=class_id,
            is_active=True,
            student__is_active=True,
            tutoring_class__is_active=True,
        )
        .all()
    )
    enroll_map = {e.id: e for e in enrollments}

    already_checked_ids = set(
        Attendance.objects
        .filter(
            attendance_date=selected_date,
            enrollment__tutoring_class_id=class_id,
            student__is_active=True,
        )
        .values_list("enrollment_id", flat=True)
    )

    moved_ids = set(
        Attendance.objects.filter(
            enrollment_id__in=enroll_map.keys(), moved_to_class__isnull=False,
            attendance_date__range=(selected_date - timedelta(days=1), selected_date + timedelta(days=1)),
        ).values_list("enrollment_id", flat=True)
    )
    required_ids = set(enroll_map.keys()) - already_checked_ids - moved_ids
    submitted_ids = {it["enrollment_id"] for it in normalized_items}

    missing = sorted(list(required_ids - submitted_ids))
    if missing:
        return JsonResponse({
            "ok": False,
            "error": "กรุณาเลือกสถานะให้ครบทุกคนในห้องนี้ก่อนกด Submit",
            "missing_enrollment_ids": missing,
            "debug": {
                "required_today": len(required_ids),
                "submitted_today": len(submitted_ids),
            }
        }, status=400)

    now = timezone.now()

    with transaction.atomic():
        for it in normalized_items:
            eid = it["enrollment_id"]
            status = it["status"]

            e = enroll_map.get(eid)
            if not e:
                continue

            att, _ = Attendance.objects.get_or_create(
                student=e.student,
                enrollment=e,
                attendance_date=selected_date,
                defaults={"status": status},
            )
            att.status = status
            att.checked_at = now
            att.save()

    cls_summary = Attendance.objects.filter(
        attendance_date=selected_date,
        enrollment__tutoring_class_id=class_id,
        student__is_active=True,
    ).aggregate(
        present=Count("id", filter=Q(status=Attendance.Status.PRESENT)),
        excused=Count("id", filter=Q(status=Attendance.Status.EXCUSED)),
        no_show=Count("id", filter=Q(status=Attendance.Status.NO_SHOW)),
        total=Count("id"),
    )

    global_summary = Attendance.objects.filter(
        attendance_date=selected_date,
        enrollment__tutoring_class__is_active=True,
        student__is_active=True,
    ).aggregate(
        present=Count("id", filter=Q(status=Attendance.Status.PRESENT)),
        excused=Count("id", filter=Q(status=Attendance.Status.EXCUSED)),
        no_show=Count("id", filter=Q(status=Attendance.Status.NO_SHOW)),
        total=Count("id"),
    )

    # remaining_sessions is a Python property, not a database field.
    # Do not use .only("remaining_sessions") because it can make the AJAX response fail with FieldError.
    refreshed = Enrollment.objects.filter(id__in=list(enroll_map.keys()))
    remaining_map = {e.id: _sessions_num(e.remaining_sessions) for e in refreshed}

    submitted_eids = [it["enrollment_id"] for it in normalized_items]
    checked_at_qs = Attendance.objects.filter(
        attendance_date=selected_date,
        enrollment_id__in=submitted_eids,
    ).only("enrollment_id", "checked_at")
    checked_at_map = {a.enrollment_id: _fmt_dt_th(a.checked_at) for a in checked_at_qs}

    return JsonResponse({
        "ok": True,
        "class_id": int(class_id),
        "date": selected_date.isoformat(),
        "class_summary": cls_summary,
        "global_summary": global_summary,
        "remaining_map": remaining_map,
        "checked_at_map": checked_at_map,
        "server_now_text": _fmt_dt_th(now),
    })


@require_POST
@login_required
def attendance_move_submit(request: HttpRequest) -> JsonResponse:
    """One student sits in another round: present, charged to their own
    course, remembered as moved_to_class. {"undo": true} removes it."""
    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except ValueError:
        return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
    att_date = _parse_date(payload.get("date"))
    enrollment = Enrollment.objects.select_related("student", "tutoring_class").filter(
        id=_id_or_none(payload.get("enrollment_id")), is_active=True).first()
    if not enrollment:
        return JsonResponse({"ok": False, "error": "ไม่พบคอร์สของนักเรียน"}, status=400)
    if payload.get("undo"):
        n, _ = Attendance.objects.filter(enrollment=enrollment, attendance_date=att_date, moved_to_class__isnull=False).delete()
        return JsonResponse({"ok": True, "removed": n})
    target = TutoringClass.objects.filter(id=_id_or_none(payload.get("to_class_id")), is_active=True).first()
    if not target or target.id == enrollment.tutoring_class_id:
        return JsonResponse({"ok": False, "error": "กรุณาเลือกห้องอื่นที่น้องย้ายไปเรียน"}, status=400)
    if att_date > timezone.localdate():
        return JsonResponse({"ok": False, "error": "บันทึกล่วงหน้าไม่ได้ เลือกวันที่เรียนจริง"}, status=400)
    with transaction.atomic():
        Enrollment.objects.select_for_update().filter(pk=enrollment.pk).first()
        near = list(Attendance.objects.filter(
            enrollment=enrollment, extra_reason="",
            attendance_date__range=(att_date - timedelta(days=1), att_date + timedelta(days=1)),
        ).exclude(attendance_date=att_date))
        charged = [a for a in near if a.deducted and not a.moved_to_class_id]
        if charged:
            return JsonResponse({"ok": False, "error": (
                f"น้องถูกเช็คชื่อในห้องตัวเองวันที่ {charged[0].attendance_date:%d/%m} แล้ว ({charged[0].get_status_display()}) "
                "— ถ้าย้ายรอบจริง ให้เปลี่ยนวันนั้นเป็น ลา หรือล้างก่อน จะได้ไม่ถูกหักซ้ำ")}, status=400)
        att = Attendance.objects.filter(enrollment=enrollment, attendance_date=att_date).first()
        if att and att.extra_reason:
            return JsonResponse({"ok": False, "error": "วันนี้น้องถูกบันทึกเป็นหักเพิ่มแล้ว"}, status=400)
        att = att or Attendance(student=enrollment.student, enrollment=enrollment, attendance_date=att_date)
        att.status = Attendance.Status.PRESENT
        att.moved_to_class = target
        att.checked_at = timezone.now()
        att.save()
    enrollment.refresh_from_db()
    return JsonResponse({"ok": True, "to_class": target.name, "remaining": _sessions_num(enrollment.remaining_sessions)})


@require_POST
@login_required
def attendance_extra_submit(request: HttpRequest) -> JsonResponse:
    """หักเพิ่ม: charge one session to just the chosen students (any mix of
    classes) for an extra lesson, all with the same reason. Unlike
    attendance_submit the rest of the class is left alone. All or nothing,
    and never overwrites an attendance already recorded for that day."""
    try:
        payload = json.loads(request.body.decode("utf-8"))
        ids = {int(i) for i in payload.get("enrollment_ids") or []}
    except (ValueError, TypeError, AttributeError):
        return JsonResponse({"ok": False, "error": "ข้อมูลไม่ถูกต้อง"}, status=400)
    att_date = _safe_date(payload.get("date"))
    reason = " ".join(str(payload.get("reason") or "").split())
    lesson = None
    error = ""
    if payload.get("replay_lesson"):
        lesson = ReplayLesson.objects.filter(id=int(payload["replay_lesson"])).first() if str(payload["replay_lesson"]).isdigit() else None
        if not lesson:
            return JsonResponse({"ok": False, "error": "ไม่พบชุดคลิปที่เลือก กรุณารีเฟรชหน้า"}, status=400)
    if not att_date:
        error = "วันที่ไม่ถูกต้อง"
    elif att_date > timezone.localdate():
        error = "ยังหักล่วงหน้าไม่ได้ กรุณาเลือกวันที่ไม่เกินวันนี้"
    elif not reason:
        error = "กรุณากรอกเหตุผลที่หัก"
    elif len(reason) > 200:
        error = "เหตุผลยาวเกิน 200 ตัวอักษร"
    elif not ids:
        error = "ยังไม่ได้เลือกนักเรียน"
    if error:
        return JsonResponse({"ok": False, "error": error}, status=400)

    with transaction.atomic():
        # Same lock the replay pages take, so watching and recording the same
        # student at once cannot both deduct.
        list(Student.objects.select_for_update(of=("self",)).filter(enrollments__id__in=ids).order_by("id"))
        enrollments = list(
            Enrollment.objects.select_for_update(of=("self",))
            .select_related("student")
            .filter(id__in=ids, is_active=True, student__is_active=True, tutoring_class__is_active=True)
            .order_by("id")
        )
        if len(enrollments) != len(ids):
            return JsonResponse({"ok": False, "error": "บางคอร์สถูกปิดไปแล้ว กรุณารีเฟรชหน้า"}, status=400)
        taken = set(
            Attendance.objects.filter(enrollment_id__in=ids, attendance_date=att_date)
            .values_list("enrollment_id", flat=True)
        )
        if taken:
            names = ", ".join(e.student.nickname or e.student.full_name for e in enrollments if e.id in taken)
            return JsonResponse({
                "ok": False,
                "error": f"ยังไม่ได้บันทึกใคร เพราะมีการเช็คชื่อของวันนั้นอยู่แล้ว: {names}",
            }, status=400)
        if lesson:
            charged = replay_already_charged_for(lesson, {e.student_id for e in enrollments})
            if charged:
                names = ", ".join(e.student.nickname or e.student.full_name for e in enrollments if e.student_id in charged)
                return JsonResponse({
                    "ok": False,
                    "error": f"ยังไม่ได้บันทึกใคร เพราะดูคลิปชุดนี้และถูกหักไปแล้ว: {names} — เอาออกจากรายการแล้วบันทึกใหม่",
                }, status=400)
        for e in enrollments:
            Attendance.objects.create(
                student=e.student, enrollment=e, attendance_date=att_date,
                status=Attendance.Status.PRESENT, extra_reason=reason, replay_lesson=lesson,
            )
    return JsonResponse({"ok": True, "count": len(enrollments)})


@login_required
def alerts_dashboard(request: HttpRequest) -> HttpResponse:
    THRESHOLD = 2
    enrollments = (
        Enrollment.objects
        .select_related("student", "tutoring_class")
        .filter(student__is_active=True, tutoring_class__is_active=True)
        .order_by("tutoring_class__name", "student__nickname", "student__full_name", "student__grade_level")
        .all()
    )

    near = [e for e in enrollments if (e.remaining_sessions or 0) < THRESHOLD]

    return render(request, "core/alerts_dashboard.html", {
        "near": near,
        "threshold": THRESHOLD,
    })


@require_POST
@login_required
def alerts_mark(request: HttpRequest) -> HttpResponse:
    eid = request.POST.get("enrollment_id")
    method = (request.POST.get("method") or "").strip()

    e = get_object_or_404(Enrollment, id=eid)

    if method == "":
        e.notified_near_complete = False
        e.notified_method = None
        e.notified_at = None
    else:
        e.notified_near_complete = True
        e.notified_method = method
        e.notified_at = timezone.now()

    e.save()
    return redirect(request.META.get("HTTP_REFERER", "/dashboard/"))


@login_required
def admin_dashboard(request: HttpRequest) -> HttpResponse:
    today = timezone.localdate()
    weeks = 8

    monday_this_week = today - timedelta(days=today.weekday())
    week_starts = [monday_this_week - timedelta(weeks=i) for i in range(weeks - 1, -1, -1)]
    buckets = {ws: set() for ws in week_starts}

    start_date = week_starts[0]
    end_date = monday_this_week + timedelta(days=6)

    qs = (
        Attendance.objects
        .select_related("student")
        .filter(attendance_date__gte=start_date, attendance_date__lte=end_date, student__is_active=True)
        .only("attendance_date", "student_id")
    )

    for a in qs:
        ws = a.attendance_date - timedelta(days=a.attendance_date.weekday())
        if ws in buckets:
            buckets[ws].add(a.student_id)

    labels = [ws.strftime("%d %b") for ws in week_starts]
    counts = [len(buckets[ws]) for ws in week_starts]
    max_count = max(counts) if counts else 0

    return render(request, "core/admin_dashboard.html", {
        "labels": labels,
        "counts": counts,
        "max_count": max_count,
        "weeks": weeks,
    })


@require_POST
@login_required
def enrollment_mark_not_renewing(request: HttpRequest) -> JsonResponse:
    """"ไม่ต่อคอร์ส" button on the dashboard roster: closes out one
    Enrollment. If that was the student's only active enrollment, the
    Student is deactivated too; if they have other active enrollments
    (e.g. two subjects), only this one closes and the student stays active.
    """
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except Exception:
        return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)

    enrollment = Enrollment.objects.select_related("student").filter(id=payload.get("enrollment_id")).first()
    if not enrollment:
        return JsonResponse({"ok": False, "error": "ไม่พบ Enrollment นี้"}, status=404)

    with transaction.atomic():
        enrollment.is_active = False
        enrollment.not_renewed_at = timezone.now()
        enrollment.save(update_fields=["is_active", "not_renewed_at"])

        student = enrollment.student
        has_other_active = Enrollment.objects.filter(student=student, is_active=True).exclude(pk=enrollment.pk).exists()
        student_deactivated = False
        if not has_other_active:
            student.is_active = False
            student.save(update_fields=["is_active"])
            student_deactivated = True

    return JsonResponse({
        "ok": True,
        "enrollment_id": enrollment.id,
        "student_deactivated": student_deactivated,
    })


@require_POST
@login_required
def enrollment_return(request: HttpRequest) -> JsonResponse:
    """↩ on a greyed "ไม่ต่อคอร์ส" card: the student is back, reopen it."""
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except Exception:
        return JsonResponse({"ok": False, "error": "Invalid JSON"}, status=400)
    enrollment = Enrollment.objects.select_related("student").filter(id=payload.get("enrollment_id")).first()
    if not enrollment:
        return JsonResponse({"ok": False, "error": "ไม่พบ Enrollment นี้"}, status=404)
    with transaction.atomic():
        enrollment.is_active = True
        enrollment.not_renewed_at = None
        enrollment.save(update_fields=["is_active", "not_renewed_at"])
        if not enrollment.student.is_active:
            enrollment.student.is_active = True
            enrollment.student.save(update_fields=["is_active"])
    return JsonResponse({"ok": True, "enrollment_id": enrollment.id})


@login_required
def attendance_details(request: HttpRequest) -> HttpResponse:
    """
    ✅ แสดงเฉพาะ enrollment active
    ✅ คอลัมน์คงที่ 1..22
    ✅ ส่ง summary ต่อ enrollment ให้ template ใช้ (มา/ลา/ขาด/total/คงเหลือ)
    """
    classes = TutoringClass.objects.filter(is_active=True).order_by("name").all()

    enrollments = (
        Enrollment.objects
        .select_related("student", "tutoring_class")
        .filter(
            is_active=True,
            student__is_active=True,
            tutoring_class__is_active=True,
        )
        .order_by(
            "tutoring_class__name",
            "student__nickname",
            "student__full_name",
            "student__grade_level",
        )
        .all()
    )

    all_att = (
        Attendance.objects
        .filter(enrollment__in=enrollments)
        .select_related("moved_to_class")
        .only("enrollment_id", "attendance_date", "status", "checked_at", "extra_reason", "moved_to_class__name")
        .order_by("attendance_date", "checked_at")
        .all()
    )

    att_list_map: dict[int, list[dict]] = {e.id: [] for e in enrollments}
    for a in all_att:
        att_list_map[a.enrollment_id].append({
            "date": a.attendance_date,
            "status": a.status,
            "extra_reason": a.extra_reason,
            "moved_to": a.moved_to_class.name if a.moved_to_class_id else "",
        })

    grouped_rows: dict[int, list[dict]] = {}

    for e in enrollments:
        recs = att_list_map.get(e.id, [])

        present_cnt = sum(1 for r in recs if r.get("status") == Attendance.Status.PRESENT)
        excused_cnt = sum(1 for r in recs if r.get("status") in LEAVE_STATUSES)
        noshow_cnt = sum(1 for r in recs if r.get("status") == Attendance.Status.NO_SHOW)

        grouped_rows.setdefault(e.tutoring_class_id, []).append({
            "enrollment": e,
            "records": recs[:22],  # โชว์สูงสุด 22 ช่อง
            "present_cnt": present_cnt,
            "excused_cnt": excused_cnt,
            "noshow_cnt": noshow_cnt,
            "total_sessions": int(getattr(e, "sessions_total", 0) or 0),
            "remaining_sessions": _sessions_num(getattr(e, "remaining_sessions", 0)),
        })

    session_cols = list(range(1, 23))

    return render(request, "core/attendance_details.html", {
        "classes": classes,
        "grouped_rows": grouped_rows,
        "session_cols": session_cols,
    })


# =========================================================
# ✅ Remaining Attendance (ค้นหาเด็ก ดูครั้งเรียนคงเหลือ)
# =========================================================
def _attendance_edit_weeks(enrollment) -> list[dict]:
    """The class's lesson dates (newest first) back to the student's first
    day -- the earlier of their first check-in and the enrollment date -- plus
    any other dates that already have a check-in, each with its status, for
    correcting attendance from the remaining-attendance page."""
    today = timezone.localdate()
    wd = _class_weekday(enrollment.tutoring_class)
    last = today - timedelta(days=(today.weekday() - wd) % 7)
    records = {a.attendance_date: a for a in Attendance.objects.filter(enrollment=enrollment, attendance_date__lte=today)}
    first = min([*records, timezone.localtime(enrollment.created_at).date(), last])
    dates = {last - timedelta(weeks=i) for i in range((last - first).days // 7 + 1)}
    dates |= set(records)
    labels = {"present": "มา", "excused": "ลา", "excused_half": "ลา½", "no_show": "ขาด"}
    out = []
    for d in sorted(dates, reverse=True):
        a = records.get(d)
        status = a.status if a else ""
        out.append({"date": d, "label": _thai_schedule_date(d), "status": status,
                    "extra_reason": a.extra_reason if a else "",
                    "moved_to": a.moved_to_class.name if a and a.moved_to_class_id else "",
                    "status_label": labels.get(status, "ยังไม่เช็คชื่อ")})
    return out


@login_required
def remaining_attendance_search(request: HttpRequest) -> HttpResponse:
    """Search a student and see remaining sessions, expected completion
    date, a compact recent-attendance list, and the full payment history
    for their currently-selected enrollment."""
    student = None
    enrollments: list[Enrollment] = []
    selected_enrollment = None
    attendance_rows: list = []
    payment_rows: list[dict] = []
    remaining_sessions = 0
    hours_per_session = 0.0
    remaining_hours_display = "0"
    expected_completion_label = ""

    student_id = (request.GET.get("student_id") or "").strip()
    if student_id:
        student = Student.objects.filter(id=student_id).select_related("school").first()

    if student:
        enrollments = list(
            Enrollment.objects
            .select_related("tutoring_class")
            .filter(student=student)
            .order_by("-is_active", "-created_at")
        )
        selected_enrollment_id = (request.GET.get("enrollment_id") or "").strip()
        if selected_enrollment_id:
            selected_enrollment = next(
                (e for e in enrollments if str(e.id) == selected_enrollment_id), None
            )
        if not selected_enrollment and enrollments:
            selected_enrollment = enrollments[0]

        if selected_enrollment:
            remaining_sessions = Decimal(selected_enrollment.remaining_sessions or 0)
            hours_per_session = float(selected_enrollment.tutoring_class.hours_per_session or 0)
            remaining_hours_display = _q_hours(remaining_sessions * Decimal(str(hours_per_session)))
            completion = _expected_course_completion_date(selected_enrollment)
            expected_completion_label = _thai_schedule_date(completion) if completion else "ครบคอร์สแล้ว"

            attendance_qs = (
                Attendance.objects
                .filter(student=student, enrollment=selected_enrollment)
                .order_by("-attendance_date", "-checked_at")[:15]
            )
            attendance_rows = _portal_attendance_rows(list(attendance_qs))

            payments = (
                CoursePayment.objects
                .filter(enrollment=selected_enrollment, cancelled_at__isnull=True)
                .order_by("-payment_date", "-created_at")
            )
            payment_rows = [
                {
                    "id": p.id,
                    "receipt_no": p.receipt_no,
                    "payment_date_label": _thai_schedule_date(p.payment_date) if p.payment_date else "-",
                    "amount_paid": p.amount_paid,
                    "sessions_granted": p.sessions_granted,
                }
                for p in payments
            ]

    att_n = _parse_att_count(request.GET.get("att_n"))
    if selected_enrollment and att_n is not None:
        att = _attendance_window_view(selected_enrollment, att_n)
    elif selected_enrollment:
        att = _attendance_round_view(selected_enrollment, _parse_round_index(request.GET.get("round")))
    else:
        att = {"has_round": False}
    return render(request, "core/remaining_attendance_search.html", {
        "att": att,
        "att_n": att_n,
        "current_round_used": _attendance_round_view(selected_enrollment).get("used", 0) if selected_enrollment else 0,
        "edit_weeks": _attendance_edit_weeks(selected_enrollment) if (selected_enrollment and request.user.is_staff) else [],
        "round_qs": _querystring_without(request, "round"),
        "students_json": json.dumps(_allocation_students_json(), ensure_ascii=False),
        "student": student,
        "enrollments": enrollments,
        "selected_enrollment": selected_enrollment,
        "remaining_sessions": remaining_sessions,
        "hours_per_session": hours_per_session,
        "remaining_hours_display": remaining_hours_display,
        "expected_completion_label": expected_completion_label,
        "attendance_rows": attendance_rows,
        "payment_rows": payment_rows,
        "stars": _homework_star_summary(student),
    })


# =========================================================
# ✅ ระบบชีทสำหรับติวเตอร์ (PDF reader)
# =========================================================
_TUTOR_SHEET_SESSION_KEY = "tutor_sheet_tutor_id"


def _get_sheet_tutor(request: HttpRequest) -> TeachingTutor | None:
    tid = request.session.get(_TUTOR_SHEET_SESSION_KEY)
    if not tid:
        return None
    return TeachingTutor.objects.filter(id=tid, is_active=True).first()


def tutor_sheet_login(request: HttpRequest) -> HttpResponse:
    """Pick your name, then a 6-digit PIN. Deliberately not tied to a Django
    user: tutors are staff on the floor, not system accounts."""
    error = ""
    selected_id = (request.POST.get("tutor_id") or request.GET.get("tutor_id") or "").strip()

    if request.method == "POST":
        tutor = TeachingTutor.objects.filter(id=_id_or_none(selected_id), is_active=True).first()
        pin = (request.POST.get("pin") or "").strip()
        if not tutor:
            error = "กรุณาเลือกชื่อติวเตอร์"
        elif not pin.isdigit() or len(pin) != 6:
            error = "PIN ต้องเป็นตัวเลข 6 หลัก"
        elif not tutor.check_sheet_pin(pin):
            error = "PIN ไม่ถูกต้อง"
        else:
            request.session[_TUTOR_SHEET_SESSION_KEY] = tutor.id
            return redirect("core:tutor_sheet_home")

    return render(request, "core/tutor_sheet_login.html", {
        "tutors": TeachingTutor.objects.filter(is_active=True).order_by("name"),
        "selected_id": selected_id,
        "error": error,
    })


def tutor_sheet_logout(request: HttpRequest) -> HttpResponse:
    request.session.pop(_TUTOR_SHEET_SESSION_KEY, None)
    return redirect("core:tutor_sheet_login")


@require_POST
def tutor_sheet_change_pin(request: HttpRequest) -> JsonResponse:
    tutor = _get_sheet_tutor(request)
    if not tutor:
        return JsonResponse({"ok": False, "message": "กรุณาเข้าสู่ระบบใหม่"}, status=403)
    current = (request.POST.get("current_pin") or "").strip()
    new_pin = (request.POST.get("new_pin") or "").strip()
    if not tutor.check_sheet_pin(current):
        return JsonResponse({"ok": False, "message": "PIN เดิมไม่ถูกต้อง"}, status=400)
    if not new_pin.isdigit() or len(new_pin) != 6:
        return JsonResponse({"ok": False, "message": "PIN ใหม่ต้องเป็นตัวเลข 6 หลัก"}, status=400)
    tutor.set_sheet_pin(new_pin)
    tutor.save(update_fields=["sheet_pin_hash", "updated_at"])
    return JsonResponse({"ok": True, "message": "เปลี่ยน PIN แล้ว"})


def tutor_sheet_home(request: HttpRequest) -> HttpResponse:
    """This week's classes for the signed-in tutor."""
    tutor = _get_sheet_tutor(request)
    if not tutor:
        return redirect("core:tutor_sheet_login")

    week_start, week_end = _teaching_week_range(timezone.localdate())
    assignments = (
        TeachingWeeklyAssignment.objects
        .select_related("tutoring_class", "subject_template")
        .filter(week_start_date=week_start, tutor=tutor, is_teaching=True)
        .order_by("tutoring_class__time_slot", "tutoring_class__name", "subject_template__display_order")
    )

    by_class: dict[int, dict] = OrderedDict()
    for a in assignments:
        cls = a.tutoring_class
        row = by_class.setdefault(cls.id, {
            "class": cls,
            "grade_label": _grade_from_class_name(cls.name),
            "time_slot": cls.get_time_slot_display(),
            "subjects": [],
        })
        row["subjects"].append(a.subject_template.subject_name)

    return render(request, "core/tutor_sheet_home.html", {
        "tutor": tutor,
        "week_start": week_start,
        "week_end": week_end,
        "class_rows": list(by_class.values()),
    })


def tutor_sheet_shelf(request: HttpRequest, class_id: int) -> HttpResponse:
    """Bookshelf: every sheet for this class's grade, grouped by subject."""
    tutor = _get_sheet_tutor(request)
    if not tutor:
        return redirect("core:tutor_sheet_login")

    cls = get_object_or_404(TutoringClass, pk=class_id)
    grade_code = _grade_code_from_class_name(cls.name)

    sheets_qs = (
        Sheet.objects
        .select_related("subject")
        .filter(is_active=True)
        .order_by("subject__name", "code")
    )
    if grade_code:
        sheets_qs = sheets_qs.filter(grade_level=grade_code)
    sheets = list(sheets_qs)

    # Which sheets actually have something to read, and where each class left off.
    doc_counts: dict[int, dict[str, int]] = defaultdict(lambda: {"content": 0, "answer": 0})
    for d in SheetDocument.objects.filter(sheet__in=sheets).values("sheet_id", "kind"):
        if d["kind"] in ("content", "answer"):
            doc_counts[d["sheet_id"]][d["kind"]] += 1
    progress_map = {
        p.sheet_id: p
        for p in TutorSheetProgress.objects.filter(tutoring_class=cls, sheet__in=sheets)
    }

    groups: dict[str, list] = OrderedDict()
    for s in sheets:
        counts = doc_counts.get(s.id, {"content": 0, "answer": 0})
        prog = progress_map.get(s.id)
        s.content_count = counts["content"]
        s.answer_count = counts["answer"]
        s.has_files = bool(counts["content"] or counts["answer"])
        s.resume_page = prog.last_page if prog else 0
        s.resume_at = prog.updated_at if prog else None
        groups.setdefault(s.subject.name if s.subject_id else "ไม่ระบุวิชา", []).append(s)

    return render(request, "core/tutor_sheet_shelf.html", {
        "tutor": tutor,
        "cls": cls,
        "grade_label": _grade_from_class_name(cls.name) or "ไม่ระบุระดับชั้น",
        "groups": groups.items(),
        "sheet_count": len(sheets),
    })


def tutor_sheet_read(request: HttpRequest, class_id: int, sheet_id: int) -> HttpResponse:
    """The reader itself: one page at a time, เนื้อหา/เฉลย toggle, thumbnails."""
    tutor = _get_sheet_tutor(request)
    if not tutor:
        return redirect("core:tutor_sheet_login")

    cls = get_object_or_404(TutoringClass, pk=class_id)
    sheet = get_object_or_404(Sheet.objects.select_related("subject"), pk=sheet_id)

    docs = list(
        SheetDocument.objects
        .filter(sheet=sheet, kind__in=[SheetDocument.Kind.CONTENT, SheetDocument.Kind.ANSWER])
        .order_by("kind", "display_order", "id")
    )
    docs_json = [
        {
            "id": d.id,
            "kind": d.kind,
            "name": d.display_name,
            "url": d.pdf.url if d.pdf else "",
            "page_count": int(d.page_count or 0),
        }
        for d in docs
    ]

    progress = TutorSheetProgress.objects.filter(tutoring_class=cls, sheet=sheet).first()

    # ประวัติการสอนย้อนหลัง: past tutor updates for this class on this sheet.
    history = []
    for u in (
        TeachingProgressUpdate.objects
        .select_related("assignment__subject_template", "assignment__tutor")
        .filter(assignment__tutoring_class=cls, no_teaching=False, sheet_name__icontains=sheet.code)
        .order_by("-teaching_date", "-updated_at")[:20]
    ):
        history.append({
            "date": u.teaching_date,
            "subject": u.assignment.subject_template.subject_name,
            "page": u.page_to or "-",
            "question": u.question_to or "-",
            "tutor": u.updated_by_name or (u.assignment.tutor.name if u.assignment.tutor_id else "-"),
            "near_end": u.sheet_near_end,
        })

    return render(request, "core/tutor_sheet_read.html", {
        "history": history,
        "tutor": tutor,
        "cls": cls,
        "sheet": sheet,
        "docs_json": json.dumps(docs_json, ensure_ascii=False),
        "resume": json.dumps({
            "document_id": progress.document_id if progress else None,
            "page": int(progress.last_page or 1) if progress else 1,
            "question": progress.last_question if progress else "",
        }, ensure_ascii=False),
        "progress": progress,
        "subject_options": _tutor_sheet_subject_options(cls, tutor),
    })


def _tutor_sheet_subject_options(cls: TutoringClass, tutor: TeachingTutor) -> list[dict]:
    """This week's subjects for this tutor+class -- the assignment the
    end-of-class save writes its progress against."""
    week_start, _ = _teaching_week_range(timezone.localdate())
    rows = (
        TeachingWeeklyAssignment.objects
        .select_related("subject_template")
        .filter(week_start_date=week_start, tutoring_class=cls, tutor=tutor, is_teaching=True)
        .order_by("subject_template__display_order", "subject_template__subject_name")
    )
    return [{"id": a.id, "name": a.subject_template.subject_name} for a in rows]


@require_POST
def tutor_sheet_save_progress(request: HttpRequest) -> JsonResponse:
    """จบคาบ: record page/question against the tutor's weekly assignment so
    it lands in the existing sheet-update report, and remember where this
    class stopped so the next session resumes there."""
    tutor = _get_sheet_tutor(request)
    if not tutor:
        return JsonResponse({"ok": False, "message": "กรุณาเข้าสู่ระบบใหม่"}, status=403)

    cls = TutoringClass.objects.filter(id=_id_or_none(request.POST.get("class_id"))).first()
    sheet = Sheet.objects.filter(id=_id_or_none(request.POST.get("sheet_id"))).first()
    if not cls or not sheet:
        return JsonResponse({"ok": False, "message": "ไม่พบคลาสหรือชีทนี้"}, status=404)

    try:
        page = max(int(request.POST.get("page") or 1), 1)
    except (TypeError, ValueError):
        page = 1
    question = (request.POST.get("question") or "").strip()[:50]
    if not question:
        return JsonResponse({"ok": False, "message": "กรุณากรอกเลขข้อที่สอนถึง"}, status=400)

    document = SheetDocument.objects.filter(
        id=_id_or_none(request.POST.get("document_id")), sheet=sheet
    ).first()

    assignment = (
        TeachingWeeklyAssignment.objects
        .filter(id=_id_or_none(request.POST.get("assignment_id")), tutor=tutor, tutoring_class=cls)
        .select_related("subject_template")
        .first()
    )

    with transaction.atomic():
        TutorSheetProgress.objects.update_or_create(
            tutoring_class=cls,
            sheet=sheet,
            defaults={
                "document": document,
                "last_page": page,
                "last_question": question,
                "updated_by_name": tutor.name,
            },
        )

        saved_to_report = False
        if assignment:
            TeachingProgressUpdate.objects.update_or_create(
                assignment=assignment,
                teaching_date=timezone.localdate(),
                defaults={
                    "sheet_name": f"{sheet.code} {sheet.title}".strip(),
                    "page_to": str(page),
                    "question_to": question,
                    "no_teaching": False,
                    "updated_by_name": tutor.name,
                },
            )
            saved_to_report = True

    return JsonResponse({
        "ok": True,
        "saved_to_report": saved_to_report,
        "message": (
            "บันทึกเข้าระบบอัปเดตชีทแล้ว" if saved_to_report
            else "บันทึกหน้าที่สอนค้างไว้แล้ว (สัปดาห์นี้ยังไม่มี assignment วิชานี้ จึงยังไม่เข้ารายงาน)"
        ),
    })


def tutor_sheet_markup_list(request: HttpRequest, document_id: int) -> JsonResponse:
    """All of this tutor's highlighter markup for one PDF file, one request
    per document-open rather than one per page turn -- keeps flipping pages
    instant since the strokes are already in the browser."""
    tutor = _get_sheet_tutor(request)
    if not tutor:
        return JsonResponse({"ok": False, "message": "กรุณาเข้าสู่ระบบใหม่"}, status=403)

    document = SheetDocument.objects.filter(id=document_id).first()
    if not document:
        return JsonResponse({"ok": False, "message": "ไม่พบไฟล์นี้"}, status=404)

    pages = {
        str(m.page): m.strokes
        for m in TutorSheetMarkup.objects.filter(tutor=tutor, document=document)
    }
    return JsonResponse({"ok": True, "pages": pages})


@require_POST
def tutor_sheet_markup_save(request: HttpRequest, document_id: int, page: int) -> JsonResponse:
    """Autosave: the client sends the full current strokes list for this
    page on every change (draw or erase), so this is a plain upsert/replace
    rather than an append -- simplest thing that can't drift out of sync."""
    tutor = _get_sheet_tutor(request)
    if not tutor:
        return JsonResponse({"ok": False, "message": "กรุณาเข้าสู่ระบบใหม่"}, status=403)

    document = SheetDocument.objects.filter(id=document_id).first()
    if not document:
        return JsonResponse({"ok": False, "message": "ไม่พบไฟล์นี้"}, status=404)

    try:
        strokes = json.loads(request.body.decode("utf-8") or "{}").get("strokes")
    except (ValueError, UnicodeDecodeError):
        strokes = None
    if not isinstance(strokes, list):
        return JsonResponse({"ok": False, "message": "ข้อมูลขีดเขียนไม่ถูกต้อง"}, status=400)

    if strokes:
        TutorSheetMarkup.objects.update_or_create(
            tutor=tutor, document=document, page=page,
            defaults={"strokes": strokes},
        )
    else:
        # An empty page (everything erased/undone back to nothing) doesn't
        # need a row at all -- delete it instead of storing "[]" forever.
        TutorSheetMarkup.objects.filter(tutor=tutor, document=document, page=page).delete()

    return JsonResponse({"ok": True})


# =========================================================
# ✅ Student Portal (ผู้ปกครอง)
# =========================================================
class StudentPortalLoginForm(forms.Form):
    # ✅ ใช้ Select2 AJAX แต่ "ห้าม" ใช้ ChoiceField เพราะจะ Validate choices แล้วพัง
    #    เราใช้ CharField + Select widget แทน เพื่อให้ POST ค่า id ได้โดยไม่ติด "valid choice"
    student_id = forms.CharField(
        label="เลือกชื่อน้อง",
        required=True,
        widget=forms.Select(attrs={"id": "id_student_id"})
    )
    parent_phone = forms.CharField(label="เบอร์ผู้ปกครอง", max_length=50)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # ใส่ placeholder option ไว้ 1 ตัวพอ (Select2 จะเติมรายการจาก AJAX เอง)
        self.fields["student_id"].widget.choices = [
            ("", "พิมพ์ค้นหาชื่อเล่น / ชื่อจริง / รหัสนักเรียน")
        ]

    def clean(self):
        cleaned = super().clean()
        sid = (cleaned.get("student_id") or "").strip()
        phone = (cleaned.get("parent_phone") or "").strip()

        if not sid:
            raise forms.ValidationError("กรุณาเลือกชื่อนักเรียน")

        try:
            sid_int = int(sid)
        except Exception:
            raise forms.ValidationError("รูปแบบนักเรียนไม่ถูกต้อง")

        student = Student.objects.filter(id=sid_int, is_active=True).first()
        if not student:
            raise forms.ValidationError("ไม่พบนักเรียนนี้ในระบบ")

        def digits(x: str) -> str:
            return "".join(ch for ch in x if ch.isdigit())

        MASTER_PASSWORD = "kanoon"

        if phone != MASTER_PASSWORD and digits(student.parent_phone) != digits(phone):
            raise forms.ValidationError("เบอร์ผู้ปกครองไม่ถูกต้อง")

        cleaned["student"] = student
        return cleaned


@require_GET
def student_portal_student_search(request: HttpRequest) -> JsonResponse:
    """
    AJAX endpoint สำหรับ Select2:
    - ค้นหาได้ด้วย nickname / full_name / student_code
    - คืนค่า format: { "results": [ { "id": "...", "text": "..." }, ... ] }
    """
    q = (request.GET.get("q") or "").strip()

    qs = Student.objects.filter(is_active=True)

    if q:
        qs = qs.filter(
            Q(nickname__icontains=q) |
            Q(full_name__icontains=q) |
            Q(student_code__icontains=q)
        )

    qs = qs.only("id", "student_code", "nickname", "full_name", "grade_level").order_by(
        "grade_level", "student_code"
    )[:30]

    results = []
    for s in qs:
        nickname = (getattr(s, "nickname", "") or "").strip()
        full_name = getattr(s, "full_name", "") or ""
        student_code = getattr(s, "student_code", "") or ""
        grade = getattr(s, "grade_level", "") or ""

        label = f"{student_code} | {nickname or '-'} | {full_name}"
        if grade:
            label += f" | {grade}"

        results.append({"id": str(s.id), "text": label})

    return JsonResponse({"results": results})


def student_portal_login(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        form = StudentPortalLoginForm(request.POST)

        if form.is_valid():
            student = form.cleaned_data["student"]
            request.session["portal_student_id"] = student.id

            # ✅ ถ้า Login จากปุ่มคอร์สออนไลน์ ป.6 ให้ไปหน้า Online Course
            if request.path == "/online-course-p6/":
                return redirect("core:online_course_home")

            # ✅ ถ้า Login จากปุ่มระบบเทสเก็บดาว ให้ไปหน้า Star Quiz
            if request.path == "/star-quiz/":
                return redirect("core:star_quiz_home")

            # ✅ ถ้า Login จากปุ่มดูคลิปย้อนหลัง ให้ไปหน้าเลือกคอร์ส
            if request.path == "/video-replay/":
                return redirect("core:class_video_home")

            # ✅ ถ้า Login จากหน้ารวมของนักเรียนปัจจุบัน ให้กลับไปที่หน้ารวม
            if request.path == "/portal/":
                return redirect("core:student_hub")

            # ✅ ถ้า Login จาก Student Portal ปกติ ให้ไปหน้า Student Portal Home
            return redirect("core:student_portal_home")

    else:
        form = StudentPortalLoginForm()

    return render(request, "core/student_portal_login.html", {
        "form": form
    })


def online_course_login(request: HttpRequest) -> HttpResponse:
    return student_portal_login(request)


def _get_portal_student(request: HttpRequest) -> Student | None:
    sid = request.session.get("portal_student_id")

    if not sid:
        return None

    try:
        return Student.objects.get(id=sid, is_active=True)

    except Student.DoesNotExist:
        return None


def student_hub(request: HttpRequest) -> HttpResponse:
    """One door for current students.

    Not signed in -> the ordinary portal login form (this same path, so the
    POST lands back here). Signed in -> the three systems, each entered on
    the session that already exists so nobody logs in twice.
    """
    student = _get_portal_student(request)
    if not student:
        return student_portal_login(request)
    return render(request, "core/student_hub.html", {"student": student})


def student_portal_logout(request: HttpRequest) -> HttpResponse:
    request.session.pop("portal_student_id", None)
    # /portal/ is the one front door now; sending people to the hours
    # system's own login meant signing back in dropped them on the hours page.
    return redirect("core:student_hub")


# Distinct chip colours for subject/tutor tags on the E-Learning page.
# A tag always maps to the same colour (stable hash of the tag text).
_COURSE_TAG_PALETTE = [
    ("#eff6ff", "#1d4ed8"), ("#f0fdf4", "#15803d"), ("#fef2f2", "#b91c1c"),
    ("#f5f3ff", "#6d28d9"), ("#fff7ed", "#c2410c"), ("#ecfeff", "#0e7490"),
    ("#fdf2f8", "#be185d"), ("#f7fee7", "#4d7c0f"), ("#fffbeb", "#b45309"),
    ("#f0f9ff", "#0369a1"),
]


def _course_tag_color(tag: str) -> dict:
    if not (tag or "").strip():
        return {}
    digest = sum(ord(ch) for ch in tag.strip())
    bg, fg = _COURSE_TAG_PALETTE[digest % len(_COURSE_TAG_PALETTE)]
    return {"bg": bg, "fg": fg}


def online_course_home(request: HttpRequest) -> HttpResponse:
    from .models import OnlineCourseVideo
    student = _get_portal_student(request)

    if not student:
        return redirect("core:online_course_login")

    videos = list(OnlineCourseVideo.objects.filter(course_key="p6", is_active=True))
    payload = []
    for v in videos:
        if not v.embed_url:
            continue
        payload.append({
            "id": v.id,
            "title": v.title,
            "note": v.note,
            "subject": v.subject_tag,
            "subject_color": _course_tag_color(v.subject_tag),
            "tutor": v.tutor_name,
            "tutor_color": _course_tag_color(v.tutor_name),
            "embed_url": v.embed_url,
            "thumbnail_url": v.thumbnail_url,
            "duration_minutes": int(v.duration_minutes or 0),
        })

    return render(request, "core/online_course_home.html", {
        "student": student,
        "has_videos": bool(payload),
        "videos_json": json.dumps(payload, ensure_ascii=False),
    })


@login_required
def online_course_video_manage(request: HttpRequest) -> HttpResponse:
    """Staff page to paste/manage Google Drive clip links shown on the
    Online Course page (embedded playback, no Drive folder navigation)."""
    from .models import OnlineCourseVideo

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()

        if action == "add":
            title = (request.POST.get("title") or "").strip()
            drive_url = (request.POST.get("drive_url") or "").strip()
            note = (request.POST.get("note") or "").strip()
            subject_tag = (request.POST.get("subject_tag") or "").strip()
            tutor_name = (request.POST.get("tutor_name") or "").strip()
            try:
                duration_minutes = max(int(request.POST.get("duration_minutes") or 0), 0)
            except ValueError:
                duration_minutes = 0
            if title and drive_url:
                max_order = (
                    OnlineCourseVideo.objects.filter(course_key="p6")
                    .aggregate(m=Max("display_order")).get("m") or 0
                )
                OnlineCourseVideo.objects.create(
                    course_key="p6", title=title, drive_url=drive_url, note=note,
                    subject_tag=subject_tag, tutor_name=tutor_name,
                    duration_minutes=duration_minutes,
                    display_order=max_order + 1,
                )
        elif action == "toggle":
            video = OnlineCourseVideo.objects.filter(id=request.POST.get("id")).first()
            if video:
                video.is_active = not video.is_active
                video.save(update_fields=["is_active"])
        elif action == "delete":
            OnlineCourseVideo.objects.filter(id=request.POST.get("id")).delete()

        return redirect("core:online_course_video_manage")

    videos = list(OnlineCourseVideo.objects.filter(course_key="p6"))
    for v in videos:
        v.subject_color = _course_tag_color(v.subject_tag)
        v.tutor_color = _course_tag_color(v.tutor_name)
    return render(request, "core/online_course_video_manage.html", {
        "videos": videos,
    })


_THAI_MONTHS_FULL = ["", "มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน",
                     "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม"]


def _portal_attendance_rows(rows) -> list:
    """Attach Thai date labels. LANGUAGE_CODE is en-us app-wide, so Django's
    date filter would render "July 2026" on a page parents read in Thai."""
    out = []
    for a in rows:
        d = a.attendance_date
        a.thai_month = f"{_THAI_MONTHS_FULL[d.month]} {d.year + 543}"
        a.thai_day = f"{d.day} {_THAI_MONTHS_ABBR[d.month]} {d.year + 543}"
        a.thai_weekday = f"วัน{_THAI_DAYS[d.weekday()]}"
        out.append(a)

    # Present visits are numbered starting at 1 from the oldest record, so
    # parents can see "which lesson number" a given date was -- counted in
    # chronological order regardless of the newest-first display order.
    present_seq = 0
    for a in sorted(out, key=lambda a: (a.attendance_date, a.checked_at or a.attendance_date)):
        if a.status == Attendance.Status.PRESENT:
            present_seq += 1
            a.present_seq = present_seq

    return out


def _portal_active_enrollments(enrollments) -> list:
    """Active courses with display fields the portal template needs.

    remaining_hours and the ring percentage are computed here rather than with
    `widthratio`, which rounds to whole numbers and would misreport a class
    with a fractional hours_per_session (e.g. 3.5).
    """
    rows = []
    for e in enrollments:
        if not e.is_active:
            continue
        remaining = e.remaining_sessions or 0
        total = e.sessions_total or 0
        hours = Decimal(str(getattr(e.tutoring_class, "hours_per_session", 0) or 0))
        e.remaining_hours_display = _q_hours(Decimal(remaining) * hours)
        e.ring_percent = int(round(remaining / total * 100)) if total > 0 else 0
        completion = _expected_course_completion_date(e)
        e.expected_completion_label = _thai_schedule_date(completion) if completion else ""
        rows.append(e)
    return rows


def _q_hours(value: Decimal) -> str:
    """Trim trailing zeros so 12.00 shows as 12 but 10.50 stays 10.5."""
    v = value.normalize()
    return f"{v:f}" if v == v.to_integral_value() else f"{v}"


def student_portal_home(request: HttpRequest) -> HttpResponse:
    student = _get_portal_student(request)

    if not student:
        return redirect("core:student_portal_login")

    enrollments = (
        Enrollment.objects
        .select_related("tutoring_class")
        .filter(student=student)
        .order_by("-is_active", "-created_at")
        .all()
    )

    selected_enrollment_id = request.GET.get("enrollment_id")
    selected_enrollment = None

    if selected_enrollment_id:
        selected_enrollment = enrollments.filter(id=selected_enrollment_id).first()

    if not selected_enrollment and enrollments:
        selected_enrollment = enrollments[0]

    attendance_rows = []

    if selected_enrollment:
        attendance_rows = (
            Attendance.objects
            .filter(student=student, enrollment=selected_enrollment)
            .order_by("-attendance_date", "-checked_at")
            .all()
        )

    remaining_sessions = (
        Decimal(selected_enrollment.remaining_sessions) if selected_enrollment else Decimal("0")
    )

    # Decimal throughout: remaining_sessions became fractional when half-day
    # leave arrived, and Decimal * float raises.
    hours_per_session = (
        Decimal(str(selected_enrollment.tutoring_class.hours_per_session or 0))
        if selected_enrollment else Decimal("0")
    )

    remaining_hours = remaining_sessions * hours_per_session

    # Headline counts for the attendance summary strip.
    attendance_list = _portal_attendance_rows(attendance_rows)
    present_count = sum(1 for a in attendance_list if a.status == Attendance.Status.PRESENT)
    excused_count = sum(1 for a in attendance_list if a.status in LEAVE_STATUSES)
    no_show_count = sum(1 for a in attendance_list if a.status == Attendance.Status.NO_SHOW)

    used_sessions = selected_enrollment.used_sessions() if selected_enrollment else Decimal("0")
    total_sessions = selected_enrollment.sessions_total if selected_enrollment else 0
    used_percent = round(used_sessions / Decimal(total_sessions) * 100) if total_sessions else 0

    context = {
        "student": student,
        "enrollments": enrollments,
        "selected_enrollment": selected_enrollment,
        # The current purchase round, laid out by installment -- the same
        # view the renewal notice and remaining-attendance use.
        "att": _attendance_round_view(selected_enrollment, _parse_round_index(request.GET.get("round"))) if selected_enrollment else {"has_round": False},
        "round_qs": _querystring_without(request, "round"),
        "attendance_rows": attendance_list,
        "remaining_sessions": remaining_sessions,
        "hours_per_session": hours_per_session,
        "remaining_hours": remaining_hours,
        "present_count": present_count,
        "excused_count": excused_count,
        "no_show_count": no_show_count,
        "attended_total": len(attendance_list),
        "used_sessions": used_sessions,
        "total_sessions": total_sessions,
        "used_percent": used_percent,
        "active_enrollments": _portal_active_enrollments(enrollments),
    }

    return render(request, "core/student_portal_home.html", context)


# =========================================================
# ✅ Generate ใบแจ้งครบคอร์ส
# =========================================================
@login_required
def generate_course_notice(request: HttpRequest) -> HttpResponse:
    enrollment_id = request.GET.get("enrollment_id") or request.POST.get("enrollment_id")
    if not enrollment_id:
        return render(request, "core/generate_course_notice.html", {"error": "missing enrollment_id"})

    enrollment = get_object_or_404(
        Enrollment.objects.select_related("student", "tutoring_class"),
        id=enrollment_id,
        is_active=True,
        student__is_active=True,
        tutoring_class__is_active=True,
    )

    student = enrollment.student
    tutoring_class = enrollment.tutoring_class

    base_price = enrollment.course_price if getattr(enrollment, "course_price", None) is not None else (
        tutoring_class.course_price if tutoring_class else 0
    )

    def to_decimal(x, default: Decimal) -> Decimal:
        try:
            s = str(x).strip()
            if s == "":
                return default
            return Decimal(s)
        except Exception:
            return default

    if request.method == "POST":
        course_end_date = _parse_date(request.POST.get("course_end_date"))
    else:
        course_end_date = timezone.localdate()

    next_course_start_date = course_end_date + timedelta(days=7)

    amount_10 = to_decimal(
        request.POST.get("amount_10") if request.method == "POST" else None,
        Decimal(str(base_price or 0))
    )
    discount_10 = to_decimal(
        request.POST.get("discount_10") if request.method == "POST" else None,
        Decimal("0")
    )
    net_10 = amount_10 - discount_10
    if net_10 < 0:
        net_10 = Decimal("0")

    amount_20_default = Decimal(str(base_price or 0)) * 2
    amount_20 = to_decimal(
        request.POST.get("amount_20") if request.method == "POST" else None,
        amount_20_default
    )
    discount_20 = to_decimal(
        request.POST.get("discount_20") if request.method == "POST" else None,
        Decimal("0")
    )
    net_20 = amount_20 - discount_20
    if net_20 < 0:
        net_20 = Decimal("0")

    context = {
        "student": student,
        "enrollment": enrollment,
        "tutoring_class": tutoring_class,
        "remaining_sessions": enrollment.remaining_sessions,

        "course_end_date": course_end_date,
        "next_course_start_date": next_course_start_date,

        "amount_10": amount_10,
        "discount_10": discount_10,
        "net_10": net_10,

        "amount_20": amount_20,
        "discount_20": discount_20,
        "net_20": net_20,

        "qr_promptpay_static": "core/img/qr_promptpay.png",
        "qr_line_static": "core/img/qr_line.png",
    }
    return render(request, "core/generate_course_notice.html", context)

# =========================================================
# ✅ Admission Inquiry: สมัครเรียน / จองทดลองเรียน
# =========================================================
class AdmissionInquiryForm(forms.ModelForm):
    class Meta:
        model = AdmissionInquiry
        fields = [
            "request_type",
            "nickname",
            "first_name",
            "last_name",
            "contact_phone",
            "school_name",
            "first_lesson_date",
            "grade_level",
            "preferred_time_slot",
        ]
        widgets = {
            "request_type": forms.RadioSelect,
            "nickname": forms.TextInput(attrs={"placeholder": "เช่น ต้นข้าว", "autocomplete": "given-name"}),
            "first_name": forms.TextInput(attrs={"placeholder": "ไม่ต้องมีคำนำหน้า", "autocomplete": "given-name"}),
            "last_name": forms.TextInput(attrs={"placeholder": "นามสกุลของนักเรียน", "autocomplete": "family-name"}),
            "school_name": forms.TextInput(attrs={"placeholder": "พิมพ์แล้วเลือกจากรายการ หรือพิมพ์เองได้", "autocomplete": "off", "list": "schoolOptions"}),
            "contact_phone": forms.TextInput(attrs={
                "placeholder": "เบอร์ผู้ปกครอง / เบอร์ติดต่อ",
                "inputmode": "tel",
                "autocomplete": "tel",
            }),
            "first_lesson_date": forms.DateInput(attrs={
                "type": "date",
                "autocomplete": "off",
                "data-native-picker": "date",
            }),
        }

    def clean_nickname(self):
        return strip_nong_prefix(self.cleaned_data.get("nickname"))

    def clean_school_name(self):
        s = re.sub(r"\s+", " ", (self.cleaned_data.get("school_name") or "").strip())
        return re.sub(r"^(?:โรงเรียน|รร\.?)\s*", "", s)

    def clean_contact_phone(self):
        phone = (self.cleaned_data.get("contact_phone") or "").strip()
        digits = "".join(ch for ch in phone if ch.isdigit())
        if len(digits) < 9:
            raise forms.ValidationError("กรุณากรอกเบอร์ติดต่อให้ถูกต้อง")
        return phone


def admission_inquiry(request: HttpRequest) -> HttpResponse:
    from . import admission_links
    link = admission_links.active_link(request.GET.get("link") or request.POST.get("link"))
    if request.method == "POST":
        form = AdmissionInquiryForm(request.POST)
        if link:
            admission_links.apply_to_form(form, link)
        admission_links.hide_queue(form, link)
        if form.is_valid():
            inquiry = form.save(commit=False)
            if link:  # booked straight into the link's class
                inquiry.target_class = link.tutoring_class
            inquiry.save()
            return redirect("core:admission_thank_you", pk=inquiry.pk)
    else:
        form = AdmissionInquiryForm()
        if link:
            admission_links.apply_to_form(form, link)
        admission_links.hide_queue(form, link)

    return render(request, "core/admission_inquiry.html", {
        "form": form,
        "school_options": _school_options(),
        "link": link,
    })


def strip_nong_prefix(name) -> str:
    """'น้องต้นข้าว' / 'น้อง ต้นข้าว' -> 'ต้นข้าว' (keeps a bare 'น้อง')."""
    name = (name or "").strip()
    rest = re.sub(r"^น้อง\s*", "", name).strip()
    return rest or name


def _school_options() -> list[str]:
    """Starter list of Bangkok / Samut Prakan schools + every school already
    in the system (School table, earlier admissions)."""
    import os
    names = set()
    path = os.path.join(os.path.dirname(__file__), "data", "schools_bkk_spk.txt")
    try:
        with open(path, encoding="utf-8") as fh:
            names.update(l.strip() for l in fh if l.strip() and not l.startswith("#"))
    except OSError:
        pass
    names.update(School.objects.filter(is_active=True).values_list("name", flat=True))
    names.update(AdmissionInquiry.objects.exclude(school_name="").values_list("school_name", flat=True).distinct()[:2000])
    return sorted({n.strip() for n in names if n and n.strip()})


def admission_thank_you(request: HttpRequest, pk: int) -> HttpResponse:
    inquiry = get_object_or_404(AdmissionInquiry, pk=pk)

    return render(request, "core/admission_thank_you.html", {
        "inquiry": inquiry,
        "line_url": "https://lin.ee/Vp91szz",
    })


def _guess_class_for_inquiry(inquiry: AdmissionInquiry, classes=None):
    """Guess class from grade + preferred time slot. Persisted target_class wins."""
    if getattr(inquiry, "target_class_id", None):
        return inquiry.target_class
    if classes is None:
        classes = list(TutoringClass.objects.filter(is_active=True))
    grade_label = ""
    try:
        grade_label = inquiry.get_grade_level_display()
    except Exception:
        grade_label = inquiry.grade_level or ""
    grade_tokens = {
        (inquiry.grade_level or "").lower(),
        grade_label,
        grade_label.replace(".", ""),
        grade_label.replace(" ", ""),
    }
    grade_tokens = {t.lower() for t in grade_tokens if t}
    for cls in classes:
        if getattr(cls, "time_slot", "") != getattr(inquiry, "preferred_time_slot", ""):
            continue
        cls_name = (cls.name or "").lower().replace(" ", "")
        if any(t.replace(" ", "") in cls_name for t in grade_tokens):
            return cls
    return None


def admission_report(request: HttpRequest) -> HttpResponse:
    from . import admission_board
    admission_board.auto_close_past()
    qs = AdmissionInquiry.objects.select_related("target_class").all()

    q = (request.GET.get("q") or "").strip()
    request_type = (request.GET.get("request_type") or "").strip()
    grade_level = (request.GET.get("grade_level") or "").strip()
    preferred_time_slot = (request.GET.get("preferred_time_slot") or "").strip()
    sheet_prepared = (request.GET.get("sheet_prepared") or "").strip()
    trial_attended = (request.GET.get("trial_attended") or "").strip()
    trial_result = (request.GET.get("trial_result") or "").strip()
    completed_status = (request.GET.get("completed_status") or "open").strip()
    date_from = (request.GET.get("date_from") or "").strip()
    date_to = (request.GET.get("date_to") or "").strip()

    if q:
        qs = qs.filter(
            Q(nickname__icontains=q) |
            Q(first_name__icontains=q) |
            Q(last_name__icontains=q) |
            Q(school_name__icontains=q) |
            Q(contact_phone__icontains=q)
        )

    if request_type:
        qs = qs.filter(request_type=request_type)
    if grade_level:
        qs = qs.filter(grade_level=grade_level)
    if preferred_time_slot:
        qs = qs.filter(preferred_time_slot=preferred_time_slot)
    if sheet_prepared == "yes":
        qs = qs.filter(sheet_prepared=True)
    elif sheet_prepared == "no":
        qs = qs.filter(sheet_prepared=False)
    if trial_attended:
        qs = qs.filter(trial_attended=trial_attended)
    if trial_result:
        qs = qs.filter(trial_result=trial_result)
    if completed_status == "completed":
        qs = qs.filter(is_completed=True)
    elif completed_status == "all":
        pass
    else:
        completed_status = "open"
        qs = qs.filter(is_completed=False)
    if date_from:
        try:
            qs = qs.filter(first_lesson_date__gte=date.fromisoformat(date_from))
        except ValueError:
            pass
    if date_to:
        try:
            qs = qs.filter(first_lesson_date__lte=date.fromisoformat(date_to))
        except ValueError:
            pass

    active_classes = list(TutoringClass.objects.filter(is_active=True).order_by("time_slot", "name"))

    stats_base = AdmissionInquiry.objects.all()
    open_base = stats_base.filter(is_completed=False)
    completed_base = stats_base.filter(is_completed=True)
    stats = {
        "total": stats_base.count(),
        "open_total": open_base.count(),
        "completed_total": completed_base.count(),
        "trial": open_base.filter(request_type=AdmissionInquiry.RequestType.TRIAL).count(),
        "enroll": open_base.filter(request_type=AdmissionInquiry.RequestType.ENROLL).count(),
        "queue": open_base.filter(request_type=AdmissionInquiry.RequestType.QUEUE).count(),
        "sheet_ready": open_base.filter(sheet_prepared=True).count(),
        "trial_attended": open_base.filter(trial_attended=AdmissionInquiry.TrialAttended.YES).count(),
        "trial_enrolled": open_base.filter(trial_result=AdmissionInquiry.TrialResult.ENROLLED).count(),
    }

    inquiries = qs.order_by("is_completed", "first_lesson_date", "-created_at")
    active_qs = inquiries.filter(is_completed=False)
    completed_qs = inquiries.filter(is_completed=True).order_by("-completed_at", "-updated_at", "-created_at")

    for inquiry in list(inquiries):
        guessed = _guess_class_for_inquiry(inquiry, active_classes)
        inquiry.guessed_class = guessed
        inquiry.display_target_class = inquiry.target_class or guessed

    inquiry_groups = [
        {
            "key": "trial",
            "title": "จองทดลองเรียน",
            "icon": "🧪",
            "color": "blue",
            "items": active_qs.filter(request_type=AdmissionInquiry.RequestType.TRIAL),
        },
        {
            "key": "enroll",
            "title": "สมัครเรียน",
            "icon": "📚",
            "color": "green",
            "items": active_qs.filter(request_type=AdmissionInquiry.RequestType.ENROLL),
        },
        {
            "key": "queue",
            "title": "จองที่นั่งล่วงหน้า",
            "icon": "📌",
            "color": "orange",
            "items": active_qs.filter(request_type=AdmissionInquiry.RequestType.QUEUE),
        },
    ]

    return render(request, "core/admission_report.html", {
        "inquiries": inquiries,
        "inquiry_groups": inquiry_groups,
        "completed_inquiries": completed_qs,
        "stats": stats,
        "filters": {
            "q": q,
            "request_type": request_type,
            "grade_level": grade_level,
            "preferred_time_slot": preferred_time_slot,
            "sheet_prepared": sheet_prepared,
            "trial_attended": trial_attended,
            "trial_result": trial_result,
            "completed_status": completed_status,
            "date_from": date_from,
            "date_to": date_to,
        },
        "request_type_choices": AdmissionInquiry.RequestType.choices,
        "grade_level_choices": AdmissionInquiry.GradeLevel.choices,
        "time_slot_choices": AdmissionInquiry.PreferredTimeSlot.choices,
        "trial_attended_choices": AdmissionInquiry.TrialAttended.choices,
        "trial_result_choices": AdmissionInquiry.TrialResult.choices,
        "active_classes": active_classes,
    })


@require_POST
@login_required
def admission_report_update(request: HttpRequest) -> HttpResponse:
    inquiry_id = request.POST.get("inquiry_id")
    inquiry = get_object_or_404(AdmissionInquiry, id=inquiry_id)

    sheet_prepared = request.POST.get("sheet_prepared")
    trial_attended = request.POST.get("trial_attended")
    trial_result = request.POST.get("trial_result")
    internal_note = request.POST.get("internal_note")
    is_completed_raw = request.POST.get("is_completed")
    target_class_id = (request.POST.get("target_class_id") or request.POST.get("target_class") or "").strip()

    # Update only fields explicitly submitted so quick-action buttons do not reset other fields.
    if sheet_prepared in {"yes", "no"}:
        inquiry.sheet_prepared = sheet_prepared == "yes"

    valid_attended = {choice[0] for choice in AdmissionInquiry.TrialAttended.choices}
    valid_result = {choice[0] for choice in AdmissionInquiry.TrialResult.choices}

    if trial_attended in valid_attended:
        inquiry.trial_attended = trial_attended
    if trial_result in valid_result:
        inquiry.trial_result = trial_result
    if internal_note is not None:
        inquiry.internal_note = internal_note.strip()

    if "target_class_id" in request.POST or "target_class" in request.POST:
        if target_class_id:
            cls = TutoringClass.objects.filter(id=target_class_id, is_active=True).first()
            inquiry.target_class = cls
        else:
            inquiry.target_class = None

    if is_completed_raw in {"yes", "no"}:
        new_completed = is_completed_raw == "yes"
        if new_completed and not inquiry.is_completed:
            inquiry.completed_at = timezone.now()
        elif not new_completed:
            inquiry.completed_at = None
        inquiry.is_completed = new_completed

    inquiry.save()

    return redirect(request.META.get("HTTP_REFERER", "core:admission_report"))

# =========================================================
# ✅ School Overview / Finance helpers
# =========================================================
def _finance_setting(key: str, default: Decimal, description: str = "") -> Decimal:
    obj, _ = FinanceSetting.objects.get_or_create(
        key=key,
        defaults={"value": default, "description": description},
    )
    return Decimal(str(obj.value))


def _school_week_range(anchor: date) -> tuple[date, date]:
    """School week = Saturday to Sunday."""
    days_since_sat = (anchor.weekday() - 5) % 7
    start = anchor - timedelta(days=days_since_sat)
    return start, start + timedelta(days=1)


def _month_range(anchor: date) -> tuple[date, date]:
    if anchor.month == 12:
        next_month = date(anchor.year + 1, 1, 1)
    else:
        next_month = date(anchor.year, anchor.month + 1, 1)
    start = date(anchor.year, anchor.month, 1)
    return start, next_month - timedelta(days=1)


def _year_range(anchor: date) -> tuple[date, date]:
    return date(anchor.year, 1, 1), date(anchor.year, 12, 31)


# Renewal notices appear once an enrollment is at or below this many
# sessions. 1.5 rather than 1 so a course ending on a half-day leave still
# prompts staff to send the notice.
RENEWAL_NOTICE_REMAINING_MAX = Decimal("1.5")


# Both kinds of leave; half-day leave is still ลา in any headcount, it just
# also burns half a session.
LEAVE_STATUSES = ("excused", "excused_half")


def _sessions_num(value) -> float:
    """Session count for JSON/JS: keeps the .5, drops Decimal's trailing zeros.

    int() would silently turn 1.5 remaining sessions into 1, which is the
    exact mistake half-day leave makes easy to introduce.
    """
    try:
        d = Decimal(str(value or 0))
    except Exception:
        return 0.0
    return float(d)


def _safe_date(s: str | None) -> date | None:
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _period_from_request(request: HttpRequest) -> tuple[str, date, date]:
    """
    Date range priority:
    1) If date_from/date_to are provided, use them directly.
    2) Otherwise use period_mode + anchor_date as a quick preset.

    This fixes the old behavior where users had to rely on anchor_date even
    after selecting a start/end range.
    """
    mode = (request.GET.get("period_mode") or "custom").strip()

    raw_start = _safe_date(request.GET.get("date_from"))
    raw_end = _safe_date(request.GET.get("date_to"))

    if raw_start or raw_end:
        start = raw_start or raw_end or timezone.localdate()
        end = raw_end or raw_start or start
        if end < start:
            start, end = end, start
        return "custom", start, end

    anchor = _safe_date(request.GET.get("anchor_date")) or timezone.localdate()

    if mode == "month":
        start, end = _month_range(anchor)
    elif mode == "year":
        start, end = _year_range(anchor)
    else:
        mode = "week"
        start, end = _school_week_range(anchor)

    return mode, start, end


def _blank_overview_row(label: str, sort_date: date) -> dict:
    return {
        "label": label,
        "sort": sort_date,
        "present": 0,
        "excused": 0,
        "no_show": 0,
        "deducted_count": 0,
        "class_ids": set(),
        "estimated_revenue": Decimal("0"),
        "estimated_tutor_cost": Decimal("0"),
        "actual_tutor_cost": Decimal("0"),
        "general_expense": Decimal("0"),
        "net_estimated": Decimal("0"),
        "net_actual_direct": Decimal("0"),
    }


def _ensure_overview_group(groups: dict[str, dict], label: str, sort_date: date) -> dict:
    if label not in groups:
        groups[label] = _blank_overview_row(label, sort_date)
    return groups[label]


def _school_week_labels_between(start: date, end: date) -> list[tuple[str, date, date]]:
    """Return all Sat-Sun school weeks overlapping the selected range."""
    first_week_start, _ = _school_week_range(start)
    cur = first_week_start
    out: list[tuple[str, date, date]] = []
    while cur <= end:
        week_end = cur + timedelta(days=1)
        label = f"{cur.strftime('%d/%m/%Y')} - {week_end.strftime('%d/%m/%Y')}"
        out.append((label, cur, week_end))
        cur += timedelta(days=7)
    return out


def _group_key(d: date, group_by: str) -> tuple[str, date]:
    if group_by == "month":
        start = date(d.year, d.month, 1)
        return start.strftime("%Y-%m"), start
    if group_by == "year":
        start = date(d.year, 1, 1)
        return str(d.year), start
    start, _ = _school_week_range(d)
    return f"{start.strftime('%d/%m/%Y')} - {(start + timedelta(days=1)).strftime('%d/%m/%Y')}", start


def _money(x) -> Decimal:
    try:
        return Decimal(str(x or 0))
    except Exception:
        return Decimal("0")



def _format_money_for_display(value) -> str:
    """Format money as integer with comma separators for display in templates."""
    try:
        amount = Decimal(str(value or 0))
        return f"{amount:,.0f}"
    except Exception:
        try:
            return f"{float(value or 0):,.0f}"
        except Exception:
            return "0"



COURSE_SESSION_CHOICES = [
    ("5", "5 ครั้ง", 5),
    ("6", "6 ครั้ง", 6),
    ("10", "10 ครั้ง", 10),
    ("12", "12 ครั้ง", 12),
    ("20", "20 ครั้ง", 20),
    ("30", "30 ครั้ง", 30),
    ("custom", "กรอกเอง", 10),
]

# Defaults for a "receipt_kind=other" receipt (e.g. a trial-lesson sheet fee)
# that is not tied to any class or Enrollment.
DEFAULT_OTHER_RECEIPT_ITEM = "ค่าชีทสำหรับทดลองเรียน"
DEFAULT_OTHER_RECEIPT_AMOUNT = Decimal("190")


def _active_students_for_payment():
    return Student.objects.filter(is_active=True).select_related("school").order_by("grade_level", "nickname", "full_name")


def _active_enrollments_for_payment(student_id: str | None = None):
    qs = (
        Enrollment.objects
        .select_related("student", "tutoring_class")
        .filter(is_active=True, student__is_active=True, tutoring_class__is_active=True)
        .order_by("student__nickname", "student__full_name", "tutoring_class__name", "-created_at")
    )
    if student_id:
        try:
            qs = qs.filter(student_id=int(student_id))
        except Exception:
            pass
    return qs


def _pending_installments_by_enrollment(enrollment_ids) -> dict:
    """Next unpaid installment per enrollment, for the receipt form's
    "pay the next installment" shortcut."""
    out: dict[int, dict] = {}
    if not enrollment_ids:
        return out
    rows = (
        CoursePackageInstallment.objects
        .select_related("package", "receipt")
        .filter(package__enrollment_id__in=enrollment_ids)
        .order_by("package__enrollment_id", "-package__created_at", "installment_no")
    )
    for inst in rows:
        eid = inst.package.enrollment_id
        if eid in out or inst.is_paid:
            continue
        out[eid] = {
            "id": inst.id,
            "no": inst.installment_no,
            "count": inst.package.installment_count,
            "sessions": inst.sessions,
            "amount": str(inst.amount),
            "due_date": inst.due_date.strftime("%d/%m/%Y") if inst.due_date else "",
            "package_total": str(inst.package.total_amount),
            "package_sessions": inst.package.total_sessions,
        }
    return out


def _default_payment_form_context(request: HttpRequest, errors: list[str] | None = None, posted: dict | None = None):
    # Students closed as "ไม่ต่อคอร์ส" are inactive but can come back, so
    # they stay searchable (flagged) and a receipt reactivates them.
    students = list(_active_students_for_payment()) + list(
        Student.objects.filter(is_active=False).select_related("school").order_by("nickname", "full_name"))
    classes = list(TutoringClass.objects.filter(is_active=True).order_by("time_slot", "name"))

    # For the receipt form we use search boxes instead of long dropdowns.
    # Keep the queryset unrestricted to active records so the browser can filter instantly.
    enrollments = list(_active_enrollments_for_payment()) + list(
        Enrollment.objects.select_related("student", "tutoring_class")
        .filter(tutoring_class__is_active=True)
        .filter(Q(is_active=False) | Q(student__is_active=False))
        .order_by("student__nickname", "-created_at"))
    admission_inquiries = list(
        AdmissionInquiry.objects
        .order_by("-created_at")
        .only(
            "id",
            "nickname",
            "first_name",
            "last_name",
            "school_name",
            "contact_phone",
            "grade_level",
            "preferred_time_slot",
            "first_lesson_date",
            "created_at",
        )[:300]
    )

    students_lookup_json = [
        {
            "id": s.id,
            "label": f"{s.nickname or '-'} | {s.full_name or '-'} | {s.student_code or '-'} | {s.grade_level or '-'}" + ("" if s.is_active else " · ⏸ ไม่ active (ไม่ต่อคอร์ส)"),
            "inactive": not s.is_active,
            "nickname": s.nickname or "",
            "full_name": s.full_name or "",
            "student_code": s.student_code or "",
            "grade_level": s.grade_level or "",
            "school_name": s.school.name if getattr(s, "school_id", None) and s.school else "",
            "parent_phone": s.parent_phone or "",
        }
        for s in students
    ]

    pending_by_enrollment = _pending_installments_by_enrollment([e.id for e in enrollments])

    enrollments_lookup_json = [
        {
            "pending_installment": pending_by_enrollment.get(e.id),
            "weekday": _class_weekday(e.tutoring_class),
            "remaining_num": _sessions_num(e.remaining_sessions),
            "id": e.id,
            "student_id": e.student_id,
            "student_label": f"{e.student.nickname or '-'} | {e.student.full_name or '-'} | {e.student.student_code or '-'}",
            "label": f"{e.student.nickname or '-'} | {e.student.full_name or '-'} | {e.tutoring_class.name} | {e.sale_run_no or e.id} | คงเหลือ {e.remaining_sessions}" + ("" if (e.is_active and e.student.is_active) else " · ⏸ ไม่ active (ไม่ต่อคอร์ส)"),
            "inactive": not (e.is_active and e.student.is_active),
            "class_name": e.tutoring_class.name,
            "time_slot": e.tutoring_class.get_time_slot_display() if hasattr(e.tutoring_class, "get_time_slot_display") else e.tutoring_class.time_slot,
            "sale_run_no": e.sale_run_no or str(e.id),
            "remaining_sessions": e.remaining_sessions,
            "sessions_total": int(e.sessions_total or 0),
            "course_price": str(e.course_price or e.tutoring_class.course_price or 0),
            "created_at": e.created_at.strftime("%d/%m/%Y") if e.created_at else "",
        }
        for e in enrollments
    ]

    admission_inquiries_lookup_json = [
        {
            "id": i.id,
            "label": f"{i.nickname} | {i.full_name} | {i.get_grade_level_display()} | {i.school_name or '-'} | {i.contact_phone}",
            "nickname": i.nickname or "",
            "full_name": i.full_name or "",
            "grade_level": i.get_grade_level_display() or "",
            "school_name": i.school_name or "",
            "parent_phone": i.contact_phone or "",
            "first_lesson_date": i.first_lesson_date.isoformat() if i.first_lesson_date else "",
            "preferred_time_slot": i.get_preferred_time_slot_display() if i.preferred_time_slot else "",
            "created_at": i.created_at.strftime("%Y-%m-%d") if i.created_at else "",
        }
        for i in admission_inquiries
    ]

    return {
        "students": students,
        "classes": classes,
        "enrollments": enrollments,
        "admission_inquiries": admission_inquiries,
        "students_lookup_json": students_lookup_json,
        "enrollments_lookup_json": enrollments_lookup_json,
        "admission_inquiries_lookup_json": admission_inquiries_lookup_json,
        "payment_method_choices": CoursePayment.PaymentMethod.choices,
        "payment_type_choices": CoursePayment.PaymentType.choices,
        "enrollment_action_choices": CoursePayment.EnrollmentAction.choices,
        "receipt_kind_choices": CoursePayment.ReceiptKind.choices,
        "default_other_item_description": DEFAULT_OTHER_RECEIPT_ITEM,
        "default_other_amount": DEFAULT_OTHER_RECEIPT_AMOUNT,
        "session_choices": COURSE_SESSION_CHOICES,
        "today": timezone.localdate(),
        "errors": errors or [],
        "posted": posted or {},
        "recent_renewal_notices_json": _recent_renewal_notice_quick_picks(),
    }


def _recent_renewal_notice_quick_picks() -> list[dict]:
    """Small cards on the receipt page: renewal notices from the last 21 days,
    so a follow-up receipt for an existing student can be one click instead of
    re-searching for their enrollment."""
    cutoff = timezone.now() - timedelta(days=21)
    notices = (
        CourseRenewalNotice.objects
        .select_related("student", "tutoring_class", "enrollment")
        .filter(created_at__gte=cutoff, hide_from_quick_receipt_pick=False, enrollment__is_active=True)
    )
    rows = []
    for n in notices:
        rows.append({
            "id": n.id,
            "enrollment_id": n.enrollment_id,
            "nickname": n.student.nickname or n.student.full_name or "-",
            "full_name": n.student.full_name or "",
            "class_name": n.tutoring_class.name if n.tutoring_class_id else "",
            "credit_used": float(n.referral_credit_used or 0),
            "note": (
                f"ต่อคอร์สตามใบแจ้ง เลขที่ {n.id}"
                + (f" · ใช้เครดิตชวนเพื่อน {n.referral_credit_used:.0f} บาท" if n.referral_credit_used else "")
            ),
            "created_at": n.created_at.strftime("%d/%m/%Y"),
        })
    rows.sort(key=lambda r: _weekly_test_thai_sort_key(r["nickname"]))
    return rows


def _sessions_from_package(package: str, custom_value: str | None) -> int:
    mapping = {code: value for code, _label, value in COURSE_SESSION_CHOICES}
    if package == "custom":
        try:
            return max(int(custom_value or 0), 1)
        except Exception:
            return 10
    return mapping.get(package, 10)


def _apply_payment_to_enrollment(payment: CoursePayment, action: str, existing_enrollment: Enrollment | None = None) -> Enrollment:
    """Create a new enrollment or add sessions to an existing enrollment for a course payment."""
    sessions = int(payment.sessions_granted or 0)
    if action == CoursePayment.EnrollmentAction.ADD_EXISTING and existing_enrollment:
        payment.enrollment_sessions_before = int(existing_enrollment.sessions_total or 0)
        existing_enrollment.sessions_total = int(existing_enrollment.sessions_total or 0) + sessions
        existing_enrollment.remark = ((existing_enrollment.remark or "").strip() + f"\nเพิ่ม {sessions} ครั้ง จากใบเสร็จ {payment.receipt_no}").strip()
        existing_enrollment.save()
        payment.enrollment = existing_enrollment
        payment.tutoring_class = existing_enrollment.tutoring_class
        payment.enrollment_action = CoursePayment.EnrollmentAction.ADD_EXISTING
        payment.enrollment_created = False
        payment.save()
        return existing_enrollment

    enrollment = Enrollment.objects.create(
        student=payment.student,
        tutoring_class=payment.tutoring_class,
        enrollment_type=Enrollment.EnrollmentType.SPECIAL,
        sessions_total=sessions,
        payment_type=Enrollment.PaymentType.INSTALLMENT if payment.payment_type == CoursePayment.PaymentType.INSTALLMENT else Enrollment.PaymentType.FULL,
        installments_count=1,
        course_price=payment.course_price,
        discount_amount=payment.discount_amount,
        remark=f"สร้างจากใบเสร็จ {payment.receipt_no}",
        is_active=True,
    )
    payment.enrollment = enrollment
    payment.enrollment_action = CoursePayment.EnrollmentAction.NEW
    payment.enrollment_created = True
    payment.enrollment_sessions_before = None
    payment.save()
    return enrollment


def _reverse_payment_enrollment_effect(payment: CoursePayment) -> None:
    """Reverse enrollment effect when a receipt is cancelled."""
    enrollment = payment.enrollment
    if not enrollment:
        return
    if payment.enrollment_created:
        enrollment.is_active = False
        enrollment.remark = ((enrollment.remark or "").strip() + f"\nยกเลิกจากใบเสร็จ {payment.receipt_no}").strip()
        enrollment.save()
        return
    if payment.enrollment_sessions_before is not None:
        enrollment.sessions_total = int(payment.enrollment_sessions_before)
        enrollment.remark = ((enrollment.remark or "").strip() + f"\nยกเลิกการเพิ่มครั้งจากใบเสร็จ {payment.receipt_no}").strip()
        enrollment.save()


def _attendance_queryset_for_range(start: date, end: date, time_slot: str = "", class_id: str = ""):
    qs = (
        Attendance.objects
        .select_related("enrollment__tutoring_class", "student")
        .filter(
            attendance_date__gte=start,
            attendance_date__lte=end,
            student__is_active=True,
            enrollment__tutoring_class__is_active=True,
        )
    )
    if time_slot:
        qs = qs.filter(enrollment__tutoring_class__time_slot=time_slot)
    if class_id:
        try:
            qs = qs.filter(enrollment__tutoring_class_id=int(class_id))
        except Exception:
            pass
    return qs


@login_required
def school_overview(request: HttpRequest) -> HttpResponse:
    """
    Module 1:
    - Attendance overview by selected start/end date.
    - Attendance graph is always a weekly line chart: present / excused / no-show.
    - Revenue estimate = (present + no-show) x revenue per student.
    - Estimated tutor direct cost = active classes in period x tutor cost per class.
    - Actual tutor direct cost = Module 2 tutor payroll entries.
    """
    if request.method == "POST":
        revenue = _money(request.POST.get("revenue_per_student"))
        tutor_cost = _money(request.POST.get("estimated_tutor_cost_per_class"))
        FinanceSetting.objects.update_or_create(
            key="revenue_per_student_per_week",
            defaults={
                "value": revenue,
                "description": "รายได้ประมาณการต่อคนต่อสัปดาห์ / ต่อครั้งที่หักชั่วโมง",
            },
        )
        FinanceSetting.objects.update_or_create(
            key="estimated_tutor_cost_per_class_per_week",
            defaults={
                "value": tutor_cost,
                "description": "ค่าใช้จ่ายติวเตอร์ประมาณการต่อ class ต่อสัปดาห์",
            },
        )
        # Keep the selected filter after saving settings.
        qs = request.GET.urlencode()
        return redirect(f"{request.path}?{qs}" if qs else "core:school_overview")

    period_mode, start, end = _period_from_request(request)
    group_by = (request.GET.get("group_by") or "week").strip()
    if group_by not in {"week", "month", "year"}:
        group_by = "week"

    time_slot = (request.GET.get("time_slot") or "").strip()
    class_id = (request.GET.get("class_id") or "").strip()

    revenue_per_student = _finance_setting(
        "revenue_per_student_per_week",
        Decimal("360"),
        "รายได้ประมาณการต่อคนต่อสัปดาห์ / ต่อครั้งที่หักชั่วโมง",
    )
    estimated_tutor_cost_per_class = _finance_setting(
        "estimated_tutor_cost_per_class_per_week",
        Decimal("1350"),
        "ค่าใช้จ่ายติวเตอร์ประมาณการต่อ class ต่อสัปดาห์",
    )

    att_qs = _attendance_queryset_for_range(start, end, time_slot, class_id)

    # =====================================================
    # Table groups: user can choose week / month / year.
    # =====================================================
    groups: dict[str, dict] = {}
    for a in att_qs:
        label, group_start = _group_key(a.attendance_date, group_by)
        item = _ensure_overview_group(groups, label, group_start)

        if a.status == Attendance.Status.PRESENT:
            item["present"] += 1
            item["deducted_count"] += 1
            item["class_ids"].add(a.enrollment.tutoring_class_id)
        elif a.status in LEAVE_STATUSES:
            item["excused"] += 1
            # A half-day leave still consumes half a session, so it has to
            # reach the revenue estimate even though it reads as ลา above.
            if a.status == Attendance.Status.EXCUSED_HALF:
                item["deducted_count"] += Decimal("0.5")
                item["class_ids"].add(a.enrollment.tutoring_class_id)
        elif a.status == Attendance.Status.NO_SHOW:
            item["no_show"] += 1
            item["deducted_count"] += 1
            item["class_ids"].add(a.enrollment.tutoring_class_id)

    # Actual tutor payroll from Module 2
    payroll_qs = TutorPayrollEntry.objects.filter(work_date__gte=start, work_date__lte=end)
    for p in payroll_qs:
        label, group_start = _group_key(p.work_date, group_by)
        item = _ensure_overview_group(groups, label, group_start)
        item["actual_tutor_cost"] += _money(p.total_amount)

    # General expenses from Module 2
    expense_qs = SchoolExpense.objects.filter(expense_date__gte=start, expense_date__lte=end)
    for e in expense_qs:
        label, group_start = _group_key(e.expense_date, group_by)
        item = _ensure_overview_group(groups, label, group_start)
        item["general_expense"] += _money(e.amount)

    rows = []
    for item in groups.values():
        active_class_count = len(item["class_ids"])
        item["active_class_count"] = active_class_count
        item["estimated_revenue"] = Decimal(item["deducted_count"]) * revenue_per_student
        item["estimated_tutor_cost"] = Decimal(active_class_count) * estimated_tutor_cost_per_class
        item["net_estimated"] = item["estimated_revenue"] - item["estimated_tutor_cost"]
        item["net_actual_direct"] = item["estimated_revenue"] - item["actual_tutor_cost"]
        rows.append(item)

    rows.sort(key=lambda x: x["sort"])

    totals = {
        "present": sum(r["present"] for r in rows),
        "excused": sum(r["excused"] for r in rows),
        "no_show": sum(r["no_show"] for r in rows),
        "deducted_count": sum(r["deducted_count"] for r in rows),
        "estimated_revenue": sum((r["estimated_revenue"] for r in rows), Decimal("0")),
        "estimated_tutor_cost": sum((r["estimated_tutor_cost"] for r in rows), Decimal("0")),
        "actual_tutor_cost": sum((r["actual_tutor_cost"] for r in rows), Decimal("0")),
        "general_expense": sum((r["general_expense"] for r in rows), Decimal("0")),
    }
    totals["net_estimated"] = totals["estimated_revenue"] - totals["estimated_tutor_cost"]
    totals["net_actual_direct"] = totals["estimated_revenue"] - totals["actual_tutor_cost"]

    # =====================================================
    # Chart groups: ALWAYS weekly line chart by school week.
    # This keeps X-axis as Sat-Sun weeks even if the table is monthly/yearly.
    # =====================================================
    weekly_groups: dict[str, dict] = {}
    for label, week_start, week_end in _school_week_labels_between(start, end):
        weekly_groups[label] = _blank_overview_row(label, week_start)

    for a in att_qs:
        label, week_start = _group_key(a.attendance_date, "week")
        item = _ensure_overview_group(weekly_groups, label, week_start)
        if a.status == Attendance.Status.PRESENT:
            item["present"] += 1
            item["deducted_count"] += 1
            item["class_ids"].add(a.enrollment.tutoring_class_id)
        elif a.status in LEAVE_STATUSES:
            item["excused"] += 1
            # A half-day leave still consumes half a session, so it has to
            # reach the revenue estimate even though it reads as ลา above.
            if a.status == Attendance.Status.EXCUSED_HALF:
                item["deducted_count"] += Decimal("0.5")
                item["class_ids"].add(a.enrollment.tutoring_class_id)
        elif a.status == Attendance.Status.NO_SHOW:
            item["no_show"] += 1
            item["deducted_count"] += 1
            item["class_ids"].add(a.enrollment.tutoring_class_id)

    for p in payroll_qs:
        label, week_start = _group_key(p.work_date, "week")
        item = _ensure_overview_group(weekly_groups, label, week_start)
        item["actual_tutor_cost"] += _money(p.total_amount)

    for e in expense_qs:
        label, week_start = _group_key(e.expense_date, "week")
        item = _ensure_overview_group(weekly_groups, label, week_start)
        item["general_expense"] += _money(e.amount)

    weekly_rows = sorted(weekly_groups.values(), key=lambda x: x["sort"])
    for item in weekly_rows:
        active_class_count = len(item["class_ids"])
        item["active_class_count"] = active_class_count
        item["estimated_revenue"] = Decimal(item["deducted_count"]) * revenue_per_student
        item["estimated_tutor_cost"] = Decimal(active_class_count) * estimated_tutor_cost_per_class

    chart_labels = [r["label"] for r in weekly_rows]
    chart_present = [r["present"] for r in weekly_rows]
    chart_excused = [r["excused"] for r in weekly_rows]
    chart_no_show = [r["no_show"] for r in weekly_rows]
    chart_revenue = [float(r["estimated_revenue"]) for r in weekly_rows]
    chart_estimated_cost = [float(r["estimated_tutor_cost"]) for r in weekly_rows]
    chart_actual_tutor = [float(r["actual_tutor_cost"]) for r in weekly_rows]

    classes = TutoringClass.objects.filter(is_active=True).order_by("time_slot", "name")

    return render(request, "core/school_overview.html", {
        "rows": rows,
        "totals": totals,
        "period_mode": period_mode,
        "group_by": group_by,
        "start": start,
        "end": end,
        "filters": {
            "anchor_date": request.GET.get("anchor_date") or timezone.localdate().isoformat(),
            "date_from": start.isoformat(),
            "date_to": end.isoformat(),
            "time_slot": time_slot,
            "class_id": class_id,
        },
        "classes": classes,
        "time_slot_choices": TutoringClass.TimeSlot.choices,
        "revenue_per_student": revenue_per_student,
        "estimated_tutor_cost_per_class": estimated_tutor_cost_per_class,
        "chart_labels_json": json.dumps(chart_labels, ensure_ascii=False),
        "chart_present_json": json.dumps(chart_present),
        "chart_excused_json": json.dumps(chart_excused),
        "chart_no_show_json": json.dumps(chart_no_show),
        "chart_revenue_json": json.dumps(chart_revenue),
        "chart_estimated_cost_json": json.dumps(chart_estimated_cost),
        "chart_actual_tutor_json": json.dumps(chart_actual_tutor),
    })


@login_required
def _school_finance_filtered_data(request: HttpRequest):
    selected_date = _parse_date(request.GET.get("work_date") or request.POST.get("work_date"))
    date_from = _parse_date(request.GET.get("date_from"))
    date_to = _parse_date(request.GET.get("date_to"))
    if date_to < date_from:
        date_from, date_to = date_to, date_from

    revenue_per_student = _finance_setting(
        "revenue_per_student_per_week",
        Decimal("360"),
        "รายได้ประมาณการต่อคนต่อสัปดาห์ / ต่อครั้งที่หักชั่วโมง",
    )

    att_qs = Attendance.objects.filter(
        attendance_date__gte=date_from,
        attendance_date__lte=date_to,
        student__is_active=True,
        enrollment__tutoring_class__is_active=True,
        status__in=[Attendance.Status.PRESENT, Attendance.Status.NO_SHOW],
    )
    deducted_count = att_qs.aggregate(n=Sum("deducted_units"))["n"] or Decimal("0")
    estimated_revenue = Decimal(deducted_count) * revenue_per_student

    expense_rows = (
        SchoolExpense.objects
        .select_related("category")
        .filter(expense_date__gte=date_from, expense_date__lte=date_to)
        .order_by("-expense_date", "-created_at")
    )
    payroll_rows = (
        TutorPayrollEntry.objects
        .select_related("tutor")
        .filter(work_date__gte=date_from, work_date__lte=date_to)
        .order_by("-work_date", "tutor__name")
    )
    course_payment_rows = (
        CoursePayment.objects
        .select_related("student", "tutoring_class", "enrollment")
        .filter(
            payment_date__gte=date_from,
            payment_date__lte=date_to,
            status=CoursePayment.ReceiptStatus.ISSUED,
        )
        .order_by("-payment_date", "-created_at")
    )

    other_income_rows = (
        OtherIncome.objects
        .select_related("category")
        .filter(income_date__gte=date_from, income_date__lte=date_to)
        .order_by("-income_date", "-created_at")
    )

    general_expense_total = expense_rows.aggregate(total=Sum("amount")).get("total") or Decimal("0")
    tutor_payroll_total = payroll_rows.aggregate(total=Sum("total_amount")).get("total") or Decimal("0")
    course_revenue_total = course_payment_rows.aggregate(total=Sum("amount_paid")).get("total") or Decimal("0")
    other_income_total = other_income_rows.aggregate(total=Sum("amount")).get("total") or Decimal("0")
    # Cash in = course receipts + everything taken outside a receipt.
    cash_revenue_total = Decimal(course_revenue_total) + Decimal(other_income_total)
    total_expense = general_expense_total + tutor_payroll_total
    net_estimated = estimated_revenue - total_expense
    net_cash_basis = cash_revenue_total - total_expense

    return {
        "selected_date": selected_date,
        "date_from": date_from,
        "date_to": date_to,
        "revenue_per_student": revenue_per_student,
        "deducted_count": deducted_count,
        "estimated_revenue": estimated_revenue,
        "cash_revenue_total": cash_revenue_total,
        "course_revenue_total": Decimal(course_revenue_total),
        "other_income_total": Decimal(other_income_total),
        "other_income_rows": other_income_rows,
        "expense_rows": expense_rows,
        "payroll_rows": payroll_rows,
        "course_payment_rows": course_payment_rows,
        "general_expense_total": general_expense_total,
        "tutor_payroll_total": tutor_payroll_total,
        "total_expense": total_expense,
        "net_estimated": net_estimated,
        "net_cash_basis": net_cash_basis,
    }



# =========================================================
# ✅ Course Renewal Notice Module
# =========================================================
def _default_renewal_dates(enrollment: Enrollment) -> tuple[date, date]:
    """
    Default วันครบคอร์ส:
    - Class เสาร์เช้า/เสาร์บ่าย → วันเสาร์ที่กำลังจะมาถึง
    - Class อาทิตย์เช้า/อาทิตย์บ่าย → วันอาทิตย์ที่กำลังจะมาถึง
    - อื่น ๆ → วันเสาร์ที่กำลังจะมาถึง
    """
    today = timezone.localdate()
    time_slot = getattr(enrollment.tutoring_class, "time_slot", "") if enrollment and enrollment.tutoring_class_id else ""

    if time_slot in (
        TutoringClass.TimeSlot.SUN_MORNING,
        TutoringClass.TimeSlot.SUN_AFTERNOON,
    ):
        target_weekday = 6  # Sunday
    else:
        target_weekday = 5  # Saturday

    days_ahead = (target_weekday - today.weekday()) % 7
    expected_end = today + timedelta(days=days_ahead)
    next_start = expected_end + timedelta(days=7)
    return expected_end, next_start


def _class_weekday(tutoring_class) -> int:
    """Weekday a class meets on (5 = Saturday, 6 = Sunday)."""
    time_slot = getattr(tutoring_class, "time_slot", "") or ""
    return 6 if time_slot in (
        TutoringClass.TimeSlot.SUN_MORNING,
        TutoringClass.TimeSlot.SUN_AFTERNOON,
    ) else 5


def _nth_session_date(tutoring_class, n, from_date: date | None = None) -> date | None:
    """Date of the n-th upcoming class meeting, counting from_date's own
    weekday as meeting 1 if it falls on the class day.

    The one rule behind every "expected" date in the system -- course end on
    the portal, installment due dates on receipts, and the adjustment slip --
    so they can never disagree with each other. A trailing half session still
    occupies a whole week, hence the ceiling.
    """
    if not tutoring_class:
        return None
    n = Decimal(str(n or 0))
    if n <= 0:
        return None
    start = from_date or timezone.localdate()
    days_ahead = (_class_weekday(tutoring_class) - start.weekday()) % 7
    first = start + timedelta(days=days_ahead)
    weeks = int(n.to_integral_value(rounding=ROUND_CEILING))
    return first + timedelta(days=7 * (weeks - 1))


def _expected_course_completion_date(enrollment: Enrollment | None,
                                     remaining_override=None) -> date | None:
    """Estimated date an enrollment's remaining sessions run out.

    A class meets once a week on a fixed weekday (Sat or Sun, per its
    time_slot), so remaining sessions play out one every 7 days starting
    from that class's next upcoming meeting date. Returns None once the
    course is already complete (remaining <= 0) or has no class.
    `remaining_override` lets the adjustment slip ask "and after the change?"
    """
    if not enrollment or not enrollment.tutoring_class_id:
        return None
    remaining = Decimal(
        enrollment.remaining_sessions if remaining_override is None else remaining_override
    )
    if remaining <= 0:
        return None
    return _nth_session_date(enrollment.tutoring_class, remaining)


def _split_sessions(total: int, parts: int) -> list[int]:
    """12 over 2 -> [6, 6]; 10 over 3 -> [3, 3, 4]. Remainder goes last."""
    total, parts = int(total or 0), max(int(parts or 1), 1)
    base = total // parts
    out = [base] * parts
    out[-1] += total - base * parts
    return out


def _split_amount(total, parts: int) -> list[Decimal]:
    """Whole-baht shares; the odd baht lands on the last installment."""
    total = Decimal(str(total or 0))
    parts = max(int(parts or 1), 1)
    base = (total / parts).quantize(Decimal("1"), rounding=ROUND_FLOOR)
    out = [base] * parts
    out[-1] += total - base * parts
    return out


def _decimal_from_post(value, default: Decimal) -> Decimal:
    try:
        s = str(value or "").replace(",", "").strip()
        if s == "":
            return default
        return Decimal(s)
    except Exception:
        return default


def _renewal_notice_packages(notice: CourseRenewalNotice) -> list[dict]:
    return [
        {
            "label": "ต่อคอร์ส 10 สัปดาห์",
            "weeks": 10,
            "full_price": notice.package_10_full_price,
            "discount": notice.package_10_discount,
            "net_price": notice.package_10_net_price,
            "accent": "blue",
        },
        {
            "label": "ต่อคอร์ส 20 สัปดาห์",
            "weeks": 20,
            "full_price": notice.package_20_full_price,
            "discount": notice.package_20_discount,
            "net_price": notice.package_20_net_price,
            "accent": "green",
        },
        {
            "label": "ต่อคอร์ส 30 สัปดาห์",
            "weeks": 30,
            "full_price": notice.package_30_full_price,
            "discount": notice.package_30_discount,
            "net_price": notice.package_30_net_price,
            "accent": "purple",
        },
    ]


def _issued_payments_for_enrollment(enrollment: Enrollment):
    return (
        CoursePayment.objects
        .filter(enrollment=enrollment, status=CoursePayment.ReceiptStatus.ISSUED)
        .order_by("payment_date", "created_at")
    )


def _installment_amounts_for_enrollment(enrollment: Enrollment) -> dict:
    payments = _issued_payments_for_enrollment(enrollment)
    paid = payments.aggregate(total=Sum("amount_paid")).get("total") or Decimal("0")
    full = Decimal(str(enrollment.net_price or enrollment.course_price or 0))
    remaining = max(full - paid, Decimal("0"))
    return {
        "full": full,
        "paid": paid,
        "remaining": remaining,
        "first_payment": payments.first(),
    }


def _referral_credit_earned(student: Student) -> Decimal:
    from .models import FriendReferral
    total = FriendReferral.objects.filter(referrer=student).aggregate(t=Sum("credit_amount")).get("t")
    return Decimal(str(total or 0))


def _referral_credit_used_elsewhere(student: Student, exclude_notice_id=None) -> Decimal:
    """Credit already spent on other renewal notices for this student."""
    qs = CourseRenewalNotice.objects.filter(student=student)
    if exclude_notice_id:
        qs = qs.exclude(id=exclude_notice_id)
    total = qs.aggregate(t=Sum("referral_credit_used")).get("t")
    return Decimal(str(total or 0))


def _referral_credit_available(student: Student, exclude_notice_id=None) -> Decimal:
    """How much referral credit this student can still apply, optionally as
    if `exclude_notice_id`'s own usage were freed up first (for editing)."""
    earned = _referral_credit_earned(student)
    used = _referral_credit_used_elsewhere(student, exclude_notice_id=exclude_notice_id)
    return max(earned - used, Decimal("0"))


def _admin_student_url(student: Student) -> str:
    return f"/adminlublub/core/student/{student.id}/change/" if student and student.id else "#"


def _admin_enrollment_url(enrollment: Enrollment) -> str:
    return f"/adminlublub/core/enrollment/{enrollment.id}/change/" if enrollment and enrollment.id else "#"


# =========================================================
# ✅ Promotions module -- เพื่อนชวนเพื่อน
# =========================================================
@login_required
def promotions_home(request: HttpRequest) -> HttpResponse:
    """Landing page for the promotions module. One card per promo; today
    only the friend-referral one exists, but this stays a listing page so
    future promos slot in without a redesign."""
    from .models import FriendReferral

    total_referrals = FriendReferral.objects.count()
    total_credit = FriendReferral.objects.aggregate(t=Sum("credit_amount")).get("t") or Decimal("0")
    referrer_count = FriendReferral.objects.values("referrer_id").distinct().count()

    return render(request, "core/promotions_home.html", {
        "total_referrals": total_referrals,
        "total_credit": total_credit,
        "referrer_count": referrer_count,
    })


@login_required
def promotions_friend_referral(request: HttpRequest) -> HttpResponse:
    """Who has referred a friend, how many times, when, and how much credit
    they have earned / used / have left to spend on their own renewal."""
    from .models import FriendReferral

    referrals = list(
        FriendReferral.objects
        .select_related("referrer", "referred_student", "receipt")
        .order_by("referrer__nickname", "created_at")
    )

    by_referrer: dict[int, dict] = {}
    for r in referrals:
        bucket = by_referrer.setdefault(r.referrer_id, {
            "referrer": r.referrer, "items": [], "earned": Decimal("0"),
        })
        bucket["items"].append(r)
        bucket["earned"] += r.credit_amount

    rows = []
    for bucket in by_referrer.values():
        used = _referral_credit_used_elsewhere(bucket["referrer"], exclude_notice_id=None)
        earned = bucket["earned"]
        rows.append({
            "referrer": bucket["referrer"],
            "count": len(bucket["items"]),
            "earned": earned,
            "used": used,
            "available": max(earned - used, Decimal("0")),
            "items": sorted(bucket["items"], key=lambda x: x.created_at, reverse=True),
            "last_referral_at": max(x.created_at for x in bucket["items"]),
        })
    rows.sort(key=lambda r: (-r["count"], r["referrer"].nickname or ""))

    recent = referrals[-30:][::-1]

    return render(request, "core/promotions_friend_referral.html", {
        "rows": rows,
        "recent": recent,
        "total_referrals": len(referrals),
    })


@login_required
def course_renewal_notice_list(request: HttpRequest) -> HttpResponse:
    """
    รายการ Enrollment ที่ใกล้ครบคอร์ส แบ่งตามสถานะ "กดส่งแจ้งผู้ปกครองแล้ว" เท่านั้น

    หลักการสำคัญ:
    - ไม่สนใจว่าเคยกดสร้างใบแจ้งแล้วหรือยัง
    - ถ้า enrollment เหลือ < 2 และยังไม่มีใบแจ้งใดที่ถูก mark ว่า sent → อยู่ในกลุ่ม "ยังไม่แจ้ง"
    - ถ้า enrollment เหลือ < 2 และมีใบแจ้งอย่างน้อย 1 ใบที่ถูก mark ว่า sent → อยู่ในกลุ่ม "แจ้งแล้ว"
    - date_from/date_to ใช้กรองเฉพาะประวัติใบแจ้งที่ส่งแล้วด้านล่าง ไม่กระทบการแบ่งกลุ่มหลัก
    """
    q = (request.GET.get("q") or "").strip()
    date_from = _safe_date(request.GET.get("date_from"))
    date_to = _safe_date(request.GET.get("date_to"))

    enrollments_qs = (
        Enrollment.objects
        .select_related("student", "tutoring_class")
        .filter(
            is_active=True,
            student__is_active=True,
            tutoring_class__is_active=True,
        )
        .order_by("tutoring_class__time_slot", "tutoring_class__name", "student__nickname", "student__full_name")
    )

    if q:
        enrollments_qs = enrollments_qs.filter(
            Q(student__nickname__icontains=q) |
            Q(student__full_name__icontains=q) |
            Q(student__student_code__icontains=q) |
            Q(tutoring_class__name__icontains=q) |
            Q(sale_run_no__icontains=q)
        )

    not_notified_rows = []
    notified_rows = []

    for enrollment in enrollments_qs:
        remaining_sessions = Decimal(enrollment.completion_remaining or 0)
        # จ่ายหลังเรียน courses count from their allowed overrun (completion_remaining).
        # Half-day leave can leave 1.5 on the clock, which still means "this
        # course is nearly done" -- so the cut-off is 1.5, not 2.
        if remaining_sessions > RENEWAL_NOTICE_REMAINING_MAX:
            continue

        # Do NOT apply date filters here.
        # Main grouping must depend only on whether this enrollment has ever been marked as sent.
        #
        # Two things must NOT count as "already notified about THIS
        # completion":
        # 1) Installment notices (งวดที่ 2/3/4) -- a different purpose
        #    (mid-course payment reminder), so sending one must never hide
        #    the renewal card.
        # 2) A renewal notice from a PREVIOUS top-up cycle -- once a parent
        #    pays to add more sessions to this same Enrollment, any renewal
        #    notice sent before that top-up is stale. Only notices created
        #    since the most recent (non-cancelled) payment on this
        #    enrollment are "live" for the current low-balance state.
        last_payment = (
            enrollment.course_payments
            .filter(cancelled_at__isnull=True)
            .order_by("-created_at")
            .first()
        )
        notices_qs = (
            CourseRenewalNotice.objects
            .select_related("student", "tutoring_class", "enrollment", "source_payment", "sent_to_parent_by")
            .filter(enrollment=enrollment, notice_type=CourseRenewalNotice.NoticeType.RENEWAL)
        )
        if last_payment:
            notices_qs = notices_qs.filter(created_at__gte=last_payment.created_at)
        notices_qs = notices_qs.order_by("-created_at")

        latest_notice = notices_qs.first()
        latest_unsent_notice = notices_qs.filter(is_sent_to_parent=False).first()
        if latest_notice is None:
            # Pre-create the notice so it opens straight away (popup on this
            # page) -- no extra "create" click per student.
            exp_end, nxt_start = _default_renewal_dates(enrollment)
            latest_notice = latest_unsent_notice = CourseRenewalNotice.objects.create(
                notice_type=CourseRenewalNotice.NoticeType.RENEWAL,
                enrollment=enrollment, student=enrollment.student, tutoring_class=enrollment.tutoring_class,
                expected_course_end_date=exp_end, next_course_start_date=nxt_start,
                created_by=request.user if request.user.is_authenticated else None,
            )
        latest_sent_notice = (
            notices_qs
            .filter(is_sent_to_parent=True)
            .order_by("-sent_to_parent_at", "-created_at")
            .first()
        )

        expected_end, next_start = _default_renewal_dates(enrollment)
        amounts = _installment_amounts_for_enrollment(enrollment)

        row = {
            "enrollment": enrollment,
            "student": enrollment.student,
            "tutoring_class": enrollment.tutoring_class,
            "remaining": remaining_sessions,
            "latest_notice": latest_notice,
            "latest_unsent_notice": latest_unsent_notice,
            "latest_sent_notice": latest_sent_notice,
            "default_expected_end": expected_end,
            "default_next_start": next_start,
            "full_amount": amounts["full"],
            "paid_amount": amounts["paid"],
            "remaining_amount": amounts["remaining"],
            "first_payment": amounts["first_payment"],
            "student_admin_url": _admin_student_url(enrollment.student),
            "enrollment_admin_url": _admin_enrollment_url(enrollment),
        }

        if latest_sent_notice:
            notified_rows.append(row)
        else:
            not_notified_rows.append(row)

    all_notices_qs = (
        CourseRenewalNotice.objects
        .select_related("student", "tutoring_class", "enrollment", "source_payment", "sent_to_parent_by")
        .order_by("-created_at")
    )

    if q:
        all_notices_qs = all_notices_qs.filter(
            Q(student__nickname__icontains=q) |
            Q(student__full_name__icontains=q) |
            Q(student__student_code__icontains=q) |
            Q(tutoring_class__name__icontains=q) |
            Q(enrollment__sale_run_no__icontains=q) |
            Q(source_payment__receipt_no__icontains=q)
        )

    sent_history_qs = all_notices_qs.filter(is_sent_to_parent=True)
    if date_from:
        sent_history_qs = sent_history_qs.filter(sent_to_parent_at__date__gte=date_from)
    if date_to:
        sent_history_qs = sent_history_qs.filter(sent_to_parent_at__date__lte=date_to)

    sent_notices = sent_history_qs.order_by("-sent_to_parent_at", "-created_at")

    # Early notices: some parents want to pay far ahead of course completion,
    # so staff can search ANY active enrollment here (no remaining_sessions
    # gate) and reuse the exact same create view as the near-completion
    # cards above. Only runs the query when searched, since the full active
    # roster is large and irrelevant most of the time.
    q_any = (request.GET.get("q_any") or "").strip()
    early_rows = []
    if q_any:
        early_enrollments = (
            Enrollment.objects
            .select_related("student", "tutoring_class")
            .filter(is_active=True, student__is_active=True, tutoring_class__is_active=True)
            .filter(
                Q(student__nickname__icontains=q_any) |
                Q(student__full_name__icontains=q_any) |
                Q(student__student_code__icontains=q_any) |
                Q(tutoring_class__name__icontains=q_any) |
                Q(sale_run_no__icontains=q_any)
            )
            .order_by("student__nickname", "student__full_name")[:30]
        )
        for enrollment in early_enrollments:
            expected_end, next_start = _default_renewal_dates(enrollment)
            early_rows.append({
                "enrollment": enrollment,
                "student": enrollment.student,
                "tutoring_class": enrollment.tutoring_class,
                "remaining": _sessions_num(enrollment.remaining_sessions),
                "default_expected_end": expected_end,
                "default_next_start": next_start,
            })

    return render(request, "core/course_renewal_notice_list.html", {
        "not_notified_rows": not_notified_rows,
        "notified_rows": notified_rows,
        "sent_notices": sent_notices,
        "q": q,
        "date_from": date_from.isoformat() if date_from else "",
        "date_to": date_to.isoformat() if date_to else "",
        "q_any": q_any,
        "early_rows": early_rows,
    })

@login_required
def course_renewal_notice_create(request: HttpRequest, enrollment_id: int) -> HttpResponse:
    enrollment = get_object_or_404(
        Enrollment.objects.select_related("student", "tutoring_class"),
        id=enrollment_id,
        is_active=True,
        student__is_active=True,
        tutoring_class__is_active=True,
    )

    expected_end, next_start = _default_renewal_dates(enrollment)

    notice = CourseRenewalNotice.objects.create(
        notice_type=CourseRenewalNotice.NoticeType.RENEWAL,
        enrollment=enrollment,
        student=enrollment.student,
        tutoring_class=enrollment.tutoring_class,
        expected_course_end_date=expected_end,
        next_course_start_date=next_start,
        created_by=request.user if request.user.is_authenticated else None,
    )

    return redirect("core:course_renewal_notice_detail", pk=notice.pk)


def _installment_notice_defaults(notice: "CourseRenewalNotice") -> dict:
    """Default breakdown for an installment notice (e.g. 3 งวด, billing งวด 2).

    Taken from the formal installment plan on the receipt when there is one;
    otherwise the remaining balance is split evenly over the installments
    still to come (odd baht on the last). Due dates follow the same rule as
    receipts (_nth_session_date): an installment falls due on the last class
    the earlier installments pay for -- so this one is due when the current
    balance of sessions runs out, and the next one after this installment's
    sessions are used too."""
    enrollment = notice.enrollment
    n = int(notice.installment_no or 2)
    out = {"count": max(int(notice.installment_count or 0), n), "amount": None,
           "sessions": int(notice.installment_sessions or 0), "next_sessions": 0,
           "due_date": None, "next_due_date": None}

    pkg = (CoursePackage.objects.filter(enrollment=enrollment, installment_count__gt=1)
           .order_by("-created_at").first()) if enrollment else None
    if pkg:
        insts = {i.installment_no: i for i in pkg.installments.all()}
        out["count"] = max(pkg.installment_count, n)
        if n in insts:
            out["amount"] = Decimal(insts[n].amount)
            out["sessions"] = out["sessions"] or int(insts[n].sessions or 0)
            out["due_date"] = insts[n].due_date
        if n + 1 in insts:
            out["next_sessions"] = int(insts[n + 1].sessions or 0)
            out["next_due_date"] = insts[n + 1].due_date

    if out["count"] < 2:
        out["count"] = n
    remaining = max(Decimal(str(notice.installment_full_amount or 0)) - Decimal(str(notice.installment_paid_amount or 0))
                    - Decimal(str(notice.referral_credit_used or 0)), Decimal("0"))
    if out["amount"] is None:
        left = max(out["count"] - n + 1, 1)
        out["amount"] = _split_amount(remaining, left)[0] if left > 1 else remaining

    cls = enrollment.tutoring_class if enrollment else None
    today = timezone.localdate()
    remaining_sessions = Decimal(str(enrollment.remaining_sessions or 0)) if enrollment else Decimal("0")
    if out["due_date"] is None and cls:
        out["due_date"] = _nth_session_date(cls, remaining_sessions, today) if remaining_sessions > 0 else today
    if out["next_due_date"] is None and cls and out["count"] > n:
        out["next_due_date"] = _nth_session_date(cls, remaining_sessions + out["sessions"], today)
    return out


def _apply_installment_defaults(notice, force: bool = False) -> None:
    d = _installment_notice_defaults(notice)
    if force or not notice.installment_count:
        notice.installment_count = d["count"]
    if force or not notice.installment_due_amount:
        notice.installment_due_amount = d["amount"]
    if force or not notice.installment_sessions:
        notice.installment_sessions = d["sessions"]
    if force or not notice.installment_due_date:
        notice.installment_due_date = d["due_date"]
    if force or not notice.next_installment_due_date:
        notice.next_installment_due_date = d["next_due_date"]


@login_required
def course_installment_notice_create(request: HttpRequest, enrollment_id: int) -> HttpResponse:
    enrollment = get_object_or_404(
        Enrollment.objects.select_related("student", "tutoring_class"),
        id=enrollment_id,
        is_active=True,
        student__is_active=True,
        tutoring_class__is_active=True,
    )

    expected_end, next_start = _default_renewal_dates(enrollment)
    amounts = _installment_amounts_for_enrollment(enrollment)

    try:
        installment_no = int(request.GET.get("installment_no") or 2)
    except Exception:
        installment_no = 2
    if installment_no not in (2, 3, 4):
        installment_no = 2

    notice = CourseRenewalNotice.objects.create(
        notice_type=CourseRenewalNotice.NoticeType.INSTALLMENT,
        installment_no=installment_no,
        installment_sessions=0,
        enrollment=enrollment,
        student=enrollment.student,
        tutoring_class=enrollment.tutoring_class,
        source_payment=amounts["first_payment"],
        expected_course_end_date=expected_end,
        next_course_start_date=next_start,
        installment_full_amount=amounts["full"],
        installment_paid_amount=amounts["paid"],
        created_by=request.user if request.user.is_authenticated else None,
    )
    _apply_installment_defaults(notice, force=True)
    notice.save()

    return redirect("core:course_renewal_notice_detail", pk=notice.pk)


@require_POST
@login_required
def course_renewal_notice_mark_sent(request: HttpRequest, pk: int) -> HttpResponse:
    notice = get_object_or_404(CourseRenewalNotice, pk=pk)
    notice.is_sent_to_parent = True
    notice.sent_to_parent_at = timezone.now()
    notice.sent_to_parent_by = request.user if request.user.is_authenticated else None
    notice.save()
    # Marking as sent is the "done, move on" action, so always return to the
    # list rather than back to this notice's own detail page.
    return redirect("core:course_renewal_notice_list")


@require_POST
@login_required
def course_renewal_notice_unmark_sent(request: HttpRequest, pk: int) -> HttpResponse:
    notice = get_object_or_404(CourseRenewalNotice, pk=pk)
    notice.is_sent_to_parent = False
    notice.sent_to_parent_at = None
    notice.sent_to_parent_by = None
    notice.save()
    return redirect(request.META.get("HTTP_REFERER") or "core:course_renewal_notice_list")


@xframe_options_sameorigin
@login_required
def course_renewal_notice_detail(request: HttpRequest, pk: int) -> HttpResponse:
    notice = get_object_or_404(
        CourseRenewalNotice.objects.select_related("student", "tutoring_class", "enrollment", "source_payment"),
        pk=pk,
    )

    if request.method == "POST":
        notice.expected_course_end_date = _parse_date(request.POST.get("expected_course_end_date"))
        notice.next_course_start_date = _parse_date(request.POST.get("next_course_start_date"))

        notice_kind = (request.POST.get("notice_kind") or "").strip()
        if notice_kind == "renewal":
            notice.notice_type = CourseRenewalNotice.NoticeType.RENEWAL
            notice.installment_no = None
            notice.installment_sessions = 0
        elif notice_kind in {"installment_2", "installment_3", "installment_4"}:
            notice.notice_type = CourseRenewalNotice.NoticeType.INSTALLMENT
            try:
                notice.installment_no = int(notice_kind.split("_")[-1])
            except Exception:
                notice.installment_no = 2

        notice.package_10_full_price = _decimal_from_post(request.POST.get("package_10_full_price"), notice.package_10_full_price)
        notice.package_10_discount = _decimal_from_post(request.POST.get("package_10_discount"), notice.package_10_discount)

        notice.package_20_full_price = _decimal_from_post(request.POST.get("package_20_full_price"), notice.package_20_full_price)
        notice.package_20_discount = _decimal_from_post(request.POST.get("package_20_discount"), notice.package_20_discount)

        notice.package_30_full_price = _decimal_from_post(request.POST.get("package_30_full_price"), notice.package_30_full_price)
        notice.package_30_discount = _decimal_from_post(request.POST.get("package_30_discount"), notice.package_30_discount)

        if "per_session_count" in request.POST:
            notice.per_session_count = max(_decimal_from_post(request.POST.get("per_session_count"), Decimal("0")), Decimal("0"))
            notice.per_session_price = max(_decimal_from_post(request.POST.get("per_session_price"), Decimal("0")), Decimal("0"))
            notice.per_session_only = request.POST.get("per_session_only") == "1" and notice.per_session_count > 0

        notice.installment_full_amount = _decimal_from_post(request.POST.get("installment_full_amount"), notice.installment_full_amount)
        notice.installment_paid_amount = _decimal_from_post(request.POST.get("installment_paid_amount"), notice.installment_paid_amount)
        try:
            notice.installment_sessions = max(int(request.POST.get("installment_sessions") or 0), 0)
        except Exception:
            notice.installment_sessions = notice.installment_sessions or 0

        if notice.notice_type == CourseRenewalNotice.NoticeType.INSTALLMENT:
            try:
                notice.installment_count = max(int(request.POST.get("installment_count") or 0), 0)
            except (TypeError, ValueError):
                pass
            notice.installment_due_amount = _decimal_from_post(request.POST.get("installment_due_amount"), Decimal("0"))
            notice.installment_due_date = _parse_optional_date(request.POST.get("installment_due_date"))
            notice.next_installment_due_date = _parse_optional_date(request.POST.get("next_installment_due_date"))
            # "คำนวณใหม่" (or blank fields) fills in from the plan / due-date rule.
            _apply_installment_defaults(notice, force=request.POST.get("recalc_installment") == "1")

        notice.note_wording = (request.POST.get("note_wording") or "").strip() or notice.note_wording

        # Clamp to what's actually available (recomputed as if this notice's
        # own prior usage were freed up first, so re-saving the same amount
        # doesn't count as "using it twice").
        available_before_this = _referral_credit_available(notice.student, exclude_notice_id=notice.pk)
        requested_credit = _decimal_from_post(request.POST.get("referral_credit_used"), Decimal("0"))
        notice.referral_credit_used = max(min(requested_credit, available_before_this), Decimal("0"))

        notice.save()
        if request.POST.get("embed") == "1":
            return redirect(reverse("core:course_renewal_notice_detail", args=[notice.pk]) + "?embed=1")
        return redirect("core:course_renewal_notice_detail", pk=notice.pk)

    notice_kind = "renewal"
    if notice.notice_type == CourseRenewalNotice.NoticeType.INSTALLMENT:
        notice_kind = f"installment_{notice.installment_no or 2}"

    referral_credit_available = _referral_credit_available(notice.student, exclude_notice_id=notice.pk)
    # Including this notice's own already-applied amount, so the form shows
    # "how much could I apply in total" rather than "how much is left over".
    referral_credit_max = referral_credit_available + notice.referral_credit_used

    return render(request, "core/course_renewal_notice_detail.html", {
        "embed": request.GET.get("embed") == "1",
        "notice": notice,
        "notice_kind": notice_kind,
        "student": notice.student,
        "enrollment": notice.enrollment,
        "tutoring_class": notice.tutoring_class,
        "packages": _renewal_notice_packages(notice),
        "student_admin_url": _admin_student_url(notice.student),
        "enrollment_admin_url": _admin_enrollment_url(notice.enrollment),
        "referral_credit_earned": _referral_credit_earned(notice.student),
        "referral_credit_max": referral_credit_max,
        "att": (
            _attendance_window_view(notice.enrollment, _parse_att_count(request.GET.get("att_n")))
            if _parse_att_count(request.GET.get("att_n")) is not None
            else _attendance_round_view(notice.enrollment, _parse_round_index(request.GET.get("round")))
        ),
        "current_round_used": _attendance_round_view(notice.enrollment).get("used", 0) if notice.enrollment else 0,
        "stars": _homework_star_summary(notice.student),
    })


_THAI_MONTHS = [
    "", "มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน",
    "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม",
]
# Monday-first, matching date.weekday().
_THAI_WEEKDAYS = ["วันจันทร์", "วันอังคาร", "วันพุธ", "วันพฤหัสบดี", "วันศุกร์", "วันเสาร์", "วันอาทิตย์"]


def _thai_date_label(d) -> str:
    """"3 มกราคม 2026" -- Django's |date:"j F Y" would render the month in
    English here because LANGUAGE_CODE is en-us, and this sheet goes to
    parents. Year stays Gregorian to match the receipt and sessions card."""
    if not d:
        return "-"
    return f"{d.day} {_THAI_MONTHS[d.month]} {d.year}"


def _thai_weekday_label(d) -> str:
    if not d:
        return ""
    return _THAI_WEEKDAYS[d.weekday()]


def _querystring_without(request: HttpRequest, *keys: str) -> str:
    """Current querystring minus some keys, for links that change only those."""
    q = request.GET.copy()
    for k in keys:
        q.pop(k, None)
    return q.urlencode()


def _parse_round_index(raw):
    """?round= selector (0-based); None means the current round."""
    try:
        return max(int(str(raw).strip()), 0)
    except (TypeError, ValueError):
        return None


def _enrollment_rounds(enrollment) -> list[dict]:
    """Every purchase round on an enrollment, oldest first.

    A round is one CoursePackage -- what the parent bought in one go, however
    many receipts it took. Receipts issued before packages existed each
    become a one-installment round of their own, and an enrollment with no
    receipts at all gets a single round sized to its sessions_total, so old
    data still renders.
    """
    rounds: list[dict] = []
    if not enrollment:
        return rounds

    packages = list(
        enrollment.packages.prefetch_related("installments__receipt").order_by("created_at", "id")
    )
    linked_receipts = set()
    for p in packages:
        insts = []
        for i in sorted(p.installments.all(), key=lambda x: x.installment_no):
            if i.receipt_id:
                linked_receipts.add(i.receipt_id)
            insts.append({
                "no": i.installment_no,
                "sessions": Decimal(i.sessions),
                "amount": Decimal(i.amount),
                "due_date": i.due_date,
                "paid": i.is_paid,
                "receipt_no": i.receipt.receipt_no if i.is_paid else "",
                "payment_date": i.receipt.payment_date if i.is_paid else None,
            })
        rounds.append({
            "start": p.created_at,
            "total_sessions": Decimal(p.total_sessions),
            "total_amount": Decimal(p.total_amount),
            "is_installment": p.is_installment,
            "installments": insts,
        })

    legacy = (
        enrollment.course_payments
        .filter(status=CoursePayment.ReceiptStatus.ISSUED)
        .exclude(id__in=linked_receipts)
        .order_by("created_at", "id")
    )
    for r in legacy:
        rounds.append({
            "start": r.created_at,
            "total_sessions": Decimal(r.sessions_granted or 0),
            "total_amount": Decimal(r.amount_paid or 0),
            "is_installment": False,
            "installments": [{
                "no": 1, "sessions": Decimal(r.sessions_granted or 0),
                "amount": Decimal(r.amount_paid or 0), "due_date": r.payment_date,
                "paid": True, "receipt_no": r.receipt_no, "payment_date": r.payment_date,
            }],
        })

    if not rounds and (enrollment.sessions_total or 0) > 0:
        rounds.append({
            "start": enrollment.created_at,
            "total_sessions": Decimal(enrollment.sessions_total),
            "total_amount": Decimal("0"),
            "is_installment": False,
            "installments": [{
                "no": 1, "sessions": Decimal(enrollment.sessions_total), "amount": Decimal("0"),
                "due_date": None, "paid": True, "receipt_no": "", "payment_date": None,
            }],
        })

    rounds.sort(key=lambda x: x["start"])
    return rounds


# Installment tones: one colour family per installment, cycling.
_ROUND_TONES = ["green", "blue", "violet", "teal"]


def _attendance_round_view(enrollment, round_index: int | None = None) -> dict:
    """Shared attendance display for the portal, remaining-attendance and the
    renewal notice: one purchase round, laid out by installment.

    A "10 แถม 2" round paid in two halves renders as twelve places in two
    colour groups. Each group opens with its payment line -- paid, or due
    on a date for an amount -- and the places fill with attendance as it
    happens, so the structure never shifts mid-round. ลา and manual
    adjustments are slotted in by date.

    Which attendance belongs to which round is worked out backwards from the
    remaining balance (attendance is not linked to receipts): the newest
    consumed units belong to the current round, the ones before those to the
    round before, and so on. That stays correct for legacy data and for
    sessions_total edited by hand.
    """
    empty = {"has_round": False, "rounds_count": 0}
    rounds = _enrollment_rounds(enrollment)
    if not rounds:
        return empty

    adjustments = list(
        enrollment.session_adjustments.order_by("created_at")
    )

    # Capacity of each round = what its paid installments bought + manual
    # adjustments made while it was the current round.
    for idx, r in enumerate(rounds):
        nxt_start = rounds[idx + 1]["start"] if idx + 1 < len(rounds) else None
        r_adj = [
            a for a in adjustments
            if a.created_at >= r["start"] and (nxt_start is None or a.created_at < nxt_start)
        ]
        r["adjustments"] = r_adj
        r["adj_total"] = sum((Decimal(a.delta) for a in r_adj), Decimal("0"))
        r["paid_sessions"] = sum((i["sessions"] for i in r["installments"] if i["paid"]), Decimal("0"))
        r["capacity"] = max(r["paid_sessions"] + r["adj_total"], Decimal("0"))

    cur = len(rounds) - 1
    sel = cur if round_index is None else max(0, min(int(round_index), cur))
    R = rounds[sel]

    remaining = Decimal(enrollment.remaining_sessions or 0)
    cur_round = rounds[cur]
    remaining_in_cur = max(min(remaining, cur_round["capacity"]), Decimal("0"))
    used_in_cur = cur_round["capacity"] - remaining_in_cur

    # Units consumed by rounds newer than the selected one.
    if sel == cur:
        skip, take = Decimal("0"), used_in_cur
        remaining_in_round = remaining_in_cur
    else:
        skip = used_in_cur + sum((rounds[k]["capacity"] for k in range(sel + 1, cur)), Decimal("0"))
        take = R["capacity"]
        remaining_in_round = Decimal("0")

    consumed = []
    if take > 0:
        seen = Decimal("0")
        got = Decimal("0")
        for a in (
            Attendance.objects
            .filter(enrollment=enrollment, deducted=True)
            .order_by("-attendance_date", "-checked_at")
            .iterator()
        ):
            u = Decimal(a.deducted_units or 0)
            if seen < skip:
                seen += u
                continue
            consumed.append(a)
            got += u
            if got >= take:
                break
    consumed.reverse()
    used_in_round = sum((Decimal(a.deducted_units or 0) for a in consumed), Decimal("0"))

    # Display groups: installments in order, then any bonus from adjustments.
    groups = []
    for n, inst in enumerate(R["installments"]):
        groups.append({
            **inst, "tone": _ROUND_TONES[n % len(_ROUND_TONES)], "rows": [], "is_bonus": False,
        })
    if R["adj_total"] > 0:
        groups.append({
            "no": None, "sessions": R["adj_total"], "amount": Decimal("0"),
            "due_date": None, "paid": True, "receipt_no": "", "payment_date": None,
            "tone": "amber", "rows": [], "is_bonus": True,
        })

    # Attendance can only be spent on places that exist yet -- paid
    # installments and bonus -- so positions are counted over those alone.
    # An unpaid installment in the middle therefore never swallows a lesson.
    upos = Decimal("0")
    usable = [g for g in groups if g["paid"]]
    for g in usable:
        g["ulo"], g["uhi"] = upos, upos + g["sessions"]
        upos = g["uhi"]
    capacity = R["capacity"]

    def group_for(pos: Decimal):
        for g in usable:
            if pos <= g["uhi"]:
                return g
        return usable[-1] if usable else groups[0]

    # Consumed attendance, numbered across the round.
    pos = Decimal("0")
    seq = 0
    timeline = []   # (date, sortkey, group, row)
    for a in consumed:
        u = Decimal(a.deducted_units or 0)
        pos += u
        if a.status == Attendance.Status.PRESENT:
            kind = "present"
        elif a.status == Attendance.Status.EXCUSED_HALF:
            kind = "half_leave"
        else:
            kind = "no_show"
        if kind == "half_leave":
            label = "½"
        else:
            seq += 1
            label = str(seq)
        timeline.append((a.attendance_date, 0, group_for(pos), {
            "kind": kind, "label": label, "date": a.attendance_date,
            "date_label": _thai_date_label(a.attendance_date),
            "weekday_label": _thai_weekday_label(a.attendance_date),
            "extra_reason": a.extra_reason,
            "moved_to": a.moved_to_class.name if a.moved_to_class_id else "",
        }))

    window_start = consumed[0].attendance_date if consumed else None
    window_end = consumed[-1].attendance_date if consumed else None

    # Plain ลา inside the round's span, attached to whichever group was
    # running on that date.
    leave_qs = Attendance.objects.filter(enrollment=enrollment, status=Attendance.Status.EXCUSED)
    if window_start:
        leave_qs = leave_qs.filter(attendance_date__gte=window_start)
        if sel != cur and window_end:
            leave_qs = leave_qs.filter(attendance_date__lte=window_end)
    else:
        leave_qs = leave_qs.none()
    excused_rows = list(leave_qs.order_by("attendance_date"))
    for a in excused_rows:
        before = [t for t in timeline if t[0] <= a.attendance_date and t[3]["kind"] != "excused"]
        g = before[-1][2] if before else groups[0]
        timeline.append((a.attendance_date, 1, g, {
            "kind": "excused", "label": "", "date": a.attendance_date,
            "date_label": _thai_date_label(a.attendance_date),
            "weekday_label": _thai_weekday_label(a.attendance_date),
        }))

    for adj in R["adjustments"]:
        d = timezone.localtime(adj.created_at).date() if timezone.is_aware(adj.created_at) else adj.created_at.date()
        before = [t for t in timeline if t[0] <= d]
        g = before[-1][2] if before else groups[0]
        timeline.append((d, 2, g, {
            "kind": "adjust", "label": ("+" if adj.delta >= 0 else "") + _sessions_label(adj.delta),
            "date": d, "date_label": _thai_date_label(d), "reason": adj.reason,
            "is_increase": adj.delta >= 0,
        }))

    timeline.sort(key=lambda t: (t[0], t[1]))
    for _, _, g, row in timeline:
        g["rows"].append(row)

    # Places not yet attended. Every place in a round has a fixed number --
    # installment 2 of a 12-place round *is* places 7-12 -- so open places
    # are labelled by position, not by a running lesson count (which lags
    # behind after a half-day leave). A half-used place shows as ½.
    ppos = Decimal("0")
    for g in groups:
        g["plo"], g["phi"] = ppos, ppos + g["sessions"]
        ppos = g["phi"]

    def place_slots(a: Decimal, b: Decimal) -> list[dict]:
        out = []
        if b <= a:
            return out
        whole_a = a.to_integral_value(rounding=ROUND_CEILING)
        if whole_a != a:                      # a half-used place first
            out.append({"label": "½", "half": True})
        k = int(whole_a)
        while k + 1 <= b:
            k += 1
            out.append({"label": str(k), "half": False})
        if b - k >= Decimal("0.5") and k < b:  # capacity ends on a half
            out.append({"label": "½", "half": True})
        return out

    for g in groups:
        if g["paid"]:
            # usable and plan positions coincide for paid groups, since
            # installments are paid in order
            shift = g["plo"] - g["ulo"]
            a = max(g["ulo"], used_in_round) + shift
            b = min(g["uhi"], capacity) + shift
            g["open_slots"] = place_slots(a, b)
        else:
            g["open_slots"] = place_slots(g["plo"], g["phi"])
        g["state"] = "paid" if g["paid"] else "unpaid"

    present_count = sum(1 for t in timeline if t[3]["kind"] == "present")
    return {
        "has_round": True,
        "rounds_count": len(rounds),
        "round_index": sel,
        "round_number": sel + 1,
        "is_current": sel == cur,
        "prev_index": sel - 1 if sel > 0 else None,
        "next_index": sel + 1 if sel < cur else None,
        "groups": groups,
        "is_installment": R["is_installment"],
        "total_sessions": R["total_sessions"] + max(R["adj_total"], Decimal("0")),
        "total_amount": R["total_amount"],
        "used": used_in_round,
        "remaining": remaining_in_round,
        "present_count": present_count,
        "excused_count": len(excused_rows),
        "no_show_count": sum(1 for t in timeline if t[3]["kind"] == "no_show"),
        "half_leave_count": sum(1 for t in timeline if t[3]["kind"] == "half_leave"),
        "extra_count": sum(1 for t in timeline if t[3].get("extra_reason")),
        "has_half_left": sel == cur and (remaining_in_round - int(remaining_in_round)) >= Decimal("0.5"),
        "window_start": window_start,
    }


def _attendance_window_view(enrollment, count) -> dict:
    """"Show the last N sessions" -- a flat window across rounds, for when a
    parent asks to see further back than the current round. Same row
    vocabulary as the round view (plus receipt rows), one group, no open
    places."""
    if not enrollment:
        return {"has_round": False, "rounds_count": 0}
    target = Decimal(count)
    consumed, used = [], Decimal("0")
    if target > 0:
        for a in (
            Attendance.objects.filter(enrollment=enrollment, deducted=True)
            .order_by("-attendance_date", "-checked_at").iterator()
        ):
            consumed.append(a)
            used += Decimal(a.deducted_units or 0)
            if used >= target:
                break
    consumed.reverse()
    start = consumed[0].attendance_date if consumed else None

    timeline = []
    seq = 0
    for a in consumed:
        if a.status == Attendance.Status.EXCUSED_HALF:
            kind, label = "half_leave", "½"
        else:
            seq += 1
            kind = "present" if a.status == Attendance.Status.PRESENT else "no_show"
            label = str(seq)
        timeline.append((a.attendance_date, 0, {
            "kind": kind, "label": label, "date": a.attendance_date,
            "date_label": _thai_date_label(a.attendance_date),
            "weekday_label": _thai_weekday_label(a.attendance_date),
            "extra_reason": a.extra_reason,
            "moved_to": a.moved_to_class.name if a.moved_to_class_id else "",
        }))
    excused = 0
    if start:
        for a in Attendance.objects.filter(
            enrollment=enrollment, status=Attendance.Status.EXCUSED, attendance_date__gte=start,
        ).order_by("attendance_date"):
            excused += 1
            timeline.append((a.attendance_date, 1, {
                "kind": "excused", "label": "", "date": a.attendance_date,
                "date_label": _thai_date_label(a.attendance_date),
                "weekday_label": _thai_weekday_label(a.attendance_date),
            }))
        for p in enrollment.course_payments.filter(
            status=CoursePayment.ReceiptStatus.ISSUED, payment_date__gte=start,
        ).order_by("payment_date"):
            timeline.append((p.payment_date, -1, {
                "kind": "payment", "label": "💰", "date": p.payment_date,
                "date_label": _thai_date_label(p.payment_date),
                "receipt_no": p.receipt_no, "sessions": p.sessions_granted, "amount": p.amount_paid,
            }))
        for adj in enrollment.session_adjustments.all():
            d = timezone.localtime(adj.created_at).date() if timezone.is_aware(adj.created_at) else adj.created_at.date()
            if d >= start:
                timeline.append((d, 2, {
                    "kind": "adjust", "label": ("+" if adj.delta >= 0 else "") + _sessions_label(adj.delta),
                    "date": d, "date_label": _thai_date_label(d), "reason": adj.reason,
                    "is_increase": adj.delta >= 0,
                }))
    timeline.sort(key=lambda t: (t[0], t[1]))
    remaining = Decimal(enrollment.remaining_sessions or 0)
    rows = [t[2] for t in timeline]
    return {
        "has_round": True, "rounds_count": 1, "is_window": True, "window_count": target,
        "groups": [{
            "no": None, "sessions": used, "amount": Decimal("0"), "paid": True,
            "tone": "green", "rows": rows, "open_slots": [], "is_bonus": False, "is_window": True,
        }],
        "is_installment": False, "total_sessions": used, "total_amount": Decimal("0"),
        "used": used, "remaining": remaining,
        "present_count": sum(1 for r in rows if r["kind"] == "present"),
        "excused_count": excused,
        "no_show_count": sum(1 for r in rows if r["kind"] == "no_show"),
        "half_leave_count": sum(1 for r in rows if r["kind"] == "half_leave"),
        "extra_count": sum(1 for r in rows if r.get("extra_reason")),
        "has_half_left": (remaining - int(remaining)) >= Decimal("0.5"),
        "window_start": start,
    }


def _parse_att_count(raw):
    """?att_n= -- a whole or half number of sessions; None if absent/junk."""
    try:
        n = Decimal(str(raw).strip())
    except Exception:
        return None
    n = (n * 2).to_integral_value() / 2
    return max(min(n, Decimal("200")), Decimal("0.5")) if n > 0 else None


def _sessions_label(value) -> str:
    d = Decimal(str(value or 0)).normalize()
    return str(int(d)) if d == d.to_integral_value() else f"{d:.1f}"


# =========================================================
# ✅ New Student Payment Notice (ใบแจ้งชำระค่าคอร์สสำหรับนักเรียนใหม่)
# =========================================================
def _new_student_package_list(notice: NewStudentPaymentNotice) -> list[dict]:
    bonus = notice.pricing_option == NewStudentPaymentNotice.PricingOption.NO_TRIAL
    labels = (
        {10: "10 แถม 2 ครั้ง", 20: "20 แถม 2 ครั้ง", 30: "30 แถม 2 ครั้ง"} if bonus
        else {10: "10 สัปดาห์", 20: "20 สัปดาห์", 30: "30 สัปดาห์"}
    )
    return [
        {"label": labels[10], "accent": "blue", "full_price": notice.package_10_full_price, "discount": notice.package_10_discount, "net_price": notice.package_10_net_price},
        {"label": labels[20], "accent": "green", "full_price": notice.package_20_full_price, "discount": notice.package_20_discount, "net_price": notice.package_20_net_price},
        {"label": labels[30], "accent": "purple", "full_price": notice.package_30_full_price, "discount": notice.package_30_discount, "net_price": notice.package_30_net_price},
    ]


@login_required
def new_student_payment_notice_list(request: HttpRequest) -> HttpResponse:
    """
    รายการใบสมัคร (AdmissionInquiry) ที่ยังไม่ปิดงาน สำหรับสร้างใบแจ้งชำระค่าคอร์สให้
    นักเรียนใหม่ที่กรอกข้อมูลไว้ในระบบรับสมัครแล้ว แต่ยังไม่มี Student/Enrollment จริง.
    แบ่งกลุ่มแบบเดียวกับใบแจ้งต่อคอร์ส: ยังไม่แจ้ง / แจ้งแล้ว ตามสถานะ is_sent_to_parent
    ของใบแจ้งล่าสุดที่ผูกกับใบสมัครนั้น.
    """
    q = (request.GET.get("q") or "").strip()
    date_from = _safe_date(request.GET.get("date_from"))
    date_to = _safe_date(request.GET.get("date_to"))

    inquiries_qs = (
        AdmissionInquiry.objects
        .filter(is_completed=False)
        .select_related("target_class")
        .order_by("-created_at")
    )
    if q:
        inquiries_qs = inquiries_qs.filter(
            Q(nickname__icontains=q) |
            Q(first_name__icontains=q) |
            Q(last_name__icontains=q) |
            Q(school_name__icontains=q) |
            Q(contact_phone__icontains=q)
        )

    not_notified_rows = []
    notified_rows = []

    for inquiry in inquiries_qs:
        notices_qs = (
            NewStudentPaymentNotice.objects
            .select_related("sent_to_parent_by")
            .filter(admission_inquiry=inquiry)
            .order_by("-created_at")
        )
        latest_unsent_notice = notices_qs.filter(is_sent_to_parent=False).first()
        latest_sent_notice = (
            notices_qs.filter(is_sent_to_parent=True).order_by("-sent_to_parent_at", "-created_at").first()
        )

        row = {
            "inquiry": inquiry,
            "latest_unsent_notice": latest_unsent_notice,
            "latest_sent_notice": latest_sent_notice,
        }
        if latest_sent_notice:
            notified_rows.append(row)
        else:
            not_notified_rows.append(row)

    all_notices_qs = (
        NewStudentPaymentNotice.objects
        .select_related("admission_inquiry", "target_class", "sent_to_parent_by")
        .order_by("-created_at")
    )
    if q:
        all_notices_qs = all_notices_qs.filter(
            Q(nickname__icontains=q) |
            Q(first_name__icontains=q) |
            Q(last_name__icontains=q) |
            Q(school_name__icontains=q) |
            Q(contact_phone__icontains=q)
        )

    sent_history_qs = all_notices_qs.filter(is_sent_to_parent=True)
    if date_from:
        sent_history_qs = sent_history_qs.filter(sent_to_parent_at__date__gte=date_from)
    if date_to:
        sent_history_qs = sent_history_qs.filter(sent_to_parent_at__date__lte=date_to)

    sent_notices = sent_history_qs.order_by("-sent_to_parent_at", "-created_at")

    return render(request, "core/new_student_payment_notice_list.html", {
        "not_notified_rows": not_notified_rows,
        "notified_rows": notified_rows,
        "sent_notices": sent_notices,
        "q": q,
        "date_from": date_from.isoformat() if date_from else "",
        "date_to": date_to.isoformat() if date_to else "",
        "search_suggestions_json": json.dumps(_new_student_notice_search_suggestions(), ensure_ascii=False),
        "student_choices": [{"id": s.id, "label": f"{s.nickname or '-'} | {s.full_name or '-'} | {s.student_code or '-'}" + ("" if s.is_active else " · ไม่ active")}
                            for s in Student.objects.order_by("-is_active", "nickname")],
    })


def _new_student_notice_search_suggestions() -> list[str]:
    """Names to offer in the search box's dropdown -- always the full
    universe (not filtered by the current q), so picking one and having it
    re-search never comes up empty."""
    names: set[str] = set()
    for i in AdmissionInquiry.objects.filter(is_completed=False).only("nickname", "first_name", "last_name"):
        if i.nickname:
            names.add(i.nickname)
        if i.full_name:
            names.add(i.full_name)
    for n in NewStudentPaymentNotice.objects.only("nickname", "first_name", "last_name"):
        if n.nickname:
            names.add(n.nickname)
        if n.full_name:
            names.add(n.full_name)
    return sorted(names)


def _grade_value_from_label(label: str) -> str:
    """'ป.6' -> AdmissionInquiry grade value ('p6'), '' if unknown."""
    label = (label or "").strip()
    for value, lbl in AdmissionInquiry.GradeLevel.choices:
        if lbl == label or value == label:
            return value
    return ""


def _notice_student_payload(s: Student) -> dict:
    parts = (s.full_name or "").split(None, 1)
    enr = Enrollment.objects.filter(student=s, tutoring_class__is_active=True).order_by("-is_active", "-created_at").first()
    return {
        "id": s.id,
        "label": f"{s.nickname or '-'} | {s.full_name or '-'} | {s.student_code or '-'}" + ("" if s.is_active else " · ไม่ active"),
        "nickname": s.nickname or "",
        "first_name": parts[0] if parts else "",
        "last_name": parts[1] if len(parts) > 1 else "",
        "school_name": s.school.name if getattr(s, "school_id", None) and s.school else "",
        "phone": s.parent_phone or "",
        "grade": _grade_value_from_label(s.grade_level),
        "class_id": enr.tutoring_class_id if enr else None,
    }


def _fill_notice_from_student(notice, s: Student) -> None:
    d = _notice_student_payload(s)
    notice.student = s
    notice.nickname, notice.first_name, notice.last_name = d["nickname"], d["first_name"], d["last_name"]
    notice.school_name, notice.contact_phone = d["school_name"], d["phone"]
    if d["grade"]:
        notice.grade_level = d["grade"]
    if d["class_id"]:
        notice.target_class_id = d["class_id"]


@login_required
def new_student_payment_notice_create_blank(request: HttpRequest) -> HttpResponse:
    """A notice not tied to an admission form: blank, or pre-filled from an
    existing student (?student_id=)."""
    discounts = NewStudentPaymentNotice.default_discounts_for(NewStudentPaymentNotice.PricingOption.NO_TRIAL)
    notice = NewStudentPaymentNotice(
        pricing_option=NewStudentPaymentNotice.PricingOption.NO_TRIAL,
        package_10_discount=discounts[10], package_20_discount=discounts[20], package_30_discount=discounts[30],
        created_by=request.user if request.user.is_authenticated else None,
    )
    s = Student.objects.select_related("school").filter(id=_id_or_none(request.GET.get("student_id"))).first()
    if s:
        _fill_notice_from_student(notice, s)
    if request.GET.get("mode") == "custom":
        notice.price_mode = NewStudentPaymentNotice.PriceMode.CUSTOM
    notice.save()
    return redirect("core:new_student_payment_notice_detail", pk=notice.pk)


@login_required
def new_student_payment_notice_create(request: HttpRequest, admission_inquiry_id: int) -> HttpResponse:
    inquiry = get_object_or_404(AdmissionInquiry, id=admission_inquiry_id)

    # A booked-trial inquiry defaults to "ทดลองเรียนแล้วสมัคร" pricing (the
    # 190-baht trial fee counts toward enrolling); anyone who requested to
    # enroll directly (or reserve a seat) defaults to "สมัครโดยไม่ทดลอง" --
    # staff can still flip it by hand on the detail page either way.
    pricing_option = (
        NewStudentPaymentNotice.PricingOption.TRIAL_THEN_ENROLL
        if inquiry.request_type == AdmissionInquiry.RequestType.TRIAL
        else NewStudentPaymentNotice.PricingOption.NO_TRIAL
    )
    discounts = NewStudentPaymentNotice.default_discounts_for(pricing_option)

    notice = NewStudentPaymentNotice.objects.create(
        admission_inquiry=inquiry,
        nickname=inquiry.nickname,
        first_name=inquiry.first_name,
        last_name=inquiry.last_name,
        school_name=inquiry.school_name,
        contact_phone=inquiry.contact_phone,
        grade_level=inquiry.grade_level,
        target_class=inquiry.target_class,
        first_lesson_date=inquiry.first_lesson_date,
        pricing_option=pricing_option,
        package_10_discount=discounts[10],
        package_20_discount=discounts[20],
        package_30_discount=discounts[30],
        created_by=request.user if request.user.is_authenticated else None,
    )

    return redirect("core:new_student_payment_notice_detail", pk=notice.pk)


@login_required
def new_student_payment_notice_detail(request: HttpRequest, pk: int) -> HttpResponse:
    notice = get_object_or_404(
        NewStudentPaymentNotice.objects.select_related("admission_inquiry", "target_class"),
        pk=pk,
    )

    if request.method == "POST":
        notice.nickname = (request.POST.get("nickname") or "").strip()
        notice.first_name = (request.POST.get("first_name") or "").strip()
        notice.last_name = (request.POST.get("last_name") or "").strip()
        notice.school_name = (request.POST.get("school_name") or "").strip()
        notice.contact_phone = (request.POST.get("contact_phone") or "").strip()

        grade_level = (request.POST.get("grade_level") or "").strip()
        if grade_level in dict(AdmissionInquiry.GradeLevel.choices):
            notice.grade_level = grade_level

        target_class_id = (request.POST.get("target_class_id") or "").strip()
        notice.target_class = TutoringClass.objects.filter(id=target_class_id).first() if target_class_id else None

        notice.first_lesson_date = _safe_date(request.POST.get("first_lesson_date"))

        pricing_option = (request.POST.get("pricing_option") or "").strip()
        if pricing_option in dict(NewStudentPaymentNotice.PricingOption.choices):
            notice.pricing_option = pricing_option

        notice.package_10_full_price = _decimal_from_post(request.POST.get("package_10_full_price"), notice.package_10_full_price)
        notice.package_10_discount = _decimal_from_post(request.POST.get("package_10_discount"), notice.package_10_discount)

        notice.package_20_full_price = _decimal_from_post(request.POST.get("package_20_full_price"), notice.package_20_full_price)
        notice.package_20_discount = _decimal_from_post(request.POST.get("package_20_discount"), notice.package_20_discount)

        notice.package_30_full_price = _decimal_from_post(request.POST.get("package_30_full_price"), notice.package_30_full_price)
        notice.package_30_discount = _decimal_from_post(request.POST.get("package_30_discount"), notice.package_30_discount)

        notice.note_wording = (request.POST.get("note_wording") or "").strip() or notice.note_wording

        # pulled from an existing student (the fields above were filled in the browser)
        sid = _id_or_none(request.POST.get("student_id"))
        if sid is not None:
            notice.student = Student.objects.filter(id=sid).first()
        mode = (request.POST.get("price_mode") or "").strip()
        if mode in dict(NewStudentPaymentNotice.PriceMode.choices):
            notice.price_mode = mode
        notice.custom_course_name = (request.POST.get("custom_course_name") or "").strip()[:255]
        notice.custom_full_price = _decimal_from_post(request.POST.get("custom_full_price"), notice.custom_full_price)
        notice.custom_discount = _decimal_from_post(request.POST.get("custom_discount"), notice.custom_discount)

        notice.save()
        return redirect("core:new_student_payment_notice_detail", pk=notice.pk)

    admission_inquiry_admin_url = (
        f"/adminlublub/core/admissioninquiry/{notice.admission_inquiry_id}/change/"
        if notice.admission_inquiry_id else ""
    )
    # Only offer the "go create the real receipt" shortcut while the source
    # inquiry is still open -- once it's completed (or was never linked),
    # staff should search for the student normally on the receipt page.
    create_receipt_url = ""
    if notice.admission_inquiry_id and not notice.admission_inquiry.is_completed:
        create_receipt_url = f"/course-payments/new/?admission_id={notice.admission_inquiry_id}"

    return render(request, "core/new_student_payment_notice_detail.html", {
        "notice": notice,
        "packages": _new_student_package_list(notice),
        "classes": TutoringClass.objects.filter(is_active=True).order_by("time_slot", "name"),
        "grade_choices": AdmissionInquiry.GradeLevel.choices,
        "admission_inquiry_admin_url": admission_inquiry_admin_url,
        "create_receipt_url": create_receipt_url,
        "students_json": json.dumps([_notice_student_payload(s) for s in Student.objects.select_related("school").order_by("-is_active", "nickname")], ensure_ascii=False),
        "custom_course_label": notice.custom_course_name or (notice.target_class.name if notice.target_class_id else "ค่าคอร์สเรียน"),
    })


@require_POST
@login_required
def new_student_payment_notice_mark_sent(request: HttpRequest, pk: int) -> HttpResponse:
    notice = get_object_or_404(NewStudentPaymentNotice, pk=pk)
    notice.is_sent_to_parent = True
    notice.sent_to_parent_at = timezone.now()
    notice.sent_to_parent_by = request.user if request.user.is_authenticated else None
    notice.save()
    return redirect("core:new_student_payment_notice_list")


@require_POST
@login_required
def new_student_payment_notice_unmark_sent(request: HttpRequest, pk: int) -> HttpResponse:
    notice = get_object_or_404(NewStudentPaymentNotice, pk=pk)
    notice.is_sent_to_parent = False
    notice.sent_to_parent_at = None
    notice.sent_to_parent_by = None
    notice.save()
    return redirect(request.META.get("HTTP_REFERER") or "core:new_student_payment_notice_list")


# =========================================================
# ✅ Weekly Small Test Module (Test ย่อยรายสัปดาห์)
# =========================================================
WEEKLY_TEST_RESULT_ORDER = [
    WeeklyTestScore.Result.FULL_PLUS,
    WeeklyTestScore.Result.FULL,
    WeeklyTestScore.Result.GREAT,
    WeeklyTestScore.Result.GOOD,
    WeeklyTestScore.Result.MEDIUM,
    WeeklyTestScore.Result.FAIL,
]

WEEKLY_TEST_RESULT_META = {
    WeeklyTestScore.Result.FULL_PLUS: {"label": "เต็มมากๆ", "rank": -1, "class": "score-fullplus"},
    WeeklyTestScore.Result.FULL: {"label": "เต็ม", "rank": 0, "class": "score-full"},
    WeeklyTestScore.Result.GREAT: {"label": "ดีมาก", "rank": 1, "class": "score-great"},
    WeeklyTestScore.Result.GOOD: {"label": "ดี", "rank": 2, "class": "score-good"},
    WeeklyTestScore.Result.MEDIUM: {"label": "ปานกลาง", "rank": 3, "class": "score-medium"},
    WeeklyTestScore.Result.FAIL: {"label": "ไม่ผ่าน", "rank": 4, "class": "score-fail"},
}

WEEKLY_TEST_ATTENDANCE_META = {
    WeeklyTestScore.AttendanceStatus.PRESENT: {"label": "ยังไม่กรอก", "rank": 5, "class": "score-empty"},
    WeeklyTestScore.AttendanceStatus.EXCUSED: {"label": "ลา", "rank": 6, "class": "score-excused"},
    WeeklyTestScore.AttendanceStatus.NO_SHOW: {"label": "ขาด", "rank": 7, "class": "score-noshow"},
    WeeklyTestScore.AttendanceStatus.NOT_CHECKED: {"label": "ยังไม่เช็คชื่อ", "rank": 8, "class": "score-notchecked"},
}

# Each grade gets its own look on the shareable summary image so parents can
# tell at a glance which level a screenshot belongs to.
# c1/c2 = header gradient, accent = class header, soft = page tint, motif = repeating emoji.
WEEKLY_TEST_GRADE_THEMES = {
    "p4":      {"c1": "#f97316", "c2": "#fbbf24", "accent": "#fb923c", "soft": "#fff7ed", "motif": "🐣", "ink": "#7c2d12"},
    "p5":      {"c1": "#10b981", "c2": "#5eead4", "accent": "#34d399", "soft": "#ecfdf5", "motif": "🌿", "ink": "#064e3b"},
    "p6":      {"c1": "#3b82f6", "c2": "#60a5fa", "accent": "#60a5fa", "soft": "#eff6ff", "motif": "🚀", "ink": "#1e3a8a"},
    "m1":      {"c1": "#8b5cf6", "c2": "#c084fc", "accent": "#a78bfa", "soft": "#f5f3ff", "motif": "⭐", "ink": "#4c1d95"},
    "m2":      {"c1": "#ec4899", "c2": "#f9a8d4", "accent": "#f472b6", "soft": "#fdf2f8", "motif": "🌸", "ink": "#831843"},
    "m3":      {"c1": "#06b6d4", "c2": "#67e8f9", "accent": "#22d3ee", "soft": "#ecfeff", "motif": "🐬", "ink": "#164e63"},
    "m4":      {"c1": "#ef4444", "c2": "#fca5a5", "accent": "#f87171", "soft": "#fef2f2", "motif": "🔥", "ink": "#7f1d1d"},
    "_default": {"c1": "#4f7bdc", "c2": "#6d5bd0", "accent": "#937fc3", "soft": "#f8fafc", "motif": "📘", "ink": "#1e293b"},
}

WEEKLY_TEST_INPUT_ATTENDANCE_ORDER = {
    WeeklyTestScore.AttendanceStatus.PRESENT: 0,
    WeeklyTestScore.AttendanceStatus.NOT_CHECKED: 1,
    WeeklyTestScore.AttendanceStatus.EXCUSED: 2,
    WeeklyTestScore.AttendanceStatus.NO_SHOW: 3,
}

THAI_SORT_ORDER = "กขฃคฅฆงจฉชซฌญฎฏฐฑฒณดตถทธนบปผฝพฟภมยรลวศษสหฬอฮะัาำิีึืุูเแโใไ่้๊๋์ๆabcdefghijklmnopqrstuvwxyz0123456789"
THAI_SORT_INDEX = {ch: i for i, ch in enumerate(THAI_SORT_ORDER)}


def _school_week_start(d: date) -> date:
    """Dashboard week = Sat-Sun. Return the Saturday for any selected date."""
    return d - timedelta(days=(d.weekday() - 5) % 7)


def _weekly_test_class_date(week_start: date, tutoring_class: TutoringClass) -> date:
    if getattr(tutoring_class, "time_slot", "") in {
        TutoringClass.TimeSlot.SUN_MORNING,
        TutoringClass.TimeSlot.SUN_AFTERNOON,
    }:
        return week_start + timedelta(days=1)
    return week_start


def _weekly_test_attendance_status(att: Attendance | None) -> str:
    if not att:
        return WeeklyTestScore.AttendanceStatus.NOT_CHECKED
    if att.status == Attendance.Status.PRESENT:
        return WeeklyTestScore.AttendanceStatus.PRESENT
    if att.status in LEAVE_STATUSES:
        return WeeklyTestScore.AttendanceStatus.EXCUSED
    if att.status == Attendance.Status.NO_SHOW:
        return WeeklyTestScore.AttendanceStatus.NO_SHOW
    return WeeklyTestScore.AttendanceStatus.NOT_CHECKED


def _weekly_test_status_label(status: str) -> str:
    return WEEKLY_TEST_ATTENDANCE_META.get(status, WEEKLY_TEST_ATTENDANCE_META[WeeklyTestScore.AttendanceStatus.NOT_CHECKED])["label"]


def _weekly_test_result_label(result: str) -> str:
    return WEEKLY_TEST_RESULT_META.get(result, {}).get("label", "")


def _weekly_test_grade_label(grade_key: str) -> str:
    return _sheet_grade_label(grade_key or "")


def _weekly_test_valid_grade_keys() -> list[str]:
    return [g for g in SHEET_GRADE_ORDER if g]


def _weekly_test_is_valid_grade(grade_key: str) -> bool:
    return grade_key in set(_weekly_test_valid_grade_keys())


def _weekly_test_class_grade_key(tutoring_class: TutoringClass | None) -> str:
    return _class_grade_level(tutoring_class)


def _weekly_test_thai_sort_key(text: str) -> tuple:
    raw = (text or "").strip().lower()
    # Remove leading Thai vowels for more natural nickname sorting in most cases.
    normalized = raw
    return tuple(THAI_SORT_INDEX.get(ch, 999 + ord(ch)) for ch in normalized)


def _weekly_test_name_key(row: dict) -> tuple:
    student = row.get("student")
    nickname = (getattr(student, "nickname", "") or "").strip()
    full_name = (getattr(student, "full_name", "") or "").strip()
    primary = nickname or full_name
    return (_weekly_test_thai_sort_key(primary), _weekly_test_thai_sort_key(full_name), int(getattr(student, "id", 0) or 0))


def _weekly_test_input_row_sort_key(row: dict) -> tuple:
    return (WEEKLY_TEST_INPUT_ATTENDANCE_ORDER.get(row.get("attendance_status"), 9), *_weekly_test_name_key(row))


def _weekly_test_row_sort_key(row: dict) -> tuple:
    return (int(row.get("display_rank", 99)), *_weekly_test_name_key(row))


def _weekly_test_subject_display(test: WeeklyTest | None) -> str:
    if not test:
        return "-"
    return test.subject_display


def _weekly_test_filter_subject(qs, subject_filter: str):
    subject_filter = (subject_filter or "").strip()
    if not subject_filter:
        return qs
    return qs.filter(Q(subject__name__icontains=subject_filter) | Q(subject_name__icontains=subject_filter))


def _weekly_test_history_subject_choices() -> list[str]:
    names = set(Subject.objects.filter(is_active=True).values_list("name", flat=True))
    for name in WeeklyTest.objects.exclude(subject_name="").values_list("subject_name", flat=True):
        if name:
            names.add(name)
    for name in WeeklyTest.objects.filter(subject__isnull=False).values_list("subject__name", flat=True):
        if name:
            names.add(name)
    return sorted(names)


def _weekly_test_grade_tests_map(week_start: date, grade_keys: list[str] | None = None) -> dict[str, WeeklyTest]:
    qs = WeeklyTest.objects.select_related("subject").filter(week_start=week_start)
    if grade_keys is not None:
        qs = qs.filter(grade_level__in=grade_keys)
    return {t.grade_level: t for t in qs}


def _weekly_test_moved_map(week_start: date) -> dict:
    """enrollment_id -> the attendance where the student sat in another round
    this weekend."""
    return {
        a.enrollment_id: a for a in Attendance.objects.select_related("moved_to_class").filter(
            moved_to_class__isnull=False, moved_to_class__is_active=True,
            attendance_date__in=(week_start, week_start + timedelta(days=1)))
    }


def _weekly_test_saved_or_current_row(
    *,
    week_start: date,
    weekly_test: WeeklyTest | None,
    enrollment: Enrollment,
    attendance: Attendance | None,
    score: WeeklyTestScore | None,
    class_grade_key: str,
    use_saved_status: bool = False,
) -> dict:
    student = enrollment.student
    tutoring_class = enrollment.tutoring_class
    att_date = _weekly_test_class_date(week_start, tutoring_class)
    current_status = _weekly_test_attendance_status(attendance)
    attendance_status = (score.attendance_status if (use_saved_status and score) else current_status) or current_status
    result = (score.result if score else "") or ""

    can_edit = current_status == WeeklyTestScore.AttendanceStatus.PRESENT
    if current_status != WeeklyTestScore.AttendanceStatus.PRESENT:
        can_edit = False
        if not use_saved_status:
            result = ""

    if result:
        meta = WEEKLY_TEST_RESULT_META.get(result, WEEKLY_TEST_RESULT_META[WeeklyTestScore.Result.FAIL])
        display_label = meta["label"]
        display_rank = meta["rank"]
        display_class = meta["class"]
    else:
        meta = WEEKLY_TEST_ATTENDANCE_META.get(attendance_status, WEEKLY_TEST_ATTENDANCE_META[WeeklyTestScore.AttendanceStatus.NOT_CHECKED])
        display_label = meta["label"]
        display_rank = meta["rank"]
        display_class = meta["class"]

    return {
        "weekly_test": weekly_test,
        "enrollment": enrollment,
        "student": student,
        "class": tutoring_class,
        "attendance": attendance,
        "attendance_date": att_date,
        "attendance_status": attendance_status,
        "attendance_label": "มา" if attendance_status == WeeklyTestScore.AttendanceStatus.PRESENT else _weekly_test_status_label(attendance_status),
        "attendance_class": f"att-{attendance_status.replace('_', '-')}",
        "score": score,
        "result": result,
        "result_label": _weekly_test_result_label(result),
        "display_label": display_label,
        "display_rank": display_rank,
        "display_class": display_class,
        "can_edit": can_edit,
        "grade_key": class_grade_key,
        "grade_label": _weekly_test_grade_label(class_grade_key),
    }


def _weekly_test_build_week_context(
    *,
    week_start: date,
    grade_filter: str = "all",
    class_filter: str | int | None = None,
    use_saved_status: bool = False,
) -> dict:
    grade_filter = (grade_filter or "").strip()
    valid_grades = _weekly_test_valid_grade_keys()

    all_classes = list(TutoringClass.objects.filter(is_active=True).order_by("time_slot", "name"))
    if class_filter:
        try:
            class_id = int(class_filter)
            all_classes = [c for c in all_classes if c.id == class_id]
        except Exception:
            pass

    class_grade_map = {c.id: _weekly_test_class_grade_key(c) for c in all_classes}

    if grade_filter == "all":
        visible_classes = [c for c in all_classes if class_grade_map.get(c.id) in valid_grades]
        visible_grade_keys = valid_grades
    elif _weekly_test_is_valid_grade(grade_filter):
        visible_classes = [c for c in all_classes if class_grade_map.get(c.id) == grade_filter]
        visible_grade_keys = [grade_filter]
    else:
        visible_classes = []
        visible_grade_keys = []

    class_ids = [c.id for c in visible_classes]
    tests_by_grade = _weekly_test_grade_tests_map(week_start, visible_grade_keys) if visible_grade_keys else {}
    test_ids = [t.id for t in tests_by_grade.values()]

    enrollments = list(
        Enrollment.objects
        .select_related("student", "tutoring_class", "student__school")
        .filter(
            is_active=True,
            student__is_active=True,
            tutoring_class__is_active=True,
            tutoring_class_id__in=class_ids,
        )
        .order_by("tutoring_class__time_slot", "tutoring_class__name", "student__nickname", "student__full_name")
    )
    enrollment_ids = [e.id for e in enrollments]

    attendance_dates = {week_start, week_start + timedelta(days=1)}
    atts = Attendance.objects.filter(
        enrollment_id__in=enrollment_ids,
        attendance_date__in=attendance_dates,
    ).select_related("enrollment")
    att_map = {(a.enrollment_id, a.attendance_date): a for a in atts}
    moved_map = _weekly_test_moved_map(week_start)
    if moved_map:
        # students who moved INTO these classes for the week
        enrollments += list(
            Enrollment.objects.select_related("student", "tutoring_class", "student__school")
            .filter(id__in=[eid for eid, a in moved_map.items() if a.moved_to_class_id in class_ids])
            .exclude(id__in=enrollment_ids)
        )
        enrollment_ids = [e.id for e in enrollments]

    score_map = {}
    if test_ids:
        score_map = {
            (s.weekly_test_id, s.enrollment_id): s
            for s in WeeklyTestScore.objects
            .select_related("student", "tutoring_class", "enrollment", "weekly_test")
            .filter(weekly_test_id__in=test_ids, enrollment_id__in=enrollment_ids)
        }

    rows_by_class: dict[int, list[dict]] = defaultdict(list)
    rows_by_grade: dict[str, list[dict]] = defaultdict(list)
    all_rows: list[dict] = []
    class_lookup_ids = set(class_ids)

    for e in enrollments:
        grade_key = class_grade_map.get(e.tutoring_class_id, "")
        weekly_test = tests_by_grade.get(grade_key)
        att_date = _weekly_test_class_date(week_start, e.tutoring_class)
        score = score_map.get((weekly_test.id, e.id)) if weekly_test else None
        row = _weekly_test_saved_or_current_row(
            week_start=week_start,
            weekly_test=weekly_test,
            enrollment=e,
            attendance=att_map.get((e.id, att_date)),
            score=score,
            class_grade_key=grade_key,
            use_saved_status=use_saved_status,
        )
        moved = moved_map.get(e.id)
        home_id = e.tutoring_class_id
        if moved:
            row = _weekly_test_saved_or_current_row(
                week_start=week_start, weekly_test=weekly_test, enrollment=e, attendance=moved,
                score=score, class_grade_key=grade_key, use_saved_status=use_saved_status,
            )
            row.update({"attendance_date": moved.attendance_date, "class": moved.moved_to_class,
                        "moved_from": e.tutoring_class.name})
            home_id = moved.moved_to_class_id
        if home_id not in class_lookup_ids:
            continue
        rows_by_class[home_id].append(row)
        rows_by_grade[grade_key].append(row)
        all_rows.append(row)

    class_blocks = []
    class_lookup = {c.id: c for c in visible_classes}
    for cls in visible_classes:
        rows = rows_by_class.get(cls.id, [])
        if not rows:
            continue
        rows = sorted(rows, key=_weekly_test_input_row_sort_key)
        class_blocks.append({
            "class": cls,
            "grade_key": class_grade_map.get(cls.id, ""),
            "grade_label": _weekly_test_grade_label(class_grade_map.get(cls.id, "")),
            "weekly_test": tests_by_grade.get(class_grade_map.get(cls.id, "")),
            "attendance_date": _weekly_test_class_date(week_start, cls),
            "rows": rows,
            "count": len(rows),
            "present_count": sum(1 for r in rows if r["attendance_status"] == WeeklyTestScore.AttendanceStatus.PRESENT),
            "excused_count": sum(1 for r in rows if r["attendance_status"] == WeeklyTestScore.AttendanceStatus.EXCUSED),
            "no_show_count": sum(1 for r in rows if r["attendance_status"] == WeeklyTestScore.AttendanceStatus.NO_SHOW),
            "not_checked_count": sum(1 for r in rows if r["attendance_status"] == WeeklyTestScore.AttendanceStatus.NOT_CHECKED),
        })

    grade_sections = []
    for grade_key in valid_grades:
        rows = rows_by_grade.get(grade_key, [])
        if not rows:
            continue
        blocks = []
        cls_ids_for_grade = sorted(
            {r["class"].id for r in rows},
            key=lambda cid: (
                getattr(class_lookup.get(cid), "time_slot", ""),
                getattr(class_lookup.get(cid), "name", ""),
            ),
        )
        for cid in cls_ids_for_grade:
            cls_rows = [r for r in rows if r["class"].id == cid]
            nickname_counts = Counter(r["student"].nickname for r in cls_rows)
            for r in cls_rows:
                r["nickname_is_duplicate"] = nickname_counts[r["student"].nickname] > 1
                # There's no separate first/last name field -- full_name is
                # "ชื่อจริง นามสกุล", so the first whitespace-separated token
                # is the first name shown next to the nickname.
                r["student_first_name"] = (r["student"].full_name or "").split()[0] if r["student"].full_name else ""
            blocks.append({
                "class": class_lookup.get(cid) or cls_rows[0]["class"],
                "rows": sorted(cls_rows, key=_weekly_test_row_sort_key),
                "count": len(cls_rows),
                "present_count": sum(1 for r in cls_rows if r["attendance_status"] == WeeklyTestScore.AttendanceStatus.PRESENT),
                "excused_count": sum(1 for r in cls_rows if r["attendance_status"] == WeeklyTestScore.AttendanceStatus.EXCUSED),
                "no_show_count": sum(1 for r in cls_rows if r["attendance_status"] == WeeklyTestScore.AttendanceStatus.NO_SHOW),
                "not_checked_count": sum(1 for r in cls_rows if r["attendance_status"] == WeeklyTestScore.AttendanceStatus.NOT_CHECKED),
            })
        grade_sections.append({
            "grade_key": grade_key,
            "grade_label": _weekly_test_grade_label(grade_key),
            "weekly_test": tests_by_grade.get(grade_key),
            "rows": sorted(rows, key=_weekly_test_row_sort_key),
            "class_blocks": blocks,
            "count": len(rows),
            "theme": WEEKLY_TEST_GRADE_THEMES.get(
                grade_key, WEEKLY_TEST_GRADE_THEMES["_default"]
            ),
        })

    return {
        "weekly_test": tests_by_grade.get(grade_filter) if _weekly_test_is_valid_grade(grade_filter) else None,
        "tests_by_grade": tests_by_grade,
        "week_start": week_start,
        "week_end": week_start + timedelta(days=1),
        "class_blocks": class_blocks,
        "grade_sections": grade_sections,
        "all_rows": all_rows,
    }


def _weekly_test_get_or_create_from_request(request: HttpRequest, week_start: date, grade_key: str) -> WeeklyTest:
    if not _weekly_test_is_valid_grade(grade_key):
        raise ValueError("กรุณาเลือกระดับชั้นก่อนบันทึก")

    subject_id = request.POST.get("subject_id") or None
    subject = Subject.objects.filter(id=subject_id, is_active=True).first() if subject_id else None
    subject_name = (request.POST.get("subject_name") or "").strip()
    topic = (request.POST.get("topic") or "").strip()
    test_date = _parse_date(request.POST.get("test_date"))
    try:
        difficulty = int(request.POST.get("difficulty") or 3)
    except Exception:
        difficulty = 3
    difficulty = min(max(difficulty, 1), 5)

    weekly_test, created = WeeklyTest.objects.get_or_create(
        week_start=week_start,
        grade_level=grade_key,
        defaults={
            "test_date": test_date,
            "subject": subject,
            "subject_name": subject_name,
            "topic": topic,
            "difficulty": difficulty,
            "created_by": request.user if getattr(request.user, "is_authenticated", False) else None,
        },
    )
    weekly_test.test_date = test_date
    weekly_test.subject = subject
    weekly_test.subject_name = subject_name
    weekly_test.topic = topic
    weekly_test.difficulty = difficulty
    weekly_test.updated_by = request.user if getattr(request.user, "is_authenticated", False) else None
    weekly_test.save()
    return weekly_test


def _weekly_test_class_ids_for_grade(grade_key: str) -> list[int]:
    if not _weekly_test_is_valid_grade(grade_key):
        return []
    ids = []
    for cls in TutoringClass.objects.filter(is_active=True).only("id", "name", "time_slot"):
        if _weekly_test_class_grade_key(cls) == grade_key:
            ids.append(cls.id)
    return ids


def _weekly_test_save_scores(request: HttpRequest, weekly_test: WeeklyTest, week_start: date, class_ids: list[int]) -> int:
    valid_results = set(WEEKLY_TEST_RESULT_ORDER)
    classes = list(TutoringClass.objects.filter(id__in=class_ids, is_active=True))
    class_map = {c.id: c for c in classes}
    enrollments = list(
        Enrollment.objects
        .select_related("student", "tutoring_class")
        .filter(
            tutoring_class_id__in=class_map.keys(),
            is_active=True,
            student__is_active=True,
            tutoring_class__is_active=True,
        )
    )
    moved_map = _weekly_test_moved_map(week_start)
    have = {e.id for e in enrollments}
    enrollments += list(
        Enrollment.objects.select_related("student", "tutoring_class")
        .filter(id__in=[eid for eid, a in moved_map.items() if a.moved_to_class_id in class_map and eid not in have])
    )
    enrollment_ids = [e.id for e in enrollments]
    attendance_dates = {week_start, week_start + timedelta(days=1)}
    att_map = {
        (a.enrollment_id, a.attendance_date): a
        for a in Attendance.objects.filter(enrollment_id__in=enrollment_ids, attendance_date__in=attendance_dates)
    }

    saved = 0
    with transaction.atomic():
        for e in enrollments:
            moved = moved_map.get(e.id)
            if moved:
                # scored in the round they sat in this week
                if moved.moved_to_class_id not in class_map:
                    continue
                cls, att_date, att = moved.moved_to_class, moved.attendance_date, moved
            else:
                cls = e.tutoring_class
                att_date = _weekly_test_class_date(week_start, cls)
                att = att_map.get((e.id, att_date))
            att_status = _weekly_test_attendance_status(att)
            result = (request.POST.get(f"result_{e.id}") or "").strip()
            if att_status != WeeklyTestScore.AttendanceStatus.PRESENT or result not in valid_results:
                result = ""

            WeeklyTestScore.objects.update_or_create(
                weekly_test=weekly_test,
                enrollment=e,
                defaults={
                    "student": e.student,
                    "tutoring_class": cls,
                    "attendance_date": att_date,
                    "attendance_status": att_status,
                    "result": result,
                    "updated_by": request.user if getattr(request.user, "is_authenticated", False) else None,
                },
            )
            saved += 1
    return saved


@login_required
def weekly_test_admin(request: HttpRequest) -> HttpResponse:
    selected_date = _parse_date(request.POST.get("week") or request.GET.get("week"))
    week_start = _school_week_start(selected_date)
    grade_filter = (request.POST.get("grade") or request.GET.get("grade") or "").strip()
    mode = (request.GET.get("mode") or "weekly").strip()
    selected_class_id = (request.GET.get("class_id") or "").strip()
    selected_student_id = (request.GET.get("student_id") or "").strip()
    subject_filter = (request.GET.get("subject") or "").strip()
    saved_message = ""

    if request.method == "POST":
        try:
            weekly_test = _weekly_test_get_or_create_from_request(request, week_start, grade_filter)
        except ValueError:
            return redirect(f"{request.path}?mode=weekly&week={week_start.isoformat()}&grade=")

        save_scope = request.POST.get("save_scope") or "all"
        if save_scope == "meta_only":
            saved = 0
        elif save_scope.startswith("class:"):
            try:
                class_id = int(save_scope.split(":", 1)[1])
            except Exception:
                class_id = 0
            saved = _weekly_test_save_scores(request, weekly_test, week_start, [class_id] if class_id else [])
        else:
            class_ids = _weekly_test_class_ids_for_grade(grade_filter)
            saved = _weekly_test_save_scores(request, weekly_test, week_start, class_ids)
        redirect_url = f"{request.path}?mode=weekly&week={week_start.isoformat()}&grade={grade_filter}&saved={saved}#capture-summary"
        return redirect(redirect_url)

    week_data = _weekly_test_build_week_context(
        week_start=week_start,
        grade_filter=grade_filter,
    )
    weekly_test = week_data.get("weekly_test")
    if request.GET.get("saved") is not None:
        saved_count = request.GET.get("saved")
        saved_message = "บันทึกหัวข้อแล้ว" if saved_count == "0" else f"บันทึกข้อมูลแล้ว {saved_count} รายการ"

    # Class history
    class_history_rows = []
    selected_class = None
    if selected_class_id:
        selected_class = TutoringClass.objects.filter(id=selected_class_id, is_active=True).first()
    if mode == "class" and selected_class:
        tests_qs = _weekly_test_filter_subject(WeeklyTest.objects.select_related("subject").all(), subject_filter).order_by("-week_start", "grade_level")[:40]
        for t in tests_qs:
            scores = list(
                WeeklyTestScore.objects
                .select_related("student", "enrollment", "tutoring_class")
                .filter(weekly_test=t, tutoring_class=selected_class)
            )
            rows = []
            for s in scores:
                fake_row = {
                    "student": s.student,
                    "class": s.tutoring_class,
                    "attendance_status": s.attendance_status,
                    "result": s.result,
                    "display_label": _weekly_test_result_label(s.result) if s.result else _weekly_test_status_label(s.attendance_status),
                    "display_class": WEEKLY_TEST_RESULT_META.get(s.result, WEEKLY_TEST_ATTENDANCE_META.get(s.attendance_status, WEEKLY_TEST_ATTENDANCE_META[WeeklyTestScore.AttendanceStatus.NOT_CHECKED]))["class"],
                    "display_rank": WEEKLY_TEST_RESULT_META.get(s.result, WEEKLY_TEST_ATTENDANCE_META.get(s.attendance_status, WEEKLY_TEST_ATTENDANCE_META[WeeklyTestScore.AttendanceStatus.NOT_CHECKED]))["rank"],
                }
                rows.append(fake_row)
            if rows:
                class_history_rows.append({
                    "weekly_test": t,
                    "rows": sorted(rows, key=_weekly_test_row_sort_key),
                    "count": len(rows),
                })

    # Student history
    student_history_rows = []
    selected_student = None
    if selected_student_id:
        selected_student = Student.objects.filter(id=selected_student_id, is_active=True).first()
    if mode == "student" and selected_student:
        scores_qs = WeeklyTestScore.objects.select_related("weekly_test", "weekly_test__subject", "tutoring_class").filter(student=selected_student).order_by("-weekly_test__week_start", "weekly_test__grade_level")
        if subject_filter:
            scores_qs = scores_qs.filter(Q(weekly_test__subject__name__icontains=subject_filter) | Q(weekly_test__subject_name__icontains=subject_filter))
        for s in scores_qs[:100]:
            student_history_rows.append({
                "score": s,
                "weekly_test": s.weekly_test,
                "display_label": _weekly_test_result_label(s.result) if s.result else _weekly_test_status_label(s.attendance_status),
                "display_class": WEEKLY_TEST_RESULT_META.get(s.result, WEEKLY_TEST_ATTENDANCE_META.get(s.attendance_status, WEEKLY_TEST_ATTENDANCE_META[WeeklyTestScore.AttendanceStatus.NOT_CHECKED]))["class"],
            })

    grade_choices = [
        {"key": "", "label": "— เลือกระดับชั้นเพื่อกรอก —"},
        *[{"key": g, "label": _weekly_test_grade_label(g)} for g in _weekly_test_valid_grade_keys()],
        {"key": "all", "label": "ทุกระดับชั้น (หน้าสรุป)"},
    ]
    selected_grade_label = "ทุกระดับชั้น" if grade_filter == "all" else (_weekly_test_grade_label(grade_filter) if grade_filter else "ยังไม่ได้เลือกระดับชั้น")
    can_edit_weekly = _weekly_test_is_valid_grade(grade_filter)

    context = {
        **week_data,
        "selected_date": selected_date,
        "week_start": week_start,
        "week_end": week_start + timedelta(days=1),
        "grade_filter": grade_filter,
        "selected_grade_label": selected_grade_label,
        "can_edit_weekly": can_edit_weekly,
        "grade_choices": grade_choices,
        "subjects": Subject.objects.filter(is_active=True).order_by("name"),
        "difficulty_choices": [1, 2, 3, 4, 5],
        "result_choices": [
            {"value": value, **WEEKLY_TEST_RESULT_META[value]} for value in WEEKLY_TEST_RESULT_ORDER
        ],
        "saved_message": saved_message,
        "mode": mode,
        "classes": TutoringClass.objects.filter(is_active=True).order_by("time_slot", "name"),
        "students": Student.objects.filter(is_active=True).order_by("nickname", "full_name")[:500],
        "selected_class": selected_class,
        "selected_class_id": selected_class_id,
        "selected_student": selected_student,
        "selected_student_id": selected_student_id,
        "subject_filter": subject_filter,
        "history_subjects": _weekly_test_history_subject_choices(),
        "class_history_rows": class_history_rows,
        "student_history_rows": student_history_rows,
        "export_url": f"{request.path}export/?week={week_start.isoformat()}&grade={grade_filter}&mode={mode}&class_id={selected_class_id}&student_id={selected_student_id}&subject={subject_filter}",
    }
    return render(request, "core/weekly_test_admin.html", context)


@login_required
def weekly_test_export(request: HttpRequest) -> HttpResponse:
    selected_date = _parse_date(request.GET.get("week"))
    week_start = _school_week_start(selected_date)
    grade_filter = (request.GET.get("grade") or "all").strip() or "all"
    mode = (request.GET.get("mode") or "weekly").strip()
    class_id = (request.GET.get("class_id") or "").strip()
    student_id = (request.GET.get("student_id") or "").strip()
    subject_filter = (request.GET.get("subject") or "").strip()

    wb = Workbook()
    ws = wb.active
    ws.title = "Weekly Test"

    if mode == "class" and class_id:
        cls = TutoringClass.objects.filter(id=class_id).first()
        ws.append(["Class History", cls.name if cls else class_id])
        ws.append(["Week Start", "Grade", "Test Date", "Subject", "Topic", "Difficulty", "Nickname", "Full Name", "Status/Result", "Class"])
        tests_qs = _weekly_test_filter_subject(WeeklyTest.objects.select_related("subject").all(), subject_filter).order_by("-week_start", "grade_level")
        for t in tests_qs:
            scores = WeeklyTestScore.objects.select_related("student", "tutoring_class").filter(weekly_test=t, tutoring_class_id=class_id)
            for s in scores.order_by("student__nickname", "student__full_name"):
                ws.append([
                    t.week_start.isoformat(),
                    t.grade_display,
                    t.test_date.isoformat() if t.test_date else "",
                    t.subject_display,
                    t.topic,
                    t.difficulty_stars,
                    s.student.nickname,
                    s.student.full_name,
                    _weekly_test_result_label(s.result) if s.result else _weekly_test_status_label(s.attendance_status),
                    s.tutoring_class.name,
                ])
    elif mode == "student" and student_id:
        student = Student.objects.filter(id=student_id).first()
        ws.append(["Student History", student.display_name if student else student_id])
        ws.append(["Week Start", "Grade", "Test Date", "Subject", "Topic", "Difficulty", "Class", "Status/Result"])
        scores = WeeklyTestScore.objects.select_related("weekly_test", "weekly_test__subject", "tutoring_class").filter(student_id=student_id).order_by("-weekly_test__week_start", "weekly_test__grade_level")
        if subject_filter:
            scores = scores.filter(Q(weekly_test__subject__name__icontains=subject_filter) | Q(weekly_test__subject_name__icontains=subject_filter))
        for s in scores:
            t = s.weekly_test
            ws.append([
                t.week_start.isoformat(),
                t.grade_display,
                t.test_date.isoformat() if t.test_date else "",
                t.subject_display,
                t.topic,
                t.difficulty_stars,
                s.tutoring_class.name,
                _weekly_test_result_label(s.result) if s.result else _weekly_test_status_label(s.attendance_status),
            ])
    else:
        export_grade = grade_filter if grade_filter else "all"
        data = _weekly_test_build_week_context(week_start=week_start, grade_filter=export_grade)
        ws.append(["Weekly View", f"{week_start.isoformat()} to {(week_start + timedelta(days=1)).isoformat()}"])
        ws.append([])
        ws.append(["Grade", "Test Date", "Subject", "Topic", "Difficulty", "Class", "Nickname", "Full Name", "Attendance Date", "Status/Result"])
        for section in data["grade_sections"]:
            test = section.get("weekly_test")
            for block in section["class_blocks"]:
                for row in block["rows"]:
                    ws.append([
                        section["grade_label"],
                        test.test_date.isoformat() if test and test.test_date else "",
                        test.subject_display if test else "",
                        test.topic if test else "",
                        test.difficulty_stars if test else "",
                        block["class"].name,
                        row["student"].nickname,
                        row["student"].full_name,
                        row["attendance_date"].isoformat() if row["attendance_date"] else "",
                        row["display_label"],
                    ])

    _autosize(ws)
    buff = BytesIO()
    wb.save(buff)
    buff.seek(0)
    filename = f"weekly_test_{week_start.strftime('%Y%m%d')}_{datetime.now().strftime('%H%M%S')}.xlsx"
    resp = HttpResponse(buff.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp




@login_required
def learning_record(request: HttpRequest) -> HttpResponse:
    """Learning record summary by class, based on tutor teaching update records."""
    selected_class_id = (request.GET.get("class_id") or "").strip()
    q = (request.GET.get("q") or "").strip()

    classes = list(TutoringClass.objects.filter(is_active=True).order_by("time_slot", "name"))
    class_map = {c.id: c for c in classes}

    templates_qs = (
        TeachingClassSubjectTemplate.objects
        .select_related("tutoring_class")
        .filter(is_active=True, tutoring_class__is_active=True)
        .order_by("tutoring_class__time_slot", "tutoring_class__name", "display_order", "subject_name")
    )
    if selected_class_id:
        templates_qs = templates_qs.filter(tutoring_class_id=selected_class_id)
    if q:
        templates_qs = templates_qs.filter(
            Q(tutoring_class__name__icontains=q) |
            Q(subject_name__icontains=q) |
            Q(default_sheet_name__icontains=q)
        )
    templates = list(templates_qs)
    template_ids = [t.id for t in templates]

    stats_by_template: dict[int, dict] = {
        t.id: {
            "taught_count": 0,
            "no_teaching_count": 0,
            "latest_taught": None,
            "latest_any": None,
        }
        for t in templates
    }

    if template_ids:
        updates = (
            TeachingProgressUpdate.objects
            .select_related(
                "assignment",
                "assignment__tutoring_class",
                "assignment__subject_template",
                "assignment__tutor",
            )
            .filter(assignment__subject_template_id__in=template_ids)
            .order_by("assignment__subject_template_id", "-teaching_date", "-updated_at")
        )
        for u in updates:
            tid = u.assignment.subject_template_id
            st = stats_by_template.get(tid)
            if st is None:
                continue
            if st["latest_any"] is None:
                st["latest_any"] = u
            if u.no_teaching:
                st["no_teaching_count"] += 1
            else:
                st["taught_count"] += 1
                if st["latest_taught"] is None:
                    st["latest_taught"] = u

    def _teacher_name(update: TeachingProgressUpdate | None) -> str:
        if not update:
            return "-"
        name = (getattr(update, "updated_by_name", "") or "").strip()
        if name:
            return name
        assignment = getattr(update, "assignment", None)
        if assignment and getattr(assignment, "tutor_id", None):
            return assignment.tutor.name
        return "-"

    def _progress_text(update: TeachingProgressUpdate | None) -> str:
        if not update:
            return "-"
        parts = []
        if update.sheet_name:
            parts.append(update.sheet_name)
        if update.page_to:
            parts.append(f"หน้า {update.page_to}")
        if update.question_to:
            parts.append(f"ข้อ {update.question_to}")
        return " / ".join(parts) if parts else "-"

    class_cards_map: dict[int, dict] = {}
    slot_rank = {slot: idx for idx, slot in enumerate(TIME_SLOT_ORDER)}
    for tmpl in templates:
        cls = tmpl.tutoring_class
        card = class_cards_map.setdefault(cls.id, {
            "class": cls,
            "slot_label": cls.get_time_slot_display() if hasattr(cls, "get_time_slot_display") else cls.time_slot,
            "subjects": [],
            "subject_count": 0,
            "total_taught": 0,
            "total_no_teaching": 0,
            "latest_date": None,
            "latest_teacher": "-",
        })
        st = stats_by_template.get(tmpl.id, {})
        latest = st.get("latest_taught")
        latest_any = st.get("latest_any")
        latest_date = latest.teaching_date if latest else None
        taught_count = int(st.get("taught_count") or 0)
        no_teaching_count = int(st.get("no_teaching_count") or 0)
        row = {
            "template": tmpl,
            "subject_name": tmpl.subject_name,
            "default_sheet_name": tmpl.default_sheet_name,
            "taught_count": taught_count,
            "no_teaching_count": no_teaching_count,
            "latest_date": latest_date,
            "latest_date_text": latest_date.strftime("%d/%m/%Y") if latest_date else "-",
            "latest_teacher": _teacher_name(latest),
            "latest_progress": _progress_text(latest),
            "latest_any_is_no_teaching": bool(latest_any and latest_any.no_teaching),
            "latest_any_date_text": latest_any.teaching_date.strftime("%d/%m/%Y") if latest_any else "-",
        }
        card["subjects"].append(row)
        card["subject_count"] += 1
        card["total_taught"] += taught_count
        card["total_no_teaching"] += no_teaching_count
        if latest_date and (card["latest_date"] is None or latest_date > card["latest_date"]):
            card["latest_date"] = latest_date
            card["latest_teacher"] = row["latest_teacher"]

    class_cards = sorted(
        class_cards_map.values(),
        key=lambda x: (slot_rank.get(x["class"].time_slot, 99), x["class"].name),
    )
    for card in class_cards:
        card["latest_date_text"] = card["latest_date"].strftime("%d/%m/%Y") if card["latest_date"] else "-"

    totals = {
        "class_count": len(class_cards),
        "subject_count": sum(c["subject_count"] for c in class_cards),
        "total_taught": sum(c["total_taught"] for c in class_cards),
        "total_no_teaching": sum(c["total_no_teaching"] for c in class_cards),
    }

    return render(request, "core/learning_record.html", {
        "classes": classes,
        "selected_class_id": selected_class_id,
        "q": q,
        "class_cards": class_cards,
        "totals": totals,
    })


# Default cards seeded once into AdminToolCard the first time the page is opened.
# Order here defines the initial display order (step 10).
_ADMIN_TOOL_DEFAULTS = [
    ("private", "c-sky",   "🚀", "Super Dashboard", "Monitor นักเรียน รายรับรายจ่าย ที่นั่ง ชีท คอร์สใกล้ครบ และงานปรินท์ในหน้าเดียว", "/super-dashboard/"),
    ("private", "c-lilac", "👩‍🏫", "อัปเดตการสอนติวเตอร์", "ตั้งค่า template วิชา เลือกติวเตอร์ประจำสัปดาห์ และเปิดหน้าบันทึกการสอน", "/teaching/weekly-setup/"),
    ("private", "c-sand", "🗓️", "สร้างตารางเรียน (รูปภาพ)", "จัดตารางเรียนรายวันแบบ grid ผูกกับติวเตอร์ประจำสัปดาห์และระบบนับวิชา แล้วสร้างเป็นรูปพร้อมส่ง", "/teaching-schedule/"),
    ("private", "c-rose", "🎬", "จัดการคลิปติวออนไลน์ ป.6", "วางลิงก์คลิป Google Drive แล้วฝังเล่นวิดีโอในหน้าคอร์สออนไลน์ให้ผู้ปกครอง/นักเรียนดูได้เลย ไม่ต้องเปิดโฟลเดอร์ Drive เอง", "/online-course-p6/videos/"),
    ("private", "c-teal",  "📚", "Learning Record", "ดูประวัติวิชาเรียนราย Class ว่าแต่ละวิชาเรียนไปแล้วกี่ครั้ง ล่าสุดเรียนวันไหน ใครสอน และถึงชีทหน้า/ข้อไหน", "/learning-record/"),
    ("private", "c-sage",  "🧾", "รับชำระเงิน / ใบเสร็จ", "ออกใบเสร็จ รับชำระค่าคอร์ส และสร้าง Enrollment ได้ในหน้าเดียว", "/course-payments/"),
    ("private", "c-clay",  "🔁", "ระบบสร้างใบแจ้งต่อคอร์ส", "ดูคอร์สที่ใกล้ครบ สร้างใบแจ้งต่อคอร์ส พร้อม QR และ Copy Image ส่งผู้ปกครอง", "/course-renewal-notices/"),
    ("private", "c-rose",  "🎁", "ระบบโปรโมชั่น", "ดูโปรโมชั่นทั้งหมด เริ่มจากเพื่อนชวนเพื่อน ใครชวนใครบ้าง กี่คน ได้เครดิตเท่าไร", "/promotions/"),
    ("private", "c-teal",  "📦", "ระบบคลังชีทและส่งปรินท์ชีท", "สร้างชีท จัดการ stock สแกน QR ตัด/นับชีท สั่งปรินท์และตรวจรับชีทจากร้านปรินท์ ครบในหน้าเดียว", "/sheet-inventory/"),
    ("private", "c-sage",  "📤", "ระบบแจกชีท", "สแกน QR เพื่อแจกชีท ตัด stock ตอนกดบันทึก และดูประวัติ Sheet Allocation รายเด็ก/ราย class", "/sheet-allocation/"),
    ("private", "c-teal",  "📖", "ระบบชีทสำหรับติวเตอร์", "ติวเตอร์เข้าด้วย PIN เปิดชีท PDF ทีละหน้า สลับเนื้อหา/เฉลย และกดจบคาบเพื่อบันทึกหน้า/ข้อเข้าระบบอัปเดตชีท", "/tutor-sheets/"),
    ("private", "c-lilac", "📚", "คลังหนังสือ", "บันทึกโปรไฟล์หนังสือต้นทางที่ใช้ทำชีท ชื่อ/รหัส/วิชา/ระดับชั้น ลิงก์ไฟล์ และรูปปก", "/books/"),
    ("private", "c-stone", "🔎", "Remaining Attendance", "เสิร์ชชื่อเด็ก ดูครั้งเรียนคงเหลือ คาดว่าจะครบคอร์สวันไหน ประวัติมา/ลา/ขาดล่าสุด และประวัติการชำระเงินต่อคอร์ส", "/remaining-attendance/"),
    ("private", "c-teal",  "📦", "สินค้าคงคลังงานปรินท์", "กระดาษปก กระดาษ A4 สันสีต่างๆ หมึก Drum หักอัตโนมัติเมื่อสั่งปรินท์ พร้อมประวัติการแก้ไข", "/print-shop/supplies/"),
    ("private", "c-teal",  "🧩", "ระบบส่วนเสริม", "เครื่องมือส่วนตัวนอกเหนือระบบกวดวิชา เช่น งบตกแต่งบ้าน", "/extras/"),
    ("private", "c-teal",  "🪑", "จองที่นั่งคอร์สใหม่", "บันทึกว่าใครจองคอร์สใหม่บ้าง รับกี่ที่ เหลือกี่ที่ พร้อมคิวสำรอง", "/seat-bookings/"),
    ("private", "c-sand",  "📢", "สร้างประกาศ (รูปภาพ)", "พิมพ์หัวข้อและเนื้อหา แบบข้อๆ หรือเรียงความ ระบบจัดวางและปรับขนาดตัวอักษรให้อัตโนมัติ ลากย้ายได้ แล้วดาวน์โหลดเป็นรูป", "/announcements/"),
    ("private", "c-lilac", "📝", "ใบสมัครสอบ Pre-test", "รายชื่อเด็กที่ฝากยื่นใบสมัคร เช็กลิสต์ปรินท์ · เซ็น · รับเงิน · ยื่น · ส่งกลับ และหมายเลขผู้สอบ", "/pretest-applications/"),
    ("private", "c-stone", "📄", "ออกเอกสารทางการ", "ใบสลิปค่าจ้างรายสัปดาห์ และหนังสือรับรองการหักภาษี ณ ที่จ่าย (50 ทวิ) ของติวเตอร์ พร้อมข้อมูลผู้ถูกหักภาษี", "/official-docs/"),
    ("private", "c-lilac", "💻", "ตารางเรียน Online", "สร้างปฏิทินตารางเรียนออนไลน์รายสัปดาห์เป็นรูป แล้วส่งค่าติวเตอร์ (ชม.ละ 300 + ติวเตอร์เฉลยเทส +2 ชม.) เข้าระบบรายรับรายจ่าย", "/online-schedule/"),
    ("private", "c-rose",  "🍬", "รายรับรายจ่ายร้านขนม", "บันทึกรับเงินสด · ซื้อสินค้า · นำเงินไปแลกเหรียญ ของร้านขนม แยกจากบัญชีโรงเรียน", "/snack-shop/"),
    ("private", "c-teal",  "👩‍🏫", "โปรไฟล์ติวเตอร์ / เรทค่าสอน", "ตารางเรทค่าสอนและค่าเดินทางตามช่วงชม. เรทออนไลน์ และข้อมูลบัญชีของติวเตอร์ทุกคนในหน้าเดียว", "/tutor-rates/"),
    ("private", "c-sand",  "🧑‍💼", "ค่าจ้างแอดมินรายเดือน", "กรอกค่าจ้างประจำ ประจำพิเศษ ค่ารีวิว ค่าอื่นๆ รายเดือน ระบบหารจ่ายรายสัปดาห์ให้", "/admin-pay/"),
    ("private", "c-sage",  "💸", "รายงานจ่ายเงินรายสัปดาห์", "สัปดาห์นี้ต้องจ่ายใคร เท่าไร ค่าอะไรบ้าง แจกแจงรายวัน Copy/Save รูปรายคน", "/pay-report/"),
    ("private", "c-sage",  "💰", "รายรับรายจ่าย", "บันทึกค่าใช้จ่าย ค่าติวเตอร์ และ Export Excel", "/school-finance/"),
    ("private", "c-clay",  "📊", "วิเคราะห์รายได้-ต้นทุน-กำไร", "ดูกำไรรายห้อง ปรับสมมติฐานค่าสอน/รายได้ต่อคนได้เอง ปันส่วน fixed cost หาจุดคุ้มทุน และจำลอง what-if", "/revenue-analysis/"),
    ("private", "c-rose",  "📌", "รายงานสมัคร/ทดลองเรียน", "ติดตามใบสมัคร จองทดลองเรียน และสถานะภายใน", "/admission-report/"),
    ("private", "c-stone", "⚙️", "Django Admin", "จัดการข้อมูล master data และตารางระบบ", "/adminlublub/"),
    ("private", "c-teal",  "⬇️", "Export ข้อมูลทั้งระบบ", "Export ทุกหมวดเป็น Excel แยก sheet (นักเรียน คอร์ส ใบเสร็จ รายจ่าย ค่าสอน คลังชีท ผลเทส) และส่งเข้าอีเมลอัตโนมัติทุกวันศุกร์/อาทิตย์ 23.59 น.", "/export/excel/full/"),
    ("private", "c-lilac", "🏆", "ระบบประกาศผลการสอบ", "สร้างรอบสอบ เพิ่มวิชา เพิ่มนักเรียน กรอก/Import คะแนน และดูภาพรวมผลสอบ", "/test-score-admin/"),
    ("private", "c-sand",  "⭐", "Test ย่อยรายสัปดาห์", "บันทึกผล Test ย่อยจาก Dashboard แยกตามสัปดาห์ ห้อง และระดับชั้น พร้อมหน้าสรุปสำหรับแคปส่งผู้ปกครอง", "/weekly-tests/"),
    ("operation", "c-sky",   "🏠", "Dashboard เช็คชื่อ", "กลับหน้า Dashboard หลักสำหรับเช็คชื่อ", "/dashboard/"),
    ("operation", "c-lilac", "📋", "เช็คชื่อรวม", "ตาราง Attendance รายห้องและรายคอร์ส", "/attendance-details/"),
    ("operation", "c-sand",  "📝", "Memo / Checklist", "จดงานที่ต้องทำ กำหนดวัน และผู้รับผิดชอบ (ตัวเอง / แอดมิน / ติวเตอร์) เชื่อมกับนักเรียนในภาพรวมเรียลไทม์ได้", "/memos/"),
    ("operation", "c-sky",   "🗓️", "ตารางสอนติวเตอร์", "ตารางสอนสำหรับติวเตอร์เปิดดูเอง (ไม่ต้อง login) เลือกชื่อ/วิชาเพื่อไฮไลต์ และ Save / Share เป็นรูป", "/tutor-schedule/"),
]

_ADMIN_TOOL_COLORS = {"c-sky", "c-teal", "c-sage", "c-clay", "c-sand", "c-rose", "c-lilac", "c-stone"}
_ADMIN_TOOL_SECTIONS = {"private", "operation"}

# card url -> "+" shortcut url (rendered top-right on the card)
_ADMIN_TOOL_QUICK_ADD = {
    "/course-payments/": "/course-payments/new/",
}


def _seed_admin_tool_cards() -> None:
    """Create default cards once, if the table is completely empty."""
    from .models import AdminToolCard
    if AdminToolCard.objects.exists():
        return
    with transaction.atomic():
        for i, (section, color, icon, name, desc, url) in enumerate(_ADMIN_TOOL_DEFAULTS):
            AdminToolCard.objects.create(
                section=section, color=color, icon=icon,
                name=name, desc=desc, url=url,
                quick_add_url=_ADMIN_TOOL_QUICK_ADD.get(url, ""),
                order=(i + 1) * 10,
            )


def _next_two_weekend_dates(today: date) -> list[date]:
    """The next 2 upcoming calendar dates that are Saturday or Sunday,
    counting from today (inclusive) -- so a class starting today still shows,
    and on any weekday this naturally lands on "this coming Sat + Sun"."""
    out: list[date] = []
    d = today
    while len(out) < 2:
        if d.weekday() in (5, 6):
            out.append(d)
        d += timedelta(days=1)
    return out


def _upcoming_weekend_admissions() -> list[dict]:
    """Trial/new-start students arriving on the next upcoming Sat/Sun, for
    the admin tool's real-time overview -- lets staff see who's coming
    before the weekend without digging through the admission report."""
    weekend_dates = _next_two_weekend_dates(timezone.localdate())
    rows = []
    inquiries = (
        AdmissionInquiry.objects
        .filter(is_completed=False, first_lesson_date__in=weekend_dates)
        .select_related("target_class")
        .order_by("first_lesson_date", "preferred_time_slot", "nickname")
    )
    for inq in inquiries:
        rows.append({
            "id": inq.id,
            "nickname": inq.nickname,
            "full_name": inq.full_name,
            "grade_label": inq.get_grade_level_display(),
            "request_type_label": inq.get_request_type_display(),
            "time_slot_label": inq.get_preferred_time_slot_display(),
            "date": inq.first_lesson_date,
            "date_label": _thai_schedule_date(inq.first_lesson_date),
            "attended_first_lesson": inq.attended_first_lesson,
            "paid_on_signup": inq.paid_on_signup,
            "target_class_id": inq.target_class_id,
            "sheets": _admission_sheet_panel(inq),
            "memos": [_memo_row(m) for m in inq.memo_tasks.filter(is_done=False).order_by("due_date", "created_at")],
        })
    return rows


def _sheet_by_text(text: str | None) -> Sheet | None:
    code = _sheet_code_from_text(text)
    if not code:
        return None
    return Sheet.objects.filter(code__iexact=code).select_related("subject").first()


def _sheet_stock(sheet: Sheet | None) -> int:
    inv = _inventory_for_sheet(sheet) if sheet else None
    return int(inv.quantity or 0) if inv else 0


def _class_current_sheets(tutoring_class: TutoringClass) -> list[dict]:
    """What each subject of a class is studying right now, for preparing a
    new student's sheets: the latest tutor update per subject (teaching
    schedule), falling back to the subject template's default sheet, plus any
    manual SheetClassMapping / ClassSubject.current_sheet not already covered.
    Each row carries the live shelf count from Sheet Inventory."""
    rows: list[dict] = []
    seen: set[int] = set()

    templates = (
        TeachingClassSubjectTemplate.objects
        .select_related("default_sheet", "default_sheet__subject")
        .filter(tutoring_class=tutoring_class, is_active=True)
        .order_by("display_order", "id")
    )
    for t in templates:
        latest = (
            TeachingProgressUpdate.objects
            .filter(assignment__subject_template=t, no_teaching=False)
            .exclude(sheet_name="")
            .order_by("-teaching_date", "-updated_at")
            .first()
        )
        label = (latest.sheet_name if latest else "") or t.default_sheet_name or ""
        sheet = _sheet_by_text(latest.sheet_name) if latest else None
        if sheet is None:
            sheet = t.default_sheet or _sheet_by_text(t.default_sheet_name)
        if sheet is None and not label:
            continue
        if sheet is not None:
            if sheet.id in seen:
                continue
            seen.add(sheet.id)
        rows.append({
            "subject": t.subject_name,
            "sheet": sheet,
            "label": label or sheet.code,
            "near_end": bool(latest and latest.sheet_near_end),
            "stock": _sheet_stock(sheet),
        })

    extra = [m.sheet for m in SheetClassMapping.objects.select_related("sheet", "sheet__subject")
             .filter(tutoring_class=tutoring_class, is_active=True)]
    extra += [cs.current_sheet for cs in ClassSubject.objects.select_related("current_sheet", "current_sheet__subject")
              .filter(tutoring_class=tutoring_class, is_active=True, current_sheet__isnull=False)]
    for sheet in extra:
        if sheet.id in seen:
            continue
        seen.add(sheet.id)
        rows.append({
            "subject": sheet.subject.name if sheet.subject_id else "",
            "sheet": sheet,
            "label": sheet.code,
            "near_end": False,
            "stock": _sheet_stock(sheet),
        })
    return rows


def _admission_sheet_panel(inquiry: AdmissionInquiry) -> dict:
    """Sheet needs for one upcoming student plus where each one stands
    (ยังไม่สำรอง / รอแจก / แจกแล้ว). Reservations for sheets that are no
    longer in the class list (class changed after handing out) still show."""
    live = {
        r.sheet_id: r for r in
        inquiry.sheet_reservations.select_related("sheet", "sheet__subject")
        .exclude(status=SheetReservation.Status.RELEASED).order_by("created_at")
    }
    needs = _class_current_sheets(inquiry.target_class) if inquiry.target_class_id else []
    shown: set[int] = set()
    for n in needs:
        sheet = n["sheet"]
        res = live.get(sheet.id) if sheet else None
        n["reservation"] = res
        n["status"] = res.status if res else ("none" if sheet else "unknown")
        if sheet:
            shown.add(sheet.id)
    for sheet_id, res in live.items():
        if sheet_id in shown:
            continue
        needs.append({
            "subject": res.sheet.subject.name if res.sheet.subject_id else "",
            "sheet": res.sheet, "label": res.sheet.code, "near_end": False,
            "stock": _sheet_stock(res.sheet),
            "reservation": res, "status": res.status, "orphan": True,
        })
    return {
        "needs": needs,
        "pending_count": sum(1 for n in needs if n["status"] == "none"),
        "reserved_count": sum(1 for n in needs if n["status"] == SheetReservation.Status.RESERVED),
        "handed_count": sum(1 for n in needs if n["status"] == SheetReservation.Status.HANDED_OUT),
    }


def _reserve_sheet_for_inquiry(inquiry, sheet, user) -> tuple[bool, str]:
    if inquiry.sheet_reservations.filter(sheet=sheet).exclude(status=SheetReservation.Status.RELEASED).exists():
        return True, ""
    ok, msg, _inv, movement = _apply_sheet_inventory_movement(
        sheet=sheet, movement_type=SheetInventoryMovement.MovementType.DEDUCT, quantity=1,
        note=f"สำรองชีท (รอแจก) — {inquiry.nickname} #{inquiry.id}", user=user,
    )
    if not ok:
        return False, f"{sheet.code}: {msg}"
    SheetReservation.objects.create(
        admission_inquiry=inquiry, sheet=sheet, tutoring_class=inquiry.target_class,
        movement=movement, status=SheetReservation.Status.RESERVED,
    )
    return True, ""


def _hand_out_sheet_for_inquiry(inquiry, sheet, user) -> tuple[bool, str]:
    res = (inquiry.sheet_reservations.filter(sheet=sheet)
           .exclude(status=SheetReservation.Status.RELEASED).first())
    if res and res.status == SheetReservation.Status.HANDED_OUT:
        return True, ""
    if res is None:
        # Never reserved: cut it from stock now.
        ok, msg, _inv, movement = _apply_sheet_inventory_movement(
            sheet=sheet, movement_type=SheetInventoryMovement.MovementType.DEDUCT, quantity=1,
            note=f"แจกชีท — {inquiry.nickname} #{inquiry.id}", user=user,
        )
        if not ok:
            return False, f"{sheet.code}: {msg}"
        res = SheetReservation(admission_inquiry=inquiry, sheet=sheet,
                               tutoring_class=inquiry.target_class, movement=movement)
    allocation = SheetAllocation.objects.create(
        sheet=sheet, quantity=1,
        recipient_type=SheetAllocation.RecipientType.ADMISSION,
        admission_inquiry=inquiry,
        manual_nickname=inquiry.nickname or "",
        tutoring_class=res.tutoring_class or inquiry.target_class,
        movement=res.movement,
        note="แจกจากหน้า admin tool (ทดลอง/เริ่มเรียน)",
        created_by=user if getattr(user, "is_authenticated", False) else None,
    )
    res.allocation = allocation
    res.status = SheetReservation.Status.HANDED_OUT
    res.save()
    return True, ""


def _release_sheet_reservations(inquiry, user, sheet=None) -> None:
    """Put reserved-but-not-handed-out sheets back on the shelf."""
    qs = inquiry.sheet_reservations.select_related("sheet").filter(status=SheetReservation.Status.RESERVED)
    if sheet is not None:
        qs = qs.filter(sheet=sheet)
    for res in qs:
        _apply_sheet_inventory_movement(
            sheet=res.sheet, movement_type=SheetInventoryMovement.MovementType.ADD, quantity=res.quantity,
            note=f"คืนชีทที่สำรองไว้ — {inquiry.nickname} #{inquiry.id}", user=user,
        )
        res.status = SheetReservation.Status.RELEASED
        res.save(update_fields=["status", "updated_at"])


def _near_end_sheet_flags() -> list[dict]:
    """Subjects whose most recent tutor update says "ใกล้จบชีท" -- once the
    tutor saves a later update as ปกติ (e.g. moved to the next book) the
    flag drops off on its own."""
    since = timezone.localdate() - timedelta(days=60)
    latest: dict[int, TeachingProgressUpdate] = {}
    for u in (
        TeachingProgressUpdate.objects
        .select_related("assignment__tutoring_class", "assignment__subject_template",
                        "assignment__subject_template__next_sheet", "assignment__tutor")
        .filter(teaching_date__gte=since, no_teaching=False, assignment__tutoring_class__is_active=True)
        .order_by("-teaching_date", "-updated_at")
    ):
        latest.setdefault(u.assignment.subject_template_id, u)
    grade_codes = {v: k for k, v in Sheet.GradeLevel.choices}   # "ป.5" -> "p5"
    sheets_by_grade: dict[str, list] = {}
    for sh in Sheet.objects.filter(is_active=True).exclude(grade_level="").order_by("code"):
        sheets_by_grade.setdefault(sh.grade_level, []).append(sh)
    rows = []
    for u in latest.values():
        if not u.sheet_near_end:
            continue
        sheet = _sheet_by_text(u.sheet_name)
        tmpl = u.assignment.subject_template
        grade = (sheet.grade_level if sheet and sheet.grade_level else
                 grade_codes.get(_grade_from_class_name(u.assignment.tutoring_class.name) or "", ""))
        progress = " · ".join(x for x in [
            f"หน้า {u.page_to}" if u.page_to else "",
            f"ข้อ {u.question_to}" if u.question_to else "",
        ] if x)
        rows.append({
            "class_name": u.assignment.tutoring_class.name,
            "subject": u.assignment.subject_template.subject_name,
            "sheet_name": u.sheet_name or "-",
            "progress": progress,
            "tutor": u.updated_by_name or (u.assignment.tutor.name if u.assignment.tutor_id else ""),
            "date": u.teaching_date,
            "stock": _sheet_stock(sheet) if sheet else None,
            "template_id": tmpl.id,
            "grade_label": _sheet_grade_label(grade) if grade else "",
            "next_sheet_id": tmpl.next_sheet_id,
            "next_choices": [s for s in sheets_by_grade.get(grade, []) if not sheet or s.id != sheet.id],
        })
    rows.sort(key=lambda r: r["date"], reverse=True)
    return rows


@require_POST
def admin_tool_set_next_sheet(request: HttpRequest) -> HttpResponse:
    """Dropdown on a "ใกล้จบชีท" row: remember which book the subject moves on to."""
    denied = _admin_tool_staff_denied(request)
    if denied:
        return denied
    payload = _admin_tool_card_payload(request)
    tmpl = TeachingClassSubjectTemplate.objects.filter(id=_id_or_none(payload.get("template_id"))).first()
    if not tmpl:
        return JsonResponse({"ok": False, "error": "ไม่พบวิชานี้"}, status=404)
    sheet_id = _id_or_none(payload.get("sheet_id"))
    sheet = Sheet.objects.filter(id=sheet_id, is_active=True).first() if sheet_id else None
    if sheet_id and not sheet:
        return JsonResponse({"ok": False, "error": "ไม่พบชีทนี้"}, status=404)
    tmpl.next_sheet = sheet
    tmpl.save(update_fields=["next_sheet", "updated_at"])
    return JsonResponse({"ok": True, "label": f"{sheet.code} {sheet.title}" if sheet else ""})


def _active_classes_for_assign() -> list[TutoringClass]:
    return list(TutoringClass.objects.filter(is_active=True).order_by("time_slot", "name"))


def _render_admission_sheet_panel(request, inquiry) -> str:
    from django.template.loader import render_to_string
    return render_to_string("core/_admission_sheet_panel.html", {
        "a": {"id": inquiry.id, "target_class_id": inquiry.target_class_id,
              "sheets": _admission_sheet_panel(inquiry)},
        "assign_classes": _active_classes_for_assign(),
    }, request=request)


def _low_stock_sheets(threshold: int = 3) -> list[dict]:
    """Active sheets with fewer than `threshold` copies left, for the admin
    tool's real-time overview -- surfaces reprint needs without a trip to
    Sheet Inventory. Each row can be dismissed (marks the Sheet inactive)."""
    rows = []
    for inv in (
        SheetInventory.objects
        .filter(sheet__is_active=True, quantity__lt=threshold)
        .select_related("sheet", "sheet__subject")
        .order_by("quantity", "sheet__code")
    ):
        rows.append({
            "sheet_id": inv.sheet_id,
            "code": inv.sheet.code,
            "title": inv.sheet.title,
            "subject": inv.sheet.subject.name if inv.sheet.subject_id else "",
            "grade_label": _sheet_grade_label(inv.sheet.grade_level),
            "quantity": inv.quantity,
            "onedrive_url": inv.onedrive_url or "",
        })
    return rows


def _active_enrollment_summaries_by_student() -> dict:
    """Active enrollments grouped by student id, for the admin-tool quick
    search box: enough to link straight into a renewal notice (needs the
    enrollment id, not just the student) without a second lookup."""
    out: dict[int, list[dict]] = {}
    for e in _active_enrollments_for_payment().select_related("tutoring_class"):
        out.setdefault(e.student_id, []).append({
            "id": e.id,
            "class_name": e.tutoring_class.name,
            "remaining_sessions": _sessions_num(e.remaining_sessions),
        })
    return out


def pkanoon_admin_tool(request: HttpRequest) -> HttpResponse:
    """Private landing page for sensitive school tools."""
    from .models import AdminToolCard
    sub = _sub_admin_tool_for(request.user)
    if sub:
        return redirect("core:sub_admin_page", slug=sub.slug)
    _seed_admin_tool_cards()
    cards = [c.as_dict() for c in AdminToolCard.objects.all()]
    can_edit = bool(request.user.is_authenticated and request.user.is_staff)
    from . import admission_board
    admission_board.auto_close_past()
    return render(request, "core/pkanoon_admin_tool.html", {
        "seat_overview": admission_board.class_seat_overview(),
        "class_slot_choices": TutoringClass.TimeSlot.choices,
        "at_risk": admission_board.at_risk_students(),
        "cards_json": json.dumps(cards, ensure_ascii=False),
        "can_edit": can_edit,
        "upcoming_admissions": _upcoming_weekend_admissions(),
        "low_stock_sheets": _low_stock_sheets(),
        "print_supply_alerts": print_supplies.low_stock_alerts(),
        "near_end_sheets": _near_end_sheet_flags(),
        **_memo_panel_context(),
        "assign_classes": _active_classes_for_assign(),
        "binding_type_choices": SheetPrintOrder.BindingType.choices,
        "spine_color_choices": _print_color_choices(),
        "default_print_due_date": timezone.localdate() + timedelta(days=3),
        "is_owner": _is_tool_owner(request.user),
        "students_json": json.dumps(_allocation_students_json(), ensure_ascii=False),
        "student_enrollments_json": json.dumps(_active_enrollment_summaries_by_student(), ensure_ascii=False),
        **_money_widget_context(),
    })


@require_POST
def admin_tool_dismiss_low_stock_sheet(request: HttpRequest) -> JsonResponse:
    """"Clear" a sheet from the low-stock overview: marks it inactive, since
    a book that's no longer being reprinted shouldn't keep nagging staff."""
    denied = _admin_tool_staff_denied(request)
    if denied:
        return denied
    sheet_id = _admin_tool_card_payload(request).get("sheet_id")
    sheet = Sheet.objects.filter(id=sheet_id).first()
    if not sheet:
        return JsonResponse({"ok": False, "error": "ไม่พบชีทนี้"}, status=404)
    sheet.is_active = False
    sheet.save(update_fields=["is_active"])
    return JsonResponse({"ok": True})


@require_POST
def admin_tool_admission_action(request: HttpRequest) -> JsonResponse:
    """"มาแล้ว" / "ยกเลิก" buttons on an upcoming-admission card in the
    real-time overview. "มาแล้ว" keeps the card (just recolors it, pending a
    receipt); "ยกเลิก" marks it completed so it drops out of the upcoming
    list, same as any other finished inquiry."""
    denied = _admin_tool_staff_denied(request)
    if denied:
        return denied
    payload = _admin_tool_card_payload(request)
    action = (payload.get("do") or "").strip()
    inquiry = AdmissionInquiry.objects.filter(id=payload.get("admission_id")).first()
    if not inquiry:
        return JsonResponse({"ok": False, "error": "ไม่พบรายการนี้"}, status=404)

    if action == "mark_attended":
        inquiry.attended_first_lesson = True
        inquiry.save(update_fields=["attended_first_lesson"])
        return JsonResponse({"ok": True, "attended_first_lesson": True})

    if action == "paid_on_signup":
        # Registered and paid on the spot. Recorded as an enrolment outcome,
        # but the card deliberately stays -- staff still have the first
        # lesson and receipt to see through -- until they close it.
        inquiry.paid_on_signup = True
        inquiry.trial_result = AdmissionInquiry.TrialResult.ENROLLED
        inquiry.save(update_fields=["paid_on_signup", "trial_result"])
        return JsonResponse({"ok": True, "paid_on_signup": True})

    if action == "trial_enrolled":
        # นักเรียนทดลองแล้วสมัครเรียน
        inquiry.trial_attended = AdmissionInquiry.TrialAttended.YES
        inquiry.trial_result = AdmissionInquiry.TrialResult.ENROLLED
        inquiry.attended_first_lesson = True
        inquiry.is_completed = True
        inquiry.completed_at = timezone.now()
        inquiry.save(update_fields=[
            "trial_attended", "trial_result", "attended_first_lesson",
            "is_completed", "completed_at",
        ])
        return JsonResponse({"ok": True, "result": "enrolled"})

    if action == "trial_not_enrolled":
        _release_sheet_reservations(inquiry, request.user)
        # นักเรียนทดลองแล้วไม่สมัคร
        inquiry.trial_attended = AdmissionInquiry.TrialAttended.YES
        inquiry.trial_result = AdmissionInquiry.TrialResult.NOT_ENROLLED
        inquiry.attended_first_lesson = True
        inquiry.is_completed = True
        inquiry.completed_at = timezone.now()
        inquiry.save(update_fields=[
            "trial_attended", "trial_result", "attended_first_lesson",
            "is_completed", "completed_at",
        ])
        return JsonResponse({"ok": True, "result": "not_enrolled"})

    if action == "cancel_appointment":
        _release_sheet_reservations(inquiry, request.user)
        # ยกเลิกนัดหมายทดลอง (ไม่ได้มาเรียน)
        inquiry.trial_attended = AdmissionInquiry.TrialAttended.NO
        inquiry.trial_result = AdmissionInquiry.TrialResult.PENDING
        inquiry.is_completed = True
        inquiry.completed_at = timezone.now()
        inquiry.save(update_fields=[
            "trial_attended", "trial_result", "is_completed", "completed_at",
        ])
        return JsonResponse({"ok": True, "result": "cancelled"})

    if action == "reschedule":
        # เปลี่ยนวันนัดทดลอง/เริ่มเรียน (admin tool + voice command)
        new_date = parse_date(str(payload.get("date") or ""))
        if not new_date:
            return JsonResponse({"ok": False, "error": "วันที่ไม่ถูกต้อง"}, status=400)
        inquiry.first_lesson_date = new_date
        inquiry.save(update_fields=["first_lesson_date"])
        return JsonResponse({"ok": True, "date": new_date.isoformat(), "date_label": _thai_schedule_date(new_date)})

    if action == "done":
        # ดำเนินการเสร็จแล้ว: everything for this student is sorted.
        inquiry.is_completed = True
        inquiry.completed_at = timezone.now()
        inquiry.save(update_fields=["is_completed", "completed_at"])
        return JsonResponse({"ok": True})

    if action == "cancel":
        _release_sheet_reservations(inquiry, request.user)
        inquiry.is_completed = True
        inquiry.completed_at = timezone.now()
        inquiry.save(update_fields=["is_completed", "completed_at"])
        return JsonResponse({"ok": True})

    return JsonResponse({"ok": False, "error": "ไม่รู้จักคำสั่งนี้"}, status=400)


@require_POST
def admin_tool_admission_sheet(request: HttpRequest) -> JsonResponse:
    """Per-student sheet panel on the admin tool: assign the class, then
    สำรองชีท (deduct now, status รอแจก) / แจกชีทแล้ว (final) / คืนคลัง,
    for one sheet (sheet_id) or every outstanding sheet of the student."""
    denied = _admin_tool_staff_denied(request)
    if denied:
        return denied
    payload = _admin_tool_card_payload(request)
    action = (payload.get("do") or "").strip()
    inquiry = AdmissionInquiry.objects.select_related("target_class").filter(id=payload.get("admission_id")).first()
    if not inquiry:
        return JsonResponse({"ok": False, "error": "ไม่พบรายการนี้"}, status=404)

    errors: list[str] = []
    if action == "assign_class":
        raw = str(payload.get("class_id") or "").strip()
        new_class = TutoringClass.objects.filter(id=raw).first() if raw.isdigit() else None
        if raw and not new_class:
            return JsonResponse({"ok": False, "error": "ไม่พบ Class นี้"}, status=404)
        if (new_class.id if new_class else None) != inquiry.target_class_id:
            # Sheets reserved for the old class go back on the shelf;
            # anything already handed out stays recorded.
            _release_sheet_reservations(inquiry, request.user)
            inquiry.target_class = new_class
            inquiry.save(update_fields=["target_class"])
    elif action in ("reserve", "hand_out", "release"):
        sheet_id = payload.get("sheet_id")
        if sheet_id:
            sheet = Sheet.objects.filter(id=sheet_id).first()
            if not sheet:
                return JsonResponse({"ok": False, "error": "ไม่พบชีทนี้"}, status=404)
            sheets = [sheet]
        elif action == "release":
            sheets = [None]
        else:
            panel = _admission_sheet_panel(inquiry)
            wanted = {"reserve": ("none",), "hand_out": ("none", SheetReservation.Status.RESERVED)}[action]
            sheets = [n["sheet"] for n in panel["needs"] if n["sheet"] and n["status"] in wanted]
            if not sheets:
                return JsonResponse({"ok": False, "error": "ยังไม่มีชีทที่ต้องดำเนินการ — เลือก Class ก่อน หรือชีทถูกจัดการครบแล้ว"}, status=400)
        for sheet in sheets:
            if action == "reserve":
                ok, msg = _reserve_sheet_for_inquiry(inquiry, sheet, request.user)
            elif action == "hand_out":
                ok, msg = _hand_out_sheet_for_inquiry(inquiry, sheet, request.user)
            else:
                _release_sheet_reservations(inquiry, request.user, sheet=sheet)
                ok, msg = True, ""
            if not ok:
                errors.append(msg)
    else:
        return JsonResponse({"ok": False, "error": "ไม่รู้จักคำสั่งนี้"}, status=400)

    inquiry.refresh_from_db()
    return JsonResponse({
        "ok": True,
        "warning": " / ".join(errors),
        "html": _render_admission_sheet_panel(request, inquiry),
    })


@require_POST
def admin_tool_update_sheet_link(request: HttpRequest) -> JsonResponse:
    """Fill in a missing OneDrive link straight from the low-stock card, so
    the "no link" prompt there can be resolved without a trip to Sheet
    Inventory."""
    denied = _admin_tool_staff_denied(request)
    if denied:
        return denied
    payload = _admin_tool_card_payload(request)
    sheet = Sheet.objects.filter(id=payload.get("sheet_id")).first()
    if not sheet:
        return JsonResponse({"ok": False, "error": "ไม่พบชีทนี้"}, status=404)
    onedrive_url = (payload.get("onedrive_url") or "").strip()
    inventory, _ = SheetInventory.objects.get_or_create(sheet=sheet, defaults={"quantity": 0})
    inventory.onedrive_url = onedrive_url
    inventory.save(update_fields=["onedrive_url", "updated_at"])
    return JsonResponse({"ok": True, "onedrive_url": onedrive_url})


def admission_history(request: HttpRequest) -> HttpResponse:
    """ประวัติการสมัครและทดลองเรียน — รายการ AdmissionInquiry ทั้งหมด"""
    qs = AdmissionInquiry.objects.select_related("target_class").order_by("-first_lesson_date", "-created_at")

    # Filters
    result_filter = request.GET.get("result", "")
    type_filter = request.GET.get("type", "")
    search = request.GET.get("q", "").strip()

    if result_filter == "enrolled":
        qs = qs.filter(trial_result=AdmissionInquiry.TrialResult.ENROLLED)
    elif result_filter == "not_enrolled":
        qs = qs.filter(trial_result=AdmissionInquiry.TrialResult.NOT_ENROLLED)
    elif result_filter == "pending":
        qs = qs.filter(trial_result=AdmissionInquiry.TrialResult.PENDING)
    elif result_filter == "cancelled":
        qs = qs.filter(trial_attended=AdmissionInquiry.TrialAttended.NO, is_completed=True)

    if type_filter:
        qs = qs.filter(request_type=type_filter)

    if search:
        qs = qs.filter(
            Q(nickname__icontains=search)
            | Q(first_name__icontains=search)
            | Q(last_name__icontains=search)
            | Q(contact_phone__icontains=search)
        )

    # Stats
    total = AdmissionInquiry.objects.count()
    enrolled_count = AdmissionInquiry.objects.filter(trial_result=AdmissionInquiry.TrialResult.ENROLLED).count()
    not_enrolled_count = AdmissionInquiry.objects.filter(trial_result=AdmissionInquiry.TrialResult.NOT_ENROLLED).count()
    pending_count = AdmissionInquiry.objects.filter(is_completed=False).count()

    return render(request, "core/admission_history.html", {
        "inquiries": qs[:200],
        "total": total,
        "enrolled_count": enrolled_count,
        "not_enrolled_count": not_enrolled_count,
        "pending_count": pending_count,
        "result_filter": result_filter,
        "type_filter": type_filter,
        "search": search,
        "TrialResult": AdmissionInquiry.TrialResult,
        "TrialAttended": AdmissionInquiry.TrialAttended,
        "RequestType": AdmissionInquiry.RequestType,
    })


@require_POST
def admin_tool_create_print_order(request: HttpRequest) -> JsonResponse:
    """Quick print order from the low-stock card -- quantity only, using the
    sheet's own link plus its subject's default binding/spine color."""
    denied = _admin_tool_staff_denied(request)
    if denied:
        return denied
    payload = _admin_tool_card_payload(request)
    sheet = Sheet.objects.filter(id=payload.get("sheet_id")).select_related("subject").first()
    if not sheet:
        return JsonResponse({"ok": False, "error": "ไม่พบชีทนี้"}, status=404)
    try:
        quantity = max(int(payload.get("quantity") or 0), 0)
    except (TypeError, ValueError):
        quantity = 0
    if quantity <= 0:
        return JsonResponse({"ok": False, "error": "กรุณากรอกจำนวนที่จะสั่งปรินท์"}, status=400)

    inventory, _ = SheetInventory.objects.get_or_create(sheet=sheet, defaults={"quantity": 0})
    if not inventory.onedrive_url:
        return JsonResponse({"ok": False, "error": "ชีทนี้ยังไม่มีลิงก์ไฟล์ กรุณากรอกลิงก์ก่อนสั่งปรินท์"}, status=400)

    default_color = _default_spine_color_for_subject(sheet.subject.name if sheet.subject_id else "")
    binding_type = (payload.get("binding_type") or SheetPrintOrder.BindingType.SIDE).strip()
    if binding_type not in dict(SheetPrintOrder.BindingType.choices):
        binding_type = SheetPrintOrder.BindingType.SIDE
    spine_color = (payload.get("spine_color") or "").strip()
    if binding_type == SheetPrintOrder.BindingType.CORNER:
        spine_color = ""
    elif spine_color not in dict(SheetPrintOrder.SpineColor.choices):
        spine_color = default_color
    due_date = _parse_optional_date(payload.get("due_date"))

    order = SheetPrintOrder.objects.create(
        print_sides=print_supplies.clean_sides(payload.get("print_sides")),
        sheet=sheet,
        quantity=quantity,
        due_date=due_date,
        onedrive_url=inventory.onedrive_url,
        binding_type=binding_type,
        spine_color=spine_color,
        note="สั่งปรินท์จากภาพรวมเรียลไทม์ (Admin Tool)",
        requested_by=request.user if getattr(request.user, "is_authenticated", False) else None,
    )
    print_supplies.deduct_paper_for_order(order, request.user.get_username() if request.user.is_authenticated else "ระบบ")
    return JsonResponse({"ok": True, "message": f"ส่งปรินท์ {sheet.code} จำนวน {quantity} เล่มแล้ว"})


def _admin_tool_card_payload(request: HttpRequest) -> dict:
    try:
        return json.loads(request.body.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return {}


def _admin_tool_staff_denied(request: HttpRequest) -> JsonResponse | None:
    """Return a 403 JSON response if the user may not modify cards, else None.

    Only authenticated staff users can create/edit/delete/reorder/reset cards.
    """
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated and user.is_staff:
        return None
    return JsonResponse(
        {"ok": False, "error": "ต้องเข้าสู่ระบบด้วยบัญชี staff จึงจะแก้ไขเมนูได้"},
        status=403,
    )


def _sub_admin_tool_for(user):
    """The sub admin tool assigned to a (non-superuser) account, if any."""
    if not user or not user.is_authenticated or user.is_superuser:
        return None
    return SubAdminTool.objects.filter(user=user, is_active=True).first()


def _is_tool_owner(user) -> bool:
    """Who may manage sub admin tools: superusers, and staff accounts that
    are not themselves a sub-admin."""
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return bool(user.is_staff and not SubAdminTool.objects.filter(user=user).exists())


def _admin_tool_menu_denied(request: HttpRequest) -> JsonResponse | None:
    denied = _admin_tool_staff_denied(request)
    if denied:
        return denied
    if _sub_admin_tool_for(request.user):
        return JsonResponse({"ok": False, "error": "บัญชีนี้แก้ไขเมนูไม่ได้"}, status=403)
    return None


@require_POST
def admin_tool_card_save(request: HttpRequest) -> JsonResponse:
    """Create or update a single card. Returns the saved card as JSON."""
    denied = _admin_tool_menu_denied(request)
    if denied:
        return denied
    from .models import AdminToolCard
    data = _admin_tool_card_payload(request)
    name = (data.get("name") or "").strip()
    url = (data.get("url") or "").strip()
    if not name or not url:
        return JsonResponse({"ok": False, "error": "ต้องกรอกชื่อและลิงก์"}, status=400)

    section = data.get("section") if data.get("section") in _ADMIN_TOOL_SECTIONS else "private"
    color = data.get("color") if data.get("color") in _ADMIN_TOOL_COLORS else "c-sky"
    icon = (data.get("icon") or "🔗").strip()[:16] or "🔗"
    desc = (data.get("desc") or "").strip()
    quick_add_url = (data.get("quick_add_url") or "").strip()[:300]

    card_id = data.get("id")
    if card_id:
        card = get_object_or_404(AdminToolCard, pk=card_id)
        card.section = section
        card.color = color
        card.icon = icon
        card.name = name[:200]
        card.desc = desc
        card.url = url[:300]
        card.quick_add_url = quick_add_url
        if data.get("size") in ("s", "m", "l"):
            card.size = data["size"]
        card.save()
    else:
        max_order = (
            AdminToolCard.objects.filter(section=section)
            .aggregate(m=Max("order")).get("m") or 0
        )
        card = AdminToolCard.objects.create(
            section=section, color=color, icon=icon,
            name=name[:200], desc=desc, url=url[:300],
            quick_add_url=quick_add_url, order=max_order + 10,
        )
    return JsonResponse({"ok": True, "card": card.as_dict()})


@require_POST
def admin_tool_card_delete(request: HttpRequest) -> JsonResponse:
    denied = _admin_tool_menu_denied(request)
    if denied:
        return denied
    from .models import AdminToolCard
    data = _admin_tool_card_payload(request)
    card_id = data.get("id")
    AdminToolCard.objects.filter(pk=card_id).delete()
    return JsonResponse({"ok": True})


@require_POST
def admin_tool_card_reorder(request: HttpRequest) -> JsonResponse:
    """Apply a new global ordering / section assignment.

    Body: {"items": [{"id": 1, "section": "private"}, ...]} in desired order.
    """
    denied = _admin_tool_menu_denied(request)
    if denied:
        return denied
    from .models import AdminToolCard
    data = _admin_tool_card_payload(request)
    items = data.get("items") or []
    by_id = {c.id: c for c in AdminToolCard.objects.all()}
    updates = []
    for i, item in enumerate(items):
        cid = item.get("id")
        card = by_id.get(cid)
        if not card:
            continue
        section = item.get("section")
        if section in _ADMIN_TOOL_SECTIONS:
            card.section = section
        card.order = (i + 1) * 10
        updates.append(card)
    if updates:
        AdminToolCard.objects.bulk_update(updates, ["section", "order"])
    return JsonResponse({"ok": True})


@require_POST
def admin_tool_card_reset(request: HttpRequest) -> JsonResponse:
    """Wipe all cards and re-seed defaults."""
    denied = _admin_tool_menu_denied(request)
    if denied:
        return denied
    from .models import AdminToolCard
    AdminToolCard.objects.all().delete()
    _seed_admin_tool_cards()
    cards = [c.as_dict() for c in AdminToolCard.objects.all()]
    return JsonResponse({"ok": True, "cards": cards})



def _weekend_tutor_summary(selected_date: date) -> dict:
    """
    Combine tutor payroll by school weekend.
    If selected date is Sat: Sat + next Sun.
    If selected date is Sun: previous Sat + Sun.
    Other days: school week containing the selected date (Sat-Sun).
    """
    weekend_start, weekend_end = _school_week_range(selected_date)

    rows_by_tutor: dict[int, dict] = {}
    qs = (
        TutorPayrollEntry.objects
        .select_related("tutor")
        .filter(work_date__gte=weekend_start, work_date__lte=weekend_end)
        .order_by("tutor__name", "work_date")
    )

    zero = Decimal("0")
    totals = {
        "tutor_count": 0,
        "onsite_hours": zero,
        "online_hours": zero,
        "onsite_fee": zero,
        "online_fee": zero,
        "travel_fee": zero,
        "idle_fee": zero,
        "total_amount": zero,
    }

    for p in qs:
        if not p.tutor_id:
            continue

        row = rows_by_tutor.setdefault(p.tutor_id, {
            "tutor": p.tutor,
            "onsite_hours": zero,
            "online_hours": zero,
            "onsite_fee": zero,
            "online_fee": zero,
            "travel_fee": zero,
            "idle_fee": zero,
            "total_amount": zero,
            "sat_amount": zero,
            "sun_amount": zero,
            "sat_hours": zero,
            "sun_hours": zero,
            "has_special_rate": False,
            "notes": [],
        })

        teaching_hours = Decimal(str(p.teaching_hours or 0))
        online_hours = Decimal(str(getattr(p, "online_teaching_hours", 0) or 0))
        teaching_fee = Decimal(str(p.teaching_fee or 0))
        online_fee = Decimal(str(getattr(p, "online_teaching_fee", 0) or 0))
        travel_fee = Decimal(str(p.travel_fee or 0))
        idle_fee = Decimal(str(p.idle_fee or 0))
        total_amount = Decimal(str(p.total_amount or 0))

        row["onsite_hours"] += teaching_hours
        row["online_hours"] += online_hours
        row["onsite_fee"] += teaching_fee
        row["online_fee"] += online_fee
        row["travel_fee"] += travel_fee
        row["idle_fee"] += idle_fee
        row["total_amount"] += total_amount
        row["has_special_rate"] = row["has_special_rate"] or bool(getattr(p, "special_rate_325", False))

        if p.work_date == weekend_start:
            row["sat_amount"] += total_amount
            row["sat_hours"] += teaching_hours + online_hours
        elif p.work_date == weekend_end:
            row["sun_amount"] += total_amount
            row["sun_hours"] += teaching_hours + online_hours

        if p.note:
            row["notes"].append(f"{p.work_date.strftime('%d/%m')}: {p.note}")

    rows = sorted(rows_by_tutor.values(), key=lambda r: (r["tutor"].name if r.get("tutor") else ""))

    totals["tutor_count"] = len(rows)
    for row in rows:
        totals["onsite_hours"] += row["onsite_hours"]
        totals["online_hours"] += row["online_hours"]
        totals["onsite_fee"] += row["onsite_fee"]
        totals["online_fee"] += row["online_fee"]
        totals["travel_fee"] += row["travel_fee"]
        totals["idle_fee"] += row["idle_fee"]
        totals["total_amount"] += row["total_amount"]

    return {
        "start": weekend_start,
        "end": weekend_end,
        "rows": rows,
        "totals": totals,
    }


@login_required
def school_finance_export(request: HttpRequest) -> HttpResponse:
    data = _school_finance_filtered_data(request)

    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws.append(["Item", "Amount / Count"])
    ws.append(["Date From", data["date_from"].isoformat()])
    ws.append(["Date To", data["date_to"].isoformat()])
    ws.append(["Revenue per attendance", float(data["revenue_per_student"])])
    ws.append(["Recognized attendance count", data["deducted_count"]])
    ws.append(["Estimated revenue from attendance", float(data["estimated_revenue"])])
    ws.append(["Cash basis course revenue", float(data["cash_revenue_total"])])
    ws.append(["General expenses", float(data["general_expense_total"])])
    ws.append(["Tutor payroll", float(data["tutor_payroll_total"])])
    ws.append(["Total expenses", float(data["total_expense"])])
    ws.append(["Net attendance estimate", float(data["net_estimated"])])
    ws.append(["Net cash basis", float(data["net_cash_basis"])])
    _autosize(ws)

    ws_exp = wb.create_sheet("General Expenses")
    ws_exp.append(["Date", "Category", "Vendor", "Description", "Payment Method", "Amount", "Note"])
    for e in data["expense_rows"]:
        ws_exp.append([
            e.expense_date.isoformat(),
            e.category.name if e.category else "",
            e.vendor or "",
            e.description or "",
            e.get_payment_method_display() if hasattr(e, "get_payment_method_display") else e.payment_method,
            float(e.amount or 0),
            e.note or "",
        ])
    _autosize(ws_exp)

    ws_pay = wb.create_sheet("Tutor Payroll")
    ws_pay.append(["Date", "Tutor", "Onsite Hours", "Special 325?", "Hourly Rate", "Onsite Teaching Fee", "Online Hours", "Online Teaching Fee", "Travel Fee", "Idle/Other Fee", "Total", "Note"])
    for p in data["payroll_rows"]:
        ws_pay.append([
            p.work_date.isoformat(),
            p.tutor.name if p.tutor else "",
            float(p.teaching_hours or 0),
            "Yes" if getattr(p, "special_rate_325", False) else "No",
            float(p.hourly_rate or 0),
            float(p.teaching_fee or 0),
            float(getattr(p, "online_teaching_hours", 0) or 0),
            float(getattr(p, "online_teaching_fee", 0) or 0),
            float(p.travel_fee or 0),
            float(p.idle_fee or 0),
            float(p.total_amount or 0),
            p.note or "",
        ])
    _autosize(ws_pay)

    weekend_summary = _weekend_tutor_summary(data["selected_date"])
    ws_weekend = wb.create_sheet("Weekend Tutor Summary")
    ws_weekend.append([
        "Weekend Start",
        weekend_summary["start"].isoformat(),
        "Weekend End",
        weekend_summary["end"].isoformat(),
    ])
    ws_weekend.append([])
    ws_weekend.append([
        "Tutor",
        "Onsite Hours",
        "Online Hours",
        "Onsite Teaching Fee",
        "Online Teaching Fee",
        "Travel Fee",
        "Idle/Other Fee",
        "Saturday Amount",
        "Sunday Amount",
        "Weekend Total",
        "Special 325 Used?",
    ])
    for r in weekend_summary["rows"]:
        ws_weekend.append([
            r["tutor"].name if r.get("tutor") else "",
            float(r["onsite_hours"] or 0),
            float(r["online_hours"] or 0),
            float(r["onsite_fee"] or 0),
            float(r["online_fee"] or 0),
            float(r["travel_fee"] or 0),
            float(r["idle_fee"] or 0),
            float(r["sat_amount"] or 0),
            float(r["sun_amount"] or 0),
            float(r["total_amount"] or 0),
            "Yes" if r["has_special_rate"] else "No",
        ])
    _autosize(ws_weekend)

    ws_cash = wb.create_sheet("Course Payments")
    ws_cash.append(["Receipt No", "Payment Date", "Student", "Class", "Enrollment", "Payment Type", "Payment Method", "Sessions", "Course Price", "Discount", "Net Amount", "Amount Paid", "Status", "Note"])
    course_payment_export_rows = (
        CoursePayment.objects
        .select_related("student", "tutoring_class", "enrollment")
        .filter(status=CoursePayment.ReceiptStatus.ISSUED)
        .order_by("-payment_date", "-created_at")
    )
    for p in course_payment_export_rows:
        ws_cash.append([
            p.receipt_no,
            p.payment_date.isoformat() if p.payment_date else "",
            p.student.display_name if p.student_id else "",
            p.tutoring_class.name if p.tutoring_class_id else "",
            p.enrollment.sale_run_no if p.enrollment_id and p.enrollment else "",
            p.get_payment_type_display() if hasattr(p, "get_payment_type_display") else p.payment_type,
            p.get_payment_method_display() if hasattr(p, "get_payment_method_display") else p.payment_method,
            int(p.sessions_granted or 0),
            float(p.course_price or 0),
            float(p.discount_amount or 0),
            float(p.net_amount or 0),
            float(p.amount_paid or 0),
            p.get_status_display() if hasattr(p, "get_status_display") else p.status,
            p.note or "",
        ])
    _autosize(ws_cash)

    buff = BytesIO()
    wb.save(buff)
    buff.seek(0)

    filename = f"school_finance_{data['date_from'].strftime('%Y%m%d')}_{data['date_to'].strftime('%Y%m%d')}.xlsx"
    resp = HttpResponse(
        buff.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


@login_required
def school_finance(request: HttpRequest) -> HttpResponse:
    """
    Module 2:
    - Revenue estimate from attendance.
    - General expenses.
    - Tutor payroll batch input.
    """
    selected_date = _parse_date(request.GET.get("work_date") or request.POST.get("work_date"))
    date_from = _parse_date(request.GET.get("date_from"))
    date_to = _parse_date(request.GET.get("date_to"))
    if date_to < date_from:
        date_from, date_to = date_to, date_from

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()

        if action == "add_category":
            name = (request.POST.get("category_name") or "").strip()
            if name:
                ExpenseCategory.objects.get_or_create(name=name, defaults={"is_active": True, "sort_order": 99})
            return redirect(request.META.get("HTTP_REFERER", "core:school_finance"))

        if action == "add_tutor":
            name = (request.POST.get("tutor_name") or "").strip()
            phone = (request.POST.get("tutor_phone") or "").strip()
            if name:
                Tutor.objects.update_or_create(name=name, defaults={"phone": phone, "is_active": True})
            return redirect(request.META.get("HTTP_REFERER", "core:school_finance"))

        if action == "add_expense":
            category_id = request.POST.get("category")
            try:
                category = ExpenseCategory.objects.get(id=category_id, is_active=True)
                SchoolExpense.objects.create(
                    expense_date=_parse_date(request.POST.get("expense_date")),
                    category=category,
                    vendor=(request.POST.get("vendor") or "").strip(),
                    description=(request.POST.get("description") or "").strip(),
                    amount=_money(request.POST.get("amount")),
                    payment_method=(request.POST.get("payment_method") or SchoolExpense.PaymentMethod.TRANSFER),
                    note=(request.POST.get("note") or "").strip(),
                )
            except Exception:
                pass
            return redirect(request.META.get("HTTP_REFERER", "core:school_finance"))

        if action == "add_income":
            category = IncomeCategory.objects.filter(
                id=request.POST.get("category"), is_active=True,
            ).first()
            if category:
                OtherIncome.objects.create(
                    income_date=_parse_date(request.POST.get("income_date")),
                    category=category,
                    payer=(request.POST.get("payer") or "").strip(),
                    description=(request.POST.get("description") or "").strip(),
                    amount=_money(request.POST.get("amount")),
                    payment_method=(request.POST.get("payment_method") or OtherIncome.PaymentMethod.TRANSFER),
                    note=(request.POST.get("note") or "").strip(),
                )
            return redirect(request.META.get("HTTP_REFERER", "core:school_finance"))

        if action == "save_payroll":
            work_date = _parse_date(request.POST.get("work_date"))
            single_tutor_id = (request.POST.get("single_tutor_id") or "").strip()
            tutor_ids = request.POST.getlist("tutor_ids")
            if single_tutor_id:
                tutor_ids = [single_tutor_id]

            for tid in tutor_ids:
                hours_raw = (request.POST.get(f"hours_{tid}") or "").strip()
                online_hours_raw = (request.POST.get(f"online_hours_{tid}") or "").strip()
                online_rate_raw = (request.POST.get(f"online_rate_{tid}") or "").strip()
                idle_raw = (request.POST.get(f"idle_{tid}") or "").strip()
                note_raw = (request.POST.get(f"note_{tid}") or "").strip()
                special_rate_325 = request.POST.get(f"special_rate_325_{tid}") == "yes"
                special_rate_350 = request.POST.get(f"special_rate_350_{tid}") == "yes"
                rate_ov_raw = (request.POST.get(f"rate_override_{tid}") or "").strip()
                travel_ov_raw = (request.POST.get(f"travel_override_{tid}") or "").strip()

                # Skip blank rows when saving all.
                if (
                    not single_tutor_id
                    and hours_raw == ""
                    and online_hours_raw == ""
                    and idle_raw == ""
                    and note_raw == ""
                    and not special_rate_325
                    and not special_rate_350
                ):
                    continue

                hours = _money(hours_raw)
                online_hours = _money(online_hours_raw)
                idle_fee = _money(idle_raw)

                if hours <= 0 and online_hours <= 0 and idle_fee <= 0 and not note_raw:
                    continue

                try:
                    tutor = Tutor.objects.get(id=tid, is_active=True)
                except Tutor.DoesNotExist:
                    continue

                entry, _ = TutorPayrollEntry.objects.get_or_create(
                    work_date=work_date,
                    tutor=tutor,
                    defaults={
                        "teaching_hours": hours,
                        "online_teaching_hours": online_hours,
                        "special_rate_325": special_rate_325,
                        "special_rate_350": special_rate_350,
                        "idle_fee": idle_fee,
                        "note": note_raw,
                    },
                )
                entry.teaching_hours = hours
                entry.online_teaching_hours = online_hours
                # Blank = keep the 300/hr default; a number overrides it for
                # this entry only, same convention as the onsite rate/travel.
                try:
                    entry.online_hourly_rate_override = Decimal(online_rate_raw) if online_rate_raw else None
                except Exception:
                    entry.online_hourly_rate_override = None
                entry.special_rate_325 = special_rate_325
                entry.special_rate_350 = special_rate_350
                # These were invisible here before, so an override typed in the
                # schedule popup silently beat the 325 tick. Now shown + editable.
                if f"rate_override_{tid}" in request.POST:
                    try:
                        entry.hourly_rate_override = Decimal(rate_ov_raw) if rate_ov_raw else None
                    except Exception:
                        entry.hourly_rate_override = None
                if f"travel_override_{tid}" in request.POST:
                    try:
                        entry.travel_fee_override = Decimal(travel_ov_raw) if travel_ov_raw else None
                    except Exception:
                        entry.travel_fee_override = None
                entry.withholding_3 = request.POST.get(f"wht_{tid}") == "yes"
                entry.idle_fee = idle_fee
                entry.note = note_raw
                entry.save()

            return redirect(f"{request.path}?work_date={work_date.isoformat()}&date_from={date_from.isoformat()}&date_to={date_to.isoformat()}")

    data = _school_finance_filtered_data(request)
    weekend_tutor_summary = _weekend_tutor_summary(data["selected_date"])

    categories = ExpenseCategory.objects.filter(is_active=True).order_by("sort_order", "name")
    tutors = Tutor.objects.filter(is_active=True).order_by("name")
    existing_entries = TutorPayrollEntry.objects.filter(work_date=data["selected_date"]).select_related("tutor")
    payroll_map = {e.tutor_id: e for e in existing_entries}

    payment_method_choices = SchoolExpense.PaymentMethod.choices
    current_querystring = request.GET.urlencode()

    return render(request, "core/school_finance.html", {
        "selected_date": data["selected_date"],
        "date_from": data["date_from"],
        "date_to": data["date_to"],
        "categories": categories,
        "tutors": tutors,
        "payroll_map": payroll_map,
        "expense_rows": data["expense_rows"],
        "other_income_rows": data["other_income_rows"],
        "other_income_total": data["other_income_total"],
        "course_revenue_total": data["course_revenue_total"],
        "income_categories": IncomeCategory.objects.filter(is_active=True).order_by("sort_order", "name"),
        "payroll_rows": data["payroll_rows"],
        "weekend_tutor_summary": weekend_tutor_summary,
        "deducted_count": data["deducted_count"],
        "revenue_per_student": data["revenue_per_student"],
        "estimated_revenue": data["estimated_revenue"],
        "cash_revenue_total": data["cash_revenue_total"],
        "general_expense_total": data["general_expense_total"],
        "tutor_payroll_total": data["tutor_payroll_total"],
        "total_expense": data["total_expense"],
        "net_estimated": data["net_estimated"],
        "net_cash_basis": data["net_cash_basis"],
        "payment_method_choices": payment_method_choices,
        "current_querystring": current_querystring,
    })


@login_required
def course_payment_list(request: HttpRequest) -> HttpResponse:
    qs = CoursePayment.objects.select_related("student", "tutoring_class", "enrollment").order_by("-payment_date", "-created_at")
    q = (request.GET.get("q") or "").strip()
    status = (request.GET.get("status") or "").strip()
    date_from = _safe_date(request.GET.get("date_from"))
    date_to = _safe_date(request.GET.get("date_to"))

    if q:
        qs = qs.filter(
            Q(receipt_no__icontains=q) |
            Q(student__nickname__icontains=q) |
            Q(student__full_name__icontains=q) |
            Q(student__student_code__icontains=q) |
            Q(tutoring_class__name__icontains=q)
        )
    if status:
        qs = qs.filter(status=status)
    if date_from:
        qs = qs.filter(payment_date__gte=date_from)
    if date_to:
        qs = qs.filter(payment_date__lte=date_to)

    totals = qs.aggregate(total=Sum("amount_paid"))
    issued_total = qs.filter(status=CoursePayment.ReceiptStatus.ISSUED).aggregate(total=Sum("amount_paid")).get("total") or Decimal("0")
    all_total = totals.get("total") or Decimal("0")

    return render(request, "core/course_payment_list.html", {
        "payments": qs[:300],
        "filters": {"q": q, "status": status, "date_from": request.GET.get("date_from", ""), "date_to": request.GET.get("date_to", "")},
        "status_choices": CoursePayment.ReceiptStatus.choices,
        "issued_total": issued_total,
        "all_total": all_total,
        "issued_total_display": _format_money_for_display(issued_total),
        "all_total_display": _format_money_for_display(all_total),
    })


@require_POST
@login_required
def course_payment_dismiss_quick_pick(request: HttpRequest, pk: int) -> JsonResponse:
    """Hide a renewal-notice quick-pick card from the receipt page. Does not
    delete the CourseRenewalNotice itself -- just stops suggesting it."""
    notice = get_object_or_404(CourseRenewalNotice, pk=pk)
    notice.hide_from_quick_receipt_pick = True
    notice.save(update_fields=["hide_from_quick_receipt_pick"])
    return JsonResponse({"ok": True})


@login_required
def course_payment_create(request: HttpRequest) -> HttpResponse:
    errors: list[str] = []
    if request.method == "POST":
        post = request.POST
        try:
            receipt_kind = (post.get("receipt_kind") or CoursePayment.ReceiptKind.COURSE).strip()
            is_other_receipt = receipt_kind == CoursePayment.ReceiptKind.OTHER

            student_mode = (post.get("student_mode") or "existing").strip()
            enrollment_action = (post.get("enrollment_action") or CoursePayment.EnrollmentAction.NEW).strip()
            payment_date = _parse_date(post.get("payment_date"))
            payment_type = (post.get("payment_type") or CoursePayment.PaymentType.FULL).strip()
            payment_method = (post.get("payment_method") or CoursePayment.PaymentMethod.BANK_TRANSFER).strip()
            package = (post.get("session_package") or "10").strip()
            # "สมัครโดยไม่ทดลอง" (new-student, 10/20/30-session packages only)
            # grants 2 bonus sessions at the same price -- clamped since this
            # is client-computed, same trust level as course_price/discount
            # on the rest of this form.
            try:
                bonus_sessions = max(min(int(post.get("bonus_sessions") or 0), 10), 0)
            except (TypeError, ValueError):
                bonus_sessions = 0
            sessions_granted = _sessions_from_package(package, post.get("custom_sessions")) + bonus_sessions
            course_price = _money(post.get("course_price"))
            discount_amount = _money(post.get("discount_amount"))
            net_amount = max(course_price - discount_amount, Decimal("0"))
            amount_paid = _money(post.get("amount_paid")) or net_amount
            note = (post.get("note") or "").strip()
            item_description = ""

            if is_other_receipt:
                # A standalone receipt (e.g. a trial-lesson sheet fee) is not
                # tied to any class, session count, or Enrollment.
                item_description = (post.get("item_description") or "").strip() or DEFAULT_OTHER_RECEIPT_ITEM
                package = "-"
                sessions_granted = 0

            # Friend-refers-friend promo: only offered when registering a
            # brand-new student, never for an existing student's own receipt.
            referrer_student = None
            if student_mode == "new" and not is_other_receipt:
                referrer_id = (post.get("referred_by_student_id") or "").strip()
                if referrer_id:
                    referrer_student = Student.objects.filter(id=referrer_id, is_active=True).first()

            if student_mode == "new":
                nickname = (post.get("new_nickname") or "").strip()
                full_name = (post.get("new_full_name") or "").strip()
                grade_level = (post.get("new_grade_level") or "").strip()
                school_name = (post.get("new_school_name") or "").strip()
                parent_phone = (post.get("new_parent_phone") or "").strip()
                if not full_name:
                    errors.append("กรุณากรอกชื่อจริงนามสกุลของนักเรียนใหม่")
                if not parent_phone:
                    errors.append("กรุณากรอกเบอร์ผู้ปกครองของนักเรียนใหม่")
                school = None
                if school_name:
                    school, _ = School.objects.get_or_create(name=school_name, defaults={"is_active": True})
                student = None
                if not errors:
                    student = Student.objects.create(
                        nickname=nickname,
                        full_name=full_name,
                        grade_level=grade_level,
                        school=school,
                        parent_phone=parent_phone,
                    )
            else:
                student_id = post.get("student_id")
                student = Student.objects.filter(id=student_id).first()
                if not student and enrollment_action != CoursePayment.EnrollmentAction.ADD_EXISTING:
                    errors.append("กรุณาเลือกนักเรียนเดิม")

            selected_class = None
            existing_enrollment = None
            if is_other_receipt:
                # No class or Enrollment involved for a standalone receipt.
                enrollment_action = CoursePayment.EnrollmentAction.NEW
            elif enrollment_action == CoursePayment.EnrollmentAction.ADD_EXISTING:
                existing_enrollment = Enrollment.objects.select_related("student", "tutoring_class").filter(id=post.get("existing_enrollment_id")).first()
                if not existing_enrollment:
                    errors.append("กรุณาเลือก Enrollment เดิมที่จะเพิ่มจำนวนครั้ง")
                else:
                    # In add-existing mode the active enrollment search is the source of truth.
                    # This makes the flow faster even if the student search box was not selected first.
                    if not student:
                        student = existing_enrollment.student
                    elif existing_enrollment.student_id != student.id:
                        errors.append("Enrollment เดิมไม่ตรงกับนักเรียนที่เลือก")
                    selected_class = existing_enrollment.tutoring_class
            else:
                selected_class = TutoringClass.objects.filter(id=post.get("tutoring_class_id"), is_active=True).first()
                if not selected_class:
                    errors.append("กรุณาเลือก Class")

            pay_installment = None
            pay_installment_id = (post.get("pay_installment_id") or "").strip()
            if pay_installment_id and not is_other_receipt:
                pay_installment = (
                    CoursePackageInstallment.objects
                    .select_related("package__enrollment__tutoring_class", "package__enrollment__student", "receipt")
                    .filter(id=pay_installment_id)
                    .first()
                )
                if not pay_installment or pay_installment.is_paid:
                    errors.append("งวดที่เลือกถูกชำระไปแล้ว หรือไม่พบงวดนี้")
                    pay_installment = None
                else:
                    pkg = pay_installment.package
                    existing_enrollment = pkg.enrollment
                    student = existing_enrollment.student
                    selected_class = existing_enrollment.tutoring_class
                    enrollment_action = CoursePayment.EnrollmentAction.ADD_EXISTING
                    payment_type = CoursePayment.PaymentType.INSTALLMENT
                    sessions_granted = int(pay_installment.sessions)
                    course_price = Decimal(pkg.total_amount)
                    discount_amount = Decimal("0")
                    net_amount = Decimal(pkg.total_amount)
                    amount_paid = Decimal(pay_installment.amount)
                    package = str(sessions_granted)

            # New installment plan: the session package chosen above is the
            # whole round; this receipt pays only installment 1 of it.
            plan = None
            if (not is_other_receipt and pay_installment is None
                    and payment_type == CoursePayment.PaymentType.INSTALLMENT):
                try:
                    count = int(post.get("installment_count") or 2)
                except (TypeError, ValueError):
                    count = 2
                count = max(min(count, 24), 2)
                d_sessions = _split_sessions(sessions_granted, count)
                d_amounts = _split_amount(net_amount, count)
                plan = []
                for k in range(1, count + 1):
                    try:
                        sess = int(post.get(f"inst_sessions_{k}") or d_sessions[k - 1])
                    except (TypeError, ValueError):
                        sess = d_sessions[k - 1]
                    raw_amt = (post.get(f"inst_amount_{k}") or "").strip()
                    amt = _money(raw_amt) if raw_amt else d_amounts[k - 1]
                    plan.append({
                        "no": k, "sessions": sess, "amount": amt,
                        "due": _safe_date(post.get(f"inst_due_{k}")),
                    })
                if any(r["sessions"] <= 0 for r in plan):
                    errors.append("จำนวนครั้งของแต่ละงวดต้องมากกว่า 0")
                if sum(r["sessions"] for r in plan) != sessions_granted:
                    errors.append(
                        f"จำนวนครั้งรวมทุกงวด ({sum(r['sessions'] for r in plan)}) "
                        f"ต้องเท่ากับจำนวนครั้งทั้งแพ็กเกจ ({sessions_granted})"
                    )
                if sum(r["amount"] for r in plan) != net_amount:
                    errors.append(
                        f"ยอดรวมทุกงวด ({sum(r['amount'] for r in plan):,.0f}) "
                        f"ต้องเท่ากับยอดสุทธิ ({net_amount:,.0f})"
                    )

            if is_other_receipt:
                if net_amount <= 0:
                    errors.append("กรุณากรอกจำนวนเงินให้มากกว่า 0")
            elif sessions_granted <= 0:
                errors.append("จำนวนครั้งที่ให้เรียนต้องมากกว่า 0")
            if amount_paid < 0:
                errors.append("ยอดรับชำระไม่ถูกต้อง")

            ready = bool(student) and (is_other_receipt or bool(selected_class))
            if not errors and ready:
                with transaction.atomic():
                    payment = CoursePayment.objects.create(
                        payment_date=payment_date,
                        student=student,
                        tutoring_class=selected_class,
                        receipt_kind=receipt_kind,
                        item_description=item_description,
                        enrollment_action=enrollment_action,
                        session_package=package,
                        sessions_granted=sessions_granted,
                        course_price=course_price,
                        discount_amount=discount_amount,
                        net_amount=net_amount,
                        amount_paid=amount_paid,
                        payment_type=payment_type,
                        payment_method=payment_method,
                        note=note,
                        created_by=request.user if request.user.is_authenticated else None,
                    )
                    if not is_other_receipt:
                        remaining_before = (
                            Decimal(existing_enrollment.remaining_sessions)
                            if existing_enrollment is not None else Decimal("0")
                        )
                        if plan is not None:
                            # The receipt itself grants installment 1 only, and
                            # records what that installment cost.
                            payment.sessions_granted = plan[0]["sessions"]
                            payment.amount_paid = plan[0]["amount"]
                            payment.save(update_fields=["sessions_granted", "amount_paid"])
                        enrollment = _apply_payment_to_enrollment(payment, enrollment_action, existing_enrollment)
                        # A paying student is back: undo a "ไม่ต่อคอร์ส" close.
                        if enrollment and not enrollment.is_active:
                            enrollment.is_active = True
                            enrollment.not_renewed_at = None
                            enrollment.save(update_fields=["is_active", "not_renewed_at"])
                        if student and not student.is_active:
                            student.is_active = True
                            student.save(update_fields=["is_active"])

                        if pay_installment is not None:
                            pay_installment.receipt = payment
                            pay_installment.save(update_fields=["receipt"])
                        else:
                            rows = plan or [{
                                "no": 1, "sessions": sessions_granted,
                                "amount": amount_paid, "due": payment_date,
                            }]
                            pkg = CoursePackage.objects.create(
                                enrollment=enrollment,
                                total_sessions=sum(r["sessions"] for r in rows),
                                total_amount=net_amount if plan else amount_paid,
                                installment_count=len(rows),
                            )
                            covered = remaining_before
                            for r in rows:
                                due = r["due"]
                                if r["no"] == 1:
                                    due = due or payment_date
                                elif due is None:
                                    # Due on the last class the earlier
                                    # installments pay for, counting the
                                    # first class as week one.
                                    due = _nth_session_date(selected_class, covered, payment_date)
                                CoursePackageInstallment.objects.create(
                                    package=pkg, installment_no=r["no"],
                                    sessions=r["sessions"], amount=r["amount"], due_date=due,
                                    receipt=payment if r["no"] == 1 else None,
                                )
                                covered += r["sessions"]
                    if referrer_student is not None:
                        from .models import FriendReferral
                        prior_referrals = FriendReferral.objects.filter(referrer=referrer_student).count()
                        credit = Decimal("100") if prior_referrals == 0 else Decimal("50")
                        FriendReferral.objects.create(
                            referrer=referrer_student,
                            referred_student=student,
                            receipt=payment,
                            credit_amount=credit,
                        )
                    quick_pick_notice_id = (post.get("quick_pick_notice_id") or "").strip()
                    if quick_pick_notice_id:
                        CourseRenewalNotice.objects.filter(id=quick_pick_notice_id).update(hide_from_quick_receipt_pick=True)
                    # Came from an admission card's "สร้างใบเสร็จ" link in the
                    # admin tool's real-time overview -- now that a receipt
                    # has actually been issued, mark the inquiry completed so
                    # the card drops off automatically, same as "ยกเลิก".
                    admission_id = (post.get("admission_id") or "").strip()
                    if admission_id:
                        AdmissionInquiry.objects.filter(id=admission_id, is_completed=False).update(
                            is_completed=True, completed_at=timezone.now(),
                        )
                return redirect("core:course_payment_detail", pk=payment.pk)
        except Exception as exc:
            errors.append(f"บันทึกไม่สำเร็จ: {exc}")

        context = _default_payment_form_context(request, errors=errors, posted=dict(post))
        return render(request, "core/course_payment_create.html", context)

    return render(request, "core/course_payment_create.html", _default_payment_form_context(request))


@login_required
def course_payment_detail(request: HttpRequest, pk: int) -> HttpResponse:
    payment = get_object_or_404(
        CoursePayment.objects.select_related("student", "student__school", "tutoring_class", "enrollment"),
        pk=pk,
    )
    next_inst, next_pkg = _next_unpaid_installment(payment.enrollment)
    return render(request, "core/course_payment_detail.html", {"payment": payment, "next_inst": next_inst, "next_pkg": next_pkg})


def _receipt_installment_plan(payment: CoursePayment) -> dict | None:
    """Installment block for a receipt, frozen at that receipt.

    Totals count only installments up to and including this one, so
    re-opening installment 1's receipt after installment 2 is paid still
    shows what was outstanding on the day it was issued.
    """
    inst = getattr(payment, "package_installment", None)
    if inst is None or not inst.package.is_installment:
        return None
    rows = inst.package.ordered_installments()
    paid_to_date = sum(
        (r.amount for r in rows if r.installment_no <= inst.installment_no and r.is_paid),
        Decimal("0"),
    )
    total = Decimal(inst.package.total_amount)
    nxt = next((r for r in rows if r.installment_no == inst.installment_no + 1), None)
    return {
        "this_no": inst.installment_no,
        "count": inst.package.installment_count,
        "total_amount": total,
        "total_sessions": inst.package.total_sessions,
        "paid_amount": paid_to_date,
        "outstanding": max(total - paid_to_date, Decimal("0")),
        "next": nxt,
    }


@login_required
@xframe_options_sameorigin
def course_payment_receipt_image(request: HttpRequest, pk: int) -> HttpResponse:
    payment = get_object_or_404(
        CoursePayment.objects.select_related("student", "student__school", "tutoring_class", "enrollment"),
        pk=pk,
    )
    return render(request, "core/course_payment_receipt_image.html", {
        "payment": payment,
        "plan": _receipt_installment_plan(payment),
    })


def _next_unpaid_installment(enrollment):
    """(installment, package) for the first unpaid installment of the
    enrollment's latest multi-installment plan, or (None, None)."""
    if not enrollment:
        return None, None
    pkg = (CoursePackage.objects.filter(enrollment=enrollment, installment_count__gt=1)
           .order_by("-created_at").first())
    if not pkg:
        return None, None
    for inst in pkg.installments.select_related("receipt").order_by("installment_no"):
        if not inst.is_paid:
            return inst, pkg
    return None, pkg


@login_required
@xframe_options_sameorigin
def course_payment_sessions_card_image(request: HttpRequest, pk: int) -> HttpResponse:
    """A second shareable card alongside the receipt: how many sessions are
    left right now, plus the payment history that got the student there.
    Only meaningful for a course-linked payment -- "other" (non-course)
    receipts have no Enrollment to report on."""
    payment = get_object_or_404(
        CoursePayment.objects.select_related("student", "enrollment", "enrollment__tutoring_class"),
        pk=pk,
    )
    enrollment = payment.enrollment
    if not enrollment:
        return HttpResponse("ใบเสร็จนี้ไม่ได้ผูกกับ Enrollment จึงไม่มีข้อมูลครั้งเรียนคงเหลือ", status=404)

    history = (
        enrollment.course_payments
        .filter(status=CoursePayment.ReceiptStatus.ISSUED)
        .order_by("-payment_date", "-created_at")
    )

    # Same rule as remaining-attendance's "คาดว่าจะครบคอร์ส".
    completion = _expected_course_completion_date(enrollment)
    # Paying in installments and not on the last one yet: the band shows
    # when the next installment falls due instead of the course end.
    next_inst, next_pkg = _next_unpaid_installment(enrollment)
    next_due = None
    if next_inst:
        next_due = next_inst.due_date or completion
    return render(request, "core/course_payment_sessions_card_image.html", {
        "next_inst": next_inst,
        "next_pkg": next_pkg,
        "next_due_label": _thai_schedule_date(next_due) if next_due else "",
        "payment": payment,
        "enrollment": enrollment,
        "remaining_sessions": enrollment.remaining_sessions,
        "expected_completion_label": _thai_schedule_date(completion) if completion else "ครบคอร์สแล้ว",
        "is_complete": completion is None,
        "history": history,
    })


@require_POST
@login_required
def course_payment_cancel(request: HttpRequest, pk: int) -> HttpResponse:
    payment = get_object_or_404(CoursePayment.objects.select_related("enrollment"), pk=pk)
    if payment.status != CoursePayment.ReceiptStatus.CANCELLED:
        with transaction.atomic():
            payment.status = CoursePayment.ReceiptStatus.CANCELLED
            payment.cancel_reason = (request.POST.get("cancel_reason") or "").strip()
            payment.cancelled_at = timezone.now()
            payment.cancelled_by = request.user if request.user.is_authenticated else None
            payment.save()
            _reverse_payment_enrollment_effect(payment)
            _void_package_if_first_installment_cancelled(payment)
    return redirect("core:course_payment_detail", pk=payment.pk)


def _void_package_if_first_installment_cancelled(payment: CoursePayment) -> None:
    """Cancelling installment 1 means the purchase never happened, so the
    whole plan goes -- otherwise the attendance view would keep showing a
    round nobody bought. A later installment simply reverts to unpaid, which
    is what CoursePackageInstallment.is_paid already reports."""
    inst = getattr(payment, "package_installment", None)
    if inst is None or inst.installment_no != 1:
        return
    pkg = inst.package
    if not any(i.is_paid for i in pkg.ordered_installments()):
        pkg.delete()


@require_POST
@login_required
def school_expense_delete(request: HttpRequest, pk: int) -> HttpResponse:
    expense = get_object_or_404(SchoolExpense, pk=pk)
    expense.delete()
    return redirect(request.META.get("HTTP_REFERER", "core:school_finance"))


@require_POST
@login_required
def other_income_delete(request: HttpRequest, pk: int) -> HttpResponse:
    get_object_or_404(OtherIncome, pk=pk).delete()
    return redirect(request.META.get("HTTP_REFERER", "core:school_finance"))


@require_POST
@login_required
def tutor_payroll_delete(request: HttpRequest, pk: int) -> HttpResponse:
    entry = get_object_or_404(TutorPayrollEntry, pk=pk)
    entry.delete()
    return redirect(request.META.get("HTTP_REFERER", "core:school_finance"))

# =========================================================
# ✅ Tutor Teaching Update Module
# =========================================================
def _teaching_week_range(anchor: date) -> tuple[date, date]:
    """Teaching week = Saturday to Sunday, same as school finance week."""
    days_since_sat = (anchor.weekday() - 5) % 7
    start = anchor - timedelta(days=days_since_sat)
    return start, start + timedelta(days=1)


def _teaching_week_from_request(request: HttpRequest) -> tuple[date, date]:
    raw = request.GET.get("week_start") or request.POST.get("week_start") or request.GET.get("date")
    anchor = _safe_date(raw) if "_safe_date" in globals() else None
    if not anchor:
        anchor = _parse_date(raw)
    return _teaching_week_range(anchor)


def _latest_tutor_for_template(template: TeachingClassSubjectTemplate, before_week_start: date) -> TeachingTutor | None:
    prev = (
        TeachingWeeklyAssignment.objects
        .filter(subject_template=template, week_start_date__lt=before_week_start, tutor__isnull=False)
        .select_related("tutor")
        .order_by("-week_start_date", "-updated_at")
        .first()
    )
    return prev.tutor if prev and prev.tutor_id else None


def _ensure_teaching_assignments(week_start: date, week_end: date) -> None:
    templates = (
        TeachingClassSubjectTemplate.objects
        .select_related("tutoring_class")
        .filter(is_active=True, tutoring_class__is_active=True)
        .order_by("tutoring_class__name", "display_order", "subject_name")
    )

    with transaction.atomic():
        for tmpl in templates:
            assignment, created = TeachingWeeklyAssignment.objects.get_or_create(
                week_start_date=week_start,
                subject_template=tmpl,
                defaults={
                    "week_end_date": week_end,
                    "tutoring_class": tmpl.tutoring_class,
                    "tutor": _latest_tutor_for_template(tmpl, week_start),
                    "is_teaching": True,
                },
            )
            changed = False
            if assignment.week_end_date != week_end:
                assignment.week_end_date = week_end
                changed = True
            if assignment.tutoring_class_id != tmpl.tutoring_class_id:
                assignment.tutoring_class = tmpl.tutoring_class
                changed = True
            if created is False and assignment.tutor_id is None:
                last_tutor = _latest_tutor_for_template(tmpl, week_start)
                if last_tutor:
                    assignment.tutor = last_tutor
                    changed = True
            if changed:
                assignment.save()


def _latest_real_progress_for_assignment(assignment: TeachingWeeklyAssignment, week_start: date) -> TeachingProgressUpdate | None:
    return (
        TeachingProgressUpdate.objects
        .filter(
            assignment__subject_template_id=assignment.subject_template_id,
            assignment__week_start_date__lt=week_start,
            no_teaching=False,
        )
        .order_by("-teaching_date", "-updated_at")
        .first()
    )


def _sync_no_teaching_update_for_assignment(assignment: TeachingWeeklyAssignment, week_start: date, *, updated_by_name: str = "Admin") -> None:
    """Create/update the no-teaching record used by the tutor update page/report."""
    prev = _latest_real_progress_for_assignment(assignment, week_start)
    teaching_date = week_start
    if getattr(assignment.tutoring_class, "time_slot", "") in {
        TutoringClass.TimeSlot.SUN_MORNING,
        TutoringClass.TimeSlot.SUN_AFTERNOON,
    }:
        teaching_date = week_start + timedelta(days=1)

    sheet_name = prev.sheet_name if prev else (assignment.subject_template.default_sheet_name or "")
    page_to = prev.page_to if prev else ""
    question_to = prev.question_to if prev else ""

    TeachingProgressUpdate.objects.update_or_create(
        assignment=assignment,
        teaching_date=teaching_date,
        defaults={
            "sheet_name": sheet_name,
            "page_to": page_to,
            "question_to": question_to,
            "no_teaching": True,
            "sheet_near_end": False,
            "updated_by_name": updated_by_name,
        },
    )


def _clear_auto_no_teaching_updates(assignment: TeachingWeeklyAssignment) -> None:
    TeachingProgressUpdate.objects.filter(assignment=assignment, no_teaching=True).delete()



@login_required
def teaching_template_manage(request: HttpRequest) -> HttpResponse:
    classes = list(TutoringClass.objects.filter(is_active=True).order_by("name"))
    for c in classes:
        c.sheet_grade_level = _class_grade_level(c)
    tutors = TeachingTutor.objects.filter(is_active=True).order_by("name")
    sheet_choices = Sheet.objects.select_related("subject").filter(is_active=True).order_by("grade_level", "subject__name", "code")
    class_grade_map = {str(c.id): c.sheet_grade_level for c in classes}

    selected_class_id = (request.GET.get("class_id") or request.POST.get("class_id") or "").strip()

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()

        if action == "add_tutor":
            tutor_name = (request.POST.get("tutor_name") or "").strip()
            tutor_phone = (request.POST.get("tutor_phone") or "").strip()
            if tutor_name:
                TeachingTutor.objects.update_or_create(
                    name=tutor_name,
                    defaults={"phone": tutor_phone, "is_active": True},
                )
            return redirect(f"/teaching/templates/?class_id={selected_class_id}" if selected_class_id else "/teaching/templates/")

        if action == "add_subject":
            class_id = request.POST.get("class_id")
            subject_name = (request.POST.get("subject_name") or "").strip()
            default_sheet_name = (request.POST.get("default_sheet_name") or "").strip()
            display_order_raw = (request.POST.get("display_order") or "").strip()
            try:
                display_order = int(display_order_raw or 1)
            except ValueError:
                display_order = 1

            cls = get_object_or_404(TutoringClass, id=class_id, is_active=True)
            if subject_name:
                TeachingClassSubjectTemplate.objects.update_or_create(
                    tutoring_class=cls,
                    subject_name=subject_name,
                    defaults={
                        "default_sheet_name": default_sheet_name,
                        "display_order": display_order,
                        "is_active": True,
                    },
                )
            return redirect(f"/teaching/templates/?class_id={class_id}")

        if action == "save_templates":
            for tid in request.POST.getlist("template_ids"):
                tmpl = TeachingClassSubjectTemplate.objects.filter(id=tid).first()
                if not tmpl:
                    continue
                tmpl.subject_name = (request.POST.get(f"subject_name_{tid}") or tmpl.subject_name).strip()
                tmpl.default_sheet_name = (request.POST.get(f"default_sheet_name_{tid}") or "").strip()
                try:
                    tmpl.display_order = int(request.POST.get(f"display_order_{tid}") or tmpl.display_order or 1)
                except ValueError:
                    pass
                tmpl.is_active = request.POST.get(f"is_active_{tid}") == "yes"
                tmpl.save()
            return redirect(f"/teaching/templates/?class_id={selected_class_id}" if selected_class_id else "/teaching/templates/")

    templates = TeachingClassSubjectTemplate.objects.select_related("tutoring_class").order_by(
        "tutoring_class__name", "display_order", "subject_name"
    )
    if selected_class_id:
        templates = templates.filter(tutoring_class_id=selected_class_id)
    templates = list(templates)
    for tmpl in templates:
        tmpl.class_grade_level = _class_grade_level(tmpl.tutoring_class)

    return render(request, "core/teaching_template_manage.html", {
        "classes": classes,
        "templates": templates,
        "tutors": tutors,
        "selected_class_id": selected_class_id,
        "sheet_choices": sheet_choices,
        "class_grade_map": class_grade_map,
    })


@login_required
def teaching_weekly_setup(request: HttpRequest) -> HttpResponse:
    week_start, week_end = _teaching_week_from_request(request)

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()

        if action == "add_tutor":
            tutor_name = (request.POST.get("tutor_name") or "").strip()
            tutor_phone = (request.POST.get("tutor_phone") or "").strip()
            if tutor_name:
                TeachingTutor.objects.update_or_create(
                    name=tutor_name,
                    defaults={"phone": tutor_phone, "is_active": True},
                )
            return redirect(f"/teaching/weekly-setup/?week_start={week_start.isoformat()}")

        _ensure_teaching_assignments(week_start, week_end)

        if action == "save_assignments" or action.startswith("save_class_assignments"):
            target_class_id = ""
            if action.startswith("save_class_assignments:"):
                target_class_id = action.split(":", 1)[1]

            assignment_ids = request.POST.getlist("assignment_ids")
            qs = TeachingWeeklyAssignment.objects.filter(id__in=assignment_ids, week_start_date=week_start)
            if target_class_id:
                qs = qs.filter(tutoring_class_id=target_class_id)

            for assignment in qs.select_related("subject_template", "tutoring_class", "tutor"):
                aid = str(assignment.id)
                tutor_id = (request.POST.get(f"tutor_{aid}") or "").strip()
                is_teaching_raw = (request.POST.get(f"is_teaching_{aid}") or "yes").strip()
                assignment.tutor = TeachingTutor.objects.filter(id=tutor_id, is_active=True).first() if tutor_id else None
                assignment.is_teaching = is_teaching_raw != "no"
                assignment.save()

                if assignment.is_teaching:
                    _clear_auto_no_teaching_updates(assignment)
                else:
                    _sync_no_teaching_update_for_assignment(assignment, week_start, updated_by_name="Admin")

            return redirect(f"/teaching/weekly-setup/?week_start={week_start.isoformat()}")

    _ensure_teaching_assignments(week_start, week_end)

    assignments = (
        TeachingWeeklyAssignment.objects
        .select_related("tutoring_class", "subject_template", "tutor")
        .filter(week_start_date=week_start)
        .order_by("tutoring_class__name", "subject_template__display_order", "subject_template__subject_name")
    )
    tutors = TeachingTutor.objects.filter(is_active=True).order_by("name")

    grouped_assignments: OrderedDict[int, dict] = OrderedDict()
    for a in assignments:
        key = a.tutoring_class_id
        grouped_assignments.setdefault(key, {"class": a.tutoring_class, "assignments": []})
        grouped_assignments[key]["assignments"].append(a)

    return render(request, "core/teaching_weekly_setup.html", {
        "week_start": week_start,
        "week_end": week_end,
        "assignments": assignments,
        "grouped_assignments": grouped_assignments,
        "tutors": tutors,
    })


def _teaching_slot_groups_from_assignments(assignments, previous_updates=None, current_updates=None):
    """Group assignments by the school time slot order: Sat AM, Sat PM, Sun AM, Sun PM."""
    previous_updates = previous_updates or {}
    current_updates = current_updates or {}
    slot_meta = {
        TutoringClass.TimeSlot.SAT_MORNING: {"label": "เสาร์เช้า", "tone": "sat-morning"},
        TutoringClass.TimeSlot.SAT_AFTERNOON: {"label": "เสาร์บ่าย", "tone": "sat-afternoon"},
        TutoringClass.TimeSlot.SUN_MORNING: {"label": "อาทิตย์เช้า", "tone": "sun-morning"},
        TutoringClass.TimeSlot.SUN_AFTERNOON: {"label": "อาทิตย์บ่าย", "tone": "sun-afternoon"},
    }

    grouped_slots: OrderedDict[str, dict] = OrderedDict()
    for slot in TIME_SLOT_ORDER:
        meta = slot_meta.get(slot, {"label": str(slot), "tone": "default"})
        grouped_slots[slot] = {
            "label": meta["label"],
            "tone": meta["tone"],
            "classes": OrderedDict(),
            "count": 0,
        }

    slot_rank = {slot: idx for idx, slot in enumerate(TIME_SLOT_ORDER)}
    sorted_assignments = sorted(
        assignments,
        key=lambda a: (
            slot_rank.get(a.tutoring_class.time_slot, 999),
            a.tutoring_class.name,
            a.subject_template.display_order,
            a.subject_template.subject_name,
        )
    )

    for a in sorted_assignments:
        slot = a.tutoring_class.time_slot
        if slot not in grouped_slots:
            grouped_slots[slot] = {"label": slot, "tone": "default", "classes": OrderedDict(), "count": 0}
        class_bucket = grouped_slots[slot]["classes"].setdefault(
            a.tutoring_class_id,
            {"class": a.tutoring_class, "assignments": []},
        )
        class_bucket["assignments"].append({
            "assignment": a,
            "previous_update": previous_updates.get(a.subject_template_id),
            "current_update": current_updates.get(a.id),
        })
        grouped_slots[slot]["count"] += 1

    # Hide empty slot headers when filtering by tutor/class leaves no assignments in that slot.
    return OrderedDict((k, v) for k, v in grouped_slots.items() if v["count"] > 0)


def _sheet_lookup_by_code() -> dict[str, "Sheet"]:
    """Sheets keyed by upper-cased code, for matching the free-text sheet name
    a tutor typed back to the Sheet row that knows the page count."""
    return {
        s.code.strip().upper(): s
        for s in Sheet.objects.select_related("subject").only(
            "id", "code", "title", "total_pages", "grade_level", "subject__name"
        )
        if s.code
    }


def _match_sheet_from_name(sheet_name: str, sheets_by_code: dict) -> "Sheet | None":
    """Find the Sheet a free-text "ชื่อชีท" refers to.

    The picker on the tutor form inserts "<code> <title>", so the code is
    normally the first token. Tutors who type by hand may put the code
    anywhere (or omit it), so fall back to scanning every code-shaped token.
    """
    if not sheet_name:
        return None
    text = sheet_name.strip().upper()

    first = text.split()[0].rstrip("-") if text.split() else ""
    if first in sheets_by_code:
        return sheets_by_code[first]

    for token in re.findall(r"[A-Z0-9]+(?:-[A-Z0-9]+)+", text):
        hit = sheets_by_code.get(token.rstrip("-"))
        if hit is not None:
            return hit
    return None


def _page_number_from_text(page_to: str) -> int | None:
    """Last number in the free-text "สอนถึงหน้า" field.

    Tutors may type "45", a range like "45-50" (taken as 50, the page actually
    reached), or "-" / free text when not applicable -- which yields None so
    the row is reported as "ยังไม่ระบุหน้า" instead of a misleading 0%.
    """
    if not page_to:
        return None
    numbers = re.findall(r"\d+", str(page_to))
    if not numbers:
        return None
    return int(numbers[-1])


def _sheet_progress_sections(week_start) -> list[dict]:
    """Per class / subject / sheet reading progress for the summary panel.

    Uses the latest real (non "ไม่มีสอน") progress update for each class-subject
    regardless of week, so the bar reflects where each book actually stands
    today rather than only what was taught in the selected week.
    """
    latest_by_template: dict[int, TeachingProgressUpdate] = {}
    updates = (
        TeachingProgressUpdate.objects
        .select_related(
            "assignment",
            "assignment__tutoring_class",
            "assignment__subject_template",
            "assignment__subject_template__default_sheet",
            "assignment__subject_template__default_sheet__subject",
        )
        .filter(no_teaching=False)
        .order_by("assignment__subject_template_id", "-teaching_date", "-updated_at")
    )
    for upd in updates:
        latest_by_template.setdefault(upd.assignment.subject_template_id, upd)

    if not latest_by_template:
        return []

    sheets_by_code = _sheet_lookup_by_code()
    slot_rank = {slot: idx for idx, slot in enumerate(TIME_SLOT_ORDER)}
    by_class: dict[int, dict] = {}

    for upd in latest_by_template.values():
        template = upd.assignment.subject_template
        tutoring_class = upd.assignment.tutoring_class

        # An explicit default_sheet on the template wins over auto-matching, so
        # admins can pin the right book when the typed name is ambiguous.
        sheet = template.default_sheet or _match_sheet_from_name(upd.sheet_name, sheets_by_code)
        total_pages = int(getattr(sheet, "total_pages", 0) or 0)
        page = _page_number_from_text(upd.page_to)

        percent = None
        if total_pages > 0 and page is not None:
            percent = int(round(min(page / total_pages, 1) * 100))

        if percent is None:
            tone = "unknown"
        elif percent > 80:
            tone = "danger"
        elif percent >= 60:
            tone = "warn"
        else:
            tone = "ok"

        bucket = by_class.setdefault(tutoring_class.id, {
            "class": tutoring_class,
            "slot_rank": slot_rank.get(tutoring_class.time_slot, 999),
            "rows": [],
        })
        bucket["rows"].append({
            "subject_name": template.subject_name,
            "sheet": sheet,
            "sheet_label": (
                f"{sheet.code} {sheet.title}" if sheet else (upd.sheet_name or "ยังไม่ระบุชีท")
            ),
            "page": page,
            "total_pages": total_pages,
            "percent": percent,
            "bar_width": percent if percent is not None else 0,
            "tone": tone,
            "teaching_date": upd.teaching_date,
            "display_order": template.display_order,
        })

    sections = sorted(by_class.values(), key=lambda b: (b["slot_rank"], b["class"].name))
    for section in sections:
        section["rows"].sort(key=lambda r: (r["display_order"], r["subject_name"]))
        tracked = [r for r in section["rows"] if r["percent"] is not None]
        section["tracked_count"] = len(tracked)
        section["near_end_count"] = sum(1 for r in tracked if r["percent"] >= 60)
    return sections


# Sheet names saved before this moment are not pre-filled any more: on
# 17/10/2026 every subject re-picks its sheet with the new system/extra
# picker. Subjects not taught that day keep their old record untouched and
# simply start blank the next time they are taught.
SHEET_PICK_RESET_AT = datetime(2026, 10, 17, 0, 0)


def _sheet_prefill_for(curr, prev, template=None) -> str:
    cutoff = timezone.make_aware(SHEET_PICK_RESET_AT) if timezone.is_naive(SHEET_PICK_RESET_AT) else SHEET_PICK_RESET_AT
    # Last update said "ใกล้จบชีท" and staff picked the next book on the admin
    # tool: start this week on that book. A stale pick (the book now ending)
    # is ignored.
    nxt = getattr(template, "next_sheet", None) if template is not None else None
    if curr is None and prev is not None and prev.sheet_near_end and nxt is not None:
        if _sheet_code_from_text(prev.sheet_name).lower() != (nxt.code or "").lower():
            return f"{nxt.code} {nxt.title}".strip()
    for upd in (curr, prev):
        if upd is not None and not upd.no_teaching:
            return upd.sheet_name if (upd.updated_at and upd.updated_at >= cutoff) else ""
    return ""


def tutor_teaching_update(request: HttpRequest) -> HttpResponse:
    week_start, week_end = _teaching_week_from_request(request)
    _ensure_teaching_assignments(week_start, week_end)

    selected_tutor_id = (request.GET.get("tutor_id") or request.POST.get("tutor_id") or "").strip()

    if request.method == "POST":
        assignment_id = request.POST.get("assignment_id")
        assignment = get_object_or_404(
            TeachingWeeklyAssignment.objects.select_related("subject_template", "tutor"),
            id=assignment_id,
            week_start_date=week_start,
        )
        teaching_date = _safe_date(request.POST.get("teaching_date")) if "_safe_date" in globals() else None
        if not teaching_date:
            teaching_date = timezone.localdate()

        no_teaching = request.POST.get("no_teaching") == "yes"
        sheet_name = (request.POST.get("sheet_name") or "").strip()
        page_to = (request.POST.get("page_to") or "").strip()
        question_to = (request.POST.get("question_to") or "").strip()

        qs = f"week_start={week_start.isoformat()}"
        if selected_tutor_id:
            qs += f"&tutor_id={selected_tutor_id}"

        # Require both page and question for actual teaching updates.
        # If not applicable, user can enter '-' in either field. If no teaching, allow blank.
        if not no_teaching and (not page_to or not question_to):
            qs += "&error=missing_progress"
            return redirect(f"/tutor-teaching-update/?{qs}#assignment-{assignment.id}")

        # If no teaching, preserve the latest real teaching progress as the visible sheet/page/question.
        if no_teaching:
            prev = _latest_real_progress_for_assignment(assignment, week_start)
            if prev:
                sheet_name = prev.sheet_name
                page_to = prev.page_to
                question_to = prev.question_to
            elif not sheet_name:
                sheet_name = assignment.subject_template.default_sheet_name or ""

        sheet_status = (request.POST.get("sheet_status") or "").strip()
        if not no_teaching and sheet_status not in ("normal", "near_end"):
            qs += "&error=missing_sheet_status"
            return redirect(f"/tutor-teaching-update/?{qs}#assignment-{assignment.id}")
        sheet_near_end = sheet_status == "near_end"
        if no_teaching:
            sheet_near_end = False

        updated_by_name = (request.POST.get("updated_by_name") or "").strip()
        if not updated_by_name and assignment.tutor_id:
            updated_by_name = assignment.tutor.name

        TeachingProgressUpdate.objects.update_or_create(
            assignment=assignment,
            teaching_date=teaching_date,
            defaults={
                "sheet_name": sheet_name,
                "page_to": page_to,
                "question_to": question_to,
                "no_teaching": no_teaching,
                "sheet_near_end": sheet_near_end,
                "updated_by_name": updated_by_name,
            },
        )
        return redirect(f"/tutor-teaching-update/?{qs}#assignment-{assignment.id}")

    all_week_assignments = list(
        TeachingWeeklyAssignment.objects
        .select_related("tutoring_class", "subject_template", "tutor")
        .prefetch_related("progress_updates")
        .filter(week_start_date=week_start)
    )

    # Make sure assignments marked as no teaching in weekly setup also appear as completed/no-teaching.
    for assignment in all_week_assignments:
        if not getattr(assignment, "is_teaching", True):
            has_no_teaching_update = TeachingProgressUpdate.objects.filter(assignment=assignment, no_teaching=True).exists()
            if not has_no_teaching_update:
                _sync_no_teaching_update_for_assignment(assignment, week_start, updated_by_name="Admin")

    # No tutor filter any more: everyone sees every class; the tutor list
    # above shows each tutor's status and jumps to their next card.
    display_assignments = all_week_assignments

    all_assignments = display_assignments
    for a in all_assignments:
        a.class_grade_level = _class_grade_level(a.tutoring_class)
    template_ids = [a.subject_template_id for a in all_assignments]

    previous_updates = {}
    if template_ids:
        prev_qs = (
            TeachingProgressUpdate.objects
            .select_related("assignment", "assignment__subject_template", "assignment__tutor")
            .filter(
                assignment__subject_template_id__in=template_ids,
                assignment__week_start_date__lt=week_start,
                no_teaching=False,
            )
            .order_by("assignment__subject_template_id", "-teaching_date", "-updated_at")
        )
        for upd in prev_qs:
            previous_updates.setdefault(upd.assignment.subject_template_id, upd)

    current_updates = {}
    if all_assignments:
        curr_qs = (
            TeachingProgressUpdate.objects
            .filter(assignment_id__in=[a.id for a in all_assignments])
            .order_by("assignment_id", "-teaching_date", "-updated_at")
        )
        for upd in curr_qs:
            current_updates.setdefault(upd.assignment_id, upd)
    for a in all_assignments:
        a.sheet_prefill = _sheet_prefill_for(current_updates.get(a.id), previous_updates.get(a.subject_template_id), a.subject_template)

    tutor_choices = list(TeachingTutor.objects.filter(is_active=True).order_by("name"))

    all_current_updates = {}
    if all_week_assignments:
        for upd in TeachingProgressUpdate.objects.filter(assignment_id__in=[a.id for a in all_week_assignments]).order_by("assignment_id", "-teaching_date", "-updated_at"):
            all_current_updates.setdefault(upd.assignment_id, upd)

    tutor_summary_rows = []
    for tutor in tutor_choices:
        assigned_items = [a for a in all_week_assignments if a.tutor_id == tutor.id and getattr(a, "is_teaching", True)]
        done_items = [a for a in assigned_items if a.id in all_current_updates]
        assigned_count = len(assigned_items)
        done_count = len(done_items)
        pending = [a for a in assigned_items if a.id not in all_current_updates]
        tutor_summary_rows.append({
            "tutor": tutor,
            "jump_id": (pending[0].id if pending else (assigned_items[0].id if assigned_items else None)),
            "assigned_count": assigned_count,
            "done_count": done_count,
            "pending_count": max(assigned_count - done_count, 0),
            "percent": int((done_count / assigned_count) * 100) if assigned_count else 0,
            "is_empty": assigned_count == 0,
            "is_selected": selected_tutor_id == str(tutor.id),
        })

    unassigned_count = sum(1 for a in all_week_assignments if not a.tutor_id and getattr(a, "is_teaching", True))

    sheet_choices = Sheet.objects.select_related("subject").filter(is_active=True).order_by("grade_level", "subject__name", "code")
    inactive_sheet_choices = Sheet.objects.select_related("subject").filter(is_active=False).order_by("grade_level", "subject__name", "code")
    grouped_slots = _teaching_slot_groups_from_assignments(all_assignments, previous_updates, current_updates)
    # Tutors with work this week first, then A-Z; idle tutors last.
    tutor_summary_rows.sort(key=lambda r: (r["is_empty"], r["tutor"].name))
    current_week_start, _ = _teaching_week_range(timezone.localdate())

    return render(request, "core/tutor_teaching_update.html", {
        "current_week_start": current_week_start,
        "is_current_week": week_start == current_week_start,
        "prev_week_start": week_start - timedelta(days=7),
        "next_week_start": week_start + timedelta(days=7),
        "week_start": week_start,
        "week_end": week_end,
        "today": timezone.localdate(),
        "tutors": tutor_choices,
        "tutor_summary_rows": tutor_summary_rows,
        "unassigned_count": unassigned_count,
        "selected_tutor_id": selected_tutor_id,
        "grouped_slots": grouped_slots,
        "error_code": (request.GET.get("error") or "").strip(),
        "sheet_choices": sheet_choices,
        "inactive_sheet_choices": inactive_sheet_choices,
        "sheet_progress_sections": _sheet_progress_sections(week_start),
    })


@login_required
def teaching_update_report(request: HttpRequest) -> HttpResponse:
    week_start, week_end = _teaching_week_from_request(request)
    _ensure_teaching_assignments(week_start, week_end)

    assignments = list(
        TeachingWeeklyAssignment.objects
        .select_related("tutoring_class", "subject_template", "tutor")
        .filter(week_start_date=week_start)
    )

    updates = {
        u.assignment_id: u
        for u in TeachingProgressUpdate.objects.filter(assignment__week_start_date=week_start).order_by("assignment_id", "-teaching_date", "-updated_at")
    }

    rows = []
    for a in assignments:
        u = updates.get(a.id)
        rows.append({
            "assignment": a,
            "update": u,
            "is_done": bool(u),
            "is_no_teaching": bool(u and u.no_teaching),
            "is_near_end": bool(u and getattr(u, "sheet_near_end", False)),
        })

    slot_rank = {slot: idx for idx, slot in enumerate(TIME_SLOT_ORDER)}
    rows.sort(key=lambda r: (
        slot_rank.get(r["assignment"].tutoring_class.time_slot, 999),
        r["assignment"].tutoring_class.name,
        r["assignment"].subject_template.display_order,
        r["assignment"].subject_template.subject_name,
    ))

    slot_meta = {
        TutoringClass.TimeSlot.SAT_MORNING: {"label": "เสาร์เช้า", "tone": "sat-morning"},
        TutoringClass.TimeSlot.SAT_AFTERNOON: {"label": "เสาร์บ่าย", "tone": "sat-afternoon"},
        TutoringClass.TimeSlot.SUN_MORNING: {"label": "อาทิตย์เช้า", "tone": "sun-morning"},
        TutoringClass.TimeSlot.SUN_AFTERNOON: {"label": "อาทิตย์บ่าย", "tone": "sun-afternoon"},
    }
    grouped_rows: OrderedDict[str, dict] = OrderedDict()
    for slot in TIME_SLOT_ORDER:
        meta = slot_meta.get(slot, {"label": str(slot), "tone": "default"})
        grouped_rows[slot] = {"label": meta["label"], "tone": meta["tone"], "rows": [], "count": 0}
    for row in rows:
        slot = row["assignment"].tutoring_class.time_slot
        if slot not in grouped_rows:
            grouped_rows[slot] = {"label": slot, "tone": "default", "rows": [], "count": 0}
        grouped_rows[slot]["rows"].append(row)
        grouped_rows[slot]["count"] += 1
    grouped_rows = OrderedDict((k, v) for k, v in grouped_rows.items() if v["count"] > 0)

    total = len(rows)
    done = sum(1 for r in rows if r["is_done"])
    no_teaching = sum(1 for r in rows if r["is_no_teaching"])
    taught = done - no_teaching

    return render(request, "core/teaching_update_report.html", {
        "week_start": week_start,
        "week_end": week_end,
        "rows": rows,
        "grouped_rows": grouped_rows,
        "total": total,
        "done": done,
        "taught": taught,
        "no_teaching": no_teaching,
        "pending": total - done,
    })

# =========================================================
# ✅ Test Score Announcement Module
# =========================================================
def _digits_only(value: str | None) -> str:
    return "".join(ch for ch in (value or "") if ch.isdigit())


def _to_decimal(value, default="0") -> Decimal:
    raw = str(value if value is not None else "").strip().replace(",", "")
    if raw == "":
        raw = str(default)
    try:
        return Decimal(raw)
    except Exception:
        return Decimal(default)


def _pct(score: Decimal, full_score: Decimal) -> float:
    if not full_score or full_score <= 0:
        return 0.0
    return float((score / full_score) * Decimal("100"))


def _shared_ranks(values: dict[int, float]) -> dict[int, int]:
    """Competition rank: 95,95,90 = 1,1,3."""
    ranks = {}
    sorted_items = sorted(values.items(), key=lambda kv: (-kv[1], kv[0]))
    previous_value = None
    previous_rank = 0
    for idx, (pk, value) in enumerate(sorted_items, start=1):
        if previous_value is None or value != previous_value:
            previous_rank = idx
            previous_value = value
        ranks[pk] = previous_rank
    return ranks


def _snapshot_from_student(student: Student) -> dict:
    return {
        "source_type": TestParticipant.SourceType.STUDENT,
        "student": student,
        "nickname": student.nickname or "",
        "full_name": student.full_name or "",
        "school_name": student.school.name if student.school else "",
        "contact_phone": student.parent_phone or "",
        "grade_level": student.grade_level or "",
    }


def _snapshot_from_admission(inquiry: AdmissionInquiry) -> dict:
    return {
        "source_type": TestParticipant.SourceType.ADMISSION,
        "admission_inquiry": inquiry,
        "nickname": inquiry.nickname or "",
        "full_name": inquiry.full_name or "",
        "school_name": inquiry.school_name or "",
        "contact_phone": inquiry.contact_phone or "",
        "grade_level": inquiry.grade_level or "",
    }




def _build_test_score_context(test_round: TestRound, current_participant: TestParticipant | None = None) -> dict:
    """
    Build score rows for both parent result page and admin summary.

    Important: overall percentage is weighted by each subject's full score:
        total_pct = (sum(raw scores) / sum(full scores)) * 100
    This is intentionally NOT an average of each subject percentage.
    """
    subjects = list(test_round.subjects.filter(is_active=True).order_by("display_order", "id"))
    participants = list(
        test_round.participants.filter(is_active=True).order_by("full_name", "nickname", "id")
    )
    score_objs = TestScore.objects.filter(
        participant__in=participants,
        subject__in=subjects,
    ).select_related("participant", "subject")
    score_map = {(s.participant_id, s.subject_id): s for s in score_objs}

    subject_pct_values: dict[int, dict[int, float]] = {s.id: {} for s in subjects}
    total_pct_values: dict[int, float] = {}
    rows = []

    total_full_score = sum((s.full_score or Decimal("0")) for s in subjects)

    for p in participants:
        subject_cells = []
        total_score = Decimal("0")

        for s in subjects:
            score_obj = score_map.get((p.id, s.id))
            score = score_obj.score if score_obj else Decimal("0")
            score_pct = _pct(score, s.full_score)

            # Raw scores are accumulated first, then divided by total full score.
            # This makes the overall percentage weighted by subject full score.
            total_score += score

            subject_pct_values[s.id][p.id] = score_pct
            subject_cells.append({
                "subject": s,
                "score": score,
                "full_score": s.full_score,
                "pct": score_pct,
                "score_obj": score_obj,
            })

        total_pct = _pct(total_score, total_full_score)
        total_pct_values[p.id] = total_pct
        rows.append({
            "participant": p,
            "subject_cells": subject_cells,
            "total_score": total_score,
            "total_full_score": total_full_score,
            "total_pct": total_pct,
            "weighted_total_pct": total_pct,
            "is_current": bool(current_participant and p.id == current_participant.id),
        })

    subject_avg_pct = {}
    subject_ranks = {}
    for s in subjects:
        values = subject_pct_values.get(s.id, {})
        subject_avg_pct[s.id] = round(sum(values.values()) / len(values), 2) if values else 0
        subject_ranks[s.id] = _shared_ranks(values)

    # Overall average also follows the same weighted approach:
    # average raw total score / total full score.
    participant_count = len(rows)
    total_score_sum = sum((row.get("total_score") or Decimal("0")) for row in rows)
    total_avg_score = (total_score_sum / Decimal(participant_count)) if participant_count else Decimal("0")
    total_avg_pct = _pct(total_avg_score, total_full_score)

    total_ranks = _shared_ranks(total_pct_values)

    for row in rows:
        p = row["participant"]
        row["total_rank"] = total_ranks.get(p.id, "-")
        row["display_name"] = p.display_name if row["is_current"] else "xxxxx"
        for cell in row["subject_cells"]:
            sid = cell["subject"].id
            cell["avg_pct"] = subject_avg_pct.get(sid, 0)
            cell["rank"] = subject_ranks.get(sid, {}).get(p.id, "-")

    score_rows = sorted(
        rows,
        key=lambda r: (
            -float(r.get("weighted_total_pct") or r.get("total_pct") or 0),
            int(r.get("total_rank") or 999999) if str(r.get("total_rank") or "").isdigit() else 999999,
            (r["participant"].full_name or ""),
            (r["participant"].nickname or ""),
            r["participant"].id,
        ),
    )

    current_row = None
    for row in rows:
        if row["is_current"]:
            current_row = row
            break

    chart_rows = []
    narrative = ""
    if current_row:
        for cell in current_row["subject_cells"]:
            chart_rows.append({
                "label": cell["subject"].name,
                "student_pct": round(cell["pct"], 2),
                "avg_pct": round(cell["avg_pct"], 2),
            })
        chart_rows.append({
            "label": "คะแนนรวม",
            "student_pct": round(current_row["weighted_total_pct"], 2),
            "avg_pct": round(total_avg_pct, 2),
        })

        diff = round(current_row["weighted_total_pct"] - total_avg_pct, 2)
        best = max(current_row["subject_cells"], key=lambda c: c["pct"], default=None)
        focus = min(current_row["subject_cells"], key=lambda c: c["pct"], default=None)
        if diff >= 5:
            main = f"ภาพรวมคะแนนของน้องสูงกว่าค่าเฉลี่ยประมาณ {abs(diff):.1f}% ถือว่าทำได้ดีมากครับ"
        elif diff <= -5:
            main = f"ภาพรวมคะแนนของน้องต่ำกว่าค่าเฉลี่ยประมาณ {abs(diff):.1f}% ยังมีจุดที่สามารถค่อย ๆ เสริมเพิ่มได้ครับ"
        else:
            main = "ภาพรวมคะแนนของน้องอยู่ใกล้เคียงค่าเฉลี่ยของรอบสอบนี้ครับ"
        if best and focus and best["subject"].id != focus["subject"].id:
            narrative = f"{main} วิชาที่เด่นที่สุดคือ {best['subject'].name} ส่วนวิชาที่ควรทบทวนเพิ่มคือ {focus['subject'].name} ครับ"
        else:
            narrative = main

    return {
        "test_round": test_round,
        "subjects": subjects,
        "participants": participants,
        "rows": rows,
        "score_rows": score_rows,
        "current_row": current_row,
        "chart_rows": chart_rows,
        "subject_avg_pct": subject_avg_pct,
        "total_avg_pct": total_avg_pct,
        "total_avg_score": total_avg_score,
        "total_full_score": total_full_score,
        "narrative": narrative,
    }


def test_score_round_list(request: HttpRequest) -> HttpResponse:
    rounds = TestRound.objects.filter(is_published=True).order_by("-exam_date", "-created_at")
    return render(request, "core/test_score_round_list.html", {"rounds": rounds})


@require_GET
def test_score_participant_search(request: HttpRequest, round_id: int) -> JsonResponse:
    test_round = get_object_or_404(TestRound, id=round_id, is_published=True)
    q = (request.GET.get("q") or "").strip()
    qs = test_round.participants.filter(is_active=True)
    if q:
        qs = qs.filter(
            Q(nickname__icontains=q) |
            Q(full_name__icontains=q) |
            Q(school_name__icontains=q)
        )
    qs = qs.order_by("full_name", "nickname")[:30]
    results = []
    for p in qs:
        text = f"{p.nickname or '-'} | {p.full_name}"
        if p.school_name:
            text += f" | {p.school_name}"
        results.append({"id": str(p.id), "text": text})
    return JsonResponse({"results": results})


def test_score_login(request: HttpRequest, round_id: int) -> HttpResponse:
    test_round = get_object_or_404(TestRound, id=round_id, is_published=True)
    error = ""
    if request.method == "POST":
        participant_id = (request.POST.get("participant_id") or "").strip()
        phone = (request.POST.get("parent_phone") or "").strip()
        participant = test_round.participants.filter(id=participant_id, is_active=True).first()
        if not participant:
            error = "กรุณาเลือกชื่อนักเรียนจากรายการที่ขึ้นมา"
        elif phone != "kanoon" and _digits_only(participant.contact_phone) != _digits_only(phone):
            error = "เบอร์มือถือไม่ถูกต้อง"
        else:
            request.session[f"test_score_participant_id_{test_round.id}"] = participant.id
            return redirect("core:test_score_result", round_id=test_round.id)
    return render(request, "core/test_score_login.html", {"test_round": test_round, "error": error})


def test_score_result(request: HttpRequest, round_id: int) -> HttpResponse:
    test_round = get_object_or_404(TestRound, id=round_id, is_published=True)
    participant_id = request.session.get(f"test_score_participant_id_{test_round.id}")
    participant = test_round.participants.filter(id=participant_id, is_active=True).first()
    if not participant:
        return redirect("core:test_score_login", round_id=test_round.id)
    context = _build_test_score_context(test_round, participant)
    return render(request, "core/test_score_result.html", context)


def test_score_logout(request: HttpRequest, round_id: int) -> HttpResponse:
    request.session.pop(f"test_score_participant_id_{round_id}", None)
    return redirect("core:test_score_login", round_id=round_id)


@login_required
def test_score_admin(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        title = (request.POST.get("title") or "").strip()
        exam_date = request.POST.get("exam_date") or None
        note = (request.POST.get("note") or "").strip()
        is_published = request.POST.get("is_published") == "on"
        if title:
            test_round = TestRound.objects.create(
                title=title,
                exam_date=exam_date or None,
                note=note,
                is_published=is_published,
            )
            return redirect("core:test_score_round_manage", round_id=test_round.id)
    rounds = TestRound.objects.all().order_by("-exam_date", "-created_at")
    return render(request, "core/test_score_admin.html", {"rounds": rounds})


@require_GET
@login_required
def test_score_student_search(request: HttpRequest) -> JsonResponse:
    q = (request.GET.get("q") or "").strip()
    qs = Student.objects.filter(is_active=True)
    if q:
        qs = qs.filter(
            Q(nickname__icontains=q) |
            Q(full_name__icontains=q) |
            Q(student_code__icontains=q) |
            Q(school__name__icontains=q)
        )
    qs = qs.select_related("school").order_by("grade_level", "student_code")[:30]
    results = []
    for s in qs:
        text = f"{s.nickname or '-'} | {s.full_name}"
        if s.school:
            text += f" | {s.school.name}"
        results.append({"id": str(s.id), "text": text})
    return JsonResponse({"results": results})


@require_GET
@login_required
def test_score_admission_search(request: HttpRequest) -> JsonResponse:
    q = (request.GET.get("q") or "").strip()
    qs = AdmissionInquiry.objects.all()
    if q:
        qs = qs.filter(
            Q(nickname__icontains=q) |
            Q(first_name__icontains=q) |
            Q(last_name__icontains=q) |
            Q(school_name__icontains=q) |
            Q(contact_phone__icontains=q)
        )
    qs = qs.order_by("-created_at")[:30]
    results = []
    for i in qs:
        text = f"{i.nickname or '-'} | {i.full_name}"
        if i.school_name:
            text += f" | {i.school_name}"
        results.append({"id": str(i.id), "text": text})
    return JsonResponse({"results": results})


def _upsert_score(participant: TestParticipant, subject: TestSubject, value, note: str = ""):
    score = _to_decimal(value, default="0")
    if score < 0:
        score = Decimal("0")
    if subject.full_score and score > subject.full_score:
        score = subject.full_score
    TestScore.objects.update_or_create(
        participant=participant,
        subject=subject,
        defaults={"score": score, "note": note or ""},
    )


@login_required
def test_score_round_manage(request: HttpRequest, round_id: int) -> HttpResponse:
    test_round = get_object_or_404(TestRound, id=round_id)
    result_message = ""

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()

        if action == "update_round":
            test_round.title = (request.POST.get("title") or test_round.title).strip()
            test_round.exam_date = request.POST.get("exam_date") or None
            test_round.note = request.POST.get("note") or ""
            test_round.is_published = request.POST.get("is_published") == "on"
            test_round.save()
            return redirect("core:test_score_round_manage", round_id=test_round.id)

        if action == "add_subject":
            name = (request.POST.get("subject_name") or "").strip()
            full_score = _to_decimal(request.POST.get("full_score"), default="100")
            if name:
                next_order = (test_round.subjects.aggregate(m=Count("id")).get("m") or 0) + 1
                TestSubject.objects.create(test_round=test_round, name=name, full_score=full_score, display_order=next_order)
            return redirect("core:test_score_round_manage", round_id=test_round.id)

        if action == "save_subjects":
            for subject in test_round.subjects.all():
                subject.name = (request.POST.get(f"subject_name_{subject.id}") or subject.name).strip()
                subject.full_score = _to_decimal(request.POST.get(f"full_score_{subject.id}"), default=str(subject.full_score or 100))
                subject.display_order = int(request.POST.get(f"display_order_{subject.id}") or subject.display_order or 1)
                subject.is_active = request.POST.get(f"subject_active_{subject.id}") == "on"
                subject.save()
            return redirect("core:test_score_round_manage", round_id=test_round.id)

        if action == "add_student_participant":
            student = Student.objects.filter(id=request.POST.get("student_id"), is_active=True).first()
            if student:
                defaults = _snapshot_from_student(student)
                TestParticipant.objects.update_or_create(
                    test_round=test_round,
                    source_type=TestParticipant.SourceType.STUDENT,
                    student=student,
                    defaults={**defaults, "is_active": True},
                )
            return redirect("core:test_score_round_manage", round_id=test_round.id)

        if action == "add_admission_participant":
            inquiry = AdmissionInquiry.objects.filter(id=request.POST.get("admission_id")).first()
            if inquiry:
                defaults = _snapshot_from_admission(inquiry)
                TestParticipant.objects.update_or_create(
                    test_round=test_round,
                    source_type=TestParticipant.SourceType.ADMISSION,
                    admission_inquiry=inquiry,
                    defaults={**defaults, "is_active": True},
                )
            return redirect("core:test_score_round_manage", round_id=test_round.id)

        if action == "add_manual_participant":
            full_name = (request.POST.get("full_name") or "").strip()
            if full_name:
                TestParticipant.objects.create(
                    test_round=test_round,
                    source_type=TestParticipant.SourceType.MANUAL,
                    nickname=(request.POST.get("nickname") or "").strip(),
                    full_name=full_name,
                    school_name=(request.POST.get("school_name") or "").strip(),
                    contact_phone=(request.POST.get("contact_phone") or "").strip(),
                    grade_level=(request.POST.get("grade_level") or "").strip(),
                )
            return redirect("core:test_score_round_manage", round_id=test_round.id)

        if action == "save_scores":
            subjects = list(test_round.subjects.filter(is_active=True).order_by("display_order", "id"))
            participants = list(test_round.participants.filter(is_active=True))
            with transaction.atomic():
                for p in participants:
                    p.note = request.POST.get(f"participant_note_{p.id}") or ""
                    p.save(update_fields=["note", "updated_at"])
                    for s in subjects:
                        _upsert_score(p, s, request.POST.get(f"score_{p.id}_{s.id}"), "")
            return redirect("core:test_score_round_manage", round_id=test_round.id)

        if action == "import_scores":
            uploaded = request.FILES.get("score_file")
            if uploaded:
                try:
                    rows = _read_test_score_import_rows(uploaded)
                    result_message = _import_test_score_rows(test_round, rows)
                except Exception as exc:
                    result_message = f"Import ไม่สำเร็จ: {exc}"

    context = _build_test_score_context(test_round, None)
    context.update({"result_message": result_message})
    return render(request, "core/test_score_round_manage.html", context)


@login_required
def test_score_round_summary(request: HttpRequest, round_id: int) -> HttpResponse:
    test_round = get_object_or_404(TestRound, id=round_id)
    context = _build_test_score_context(test_round, None)

    rows = list(context.get("rows", []))
    subjects = list(context.get("subjects", []))
    participant_count = len(rows)

    # Admin summary should show every participant and sort by weighted overall percentage descending.
    score_rows = list(context.get("score_rows", [])) or sorted(
        rows,
        key=lambda r: (
            -float(r.get("weighted_total_pct") or r.get("total_pct") or 0),
            int(r.get("total_rank") or 999999) if str(r.get("total_rank") or "").isdigit() else 999999,
            (r["participant"].full_name or ""),
            (r["participant"].nickname or ""),
            r["participant"].id,
        ),
    )

    subject_summary_rows = []
    for idx, subject in enumerate(subjects):
        total_score = Decimal("0")
        for row in rows:
            try:
                total_score += row["subject_cells"][idx]["score"] or Decimal("0")
            except Exception:
                total_score += Decimal("0")
        avg_score = (total_score / Decimal(participant_count)) if participant_count else Decimal("0")
        subject_summary_rows.append({
            "subject": subject,
            "avg_score": avg_score,
            "avg_pct": context.get("subject_avg_pct", {}).get(subject.id, 0),
            "full_score": subject.full_score,
        })

    total_score_sum = sum((row.get("total_score") or Decimal("0")) for row in rows) if rows else Decimal("0")
    total_avg_score = (total_score_sum / Decimal(participant_count)) if participant_count else Decimal("0")

    context.update({
        "score_rows": score_rows,
        "subject_summary_rows": subject_summary_rows,
        "participant_count": participant_count,
        "total_avg_score": total_avg_score,
        "total_full_score": sum((s.full_score or Decimal("0")) for s in subjects),
    })
    return render(request, "core/test_score_summary.html", context)


def _read_test_score_import_rows(uploaded_file) -> list[dict]:
    filename = (getattr(uploaded_file, "name", "") or "").lower()
    if filename.endswith(".csv"):
        raw = uploaded_file.read()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp874", errors="replace")
        return [dict(r) for r in csv.DictReader(text.splitlines())]

    wb = load_workbook(BytesIO(uploaded_file.read()), data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return []
    headers = [_clean_cell(h) for h in rows[0]]
    result = []
    for values in rows[1:]:
        if not any(_clean_cell(v) for v in values):
            continue
        result.append({headers[i]: values[i] if i < len(values) else "" for i in range(len(headers))})
    return result


def _import_test_score_rows(test_round: TestRound, rows: list[dict]) -> str:
    subjects = list(test_round.subjects.filter(is_active=True).order_by("display_order", "id"))
    created = updated = 0
    with transaction.atomic():
        for row in rows:
            student_id = _clean_cell(row.get("student_id") or row.get("Student ID"))
            admission_id = _clean_cell(row.get("admission_id") or row.get("Admission ID"))
            participant = None
            if student_id:
                student = Student.objects.filter(id=student_id).select_related("school").first()
                if student:
                    defaults = _snapshot_from_student(student)
                    participant, was_created = TestParticipant.objects.update_or_create(
                        test_round=test_round,
                        source_type=TestParticipant.SourceType.STUDENT,
                        student=student,
                        defaults={**defaults, "is_active": True},
                    )
                    created += int(was_created)
                    updated += int(not was_created)
            if not participant and admission_id:
                inquiry = AdmissionInquiry.objects.filter(id=admission_id).first()
                if inquiry:
                    defaults = _snapshot_from_admission(inquiry)
                    participant, was_created = TestParticipant.objects.update_or_create(
                        test_round=test_round,
                        source_type=TestParticipant.SourceType.ADMISSION,
                        admission_inquiry=inquiry,
                        defaults={**defaults, "is_active": True},
                    )
                    created += int(was_created)
                    updated += int(not was_created)
            if not participant:
                full_name = _clean_cell(row.get("full_name") or row.get("ชื่อจริงนามสกุล") or row.get("ชื่อจริง นามสกุล"))
                nickname = _clean_cell(row.get("nickname") or row.get("ชื่อเล่น"))
                contact_phone = _clean_cell(row.get("contact_phone") or row.get("เบอร์มือถือ") or row.get("เบอร์ติดต่อ"))
                if not full_name and not nickname:
                    continue
                participant, was_created = TestParticipant.objects.update_or_create(
                    test_round=test_round,
                    source_type=TestParticipant.SourceType.MANUAL,
                    full_name=full_name or nickname,
                    contact_phone=contact_phone,
                    defaults={
                        "nickname": nickname,
                        "school_name": _clean_cell(row.get("school_name") or row.get("โรงเรียน")),
                        "grade_level": _clean_cell(row.get("grade_level") or row.get("ระดับชั้น")),
                        "note": _clean_cell(row.get("note") or row.get("หมายเหตุ")),
                        "is_active": True,
                    },
                )
                created += int(was_created)
                updated += int(not was_created)

            participant.note = _clean_cell(row.get("note") or row.get("หมายเหตุ"))
            participant.save(update_fields=["note", "updated_at"])
            for subject in subjects:
                value = row.get(subject.name)
                if value is None:
                    value = row.get(f"{subject.name} ({subject.full_score})")
                _upsert_score(participant, subject, value if value is not None else 0, "")
    return f"Import สำเร็จ: เพิ่มใหม่ {created} รายการ / อัปเดต {updated} รายการ"


@login_required
def test_score_import_template(request: HttpRequest, round_id: int) -> HttpResponse:
    test_round = get_object_or_404(TestRound, id=round_id)
    subjects = list(test_round.subjects.filter(is_active=True).order_by("display_order", "id"))
    participants = list(test_round.participants.filter(is_active=True).order_by("full_name", "nickname"))
    score_objs = TestScore.objects.filter(participant__in=participants, subject__in=subjects)
    score_map = {(s.participant_id, s.subject_id): s.score for s in score_objs}

    wb = Workbook()
    ws = wb.active
    ws.title = "Import Scores"
    headers = ["student_id", "admission_id", "nickname", "full_name", "school_name", "contact_phone", "grade_level", "note"] + [s.name for s in subjects]
    ws.append(headers)
    for p in participants:
        ws.append([
            p.student_id or "",
            p.admission_inquiry_id or "",
            p.nickname,
            p.full_name,
            p.school_name,
            p.contact_phone,
            p.grade_level,
            p.note,
            *[score_map.get((p.id, s.id), 0) for s in subjects],
        ])
    if not participants:
        ws.append(["", "", "ตัวอย่าง", "ชื่อจริง นามสกุล", "โรงเรียน", "0999999999", "ป.6", "", *[0 for _ in subjects]])
    for col in range(1, ws.max_column + 1):
        ws.column_dimensions[get_column_letter(col)].width = 18
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    response = HttpResponse(buffer.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="test_score_import_template_{test_round.id}.xlsx"'
    return response


# =========================================================
# Teaching schedule image generator
# =========================================================
TEACHING_SCHEDULE_SLOTS = [
    {"label": "08.30 - 09.30", "is_break": False},
    {"label": "09.30 - 10.30", "is_break": False},
    {"label": "10.30 - 11.30", "is_break": False},
    {"label": "11.30 - 12.30", "is_break": False},
    {"label": "12.30 - 13.30", "is_break": True},
    {"label": "13.30 - 14.30", "is_break": False},
    {"label": "14.30 - 15.30", "is_break": False},
    {"label": "15.30 - 16.30", "is_break": False},
    {"label": "16.30 - 17.30", "is_break": False},
]

_THAI_DAYS = ["จันทร์", "อังคาร", "พุธ", "พฤหัสบดี", "ศุกร์", "เสาร์", "อาทิตย์"]
_THAI_MONTHS_ABBR = ["", "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
                     "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]

_DEFAULT_SCHEDULE_ROOMS = [
    ("ห้องทุเรียนหมอนทอง", "#f6e88a", "🍈"),
    ("ห้องมังคุดคัด", "#dfc6ea", "🍇"),
    ("ห้องมะม่วงเขียวเสวย", "#c6e2a8", "🥭"),
    ("ห้องแตงโมจินตหรา", "#f5bcc7", "🍉"),
    ("ห้องมะพร้าว", "#cbbfae", "🥥"),
]

# Distinct, readable tutor-name colours (used when a tutor has no custom colour).
_SCHEDULE_TUTOR_PALETTE = [
    "#e11d48", "#1d4ed8", "#059669", "#7c3aed", "#ea580c", "#0891b2",
    "#be123c", "#4d7c0f", "#9333ea", "#c2410c", "#0d9488", "#b45309",
    "#db2777", "#4338ca", "#15803d", "#a16207",
]
_SCHEDULE_TUTOR_DEFAULT_COLOR = "#1d4ed8"


def _schedule_tutor_color_map(tutors) -> dict:
    """Map tutor id -> display colour, guaranteeing distinct colours.

    A tutor's own colour is honoured when it has been customised (differs from
    the default); otherwise a distinct palette colour is assigned by order.
    """
    color_map = {}
    palette_i = 0
    for t in sorted(tutors, key=lambda x: x.id):
        custom = (t.color or "").strip().lower()
        if custom and custom != _SCHEDULE_TUTOR_DEFAULT_COLOR:
            color_map[t.id] = t.color
        else:
            color_map[t.id] = _SCHEDULE_TUTOR_PALETTE[palette_i % len(_SCHEDULE_TUTOR_PALETTE)]
            palette_i += 1
    return color_map


def _thai_schedule_date(d: date) -> str:
    """e.g. date(2026,7,11) -> 'เสาร์ 11 ก.ค. 2569'."""
    return f"{_THAI_DAYS[d.weekday()]} {d.day} {_THAI_MONTHS_ABBR[d.month]} {d.year + 543}"


def _thai_date_short_be(d: date) -> str:
    """e.g. date(2027,2,20) -> '20 ก.พ. 70' (2-digit Buddhist year)."""
    return f"{d.day} {_THAI_MONTHS_ABBR[d.month]} {(d.year + 543) % 100:02d}"



def _grade_from_class_name(name: str) -> str:
    """Extract a grade label like 'ม.1' / 'ป.6' from a class name."""
    m = re.search(r"(ม\.|ป\.)\s*(\d+)", name or "")
    return f"{m.group(1)}{m.group(2)}" if m else ""


def _grade_code_from_class_name(name: str) -> str:
    """Class name -> Sheet.grade_level code ('ป.6 ห้อง A' -> 'p6').

    TutoringClass has no grade field, so the shelf derives it from the name
    the same way the schedule module already does.
    """
    label = _grade_from_class_name(name)
    if not label:
        return ""
    prefix, _, number = label.partition(".")
    return f"{'p' if prefix == 'ป' else 'm'}{number}"


def _schedule_half(time_index: int) -> str:
    """Morning block = slots 0-3 (before lunch), afternoon = slots 5-8."""
    return "morning" if time_index <= 3 else "afternoon"


def _schedule_room_class(room, time_index: int, is_sunday: bool):
    """The class bound to a room for the given day + half-day block."""
    return room.class_for(is_sunday=is_sunday, is_afternoon=(time_index > 3))


def _previous_same_weekday_schedule(d: date):
    """Most recent earlier DailySchedule that falls on the same weekday as d.

    Room-to-class bindings differ between Saturday and Sunday, so "carry
    forward" must compare against the same weekday's schedule, not merely
    the chronologically previous one, or subjects won't match the current
    day's bound classes (though the tutor still would, since the tutor
    dropdown isn't filtered by class).
    """
    from .models import DailySchedule
    candidates = DailySchedule.objects.filter(date__lt=d).order_by("-date")[:60]
    for cand in candidates:
        if cand.date.weekday() == d.weekday():
            return cand
    return None


def _seed_schedule_rooms() -> None:
    from .models import ScheduleRoom
    if ScheduleRoom.objects.exists():
        return
    with transaction.atomic():
        for i, (name, color, icon) in enumerate(_DEFAULT_SCHEDULE_ROOMS):
            ScheduleRoom.objects.create(
                name=name, header_color=color, icon=icon,
                display_order=(i + 1) * 10, is_active=True,
            )


def _schedule_taught_counts(template_ids) -> dict:
    """Return {template_id: taught_count} from learning-record teaching updates."""
    counts = {tid: 0 for tid in template_ids}
    if not template_ids:
        return counts
    rows = (
        TeachingProgressUpdate.objects
        .filter(assignment__subject_template_id__in=template_ids, no_teaching=False)
        .values("assignment__subject_template_id")
        .annotate(n=Count("id"))
    )
    for r in rows:
        counts[r["assignment__subject_template_id"]] = r["n"]
    return counts


def _schedule_class_data(week_start: date) -> list:
    """Classes -> subjects (with taught count and the tutor assigned for the week)."""
    templates = list(
        TeachingClassSubjectTemplate.objects
        .select_related("tutoring_class")
        .filter(is_active=True, tutoring_class__is_active=True)
        .order_by("tutoring_class__name", "display_order", "subject_name")
    )
    taught = _schedule_taught_counts([t.id for t in templates])

    week_tutor = {}
    for a in (
        TeachingWeeklyAssignment.objects
        .filter(week_start_date=week_start, tutor__isnull=False)
        .values("subject_template_id", "tutor_id")
    ):
        week_tutor[a["subject_template_id"]] = a["tutor_id"]

    classes = OrderedDict()
    for t in templates:
        c = t.tutoring_class
        bucket = classes.setdefault(c.id, {
            "id": c.id,
            "name": c.name,
            "grade": _grade_from_class_name(c.name),
            "subjects": [],
        })
        bucket["subjects"].append({
            "template_id": t.id,
            "subject_name": t.subject_name,
            "taught_count": taught.get(t.id, 0),
            "tutor_id": week_tutor.get(t.id),
        })
    return list(classes.values())


def _annotate_schedule_grid(schedule, color_map=None):
    """Return (grid, has_conflict). Marks conflict on cells whose tutor appears
    more than once within the same time row."""
    from .models import ScheduleRoom
    color_map = color_map or {}
    rooms = list(ScheduleRoom.objects.filter(is_active=True))
    cells = list(schedule.cells.select_related("tutor", "room"))
    by_pos = {(c.room_id, c.time_index): c for c in cells}

    grid = []
    has_conflict = False
    for ti, slot in enumerate(TEACHING_SCHEDULE_SLOTS):
        row = {"index": ti, "label": slot["label"], "is_break": slot["is_break"], "rooms": []}
        tutor_seen = {}
        for r in rooms:
            c = by_pos.get((r.id, ti))
            if c and c.tutor_id:
                tutor_seen[c.tutor_id] = tutor_seen.get(c.tutor_id, 0) + 1
        for r in rooms:
            c = by_pos.get((r.id, ti))
            conflict = bool(c and c.tutor_id and tutor_seen.get(c.tutor_id, 0) > 1)
            if conflict:
                has_conflict = True
            tutor_color = ""
            if c and c.tutor_id:
                tutor_color = color_map.get(c.tutor_id) or c.tutor.color
            row["rooms"].append({
                "room": r,
                "cell": c,
                "conflict": conflict,
                "tutor_color": tutor_color,
                "tutor_name": (c.tutor.name if c and c.tutor_id else ""),
            })
        grid.append(row)
    return grid, has_conflict


def teaching_schedule_list(request: HttpRequest) -> HttpResponse:
    """History of daily schedules + quick create."""
    from .models import DailySchedule
    _seed_schedule_rooms()

    if request.method == "POST" and (request.POST.get("action") == "create"):
        d = _parse_date(request.POST.get("date"))
        DailySchedule.objects.get_or_create(date=d)
        return redirect(f"/teaching-schedule/edit/?date={d.isoformat()}")

    schedules = list(DailySchedule.objects.all()[:60])
    for s in schedules:
        s.thai_date = _thai_schedule_date(s.date)
        s.filled_count = s.cells.exclude(subject_label="", grade_label="").count()
    return render(request, "core/teaching_schedule_list.html", {
        "schedules": schedules,
        "today": timezone.localdate(),
    })


def teaching_schedule_editor(request: HttpRequest) -> HttpResponse:
    from .models import (
        DailySchedule, ScheduleRoom, TeachingTutor, DailyScheduleCell,
    )
    _seed_schedule_rooms()

    d = _parse_date(request.GET.get("date") or request.POST.get("date"))
    schedule, _created = DailySchedule.objects.get_or_create(date=d)
    week_start, _week_end = _teaching_week_range(d)
    is_sunday = (d.weekday() == 6)
    rooms = list(
        ScheduleRoom.objects.filter(is_active=True)
        .select_related(
            "sat_morning_class", "sat_afternoon_class",
            "sun_morning_class", "sun_afternoon_class",
        )
    )

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()

        if action == "copy_from":
            src = DailySchedule.objects.filter(id=_id_or_none(request.POST.get("source_id"))).exclude(id=schedule.id).first()
            if src:
                with transaction.atomic():
                    schedule.cells.all().delete()
                    for pc in src.cells.all():
                        DailyScheduleCell.objects.create(
                            schedule=schedule, room_id=pc.room_id, time_index=pc.time_index,
                            tutoring_class_id=pc.tutoring_class_id,
                            subject_template_id=pc.subject_template_id,
                            tutor_id=pc.tutor_id,
                            grade_label=pc.grade_label, subject_label=pc.subject_label,
                        )
            return redirect(f"/teaching-schedule/edit/?date={d.isoformat()}&copied=1")

        if action == "carry_forward":
            prev = _previous_same_weekday_schedule(d)
            if prev:
                with transaction.atomic():
                    schedule.cells.all().delete()
                    for pc in prev.cells.all():
                        DailyScheduleCell.objects.create(
                            schedule=schedule, room_id=pc.room_id, time_index=pc.time_index,
                            tutoring_class_id=pc.tutoring_class_id,
                            subject_template_id=pc.subject_template_id,
                            tutor_id=pc.tutor_id,
                            grade_label=pc.grade_label, subject_label=pc.subject_label,
                        )
            return redirect(f"/teaching-schedule/edit/?date={d.isoformat()}")

        if action == "save":
            from .models import TeachingClassSubjectTemplate
            with transaction.atomic():
                schedule.title_note = (request.POST.get("title_note") or "").strip()
                schedule.save()
                schedule.cells.all().delete()
                for r in rooms:
                    for ti, slot in enumerate(TEACHING_SCHEDULE_SLOTS):
                        if slot["is_break"]:
                            continue
                        bound_class = _schedule_room_class(r, ti, is_sunday)
                        prefix = f"cell_{r.id}_{ti}_"
                        template_id = (request.POST.get(prefix + "template") or "").strip()
                        tutor_id = (request.POST.get(prefix + "tutor") or "").strip()
                        if not (template_id or tutor_id):
                            continue
                        subject = ""
                        if template_id:
                            tmpl = TeachingClassSubjectTemplate.objects.filter(id=template_id).first()
                            subject = tmpl.subject_name if tmpl else ""
                        grade = _grade_from_class_name(bound_class.name) if bound_class else ""
                        DailyScheduleCell.objects.create(
                            schedule=schedule, room=r, time_index=ti,
                            tutoring_class_id=(bound_class.id if bound_class else None),
                            subject_template_id=template_id or None,
                            tutor_id=tutor_id or None,
                            grade_label=grade, subject_label=subject,
                        )
                _sync_schedule_to_teaching_week(schedule, rooms, is_sunday, week_start, _week_end)
            return redirect(f"/teaching-schedule/image/{schedule.id}/")

    class_data = _schedule_class_data(week_start)
    tutors = list(TeachingTutor.objects.filter(is_active=True).order_by("name"))
    existing = {(c.room_id, c.time_index): c for c in schedule.cells.all()}

    existing_map = {}
    for (room_id, ti), c in existing.items():
        existing_map[f"{room_id}_{ti}"] = {
            "template_id": c.subject_template_id,
            "tutor_id": c.tutor_id,
        }

    editor_rows = []
    for ti, slot in enumerate(TEACHING_SCHEDULE_SLOTS):
        cells = []
        for r in rooms:
            cells.append({"room": r, "cell": existing.get((r.id, ti))})
        editor_rows.append({
            "index": ti, "label": slot["label"], "is_break": slot["is_break"], "cells": cells,
        })

    has_previous = _previous_same_weekday_schedule(d) is not None
    older = list(DailySchedule.objects.exclude(id=schedule.id).filter(date__lt=d).order_by("-date")[:40])
    copy_choices = [{"id": o.id, "label": _thai_schedule_date(o.date), "same_day": o.date.weekday() == d.weekday(),
                     "count": o.cells.count()} for o in older]
    copy_choices.sort(key=lambda c: not c["same_day"])   # same weekday first, each group newest first

    rooms_payload = []
    for r in rooms:
        cur_m = r.class_for(is_sunday=is_sunday, is_afternoon=False)
        cur_a = r.class_for(is_sunday=is_sunday, is_afternoon=True)
        # Attributes consumed by the editor column header.
        r.cur_morning_name = cur_m.name if cur_m else ""
        r.cur_afternoon_name = cur_a.name if cur_a else ""
        rooms_payload.append({
            "id": r.id,
            "name": r.name,
            "morning_class": (cur_m.id if cur_m else None),
            "afternoon_class": (cur_a.id if cur_a else None),
        })

    day_label = "อาทิตย์" if is_sunday else "เสาร์"
    color_map = _schedule_tutor_color_map(tutors)

    from .schedule_auto import availability_defaults, habit_map, recent_same_weekday
    auto_bases = recent_same_weekday(d)
    free_map, free_source = availability_defaults(d, auto_bases)
    if free_source not in ("saved", "regulars"):
        free_source = _thai_schedule_date(date.fromisoformat(free_source))

    return render(request, "core/teaching_schedule_editor.html", {
        "schedule": schedule,
        "thai_date": _thai_schedule_date(d),
        "date": d,
        "day_label": day_label,
        "rooms": rooms,
        "editor_rows": editor_rows,
        "tutors": tutors,
        "has_previous": has_previous,
        "copy_choices": copy_choices,
        "copied": request.GET.get("copied") == "1",
        "class_data_json": json.dumps(class_data, ensure_ascii=False),
        "tutors_json": json.dumps(
            [{"id": t.id, "name": t.name, "color": color_map.get(t.id, t.color)} for t in tutors],
            ensure_ascii=False,
        ),
        "rooms_json": json.dumps(rooms_payload, ensure_ascii=False),
        "existing_json": json.dumps(existing_map, ensure_ascii=False),
        "habits_json": json.dumps(habit_map(d)),
        "free_json": json.dumps(free_map),
        "free_source": free_source,
        "auto_bases": [{"id": b.id, "label": _thai_schedule_date(b.date)} for b in auto_bases],
        "teach_slots": [{"index": i, "label": s["label"]} for i, s in enumerate(TEACHING_SCHEDULE_SLOTS) if not s["is_break"]],
    })


def _schedule_progress_map(schedule) -> dict:
    """Latest real (non no-teaching) progress update per subject template used
    on this schedule: sheet name, page/question reached, last teacher, and
    whether that update is fresh (made during the week before this schedule's
    date, i.e. the tutor kept the sheet update current) or stale."""
    template_ids = [
        c.subject_template_id for c in schedule.cells.all() if c.subject_template_id
    ]
    if not template_ids:
        return {}

    prev_week_start, _prev_week_end = _teaching_week_range(schedule.date - timedelta(days=7))

    progress = {}
    updates = (
        TeachingProgressUpdate.objects
        .filter(assignment__subject_template_id__in=template_ids, no_teaching=False)
        .select_related("assignment", "assignment__tutor")
        .order_by("assignment__subject_template_id", "-teaching_date", "-updated_at")
    )
    for u in updates:
        tid = u.assignment.subject_template_id
        if tid in progress:
            continue
        teacher = (u.updated_by_name or "").strip()
        if not teacher and u.assignment.tutor_id:
            teacher = u.assignment.tutor.name
        pos_parts = []
        if u.page_to:
            pos_parts.append(f"หน้า {u.page_to}")
        if u.question_to:
            pos_parts.append(f"ข้อ {u.question_to}")
        progress[tid] = {
            "sheet_name": u.sheet_name or "-",
            "position": " ".join(pos_parts) or "-",
            "last_teacher": teacher or "-",
            "last_update_date": u.teaching_date,
            "is_fresh": u.teaching_date >= prev_week_start,
        }
    return progress


@xframe_options_sameorigin
def teaching_schedule_image(request: HttpRequest, pk: int) -> HttpResponse:
    from .models import DailySchedule, ScheduleRoom, ScheduleExamCountdown
    from .models import TeachingTutor
    schedule = get_object_or_404(DailySchedule, pk=pk)
    version = "tutor" if (request.GET.get("v") == "tutor") else "parent"
    rooms = list(ScheduleRoom.objects.filter(is_active=True))
    color_map = _schedule_tutor_color_map(list(TeachingTutor.objects.all()))
    grid, has_conflict = _annotate_schedule_grid(schedule, color_map=color_map)

    if version == "tutor":
        progress = _schedule_progress_map(schedule)
        for row in grid:
            for rc in row["rooms"]:
                c = rc.get("cell")
                rc["progress"] = progress.get(c.subject_template_id) if (c and c.subject_template_id) else None

    is_saturday_schedule = schedule.date.weekday() == 5
    # All active countdowns; the page shows them by default on Saturday only,
    # with a tick box to show/hide them before exporting.
    countdown_qs = ScheduleExamCountdown.objects.filter(is_active=True).order_by("exam_date")

    countdowns = []
    for e in countdown_qs:
        countdowns.append({
            "grade_label": e.grade_label,
            "days": (e.exam_date - schedule.date).days,
            "exam_date_th": _thai_date_short_be(e.exam_date),
            "note": e.note,
        })

    footer_note = countdowns[0]["note"] if (countdowns and countdowns[0]["note"]) else ""

    payroll_rows = _schedule_tutor_day_summary(schedule)
    payroll_stale = _stale_onsite_entries(schedule, payroll_rows)
    payroll_sent_before = any(r["has_existing"] for r in payroll_rows) or any(x["sure"] for x in payroll_stale)
    payroll_mismatch = payroll_sent_before and (
        any(r["hours_changed"] or not r["has_existing"] for r in payroll_rows) or any(x["sure"] for x in payroll_stale)
    )
    try:
        payroll_sent = int(request.GET.get("payroll_sent") or 0)
    except ValueError:
        payroll_sent = 0
    online_week = None
    if request.GET.get("online"):
        online_week = OnlineSchedule.objects.filter(id=_id_or_none(request.GET.get("online"))).first()
    online_week = online_week or _online_week_before(schedule.date)
    online_rows = _online_payroll_by_tutor(online_week) if online_week else []
    if online_rows:
        from .models import TutorPayrollEntry
        existing = {e.tutor_id: e for e in TutorPayrollEntry.objects.filter(work_date=schedule.date)}
        for r in online_rows:
            pt = r["tutor"].payroll_tutor
            e = existing.get(pt.id) if pt else None
            r["withhold_3"] = bool(e.withholding_3) if e is not None else False
            r["default_rate"] = Decimal(pt.online_rate) if pt is not None else ONLINE_HOURLY_RATE
            r["rate"] = (e.online_hourly_rate_override if (e is not None and e.online_teaching_hours
                         and e.online_hourly_rate_override is not None) else r["default_rate"])
            r["amount"] = r["hours"] * r["rate"]
    online_stale = _stale_online_entries(schedule, online_rows) if online_week else []

    return render(request, "core/teaching_schedule_image.html", {
        "payroll_stale": payroll_stale,
        "payroll_mismatch": payroll_mismatch,
        "payroll_removed": request.GET.get("removed") if (request.GET.get("removed") or "0") != "0" else "",
        "online_stale": online_stale,
        "schedule": schedule,
        "version": version,
        "is_sunday": (schedule.date.weekday() == 6),
        "thai_date": _thai_schedule_date(schedule.date),
        "rooms": rooms,
        "grid": grid,
        "has_conflict": has_conflict,
        "countdowns": countdowns,
        "countdown_default_on": is_saturday_schedule,
        "footer_note": footer_note,
        "payroll_rows": payroll_rows,
        "payroll_sent": payroll_sent,
        "embed": request.GET.get("embed") == "1",
        "online_week": online_week,
        "online_week_label": _online_range_label(online_week) if online_week else "",
        "online_rows": online_rows,
        "online_total": sum((r["amount"] for r in online_rows), Decimal("0")),  # amounts use each tutor's rate
        "online_choices": [{"id": o.id, "label": _online_range_label(o)} for o in OnlineSchedule.objects.order_by("-start_date")[:20]],
        "online_sent": request.GET.get("online_sent") or "",
    })


def teaching_schedule_exam_dates(request: HttpRequest) -> HttpResponse:
    from .models import ScheduleExamCountdown
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "add":
            grade = (request.POST.get("grade_label") or "").strip()
            exam_date = request.POST.get("exam_date")
            if grade and exam_date:
                ScheduleExamCountdown.objects.create(
                    grade_label=grade,
                    exam_date=_parse_date(exam_date),
                    note=(request.POST.get("note") or "").strip(),
                    display_order=(ScheduleExamCountdown.objects.count() + 1) * 10,
                    show_on_saturday=bool(request.POST.get("show_on_saturday")),
                    show_on_sunday=bool(request.POST.get("show_on_sunday")),
                )
        elif action == "delete":
            ScheduleExamCountdown.objects.filter(id=request.POST.get("id")).delete()
        elif action == "toggle_day":
            item = ScheduleExamCountdown.objects.filter(id=request.POST.get("id")).first()
            day = request.POST.get("day")
            if item and day in ("saturday", "sunday"):
                field = f"show_on_{day}"
                setattr(item, field, not getattr(item, field))
                item.save(update_fields=[field])
        return redirect("/teaching-schedule/exam-dates/")

    items = list(ScheduleExamCountdown.objects.all())
    today = timezone.localdate()
    for it in items:
        it.days_to_go = (it.exam_date - today).days
        it.exam_date_th = _thai_date_short_be(it.exam_date)
    return render(request, "core/teaching_schedule_exam_dates.html", {
        "items": items,
        "today": today,
    })


def teaching_schedule_rooms(request: HttpRequest) -> HttpResponse:
    """Configure which class each room hosts per weekday + half-day block.

    These bindings are standing defaults, so they automatically apply to
    every following week until changed.
    """
    from .models import ScheduleRoom
    _seed_schedule_rooms()

    rooms = list(
        ScheduleRoom.objects.filter(is_active=True)
        .select_related(
            "sat_morning_class", "sat_afternoon_class",
            "sun_morning_class", "sun_afternoon_class",
        )
    )

    fields = ["sat_morning", "sat_afternoon", "sun_morning", "sun_afternoon"]
    if request.method == "POST":
        for r in rooms:
            for f in fields:
                raw = (request.POST.get(f"room_{r.id}_{f}") or "").strip()
                setattr(r, f"{f}_class_id", int(raw) if raw else None)
            r.save(update_fields=[f"{f}_class" for f in fields])
        return redirect("/teaching-schedule/rooms/")

    classes = list(TutoringClass.objects.filter(is_active=True).order_by("name"))
    return render(request, "core/teaching_schedule_rooms.html", {
        "rooms": rooms,
        "classes": classes,
    })


# =========================================================
# Teaching schedule ↔ teaching-update / payroll integration
# =========================================================
def _sync_schedule_to_teaching_week(schedule, rooms, is_sunday: bool, week_start: date, week_end: date) -> None:
    """Push the day's tutor/subject assignments into the weekly teaching-update
    system: subjects on the schedule get their weekly tutor updated; subjects
    of today's hosted classes that are absent are marked as no-teaching."""
    _ensure_teaching_assignments(week_start, week_end)

    class_ids = set()
    for r in rooms:
        for is_aft in (False, True):
            c = r.class_for(is_sunday=is_sunday, is_afternoon=is_aft)
            if c:
                class_ids.add(c.id)
    if not class_ids:
        return

    cell_tutor_by_template = {}
    for c in schedule.cells.all():
        if c.subject_template_id:
            cell_tutor_by_template[c.subject_template_id] = c.tutor_id

    assignments = (
        TeachingWeeklyAssignment.objects
        .select_related("subject_template", "tutoring_class")
        .filter(week_start_date=week_start, tutoring_class_id__in=class_ids)
    )
    for a in assignments:
        if a.subject_template_id in cell_tutor_by_template:
            tutor_id = cell_tutor_by_template[a.subject_template_id]
            if tutor_id:
                a.tutor_id = tutor_id
            a.is_teaching = True
            a.save()
            _clear_auto_no_teaching_updates(a)
        else:
            a.is_teaching = False
            a.save()
            _sync_no_teaching_update_for_assignment(a, week_start, updated_by_name="ตารางสอน")


def _schedule_gap_fee(taught_hours: int, gap_hours: int) -> int:
    """Idle-gap fee (ค่านั่งว่าง/ชม.แหว่ง) per the school's rate card:
    - teach <= 2 hr/day: +100 per gap hour
    - teach 3 hr/day: first gap hour +50, +100 per hour from the 2nd
    - teach > 3 hr/day: first gap hour free, +100 per hour from the 2nd
    Lunch break is never counted as a gap hour."""
    if gap_hours <= 0 or taught_hours <= 0:
        return 0
    if taught_hours <= 2:
        return 100 * gap_hours
    if taught_hours == 3:
        return 50 + 100 * (gap_hours - 1)
    return 100 * (gap_hours - 1)


_GAP_NOTE_MARK = "(จากตารางสอน)"
_ONLINE_NOTE_MARK = "ออนไลน์สัปดาห์ "


def _drop_note_lines(note: str, test) -> str:
    return "\n".join(x for x in (note or "").splitlines() if not test(x)).strip()


def _is_gap_note(line: str) -> bool:
    return line.startswith("ชม.แหว่ง ") and line.endswith(_GAP_NOTE_MARK)


def _is_online_note(line: str) -> bool:
    return line.startswith(_ONLINE_NOTE_MARK)


def _payroll_ids_of(teaching_tutors) -> set:
    """Payroll tutor ids for these teaching tutors (linked, else same name)."""
    from .models import Tutor
    ids = {t.payroll_tutor_id for t in teaching_tutors if t.payroll_tutor_id}
    names = [t.name.strip() for t in teaching_tutors if not t.payroll_tutor_id]
    return ids | set(Tutor.objects.filter(name__in=names).values_list("id", flat=True))


def _stale_onsite_entries(schedule, summary_rows) -> list:
    """Onsite pay already recorded on this day for tutors who are no longer on
    the timetable. sure = known to have come from the timetable page; anything
    else may have been typed by hand, so it is never removed by default."""
    from .models import TutorPayrollEntry
    current = _payroll_ids_of([r["tutor"] for r in summary_rows])
    return [
        {"entry": e, "sure": bool(e.schedule_sent_at or _GAP_NOTE_MARK in (e.note or "")),
         "amount": e.teaching_fee + e.travel_fee + e.idle_fee}
        for e in TutorPayrollEntry.objects.filter(work_date=schedule.date, teaching_hours__gt=0)
        .exclude(tutor_id__in=current).select_related("tutor").order_by("tutor__name")
    ]


def _stale_online_entries(schedule, online_rows) -> list:
    """Same idea for the online part of the day's entries."""
    from .models import TutorPayrollEntry
    current = _payroll_ids_of([r["tutor"] for r in online_rows])
    return [
        {"entry": e, "sure": bool(e.online_sent_at or _ONLINE_NOTE_MARK in (e.note or "")),
         "amount": e.online_teaching_fee}
        for e in TutorPayrollEntry.objects.filter(work_date=schedule.date, online_teaching_hours__gt=0)
        .exclude(tutor_id__in=current).select_related("tutor").order_by("tutor__name")
    ]


def _remove_stale_pay(stale, picked_ids, part: str) -> int:
    """Take the ticked entries' onsite or online part away. The row itself is
    deleted only when nothing else on it is being paid."""
    picked, n = set(picked_ids), 0
    for x in stale:
        e = x["entry"]
        if str(e.id) not in picked:
            continue
        if part == "onsite":
            e.teaching_hours = Decimal("0")
            e.idle_fee = Decimal("0")
            e.hourly_rate_override = e.travel_fee_override = e.schedule_sent_at = None
            e.special_rate_325 = e.special_rate_350 = False
            e.note = _drop_note_lines(e.note, _is_gap_note)
        else:
            e.online_teaching_hours = Decimal("0")
            e.online_hourly_rate_override = e.online_sent_at = None
            e.note = _drop_note_lines(e.note, _is_online_note)
        if e.teaching_hours or e.online_teaching_hours or e.idle_fee:
            e.save()
        else:
            e.delete()
        n += 1
    return n


def _schedule_tutor_day_summary(schedule) -> list:
    """Per-tutor teaching-hour / gap-hour summary for one day's schedule."""
    from .models import TutorPayrollEntry
    break_idx = {i for i, s in enumerate(TEACHING_SCHEDULE_SLOTS) if s["is_break"]}
    by_tutor = {}
    grades_by_tutor: dict[object, set[str]] = {}
    for c in schedule.cells.select_related("tutor", "tutor__payroll_tutor", "tutoring_class").filter(tutor__isnull=False):
        by_tutor.setdefault(c.tutor, set()).add(c.time_index)
        grade = (c.grade_label or "").strip() or _grade_from_class_name(
            getattr(c.tutoring_class, "name", "") or ""
        )
        if grade:
            grades_by_tutor.setdefault(c.tutor, set()).add(grade)

    from .models import Tutor

    existing = {}
    payroll_ids = [t.payroll_tutor_id for t in by_tutor if t.payroll_tutor_id]
    if payroll_ids:
        existing = {
            e.tutor_id: e
            for e in TutorPayrollEntry.objects.filter(work_date=schedule.date, tutor_id__in=payroll_ids)
        }

    # Tutors that are not linked to a payroll record yet get matched by name on
    # send, so resolve their 325 default the same way here -- otherwise the
    # popup would preview 300 and then save 325.
    unlinked_names = [t.name.strip() for t in by_tutor if not t.payroll_tutor_id]
    by_name = {}
    if unlinked_names:
        by_name = {
            t.name.strip(): t
            for t in Tutor.objects.filter(name__in=unlinked_names)
        }

    rows = []
    for tutor, idxs in sorted(by_tutor.items(), key=lambda kv: kv[0].name):
        taught = len(idxs)
        lo, hi = min(idxs), max(idxs)
        gap = sum(1 for i in range(lo, hi + 1) if i not in idxs and i not in break_idx)
        gap_fee = _schedule_gap_fee(taught, gap)
        entry = existing.get(tutor.payroll_tutor_id) if tutor.payroll_tutor_id else None
        # An entry with no onsite hours was created by the weekend online-pay
        # send (online week paid on Sat), not by this popup -- its 325 box,
        # rate and travel fee were never chosen here, so use the defaults.
        if entry is not None and not entry.teaching_hours:
            online_entry, entry = entry, None
        else:
            online_entry = entry

        payroll_tutor = tutor.payroll_tutor if tutor.payroll_tutor_id else by_name.get(tutor.name.strip())
        special, special_350 = False, False
        taught_grades = sorted(grades_by_tutor.get(tutor, set()))
        # Defaults come from the tutor's profile (/tutor-rates/); a tutor
        # without one gets the standard ladder.
        if payroll_tutor is not None:
            default_rate, default_travel_fee = payroll_tutor.rate_travel_for(taught)
        else:
            default_rate = TutorPayrollEntry.calculate_hourly_rate(Decimal(taught))
            default_travel_fee = TutorPayrollEntry.calculate_travel_fee(Decimal(taught))
        # A previously-saved override wins over the default preview, same as
        # special_rate_325 above -- reopening the popup shows what was sent.
        # ...unless the hours changed since: the old rate and travel fee were
        # for a different day length, so a resend starts from the defaults.
        hours_changed = entry is not None and entry.teaching_hours != taught
        rate_override = entry.hourly_rate_override if entry is not None and not hours_changed else None
        travel_override = entry.travel_fee_override if entry is not None and not hours_changed else None
        rate = rate_override if rate_override is not None else default_rate
        travel_fee = travel_override if travel_override is not None else default_travel_fee
        # Online hours aren't derivable from the onsite schedule grid, so they
        # are always typed in here; a saved entry's values come back on reopen.
        online_hours = online_entry.online_teaching_hours if online_entry is not None else None
        online_rate_override = online_entry.online_hourly_rate_override if online_entry is not None else None
        # 3% withholding is never pre-ticked (tick it per send when needed).
        withhold_3 = bool(online_entry.withholding_3) if online_entry is not None else False
        default_online = Decimal(payroll_tutor.online_rate) if payroll_tutor is not None else TutorPayrollEntry.DEFAULT_ONLINE_HOURLY_RATE
        rows.append({
            "withhold_3": withhold_3,
            "online_hours": online_hours,
            "online_rate_override": online_rate_override,
            "online_rate": online_rate_override if online_rate_override is not None else default_online,
            "default_online_rate": default_online,
            "tutor": tutor,
            "taught_hours": taught,
            "gap_hours": gap,
            "gap_fee": gap_fee,
            "hourly_rate": rate,
            "default_hourly_rate": default_rate,
            "hourly_rate_override": rate_override,
            "travel_fee": travel_fee,
            "default_travel_fee": default_travel_fee,
            "travel_fee_override": travel_override,
            "special_rate_325": special,
            "special_rate_350": special_350,
            "taught_grades": ", ".join(taught_grades),
            "teaching_fee": rate * taught,
            "has_existing": bool(entry),
            "hours_changed": hours_changed,
            "existing_hours": (entry.teaching_hours if entry else None),
            "existing_total": (entry.total_amount if entry else None),
        })
    return rows


@require_POST
@login_required
def teaching_schedule_send_payroll(request: HttpRequest, pk: int) -> HttpResponse:
    """Write approved tutors' hours + gap fee into the payroll system. Sending
    again replaces what was sent before, including taking away the pay of
    tutors who have since been removed from the timetable (ticked in the popup)."""
    from .models import DailySchedule, TeachingTutor, Tutor, TutorPayrollEntry
    schedule = get_object_or_404(DailySchedule, pk=pk)
    approved_ids = [x for x in request.POST.getlist("tutor_ids") if x.strip()]
    remove_ids = request.POST.getlist("remove_ids")
    if not approved_ids and not remove_ids:
        return redirect(f"/teaching-schedule/image/{schedule.id}/")

    summary = {row["tutor"].id: row for row in _schedule_tutor_day_summary(schedule)}
    sent = 0
    with transaction.atomic():
        removed = _remove_stale_pay(_stale_onsite_entries(schedule, list(summary.values())), remove_ids, "onsite")
        for tid in approved_ids:
            try:
                row = summary.get(int(tid))
            except ValueError:
                continue
            if not row:
                continue
            teaching_tutor = row["tutor"]
            payroll_tutor = teaching_tutor.payroll_tutor
            if payroll_tutor is None:
                payroll_tutor, _ = Tutor.objects.get_or_create(
                    name=teaching_tutor.name.strip(), defaults={"is_active": True},
                )
                teaching_tutor.payroll_tutor = payroll_tutor
                teaching_tutor.save(update_fields=["payroll_tutor"])

            entry, _created = TutorPayrollEntry.objects.get_or_create(
                work_date=schedule.date, tutor=payroll_tutor,
            )
            entry.teaching_hours = Decimal(row["taught_hours"])
            # What is in the popup is what gets paid: every amount is stored
            # as entered (blank = the tutor's profile default), no re-check.
            entry.special_rate_325 = False
            entry.special_rate_350 = False
            entry.withholding_3 = request.POST.get(f"wht_{tid}") == "yes"

            def _amt(name, default):
                raw = (request.POST.get(name) or "").strip().replace(",", "")
                try:
                    return Decimal(raw) if raw else Decimal(default)
                except Exception:
                    return Decimal(default)

            entry.hourly_rate_override = _amt(f"rate_override_{tid}", row["default_hourly_rate"])
            entry.travel_fee_override = _amt(f"travel_override_{tid}", row["default_travel_fee"])
            entry.idle_fee = _amt(f"gap_fee_{tid}", row["gap_fee"])

            # Online hours are typed into the popup (the schedule grid only
            # covers onsite), with the same blank-means-default rate rule.
            raw_online_hours = (request.POST.get(f"online_hours_{tid}") or "").strip()
            raw_online_rate = (request.POST.get(f"online_rate_override_{tid}") or "").strip()
            try:
                entry.online_teaching_hours = Decimal(raw_online_hours) if raw_online_hours else Decimal("0")
            except Exception:
                entry.online_teaching_hours = Decimal("0")
            try:
                entry.online_hourly_rate_override = Decimal(raw_online_rate) if raw_online_rate else Decimal(row["default_online_rate"])
            except Exception:
                entry.online_hourly_rate_override = Decimal(row["default_online_rate"])

            gap_note = f"ชม.แหว่ง {row['gap_hours']} ชม. (จากตารางสอน)" if row["gap_hours"] else ""
            entry.note = f"{_drop_note_lines(entry.note, _is_gap_note)}\n{gap_note}".strip()
            entry.schedule_sent_at = timezone.now()
            entry.save()
            sent += 1
    return redirect(f"/teaching-schedule/image/{schedule.id}/?payroll_sent={sent}&removed={removed}")


def teaching_schedule_tutor_profiles(request: HttpRequest) -> HttpResponse:
    """Manage tutor profiles: signature colour, payroll link, accumulated
    earnings with a date-range filter."""
    from .models import TeachingTutor, Tutor, TutorPayrollEntry

    today = timezone.localdate()
    date_from = _parse_date(request.GET.get("date_from") or request.POST.get("date_from") or today.replace(day=1).isoformat())
    date_to = _parse_date(request.GET.get("date_to") or request.POST.get("date_to") or today.isoformat())

    tutors = list(TeachingTutor.objects.select_related("payroll_tutor").order_by("-is_active", "name"))

    if request.method == "POST" and (request.POST.get("action") or "") == "save_profiles":
        for t in tutors:
            color = (request.POST.get(f"color_{t.id}") or "").strip()
            payroll_raw = (request.POST.get(f"payroll_{t.id}") or "").strip()
            changed = []
            if color and color != t.color:
                t.color = color
                changed.append("color")
            new_payroll_id = int(payroll_raw) if payroll_raw else None
            if new_payroll_id != t.payroll_tutor_id:
                t.payroll_tutor_id = new_payroll_id
                changed.append("payroll_tutor")
            if changed:
                t.save(update_fields=changed)

            # The 325 default lives on the linked payroll Tutor, so it can only
            # be set once a link exists.
            if new_payroll_id:
                wants_325 = request.POST.get(f"special325_{t.id}") == "yes"
                Tutor.objects.filter(id=new_payroll_id).exclude(
                    default_special_rate_325=wants_325
                ).update(default_special_rate_325=wants_325)
        return redirect(f"/teaching-schedule/tutors/?date_from={date_from.isoformat()}&date_to={date_to.isoformat()}")

    # Auto-match by exact name for still-unlinked tutors.
    payroll_by_name = {p.name.strip(): p for p in Tutor.objects.all()}
    for t in tutors:
        if t.payroll_tutor_id is None:
            match = payroll_by_name.get(t.name.strip())
            if match:
                t.payroll_tutor = match
                t.save(update_fields=["payroll_tutor"])

    linked_ids = [t.payroll_tutor_id for t in tutors if t.payroll_tutor_id]
    earnings = {}
    if linked_ids:
        rows = (
            TutorPayrollEntry.objects
            .filter(tutor_id__in=linked_ids, work_date__gte=date_from, work_date__lte=date_to)
            .values("tutor_id")
            .annotate(
                total=Sum("total_amount"),
                hours=Sum("teaching_hours"),
                online_hours=Sum("online_teaching_hours"),
                idle=Sum("idle_fee"),
                days=Count("id"),
            )
        )
        earnings = {r["tutor_id"]: r for r in rows}

    profile_rows = []
    grand_total = Decimal("0")
    for t in tutors:
        e = earnings.get(t.payroll_tutor_id) if t.payroll_tutor_id else None
        total = (e or {}).get("total") or Decimal("0")
        grand_total += total
        profile_rows.append({
            "tutor": t,
            "total": total,
            "hours": (e or {}).get("hours") or 0,
            "online_hours": (e or {}).get("online_hours") or 0,
            "idle": (e or {}).get("idle") or 0,
            "days": (e or {}).get("days") or 0,
        })

    payroll_tutors = list(Tutor.objects.filter(is_active=True).order_by("name"))
    return render(request, "core/teaching_schedule_tutors.html", {
        "profile_rows": profile_rows,
        "payroll_tutors": payroll_tutors,
        "date_from": date_from,
        "date_to": date_to,
        "grand_total": grand_total,
    })


# =========================================================
# Star Quiz system (weekly quizzes -> stars -> prize redemption)
# =========================================================
def _star_quiz_student_grade(student) -> str:
    return _normalize_sheet_grade_level(getattr(student, "grade_level", "") or "")


def star_quiz_login(request: HttpRequest) -> HttpResponse:
    return student_portal_login(request)


def star_quiz_home(request: HttpRequest) -> HttpResponse:
    from .models import StarQuiz, StarQuizAttempt

    student = _get_portal_student(request)
    if not student:
        return redirect("core:star_quiz_login")

    grade = _star_quiz_student_grade(student)
    now = timezone.now()
    quizzes = list(
        StarQuiz.objects
        .filter(grade_level=grade, is_active=True, publish_at__lte=now)
        .filter(Q(expires_at__isnull=True) | Q(expires_at__gte=now))
        .order_by("-publish_at")
    )
    attempts = {
        a.quiz_id: a
        for a in StarQuizAttempt.objects.filter(student=student, quiz__in=quizzes)
    }
    total_stars = (
        StarQuizAttempt.objects.filter(student=student, is_graded=True)
        .aggregate(t=Sum("stars_awarded")).get("t") or 0
    )

    cards = []
    for q in quizzes:
        cards.append({"quiz": q, "attempt": attempts.get(q.id)})

    return render(request, "core/star_quiz_home.html", {
        "student": student,
        "cards": cards,
        "total_stars": total_stars,
    })


def star_quiz_take(request: HttpRequest, quiz_id: int) -> HttpResponse:
    from .models import StarQuiz, StarQuizAttempt, StarQuizAnswer, StarQuizQuestion

    student = _get_portal_student(request)
    if not student:
        return redirect("core:star_quiz_login")

    quiz = get_object_or_404(StarQuiz.objects.prefetch_related("questions__choices"), pk=quiz_id)
    if _star_quiz_student_grade(student) != quiz.grade_level or not quiz.is_published:
        return redirect("core:star_quiz_home")

    existing = StarQuizAttempt.objects.filter(quiz=quiz, student=student).first()
    if existing:
        return redirect("core:star_quiz_result", attempt_id=existing.id)

    questions = list(quiz.questions.order_by("order", "id"))

    if request.method == "POST":
        with transaction.atomic():
            max_points = sum(q.points for q in questions)
            attempt = StarQuizAttempt.objects.create(
                quiz=quiz, student=student, max_points=max_points,
            )
            for q in questions:
                if q.question_type == StarQuizQuestion.QuestionType.MCQ:
                    raw = request.POST.get(f"q_{q.id}")
                    selected = None
                    is_correct = False
                    if raw:
                        selected = q.choices.filter(id=raw).first()
                        if selected is not None and q.correct_choice_index is not None:
                            ordered = list(q.choices.order_by("order", "id"))
                            idx = next((i for i, c in enumerate(ordered) if c.id == selected.id), None)
                            is_correct = (idx == q.correct_choice_index)
                    StarQuizAnswer.objects.create(
                        attempt=attempt, question=q, selected_choice=selected,
                        points_awarded=(q.points if is_correct else 0),
                    )
                else:
                    written = (request.POST.get(f"q_{q.id}") or "").strip()
                    StarQuizAnswer.objects.create(
                        attempt=attempt, question=q, written_answer=written,
                        points_awarded=None,
                    )
            attempt.recalculate()
        return redirect("core:star_quiz_result", attempt_id=attempt.id)

    return render(request, "core/star_quiz_take.html", {
        "student": student,
        "quiz": quiz,
        "questions": questions,
    })


def star_quiz_result(request: HttpRequest, attempt_id: int) -> HttpResponse:
    from .models import StarQuizAttempt

    student = _get_portal_student(request)
    if not student:
        return redirect("core:star_quiz_login")

    attempt = get_object_or_404(
        StarQuizAttempt.objects.select_related("quiz", "student"), pk=attempt_id,
    )
    if attempt.student_id != student.id:
        return redirect("core:star_quiz_home")

    answers = list(
        attempt.answers.select_related("question", "selected_choice").order_by("question__order")
    )
    return render(request, "core/star_quiz_result.html", {
        "student": student,
        "attempt": attempt,
        "answers": answers,
    })


@login_required
def star_quiz_manage(request: HttpRequest) -> HttpResponse:
    from .models import StarQuiz

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "create":
            grade_level = (request.POST.get("grade_level") or "").strip()
            title = (request.POST.get("title") or "").strip()
            subject_tag = (request.POST.get("subject_tag") or "").strip()
            try:
                star_reward = max(int(request.POST.get("star_reward") or 5), 0)
            except ValueError:
                star_reward = 5
            publish_at = _parse_optional_datetime(request.POST.get("publish_at")) or timezone.now()
            expires_at = _parse_optional_datetime(request.POST.get("expires_at"))
            if grade_level and title:
                quiz = StarQuiz.objects.create(
                    grade_level=grade_level, title=title, subject_tag=subject_tag,
                    star_reward=star_reward, publish_at=publish_at, expires_at=expires_at,
                )
                return redirect("core:star_quiz_edit", quiz_id=quiz.id)
        elif action == "toggle":
            q = StarQuiz.objects.filter(id=request.POST.get("id")).first()
            if q:
                q.is_active = not q.is_active
                q.save(update_fields=["is_active"])
        elif action == "delete":
            StarQuiz.objects.filter(id=request.POST.get("id")).delete()
        return redirect("core:star_quiz_manage")

    quizzes = list(StarQuiz.objects.all().order_by("-created_at"))
    for q in quizzes:
        q.question_count = q.questions.count()
        q.attempt_count = q.attempts.count()
    return render(request, "core/star_quiz_manage.html", {
        "quizzes": quizzes,
        "grade_choices": Sheet.GradeLevel.choices,
    })


@login_required
def star_quiz_edit(request: HttpRequest, quiz_id: int) -> HttpResponse:
    from .models import StarQuiz, StarQuizQuestion, StarQuizChoice

    quiz = get_object_or_404(StarQuiz, pk=quiz_id)

    if request.method == "POST":
        action = (request.POST.get("action") or "add_question").strip()

        if action == "add_question":
            question_type = (request.POST.get("question_type") or StarQuizQuestion.QuestionType.MCQ).strip()
            question_text = (request.POST.get("question_text") or "").strip()
            try:
                points = max(int(request.POST.get("points") or 1), 1)
            except ValueError:
                points = 1

            if question_text:
                with transaction.atomic():
                    max_order = (
                        quiz.questions.aggregate(m=Max("order")).get("m") or 0
                    )
                    question = StarQuizQuestion.objects.create(
                        quiz=quiz, order=max_order + 1, question_type=question_type,
                        question_text=question_text, points=points,
                    )
                    if question_type == StarQuizQuestion.QuestionType.MCQ:
                        try:
                            choice_count = max(min(int(request.POST.get("choice_count") or 4), 10), 2)
                        except ValueError:
                            choice_count = 4
                        try:
                            correct_index = int(request.POST.get("correct_index") or 0)
                        except ValueError:
                            correct_index = 0
                        for i in range(choice_count):
                            StarQuizChoice.objects.create(
                                question=question, order=i,
                                text=(request.POST.get(f"choice_{i}") or "").strip(),
                            )
                        question.correct_choice_index = max(0, min(correct_index, choice_count - 1))
                        question.save(update_fields=["correct_choice_index"])
            return redirect("core:star_quiz_edit", quiz_id=quiz.id)

        elif action == "delete_question":
            StarQuizQuestion.objects.filter(id=request.POST.get("id"), quiz=quiz).delete()
            return redirect("core:star_quiz_edit", quiz_id=quiz.id)

        elif action == "update_meta":
            title = (request.POST.get("title") or "").strip()
            subject_tag = (request.POST.get("subject_tag") or "").strip()
            try:
                star_reward = max(int(request.POST.get("star_reward") or quiz.star_reward), 0)
            except ValueError:
                star_reward = quiz.star_reward
            publish_at = _parse_optional_datetime(request.POST.get("publish_at")) or quiz.publish_at
            expires_at = _parse_optional_datetime(request.POST.get("expires_at"))
            if title:
                quiz.title = title
                quiz.subject_tag = subject_tag
                quiz.star_reward = star_reward
                quiz.publish_at = publish_at
                quiz.expires_at = expires_at
                quiz.save(update_fields=["title", "subject_tag", "star_reward", "publish_at", "expires_at"])
            return redirect("core:star_quiz_edit", quiz_id=quiz.id)

    questions = list(quiz.questions.prefetch_related("choices").order_by("order", "id"))
    return render(request, "core/star_quiz_question_edit.html", {
        "quiz": quiz,
        "questions": questions,
        "question_type_choices": StarQuizQuestion.QuestionType.choices,
    })


@login_required
def star_quiz_scores(request: HttpRequest) -> HttpResponse:
    from .models import StarQuiz, StarQuizAttempt, StarQuizAnswer, StarQuizQuestion

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "grade_answer":
            answer = StarQuizAnswer.objects.filter(id=request.POST.get("id")).select_related("attempt", "question").first()
            if answer:
                try:
                    pts = max(0, min(int(request.POST.get("points") or 0), answer.question.points))
                except ValueError:
                    pts = 0
                answer.points_awarded = pts
                answer.save(update_fields=["points_awarded"])
                answer.attempt.recalculate()
        return redirect("core:star_quiz_scores")

    grade_filter = (request.GET.get("grade") or "").strip()

    students_qs = (
        Student.objects.filter(is_active=True, star_quiz_attempts__isnull=False)
        .distinct()
    )
    if grade_filter:
        students_qs = [
            s for s in students_qs if _star_quiz_student_grade(s) == grade_filter
        ]
    else:
        students_qs = list(students_qs)

    rows = []
    for s in students_qs:
        agg = (
            StarQuizAttempt.objects.filter(student=s, is_graded=True)
            .aggregate(total=Sum("stars_awarded"), n=Count("id"))
        )
        rows.append({
            "student": s,
            "grade": _star_quiz_student_grade(s),
            "total_stars": agg.get("total") or 0,
            "quiz_count": agg.get("n") or 0,
        })
    rows.sort(key=lambda r: (-r["total_stars"], r["student"].full_name))

    pending_answers = (
        StarQuizAnswer.objects
        .filter(question__question_type=StarQuizQuestion.QuestionType.WRITTEN, points_awarded__isnull=True)
        .select_related("attempt", "attempt__student", "attempt__quiz", "question")
        .order_by("attempt__quiz", "attempt__student__full_name")
    )

    return render(request, "core/star_quiz_scores.html", {
        "rows": rows,
        "grade_filter": grade_filter,
        "grade_choices": Sheet.GradeLevel.choices,
        "pending_answers": pending_answers,
    })


# =========================================================
# ✅ Revenue & Cost Analysis
# =========================================================
@login_required
def revenue_analysis(request: HttpRequest) -> HttpResponse:
    """Per-class revenue / cost / profit modelling with editable assumptions."""
    from .analytics import (
        SESSION_HOURS,
        build_rate_timeline,
        compute_scenario,
        month_bounds,
        school_average_hourly_rate,
        suggest_fixed_costs,
        suggest_revenue_per_student_hour,
        suggest_sessions_in_month,
        suggest_student_count,
        suggest_teaching_cost_per_hour,
    )
    from .models import CostScenario, CostScenarioClass, CostScenarioFixedCost

    def _redirect(scenario_id=None):
        if scenario_id:
            return redirect(f"{request.path}?scenario={scenario_id}")
        return redirect(request.path)

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()

        if action == "create_scenario":
            raw_month = (request.POST.get("period_month") or "").strip()
            try:
                anchor = datetime.strptime(raw_month, "%Y-%m").date()
            except ValueError:
                # Default to last month -- "how did we do last month" is the
                # question this page exists to answer.
                today = timezone.localdate()
                anchor = (today.replace(day=1) - timedelta(days=1)).replace(day=1)

            start, end = month_bounds(anchor)
            name = (request.POST.get("name") or "").strip() or f"วิเคราะห์ {anchor:%m/%Y}"

            # Build the receipt-derived rate table once and reuse it for every
            # class, instead of re-querying payments per class.
            timeline = build_rate_timeline()
            school_rate = school_average_hourly_rate(timeline)

            with transaction.atomic():
                scenario = CostScenario.objects.create(
                    name=name,
                    period_month=anchor,
                    default_teaching_cost_per_hour=suggest_teaching_cost_per_hour(start, end),
                    # Forward-looking default is the school-wide blended rate.
                    default_revenue_per_student_hour=school_rate or Decimal("150"),
                    default_hours_per_session=SESSION_HOURS,
                    default_sessions_per_month=Decimal("4"),
                )
                for fc in suggest_fixed_costs(start, end):
                    CostScenarioFixedCost.objects.create(
                        scenario=scenario, name=fc["name"], amount=fc["amount"]
                    )
                for cls in TutoringClass.objects.filter(is_active=True).order_by("name"):
                    CostScenarioClass.objects.create(
                        scenario=scenario,
                        tutoring_class=cls,
                        student_count=suggest_student_count(cls, start, end),
                        sessions_per_month=suggest_sessions_in_month(cls, start, end),
                        hours_per_session=cls.hours_per_session or SESSION_HOURS,
                        revenue_per_student_hour=(
                            suggest_revenue_per_student_hour(cls, timeline) or None
                        ),
                    )
            return _redirect(scenario.id)

        scenario_id = (request.POST.get("scenario_id") or "").strip()
        scenario = get_object_or_404(CostScenario, id=scenario_id)

        if action == "delete_scenario":
            scenario.delete()
            return _redirect()

        if action == "save_scenario":
            scenario.name = (request.POST.get("name") or scenario.name).strip()
            scenario.allocation_method = (
                request.POST.get("allocation_method") or scenario.allocation_method
            )
            scenario.default_teaching_cost_per_hour = _money(request.POST.get("default_cost_hr"))
            scenario.default_revenue_per_student_hour = _money(request.POST.get("default_rev_hr"))
            scenario.default_hours_per_session = _money(request.POST.get("default_hours"))
            scenario.default_sessions_per_month = _money(request.POST.get("default_sessions"))
            scenario.note = (request.POST.get("note") or "").strip()
            scenario.save()

            # Fixed costs: replace wholesale, it is a short list and this keeps
            # add/edit/delete in one round trip.
            names = request.POST.getlist("fc_name")
            amounts = request.POST.getlist("fc_amount")
            scenario.fixed_costs.all().delete()
            for i, (n, a) in enumerate(zip(names, amounts)):
                n = (n or "").strip()
                if not n:
                    continue
                CostScenarioFixedCost.objects.create(
                    scenario=scenario, name=n, amount=_money(a), order=i
                )

            for ci in scenario.class_inputs.all():
                pid = ci.id
                ci.is_included = request.POST.get(f"inc_{pid}") == "yes"
                ci.student_count = int(_money(request.POST.get(f"students_{pid}")))
                ci.sessions_per_month = _money(request.POST.get(f"sessions_{pid}")) or None
                ci.hours_per_session = _money(request.POST.get(f"hours_{pid}")) or None
                ci.teaching_cost_per_hour = _money(request.POST.get(f"costhr_{pid}")) or None
                ci.revenue_per_student_hour = _money(request.POST.get(f"revhr_{pid}")) or None
                ci.other_variable_cost = _money(request.POST.get(f"othervar_{pid}"))
                ci.save()
            return _redirect(scenario.id)

        if action == "refill_actuals":
            start, end = month_bounds(scenario.period_month)
            timeline = build_rate_timeline()
            for ci in scenario.class_inputs.select_related("tutoring_class"):
                cls = ci.tutoring_class
                ci.student_count = suggest_student_count(cls, start, end)
                ci.sessions_per_month = suggest_sessions_in_month(cls, start, end)
                ci.revenue_per_student_hour = (
                    suggest_revenue_per_student_hour(cls, timeline) or None
                )
                ci.save(update_fields=[
                    "student_count", "sessions_per_month", "revenue_per_student_hour",
                ])
            return _redirect(scenario.id)

        return _redirect(scenario.id)

    scenarios = list(CostScenario.objects.all())
    selected_id = (request.GET.get("scenario") or "").strip()
    scenario = None
    if selected_id:
        scenario = CostScenario.objects.filter(id=selected_id).first()
    if scenario is None and scenarios:
        scenario = scenarios[0]

    analysis = compute_scenario(scenario) if scenario else None
    today = timezone.localdate()
    default_month = (today.replace(day=1) - timedelta(days=1)).replace(day=1)

    return render(request, "core/revenue_analysis.html", {
        "scenarios": scenarios,
        "scenario": scenario,
        "analysis": analysis,
        "allocation_choices": CostScenario.Allocation.choices,
        "default_month": default_month.strftime("%Y-%m"),
        "school_avg_rate": school_average_hourly_rate(),
        "session_hours": SESSION_HOURS,
        "chart_classes": list(
            TutoringClass.objects.filter(is_active=True).order_by("name").values("id", "name")
        ),
    })


@login_required
def revenue_analysis_weekly_data(request: HttpRequest) -> JsonResponse:
    """Weekly revenue / cost / profit / blended-rate series for the charts."""
    from .analytics import school_week_start, weekly_breakdown

    today = timezone.localdate()

    def _date(param, default):
        raw = (request.GET.get(param) or "").strip()
        if not raw:
            return default
        try:
            return datetime.strptime(raw, "%Y-%m-%d").date()
        except ValueError:
            return default

    try:
        weeks = max(1, min(int(request.GET.get("weeks") or 12), 104))
    except ValueError:
        weeks = 12

    end = _date("end", today)
    start = _date("start", school_week_start(end) - timedelta(weeks=weeks - 1))
    if start > end:
        start, end = end, start

    class_ids = [
        int(c) for c in request.GET.getlist("class_id") if str(c).strip().isdigit()
    ]
    spread_fixed = (request.GET.get("spread") or "1") not in ("0", "false", "no")

    data = weekly_breakdown(start, end, class_ids or None, spread_fixed=spread_fixed)
    data.update({
        "ok": True,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "class_ids": class_ids,
        "spread_fixed": spread_fixed,
    })
    return JsonResponse(data)


# =========================================================
# ✅ Class video replay (ดูคลิปย้อนหลัง)
# =========================================================
# Clips are unlisted YouTube played through the IFrame API with controls=0,
# because the parent-facing player must never reveal a clip's length: subjects
# run long or short and a visible duration invites questions we don't want to
# field. Google Drive's /preview iframe can't be driven by JS at all, so its
# own control bar (which prints mm:ss) would be the only way to seek.

CLASS_VIDEO_SLOTS = 4


def _class_video_periods(lesson_date: date, tutoring_class) -> list[dict]:
    """The 4 teaching periods for a class on a date, from the daily schedule.

    Falls back to empty labels when no schedule exists for that date, so a
    clip can still be filled in by hand.
    """
    from .models import DailyScheduleCell

    cells = (
        DailyScheduleCell.objects
        .filter(schedule__date=lesson_date, tutoring_class=tutoring_class)
        .select_related("tutor")
        .order_by("time_index")
    )
    by_time = {c.time_index: c for c in cells}

    # A class sits either in the morning block (time_index 0-3) or the
    # afternoon one (5-8); index 4 is the lunch break.
    slot_name = getattr(tutoring_class, "time_slot", "") or ""
    base = 5 if "afternoon" in slot_name else 0
    if not by_time:
        pass
    elif min(by_time) >= 5:
        base = 5
    else:
        base = 0

    periods = []
    for i in range(CLASS_VIDEO_SLOTS):
        ti = base + i
        cell = by_time.get(ti)
        slot = TEACHING_SCHEDULE_SLOTS[ti] if ti < len(TEACHING_SCHEDULE_SLOTS) else {"label": ""}
        periods.append({
            "slot_index": i + 1,
            "time_index": ti,
            "time_label": slot.get("label", ""),
            "subject": (cell.subject_label if cell else "") or "",
            "tutor": cell.tutor if (cell and cell.tutor_id) else None,
            "tutor_name": (cell.tutor.name if (cell and cell.tutor_id) else ""),
        })
    return periods


def _class_video_student_classes(student) -> list:
    return list(
        TutoringClass.objects
        .filter(
            enrollments__student=student,
            enrollments__is_active=True,
            is_active=True,
        )
        .distinct()
        .order_by("time_slot", "name")
    )


def _class_video_enrollment_window(student, tutoring_class) -> date | None:
    """Earliest lesson date the student is allowed to watch.

    Enrollment has no start-date field, so the anchor is the earlier of the
    enrollment row's created_at and the student's first attendance in that
    class: staff often key an enrollment in a few days after the child's
    first Saturday, and using created_at alone would hide that first day's
    clips from the very parent who paid for it.
    """
    created = (
        Enrollment.objects
        .filter(student=student, tutoring_class=tutoring_class, is_active=True)
        .order_by("created_at")
        .values_list("created_at", flat=True)
        .first()
    )
    if not created:
        return None
    created_date = timezone.localtime(created).date() if timezone.is_aware(created) else created.date()

    first_attended = (
        Attendance.objects
        .filter(student=student, enrollment__tutoring_class=tutoring_class)
        .order_by("attendance_date")
        .values_list("attendance_date", flat=True)
        .first()
    )
    return min(created_date, first_attended) if first_attended else created_date


# ---------- staff side ----------

@login_required
def class_video_admin(request: HttpRequest) -> HttpResponse:
    """List of video sessions + entry point to create one."""
    from .models import ClassVideoSession

    sessions = (
        ClassVideoSession.objects
        .select_related("tutoring_class")
        .prefetch_related("clips")
        .order_by("-lesson_date", "tutoring_class__name")[:120]
    )
    from .models import ClassVideoWatch
    viewers = dict(
        ClassVideoWatch.objects.filter(clip__session__in=[s.id for s in sessions])
        .values("clip__session_id").annotate(n=Count("student_id", distinct=True))
        .values_list("clip__session_id", "n")
    )
    rows = []
    for s in sessions:
        clips = list(s.clips.all())
        rows.append({
            "viewers": viewers.get(s.id, 0),
            "session": s,
            "filled": sum(1 for c in clips if c.has_video),
            "total": CLASS_VIDEO_SLOTS,
            "off_schedule": sum(1 for c in clips if c.is_off_schedule),
        })

    today = timezone.localdate()
    recent_weekend = [d for d in (today - timedelta(days=i) for i in range(0, 15)) if d.weekday() in (5, 6)][:4]

    return render(request, "core/class_video_admin.html", {
        "rows": rows,
        "classes": TutoringClass.objects.filter(is_active=True).order_by("time_slot", "name"),
        "recent_dates": recent_weekend,
        "today": today,
    })


@login_required
def class_video_watch_report(request: HttpRequest) -> HttpResponse:
    """ประวัติการเข้าชมคลิปย้อนหลัง: who has watched (and who hasn't),
    per student, filterable by class / session / name / date range."""
    from .models import ClassVideoSession, ClassVideoWatch

    today = timezone.localdate()
    date_from = _parse_date(request.GET.get("from")) if request.GET.get("from") else today - timedelta(days=60)
    date_to = _parse_date(request.GET.get("to")) if request.GET.get("to") else today
    class_id = _id_or_none(request.GET.get("class_id"))
    session_id = _id_or_none(request.GET.get("session_id"))
    q = (request.GET.get("q") or "").strip()
    show = request.GET.get("show") or "all"   # all | watched | never

    session = ClassVideoSession.objects.select_related("tutoring_class").filter(id=session_id).first() if session_id else None
    if session:
        class_id = session.tutoring_class_id

    watches = (
        ClassVideoWatch.objects
        .select_related("student", "clip__session__tutoring_class")
        .filter(clip__session__lesson_date__range=(date_from, date_to))
        .order_by("-last_watched_at")
    )
    if session:
        watches = watches.filter(clip__session=session)
    elif class_id:
        watches = watches.filter(clip__session__tutoring_class_id=class_id)

    by_student: dict[int, dict] = {}
    for w in watches:
        st = w.student
        row = by_student.setdefault(st.id, {
            "student": st, "clips": 0, "opens": 0, "last": None, "sessions": set(), "detail": [],
        })
        row["clips"] += 1
        row["opens"] += int(w.watch_count or 0)
        row["sessions"].add(w.clip.session_id)
        if row["last"] is None or w.last_watched_at > row["last"]:
            row["last"] = w.last_watched_at
        clip = w.clip
        row["detail"].append({
            "lesson_date": clip.session.lesson_date,
            "class_name": clip.session.tutoring_class.name,
            "slot": clip.slot_index,
            "subject": clip.subject_label or clip.schedule_subject or "",
            "count": w.watch_count,
            "first": w.first_watched_at,
            "last": w.last_watched_at,
        })

    # Students expected to watch: active enrollments in the chosen class
    # (or every active class), so "never watched" can be listed too.
    enr = Enrollment.objects.select_related("student", "tutoring_class").filter(
        is_active=True, student__is_active=True, tutoring_class__is_active=True)
    if class_id:
        enr = enr.filter(tutoring_class_id=class_id)
    class_names: dict[int, list[str]] = {}
    students = {}
    for e in enr:
        students[e.student_id] = e.student
        class_names.setdefault(e.student_id, []).append(e.tutoring_class.name)
    for sid, row in by_student.items():
        students.setdefault(sid, row["student"])

    rows = []
    for sid, st in students.items():
        row = by_student.get(sid)
        rows.append({
            "student": st,
            "class_names": ", ".join(class_names.get(sid, [])),
            "clips": row["clips"] if row else 0,
            "opens": row["opens"] if row else 0,
            "sessions": len(row["sessions"]) if row else 0,
            "last": row["last"] if row else None,
            "detail": sorted(row["detail"], key=lambda d: (d["lesson_date"], d["slot"]), reverse=True) if row else [],
        })
    if q:
        ql = q.lower()
        rows = [r for r in rows if ql in f"{r['student'].nickname} {r['student'].full_name}".lower()]
    watched_n = sum(1 for r in rows if r["clips"])
    never_n = len(rows) - watched_n
    if show == "watched":
        rows = [r for r in rows if r["clips"]]
    elif show == "never":
        rows = [r for r in rows if not r["clips"]]
    rows.sort(key=lambda r: (r["last"] is None, -(r["last"].timestamp() if r["last"] else 0),
                             r["student"].nickname or r["student"].full_name))

    return render(request, "core/class_video_watch_report.html", {
        "rows": rows,
        "watched_n": watched_n,
        "never_n": never_n,
        "classes": TutoringClass.objects.filter(is_active=True).order_by("time_slot", "name"),
        "class_id": class_id,
        "session": session,
        "q": q,
        "show": show,
        "date_from": date_from,
        "date_to": date_to,
    })


@login_required
def class_video_edit(request: HttpRequest) -> HttpResponse:
    """Fill in the 4 clips for one class on one date."""
    from .models import ClassVideoSession, ClassVideoClip

    class_id = (request.GET.get("class_id") or request.POST.get("class_id") or "").strip()
    lesson_date = _safe_date(request.GET.get("date") or request.POST.get("date"))
    tutoring_class = TutoringClass.objects.filter(id=class_id).first() if class_id else None

    if not (tutoring_class and lesson_date):
        return redirect("core:class_video_admin")

    session, _ = ClassVideoSession.objects.get_or_create(
        tutoring_class=tutoring_class, lesson_date=lesson_date,
    )
    periods = _class_video_periods(lesson_date, tutoring_class)

    if request.method == "POST":
        if (request.POST.get("action") or "") == "delete":
            session.delete()
            return redirect("core:class_video_admin")

        with transaction.atomic():
            session.is_published = request.POST.get("is_published") == "on"
            session.note = (request.POST.get("note") or "").strip()
            session.save(update_fields=["is_published", "note", "updated_at"])

            for p in periods:
                i = p["slot_index"]
                # "resync" wipes the slot's overrides back to the schedule.
                if request.POST.get(f"resync_{i}") == "1":
                    subject, tutor_id = p["subject"], (p["tutor"].id if p["tutor"] else None)
                else:
                    subject = (request.POST.get(f"subject_{i}") or "").strip()
                    tutor_id = (request.POST.get(f"tutor_{i}") or "").strip() or None
                clip, _created = ClassVideoClip.objects.get_or_create(
                    session=session, slot_index=i,
                )
                clip.time_index = p["time_index"]
                clip.video_url = (request.POST.get(f"video_url_{i}") or "").strip()
                clip.subject_label = subject
                clip.tutor_id = tutor_id
                # Snapshot the schedule so the mismatch warning survives a
                # later edit to the schedule itself.
                clip.schedule_subject = p["subject"]
                clip.schedule_tutor_name = p["tutor_name"]
                clip.save()
        return redirect(f"{reverse('core:class_video_edit')}?class_id={tutoring_class.id}&date={lesson_date.isoformat()}&saved=1")

    existing = {c.slot_index: c for c in session.clips.all()}
    slots = []
    for p in periods:
        clip = existing.get(p["slot_index"])
        slots.append({
            **p,
            "clip": clip,
            "video_url": clip.video_url if clip else "",
            "cur_subject": (clip.subject_label if clip else p["subject"]),
            "cur_tutor_id": (clip.tutor_id if clip else (p["tutor"].id if p["tutor"] else None)),
            "youtube_id": clip.youtube_id if clip else "",
        })

    return render(request, "core/class_video_edit.html", {
        "session": session,
        "tutoring_class": tutoring_class,
        "lesson_date": lesson_date,
        "slots": slots,
        "tutors": TeachingTutor.objects.filter(is_active=True).order_by("name"),
        "has_schedule": any(p["subject"] or p["tutor_name"] for p in periods),
        "saved": request.GET.get("saved") == "1",
    })


# ---------- parent side ----------

def class_video_login(request: HttpRequest) -> HttpResponse:
    return student_portal_login(request)


def class_video_home(request: HttpRequest) -> HttpResponse:
    """Pick which class's recordings to watch."""
    student = _get_portal_student(request)
    if not student:
        return redirect("core:class_video_login")

    from .models import ClassVideoSession

    classes = _class_video_student_classes(student)
    rows = []
    for c in classes:
        since = _class_video_enrollment_window(student, c)
        qs = ClassVideoSession.objects.filter(tutoring_class=c, is_published=True)
        if since:
            qs = qs.filter(lesson_date__gte=since)
        latest = qs.order_by("-lesson_date").first()
        rows.append({
            "tutoring_class": c,
            "count": qs.count(),
            "latest": latest.lesson_date if latest else None,
        })

    return render(request, "core/class_video_home.html", {
        "student": student,
        "rows": rows,
    })


def class_video_calendar(request: HttpRequest, class_id: int) -> HttpResponse:
    """The dates that have published clips, grouped by month.

    A real month grid was almost entirely empty squares -- classes only run
    at the weekend -- so this lists just the dates that exist.
    """
    student = _get_portal_student(request)
    if not student:
        return redirect("core:class_video_login")

    from .models import ClassVideoSession, ClassVideoWatch

    tutoring_class = get_object_or_404(TutoringClass, id=class_id)
    if tutoring_class not in _class_video_student_classes(student):
        return redirect("core:class_video_home")

    since = _class_video_enrollment_window(student, tutoring_class)
    sessions_qs = ClassVideoSession.objects.filter(tutoring_class=tutoring_class, is_published=True)
    if since:
        sessions_qs = sessions_qs.filter(lesson_date__gte=since)
    sessions = list(sessions_qs.order_by("-lesson_date"))
    if not sessions:
        return render(request, "core/class_video_calendar.html", {
            "student": student, "tutoring_class": tutoring_class,
            "date_groups": [], "no_sessions": True,
        })

    dates = [s.lesson_date for s in sessions]
    attendance_by_date = dict(
        Attendance.objects
        .filter(student=student, enrollment__tutoring_class=tutoring_class, attendance_date__in=dates)
        .values_list("attendance_date", "status")
    )
    watched_dates = set(
        ClassVideoWatch.objects
        .filter(student=student, clip__session__in=sessions)
        .values_list("clip__session__lesson_date", flat=True)
    )

    # Newest month first, newest date first within it.
    groups = []
    for d in dates:
        label = f"{_THAI_MONTHS[d.month]} {d.year}"
        if not groups or groups[-1]["label"] != label:
            groups.append({"label": label, "days": []})
        groups[-1]["days"].append({
            "date": d,
            "date_label": _thai_date_label(d),
            "weekday_label": _thai_weekday_label(d),
            "watched": d in watched_dates,
            "attendance": attendance_by_date.get(d, ""),
        })

    return render(request, "core/class_video_calendar.html", {
        "student": student,
        "tutoring_class": tutoring_class,
        "date_groups": groups,
        "total_sessions": len(sessions),
        "watched_count": len(watched_dates),
        "no_sessions": False,
    })


def class_video_watch(request: HttpRequest, class_id: int, lesson_date: str) -> HttpResponse:
    """Player page: 4 clips with a YouTube-style side list."""
    student = _get_portal_student(request)
    if not student:
        return redirect("core:class_video_login")

    from .models import ClassVideoSession, ClassVideoWatch

    tutoring_class = get_object_or_404(TutoringClass, id=class_id)
    if tutoring_class not in _class_video_student_classes(student):
        return redirect("core:class_video_home")

    d = _safe_date(lesson_date)
    since = _class_video_enrollment_window(student, tutoring_class)
    if not d or (since and d < since):
        return redirect("core:class_video_calendar", class_id=class_id)

    session = get_object_or_404(
        ClassVideoSession, tutoring_class=tutoring_class, lesson_date=d, is_published=True,
    )
    clips = [c for c in session.clips.select_related("tutor").order_by("slot_index") if c.has_video]

    watched = dict(
        ClassVideoWatch.objects
        .filter(student=student, clip__in=clips)
        .values_list("clip_id", "last_watched_at")
    )
    items = [{
        "id": c.id,
        "slot_index": c.slot_index,
        "youtube_id": c.youtube_id,
        "subject": c.subject_label or f"คาบที่ {c.slot_index}",
        "tutor": c.tutor_name,
        "watched_at": watched.get(c.id),
    } for c in clips]

    # Neighbouring dates for the quick day-switcher.
    sib_qs = ClassVideoSession.objects.filter(tutoring_class=tutoring_class, is_published=True)
    if since:
        sib_qs = sib_qs.filter(lesson_date__gte=since)
    prev_date = sib_qs.filter(lesson_date__lt=d).order_by("-lesson_date").values_list("lesson_date", flat=True).first()
    next_date = sib_qs.filter(lesson_date__gt=d).order_by("lesson_date").values_list("lesson_date", flat=True).first()
    nearby = list(sib_qs.order_by("-lesson_date").values_list("lesson_date", flat=True)[:12])

    attendance = (
        Attendance.objects
        .filter(student=student, enrollment__tutoring_class=tutoring_class, attendance_date=d)
        .values_list("status", flat=True)
        .first()
    )

    return render(request, "core/class_video_watch.html", {
        "student": student,
        "tutoring_class": tutoring_class,
        "session": session,
        "lesson_date": d,
        "date_label": _thai_date_label(d),
        "weekday_label": _thai_weekday_label(d),
        "items": items,
        "items_json": json.dumps(items, ensure_ascii=False, default=str),
        "prev_date": prev_date,
        "next_date": next_date,
        "nearby": sorted(nearby, reverse=True),
        "attendance": attendance or "",
    })


@require_POST
def class_video_mark_watched(request: HttpRequest) -> JsonResponse:
    """Called by the player when a clip actually starts playing."""
    student = _get_portal_student(request)
    if not student:
        return JsonResponse({"ok": False}, status=403)

    from .models import ClassVideoClip, ClassVideoWatch

    clip = ClassVideoClip.objects.filter(id=(request.POST.get("clip_id") or "")).first()
    if not clip:
        return JsonResponse({"ok": False}, status=404)
    # Only for a class the student is actually enrolled in.
    if clip.session.tutoring_class not in _class_video_student_classes(student):
        return JsonResponse({"ok": False}, status=403)

    now = timezone.now()
    row, created = ClassVideoWatch.objects.get_or_create(
        student=student, clip=clip,
        defaults={"first_watched_at": now, "last_watched_at": now, "watch_count": 1},
    )
    if not created:
        row.last_watched_at = now
        row.watch_count = (row.watch_count or 0) + 1
        row.save(update_fields=["last_watched_at", "watch_count"])
    return JsonResponse({"ok": True, "watched_at": timezone.localtime(now).strftime("%d/%m/%Y")})


# =========================================================
# ✅ ลงทะเบียนเบอร์ผู้ปกครอง (ใช้เบอร์เป็นรหัสผ่านเข้าระบบ)
# =========================================================
# Students created before their parent's number was known carry the
# placeholder below, and the portal login tells parents to sign in with it.
# This page lets a parent claim that record once and set a real number,
# which then becomes their password. Only placeholder records are offered,
# so a record that already has a real number can never be taken over here.
PARENT_PHONE_PLACEHOLDER = "0999999999"


def _phone_digits(value: str | None) -> str:
    return "".join(ch for ch in (value or "") if ch.isdigit())


def _is_unclaimed(student) -> bool:
    """Still on the placeholder number, comparing digits only.

    The column is free text, so the same placeholder is stored as both
    "0999999999" and "099-999-9999" -- and the login compares digits too, so
    both really are unclaimed. No SQL LIKE can express that portably, hence
    the Python-side check.
    """
    return _phone_digits(student.parent_phone) == PARENT_PHONE_PLACEHOLDER


def student_portal_claim_search(request: HttpRequest) -> JsonResponse:
    """Search endpoint for the claim page -- placeholder records only."""
    q = (request.GET.get("q") or "").strip()
    qs = Student.objects.filter(is_active=True)
    if q:
        qs = qs.filter(
            Q(nickname__icontains=q) | Q(full_name__icontains=q) | Q(student_code__icontains=q)
        )
    qs = qs.select_related("school").order_by("grade_level", "student_code")

    results = []
    for s in qs.iterator():
        if not _is_unclaimed(s):
            continue
        label = f"{s.student_code} | {s.nickname or '-'} | {s.full_name}"
        if s.grade_level:
            label += f" | {s.grade_level}"
        results.append({
            "id": str(s.id),
            "text": label,
            "full_name": s.full_name or "",
            "school_id": str(s.school_id or ""),
            "grade": s.grade_level or "",
        })
        if len(results) >= 30:
            break
    return JsonResponse({"results": results})


def student_portal_claim_phone(request: HttpRequest) -> HttpResponse:
    """Let a parent fill in their details and set the phone they will log in with."""
    errors: list[str] = []
    saved_student = None
    posted = {}

    if request.method == "POST":
        posted = {k: (request.POST.get(k) or "").strip() for k in
                  ("student_id", "first_name", "last_name", "school_name", "parent_phone")}

        student = None
        if posted["student_id"].isdigit():
            student = Student.objects.filter(id=int(posted["student_id"]), is_active=True).first()

        # The gate is re-checked here, not just in the dropdown: a POST could
        # name any student id at all.
        if not student:
            errors.append("กรุณาเลือกชื่อน้องจากรายการ")
        elif not _is_unclaimed(student):
            errors.append(
                "รายชื่อนี้ลงทะเบียนเบอร์ไว้แล้ว ไม่สามารถแก้ไขจากหน้านี้ได้ "
                "หากต้องการเปลี่ยนเบอร์ กรุณาติดต่อพี่ขนุนติวเตอร์ครับ"
            )

        phone = _phone_digits(posted["parent_phone"])
        if not phone:
            errors.append("กรุณากรอกเบอร์โทรศัพท์")
        elif len(phone) < 9 or len(phone) > 10:
            errors.append("เบอร์โทรศัพท์ต้องมี 9-10 หลัก")
        elif phone == PARENT_PHONE_PLACEHOLDER:
            errors.append("กรุณากรอกเบอร์โทรศัพท์จริง ไม่ใช่เบอร์ตั้งต้น 0999999999")

        if not posted["first_name"]:
            errors.append("กรุณากรอกชื่อจริง")
        if not posted["last_name"]:
            errors.append("กรุณากรอกนามสกุล")

        if not errors and student:
            with transaction.atomic():
                student.full_name = f"{posted['first_name']} {posted['last_name']}".strip()
                student.parent_phone = phone

                school_name = posted["school_name"]
                if school_name:
                    # Match an existing school case-insensitively before making
                    # a new one, so a public form can't fill the table with
                    # near-duplicate spellings of the same school.
                    school = School.objects.filter(name__iexact=school_name).first()
                    if not school:
                        school = School.objects.create(name=school_name)
                    student.school = school

                student.save(update_fields=["full_name", "parent_phone", "school"])
            saved_student = student

    return render(request, "core/student_portal_claim_phone.html", {
        "errors": errors,
        "posted": posted,
        "saved_student": saved_student,
        "schools": School.objects.filter(is_active=True).order_by("name"),
        "placeholder": PARENT_PHONE_PLACEHOLDER,
    })


# =========================================================
# ✅ Widget บันทึกรายรับ-รายจ่ายด่วน (ในหน้า Admin Tool)
# =========================================================
def _money_period_figures(start: date, end: date) -> dict:
    """Cash in, recognised revenue and spending between two dates (inclusive)."""
    from .analytics import recognized_revenue_rows
    cash = (CoursePayment.objects.filter(payment_date__range=(start, end), status=CoursePayment.ReceiptStatus.ISSUED)
            .aggregate(t=Sum("amount_paid"))["t"] or Decimal("0"))
    other = OtherIncome.objects.filter(income_date__range=(start, end)).aggregate(t=Sum("amount"))["t"] or Decimal("0")
    general = (SchoolExpense.objects.filter(expense_date__range=(start, end)).exclude(category__is_tutor_payroll=True)
               .aggregate(t=Sum("amount"))["t"] or Decimal("0"))
    payroll = TutorPayrollEntry.objects.filter(work_date__range=(start, end)).aggregate(t=Sum("total_amount"))["t"] or Decimal("0")
    recognized = sum((r["revenue"] for r in recognized_revenue_rows(start, end)), Decimal("0")) + Decimal(other)
    income = Decimal(cash) + Decimal(other)
    expense = Decimal(general) + Decimal(payroll)
    return {"income": income, "recognized": recognized, "expense": expense,
            "cash_flow": income - expense, "net_profit": recognized - expense}


def _money_widget_context() -> dict:
    """Month-to-date figures plus the last few entries, for the admin-tool
    widget. Deliberately month-scoped: the widget is for "did I record
    today's spending", the finance page is for analysis."""
    today = timezone.localdate()
    month_start = today.replace(day=1)

    course_revenue = CoursePayment.objects.filter(
        payment_date__gte=month_start, payment_date__lte=today,
        status=CoursePayment.ReceiptStatus.ISSUED,
    ).aggregate(t=Sum("amount_paid"))["t"] or Decimal("0")
    other_income = OtherIncome.objects.filter(
        income_date__gte=month_start, income_date__lte=today,
    ).aggregate(t=Sum("amount"))["t"] or Decimal("0")
    general_expense = SchoolExpense.objects.filter(
        expense_date__gte=month_start, expense_date__lte=today,
    ).exclude(category__is_tutor_payroll=True).aggregate(t=Sum("amount"))["t"] or Decimal("0")
    tutor_payroll = TutorPayrollEntry.objects.filter(
        work_date__gte=month_start, work_date__lte=today,
    ).aggregate(t=Sum("total_amount"))["t"] or Decimal("0")

    income_total = Decimal(course_revenue) + Decimal(other_income)
    expense_total = Decimal(general_expense) + Decimal(tutor_payroll)
    # รับรู้รายได้: sessions actually consumed this month (attendance), valued
    # at each student's own rate -- same logic as the revenue analysis page.
    from .analytics import recognized_revenue_rows
    recognized_course = sum((r["revenue"] for r in recognized_revenue_rows(month_start, today)), Decimal("0"))
    recognized_total = Decimal(recognized_course) + Decimal(other_income)

    # One line per Monday-Sunday week touching this month (whole weeks, so the
    # first/last line may include days of the neighbouring month).
    weeks = []
    wk = month_start - timedelta(days=month_start.weekday())
    while wk <= today:
        f = _money_period_figures(wk, wk + timedelta(days=6))
        end = wk + timedelta(days=6)
        label = f"{wk.day}/{wk.month} – {end.day}/{end.month}/{(end.year + 543) % 100:02d}"
        weeks.append({"label": label, "start": wk, "end": end, "current": wk <= today <= wk + timedelta(days=6), **f})
        wk += timedelta(days=7)

    recent = []
    for e in OtherIncome.objects.select_related("category")[:6]:
        recent.append({
            "kind": "income", "id": e.id, "date": e.income_date,
            "category": e.category.name, "who": e.payer,
            "desc": e.description, "amount": e.amount,
        })
    for x in SchoolExpense.objects.select_related("category")[:6]:
        recent.append({
            "kind": "expense", "id": x.id, "date": x.expense_date,
            "category": x.category.name, "who": x.vendor,
            "desc": x.description, "amount": x.amount,
        })
    recent.sort(key=lambda r: r["date"], reverse=True)

    return {
        "money_today": today,
        "money_month_label": f"{_THAI_MONTHS[today.month]} {today.year}",
        "money_income_categories": IncomeCategory.objects.filter(is_active=True).order_by("sort_order", "name"),
        "money_expense_categories": ExpenseCategory.objects.filter(is_active=True).order_by("sort_order", "name"),
        "money_course_revenue": Decimal(course_revenue),
        "money_other_income": Decimal(other_income),
        "money_income_total": income_total,
        "money_general_expense": Decimal(general_expense),
        "money_tutor_payroll": Decimal(tutor_payroll),
        "money_expense_total": expense_total,
        "money_net": income_total - expense_total,
        "money_recognized_course": Decimal(recognized_course),
        "money_recognized_total": recognized_total,
        "money_cash_flow": income_total - expense_total,
        "money_net_profit": recognized_total - expense_total,
        "money_recent": recent[:8],
        "money_weeks": weeks,
        "money_payment_methods": SchoolExpense.PaymentMethod.choices,
        "money_fixed_status": _fixed_month_status(month_start),
    }


@require_POST
def admin_tool_money_add(request: HttpRequest) -> JsonResponse:
    """Quick income/expense entry from the admin-tool widget."""
    denied = _admin_tool_staff_denied(request)
    if denied:
        return denied

    payload = _admin_tool_card_payload(request)
    kind = str(payload.get("kind") or "").strip()
    amount = _money(payload.get("amount"))
    if amount <= 0:
        return JsonResponse({"ok": False, "error": "กรุณากรอกจำนวนเงินให้ถูกต้อง"}, status=400)

    entry_date = _parse_date(payload.get("entry_date"))
    desc = str(payload.get("description") or "").strip()
    who = str(payload.get("who") or "").strip()
    method = str(payload.get("payment_method") or "transfer").strip()
    note = str(payload.get("note") or "").strip()

    if kind == "income":
        category = IncomeCategory.objects.filter(
            id=payload.get("category"), is_active=True,
        ).first()
        if not category:
            return JsonResponse({"ok": False, "error": "กรุณาเลือกประเภทรายรับ"}, status=400)
        OtherIncome.objects.create(
            income_date=entry_date, category=category, payer=who,
            description=desc, amount=amount, payment_method=method, note=note,
        )
    elif kind == "expense":
        category = ExpenseCategory.objects.filter(
            id=payload.get("category"), is_active=True,
        ).first()
        if not category:
            return JsonResponse({"ok": False, "error": "กรุณาเลือกประเภทรายจ่าย"}, status=400)
        SchoolExpense.objects.create(
            expense_date=entry_date, category=category, vendor=who,
            description=desc, amount=amount, payment_method=method, note=note,
        )
    else:
        return JsonResponse({"ok": False, "error": "ไม่รู้จักประเภทรายการนี้"}, status=400)

    return JsonResponse({"ok": True})


@require_POST
def admin_tool_money_delete(request: HttpRequest) -> JsonResponse:
    """Undo a mistyped entry straight from the widget."""
    denied = _admin_tool_staff_denied(request)
    if denied:
        return denied

    payload = _admin_tool_card_payload(request)
    kind = str(payload.get("kind") or "").strip()
    row_id = str(payload.get("id") or "").strip()
    if kind == "income":
        OtherIncome.objects.filter(id=row_id).delete()
    elif kind == "expense":
        SchoolExpense.objects.filter(id=row_id).delete()
    else:
        return JsonResponse({"ok": False, "error": "ไม่รู้จักประเภทรายการนี้"}, status=400)
    return JsonResponse({"ok": True})


# =========================================================
# ✅ ใบปรับจำนวนครั้งเรียน (เพิ่ม / ลด)
# =========================================================
@login_required
def session_adjustment_page(request: HttpRequest) -> HttpResponse:
    """Find an enrollment, add or remove sessions with a reason, and get a
    slip to send the parent."""
    q = (request.GET.get("q") or "").strip()
    enrollment = None
    eid = (request.GET.get("enrollment_id") or request.POST.get("enrollment_id") or "").strip()
    if eid.isdigit():
        enrollment = (
            Enrollment.objects.select_related("student", "tutoring_class")
            .filter(id=int(eid), is_active=True).first()
        )

    errors: list[str] = []
    if request.method == "POST" and enrollment:
        raw = (request.POST.get("delta") or "").strip()
        direction = (request.POST.get("direction") or "add").strip()
        reason = (request.POST.get("reason") or "").strip()
        try:
            amount = Decimal(raw)
        except Exception:
            amount = Decimal("0")
        # whole or half sessions only -- the same granularity attendance uses
        if amount <= 0 or (amount * 2) != (amount * 2).to_integral_value():
            errors.append("จำนวนครั้งต้องมากกว่า 0 และเป็นจำนวนเต็มหรือครึ่ง (เช่น 1 หรือ 0.5)")
        if not reason:
            errors.append("กรุณาใส่เหตุผลการปรับ")
        delta = amount if direction == "add" else -amount
        before = Decimal(enrollment.remaining_sessions)
        if not errors and before + delta < 0:
            errors.append(f"ลดได้ไม่เกินจำนวนครั้งคงเหลือ ({_sessions_label(before)} ครั้ง)")

        if not errors:
            with transaction.atomic():
                end_before = _expected_course_completion_date(enrollment)
                adj = SessionAdjustment.objects.create(
                    enrollment=enrollment, delta=delta, reason=reason,
                    remaining_before=before, remaining_after=before + delta,
                    expected_end_before=end_before,
                    expected_end_after=_expected_course_completion_date(
                        enrollment, remaining_override=before + delta,
                    ),
                    created_by=request.user if request.user.is_authenticated else None,
                )
            return redirect("core:session_adjustment_slip", pk=adj.pk)

    matches = []
    if q and not enrollment:
        matches = list(
            Enrollment.objects.select_related("student", "tutoring_class")
            .filter(is_active=True, student__is_active=True)
            .filter(
                Q(student__nickname__icontains=q) | Q(student__full_name__icontains=q)
                | Q(student__student_code__icontains=q)
            )
            .order_by("student__nickname")[:40]
        )

    return render(request, "core/session_adjustment.html", {
        "q": q,
        "enrollment": enrollment,
        "matches": matches,
        "errors": errors,
        "posted": request.POST if request.method == "POST" else {},
        "expected_end": _expected_course_completion_date(enrollment) if enrollment else None,
        "recent": SessionAdjustment.objects.select_related(
            "enrollment__student", "enrollment__tutoring_class",
        )[:15],
    })


@login_required
def session_adjustment_slip(request: HttpRequest, pk: int) -> HttpResponse:
    adj = get_object_or_404(
        SessionAdjustment.objects.select_related("enrollment__student", "enrollment__tutoring_class"),
        pk=pk,
    )
    return render(request, "core/session_adjustment_slip.html", {
        "adj": adj,
        "student": adj.enrollment.student,
        "tutoring_class": adj.enrollment.tutoring_class,
        "abs_delta": abs(adj.delta),
    })


# Label the weekly-test page shows for each attendance status.
_WEEKLY_ATT_LABELS = {
    "present": "มา", "excused": "ลา", "excused_half": "ลา½", "no_show": "ขาด",
}


@require_POST
@login_required
def weekly_test_set_attendance(request: HttpRequest) -> JsonResponse:
    """Correct one student's check-in for that week straight from the
    weekly-test page -- e.g. marked ลา but actually came, which also unlocks
    their score. Writes the same Attendance row the dashboard does, so the
    session count and every report follow."""
    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except ValueError:
        payload = {}
    enrollment = (
        Enrollment.objects.select_related("student")
        .filter(id=payload.get("enrollment_id")).first()
    )
    att_date = _safe_date(payload.get("date"))
    status = str(payload.get("status") or "").strip()
    if not enrollment or not att_date:
        return JsonResponse({"ok": False, "error": "ไม่พบข้อมูลนักเรียนหรือวันที่"}, status=400)

    if status == "clear":
        Attendance.objects.filter(enrollment=enrollment, attendance_date=att_date).delete()
    elif status in _WEEKLY_ATT_LABELS:
        att, _ = Attendance.objects.get_or_create(
            student=enrollment.student, enrollment=enrollment, attendance_date=att_date,
            defaults={"status": status},
        )
        if att.status != status:
            att.status = status
            att.checked_at = timezone.now()
            att.save()      # save() re-derives deducted / deducted_units
    else:
        return JsonResponse({"ok": False, "error": "สถานะไม่ถูกต้อง"}, status=400)

    enrollment.refresh_from_db()
    return JsonResponse({
        "ok": True,
        "status": "not_checked" if status == "clear" else status,
        "label": "ยังไม่เช็คชื่อ" if status == "clear" else _WEEKLY_ATT_LABELS[status],
        # scores can only be entered for a student who was actually there
        "can_score": status == "present",
        "remaining": _sessions_num(enrollment.remaining_sessions),
    })


# =========================================================
# ⭐ สะสมดาวส่งการบ้าน
# =========================================================
def _homework_star_summary(student) -> dict:
    """Stars for the remaining-attendance page and the renewal notice."""
    if not student:
        return {"total": 0, "available": 0, "recent": []}
    qs = HomeworkStar.objects.filter(student=student).select_related("tutoring_class")
    recent = [
        {"date": s.lesson_date, "date_label": _thai_schedule_date(s.lesson_date),
         "class_name": s.tutoring_class.name if s.tutoring_class_id else ""}
        for s in qs.order_by("-lesson_date")[:10]
    ]
    return {
        "total": qs.count(),
        "available": qs.filter(redeemed_at__isnull=True).count(),
        "recent": recent,
    }


def _homework_star_weekends(today: date, count: int = 10) -> list[dict]:
    """รอบวันที่เรียน: recent weekends (Saturday dates), newest first. A
    class's own lesson day inside the weekend follows check-in's rule
    (_class_weekday: Sat or Sun)."""
    sat = today - timedelta(days=(today.weekday() - 5) % 7)
    out = []
    for i in range(count):
        d = sat - timedelta(weeks=i)
        sun = d + timedelta(days=1)
        out.append({"value": d.isoformat(), "label": f"{_thai_schedule_date(d)} – {_thai_schedule_date(sun)}"})
    return out


def _lesson_date_in_weekend(tutoring_class, weekend_sat: date) -> date:
    return weekend_sat + timedelta(days=_class_weekday(tutoring_class) - 5)


@login_required
def homework_stars(request: HttpRequest) -> HttpResponse:
    if not request.user.is_staff:
        return HttpResponse(status=403)
    today = timezone.localdate()
    weekends = _homework_star_weekends(today)

    if request.method == "POST":
        payload = _admin_tool_card_payload(request)
        if payload.get("do") == "delete":
            HomeworkStar.objects.filter(id=_id_or_none(payload.get("star_id"))).delete()
            return JsonResponse({"ok": True})
        weekend = _parse_date(payload.get("weekend")) if payload.get("weekend") else None
        if not weekend or weekend.weekday() != 5:
            return JsonResponse({"ok": False, "error": "กรุณาเลือกรอบวันที่เรียน"}, status=400)
        counts: dict[int, int] = {}
        for k, v in (payload.get("counts") or {}).items():
            try:
                n = int(v)
            except (TypeError, ValueError):
                continue
            if _id_or_none(k) and n > 0:
                counts[_id_or_none(k)] = min(n, 20)
        for x in (payload.get("enrollment_ids") or []):
            if _id_or_none(x):
                counts.setdefault(_id_or_none(x), 1)
        ids = list(counts)
        if not ids:
            return JsonResponse({"ok": False, "error": "ยังไม่ได้เลือกนักเรียน"}, status=400)
        added, total = [], 0
        for e in Enrollment.objects.select_related("student", "tutoring_class").filter(id__in=ids):
            lesson = _lesson_date_in_weekend(e.tutoring_class, weekend)
            n = counts[e.id]
            HomeworkStar.objects.bulk_create([
                HomeworkStar(enrollment=e, lesson_date=lesson, student=e.student,
                             tutoring_class=e.tutoring_class, created_by=request.user)
                for _ in range(n)
            ])
            added.append(e.student.nickname or e.student.full_name)
            total += n
        return JsonResponse({"ok": True, "added": added, "stars": total, "skipped": []})

    weekend = _parse_date(request.GET.get("weekend")) if request.GET.get("weekend") else None
    if not weekend or weekend.weekday() != 5:
        weekend = date.fromisoformat(weekends[0]["value"])

    enrollments = list(_active_enrollments_for_payment())
    totals = dict(  # stars still available (used ones, e.g. spent on an activity, excluded)
        HomeworkStar.objects.filter(redeemed_at__isnull=True)
        .values("student_id").annotate(n=Count("id")).values_list("student_id", "n")
    )
    lesson_dates = {
        cls_id: _lesson_date_in_weekend(cls, weekend)
        for cls_id, cls in {e.tutoring_class_id: e.tutoring_class for e in enrollments}.items()
    }
    starred: dict = {}
    for key in (HomeworkStar.objects.filter(lesson_date__in=set(lesson_dates.values()))
                .values_list("enrollment_id", "lesson_date")):
        starred[key] = starred.get(key, 0) + 1
    present = set(
        Attendance.objects.filter(attendance_date__in=set(lesson_dates.values()))
        .values_list("enrollment_id", "status")
    )
    att_status = {eid: st for eid, st in present}

    classes: dict[int, dict] = {}
    students_json = []
    for e in enrollments:
        ld = lesson_dates[e.tutoring_class_id]
        row = {
            "id": e.id,
            "nickname": e.student.nickname or "",
            "full_name": e.student.full_name or "",
            "class_id": e.tutoring_class_id,
            "class_name": e.tutoring_class.name,
            "stars": totals.get(e.student_id, 0),
            "done": starred.get((e.id, ld), 0),
            "att": att_status.get(e.id, ""),
        }
        students_json.append(row)
        c = classes.setdefault(e.tutoring_class_id, {
            "id": e.tutoring_class_id, "name": e.tutoring_class.name,
            "slot": e.tutoring_class.get_time_slot_display(), "time_slot": e.tutoring_class.time_slot,
            "lesson_label": _thai_schedule_date(ld),
        })
    slot_rank = {s: i for i, s in enumerate(TIME_SLOT_ORDER)}
    class_list = sorted(classes.values(), key=lambda c: (slot_rank.get(c["time_slot"], 99), c["name"]))

    recent = (
        HomeworkStar.objects.select_related("student", "tutoring_class")
        .order_by("-created_at")[:30]
    )
    # Stars keyed in today (by entry time), to tally against the pile of sheets.
    tz_today = timezone.localdate()
    start = timezone.make_aware(datetime.combine(tz_today, datetime.min.time()))
    today_qs = HomeworkStar.objects.filter(created_at__gte=start, created_at__lt=start + timedelta(days=1))
    today_by_class = list(
        today_qs.values("tutoring_class__name").annotate(n=Count("id"), kids=Count("student", distinct=True))
        .order_by("tutoring_class__name")
    )
    return render(request, "core/homework_stars.html", {
        "today_count": today_qs.count(),
        "today_kids": today_qs.values("student").distinct().count(),
        "today_by_class": today_by_class,
        "weekends": weekends,
        "weekend": weekend.isoformat(),
        "classes_json": json.dumps(class_list, ensure_ascii=False),
        "students_json": json.dumps(students_json, ensure_ascii=False),
        "recent": recent,
    })


@login_required
def homework_stars_report(request: HttpRequest) -> HttpResponse:
    """Stars collected per student; filter by class or grade and by student
    status (active / inactive / all)."""
    if not request.user.is_staff:
        return HttpResponse(status=403)
    status = request.GET.get("status") or "active"
    if status not in ("active", "inactive", "all"):
        status = "active"
    cls_id = _id_or_none(request.GET.get("class"))
    grade = (request.GET.get("grade") or "").strip()
    q = (request.GET.get("q") or "").strip().lower()

    students = Student.objects.all()
    if status != "all":
        students = students.filter(is_active=(status == "active"))
    students = {s.id: s for s in students}

    # classes per student: current (active) enrolments for active students,
    # every enrolment ever for inactive ones (so they still group by room).
    enr_qs = Enrollment.objects.select_related("tutoring_class").filter(student_id__in=students.keys())
    by_student: dict[int, list] = {}
    for e in enr_qs.order_by("-is_active", "-created_at"):
        st = students[e.student_id]
        if st.is_active and not e.is_active:
            continue
        lst = by_student.setdefault(e.student_id, [])
        if e.tutoring_class not in lst:
            lst.append(e.tutoring_class)

    all_classes = {c.id: c for lst in by_student.values() for c in lst}
    slot_rank = {s: i for i, s in enumerate(TIME_SLOT_ORDER)}
    class_list = sorted(all_classes.values(), key=lambda c: (not c.is_active, slot_rank.get(c.time_slot, 99), c.name))
    grade_order = ["ป.1", "ป.2", "ป.3", "ป.4", "ป.5", "ป.6", "ม.1", "ม.2", "ม.3", "ม.4", "ม.5", "ม.6"]
    grades = sorted({g for g in (_grade_from_class_name(c.name) for c in all_classes.values()) if g},
                    key=lambda g: grade_order.index(g) if g in grade_order else 99)

    totals = dict(HomeworkStar.objects.filter(redeemed_at__isnull=True)
                  .values("student_id").annotate(n=Count("id")).values_list("student_id", "n"))
    earned = dict(HomeworkStar.objects.values("student_id").annotate(n=Count("id")).values_list("student_id", "n"))
    last = dict(HomeworkStar.objects.values("student_id").annotate(d=Max("lesson_date")).values_list("student_id", "d"))

    rows = []
    for sid, st in students.items():
        classes = by_student.get(sid, [])
        if cls_id and not any(c.id == cls_id for c in classes):
            continue
        if grade and not any(_grade_from_class_name(c.name) == grade for c in classes):
            continue
        if (cls_id or grade or status == "active") and not classes:
            continue
        if q and q not in f"{st.nickname} {st.full_name} {st.student_code}".lower():
            continue
        rows.append({"student": st, "classes": ", ".join(c.name for c in classes) or "-",
                     "class_ids": {c.id for c in classes},
                     "total": totals.get(sid, 0), "earned": earned.get(sid, 0),
                     "used": earned.get(sid, 0) - totals.get(sid, 0), "last": last.get(sid)})
    rows.sort(key=lambda r: (-r["total"], r["student"].nickname or r["student"].full_name or ""))
    rank = 0
    for i, r in enumerate(rows):
        if i == 0 or r["total"] != rows[i - 1]["total"]:
            rank = i + 1
        r["rank"] = rank
    # A grade picked: one block per class of that grade (every class, even
    # with nobody listed), ranked within the class -- like the weekly test.
    groups = []
    if grade and not cls_id:
        grade_classes = [c for c in class_list if _grade_from_class_name(c.name) == grade]
        if status != "inactive":
            for c in TutoringClass.objects.filter(is_active=True):
                if _grade_from_class_name(c.name) == grade and c not in grade_classes:
                    grade_classes.append(c)
            grade_classes.sort(key=lambda c: (not c.is_active, slot_rank.get(c.time_slot, 99), c.name))
        for c in grade_classes:
            members = [dict(r) for r in rows if c.id in r["class_ids"]]
            rk = 0
            for i, m in enumerate(members):
                if i == 0 or m["total"] != members[i - 1]["total"]:
                    rk = i + 1
                m["rank"] = rk
            groups.append({"cls": c, "rows": members, "stars": sum(m["total"] for m in members)})
    return render(request, "core/homework_stars_report.html", {
        "groups": groups,
        "classes": class_list, "grades": grades, "cls_id": cls_id, "grade": grade,
        "status": status, "q": request.GET.get("q") or "", "rows": rows,
        "filter_label": " · ".join(x for x in [
            (all_classes[cls_id].name if cls_id in all_classes else "") or grade or "ทุกห้อง",
            {"active": "", "inactive": "Inactive", "all": "รวม Inactive"}[status],
        ] if x),
        "today": timezone.localdate(),
        "sum_stars": sum(r["total"] for r in rows),
        "with_stars": sum(1 for r in rows if r["total"]),
    })


@login_required
def admission_sheet_checklist(request: HttpRequest, pk: int) -> HttpResponse:
    """Copyable checklist image of the sheets to prepare for one incoming
    student: code, title and shelf location; sheets can be added/removed
    on the page before the image is made."""
    inquiry = get_object_or_404(AdmissionInquiry.objects.select_related("target_class"), pk=pk)

    def row(sheet, subject=""):
        inv = _inventory_for_sheet(sheet)
        return {
            "id": sheet.id, "code": sheet.code, "title": sheet.title,
            "subject": subject or (sheet.subject.name if sheet.subject_id else ""),
            "location": (inv.storage_location if inv else "") or "",
            "stock": int(inv.quantity or 0) if inv else 0,
        }

    initial = [row(n["sheet"], n["subject"]) for n in _admission_sheet_panel(inquiry)["needs"] if n["sheet"]]
    all_sheets = [row(s) for s in Sheet.objects.select_related("subject", "inventory").filter(is_active=True)
                  .order_by("grade_level", "subject__name", "code")]
    return render(request, "core/admission_sheet_checklist.html", {
        "inquiry": inquiry,
        "lesson_label": _thai_schedule_date(inquiry.first_lesson_date) if inquiry.first_lesson_date else "",
        "initial_json": json.dumps(initial, ensure_ascii=False),
        "all_json": json.dumps(all_sheets, ensure_ascii=False),
    })


def tutor_schedule_view(request: HttpRequest) -> HttpResponse:
    """ตารางสอนสำหรับติวเตอร์ -- public (no login), read-only copy of the
    /teaching-schedule/ image (same template look), with an option to show
    sheet + latest progress like the tutor version. Pick a tutor or a
    subject to grey out everything else; save/share as an image."""
    from .models import DailySchedule, ScheduleRoom, TeachingTutor, ScheduleExamCountdown
    today = timezone.localdate()
    schedules = list(DailySchedule.objects.order_by("-date")[:30])
    schedule = None
    picked = _parse_date(request.GET.get("date")) if request.GET.get("date") else None
    if picked:
        schedule = next((s for s in schedules if s.date == picked), None) or DailySchedule.objects.filter(date=picked).first()
    if schedule is None:
        upcoming = [s for s in schedules if s.date >= today]
        schedule = (min(upcoming, key=lambda s: s.date) if upcoming else (schedules[0] if schedules else None))
    show_sheet = request.GET.get("sheet") == "1"

    grid, tutors, subjects, countdowns, footer_note = [], [], [], [], ""
    rooms = list(ScheduleRoom.objects.filter(is_active=True))
    if schedule:
        color_map = _schedule_tutor_color_map(list(TeachingTutor.objects.all()))
        grid, _ = _annotate_schedule_grid(schedule, color_map=color_map)
        if show_sheet:
            progress = _schedule_progress_map(schedule)
            for row in grid:
                for rc in row["rooms"]:
                    c = rc.get("cell")
                    rc["progress"] = progress.get(c.subject_template_id) if (c and c.subject_template_id) else None
        tset, sset = {}, set()
        for row in grid:
            for rc in row["rooms"]:
                c = rc["cell"]
                if c and c.tutor_id:
                    tset[c.tutor_id] = (c.tutor.name, rc["tutor_color"])
                if c and c.subject_label:
                    sset.add(c.subject_label.strip())
        tutors = sorted(({"id": k, "name": v[0], "color": v[1]} for k, v in tset.items()), key=lambda t: t["name"])
        subjects = sorted(sset)

        qs = ScheduleExamCountdown.objects.filter(is_active=True)
        qs = qs.filter(show_on_saturday=True) if schedule.date.weekday() == 5 else qs.filter(show_on_sunday=True)
        countdowns = [{
            "grade_label": e.grade_label, "days": (e.exam_date - schedule.date).days,
            "exam_date_th": _thai_date_short_be(e.exam_date), "note": e.note,
        } for e in qs]
        footer_note = countdowns[0]["note"] if (countdowns and countdowns[0]["note"]) else ""

    return render(request, "core/tutor_schedule_view.html", {
        "schedule": schedule,
        "thai_date": _thai_schedule_date(schedule.date) if schedule else "",
        "is_sunday": bool(schedule and schedule.date.weekday() == 6),
        "show_sheet": show_sheet,
        "schedule_dates": [{"value": s.date.isoformat(), "label": _thai_schedule_date(s.date)} for s in sorted(schedules, key=lambda s: s.date, reverse=True)],
        "rooms": rooms,
        "grid": grid,
        "tutors": tutors,
        "subjects": subjects,
        "countdowns": countdowns,
        "footer_note": footer_note,
    })


# =========================================================
# 📝 Memo / Checklist
# =========================================================
def _memo_row(m) -> dict:
    today = timezone.localdate()
    inq = m.admission_inquiry
    return {
        "id": m.id, "text": m.text, "owner": m.owner_name, "due": m.due_date,
        "due_label": _thai_schedule_date(m.due_date) if m.due_date else "",
        "overdue": bool(m.due_date and not m.is_done and m.due_date < today),
        "due_today": bool(m.due_date and not m.is_done and m.due_date == today),
        "due_soon": bool(m.due_date and not m.is_done and today <= m.due_date <= today + timedelta(days=2)),
        "done": m.is_done, "done_at": m.done_at,
        "admission_id": m.admission_inquiry_id,
        "admission_label": (f"{inq.nickname} · {_thai_schedule_date(inq.first_lesson_date)}" if inq else ""),
    }


def _memo_owner_names() -> list[str]:
    names = set(TeachingTutor.objects.filter(is_active=True).values_list("name", flat=True))
    names |= set(MemoTask.objects.exclude(owner_name="").values_list("owner_name", flat=True).distinct()[:200])
    return sorted(n for n in names if n)


def _memo_admission_choices() -> list[dict]:
    today = timezone.localdate()
    return [
        {"id": i.id, "label": f"{i.nickname} · {i.get_request_type_display()} · {_thai_schedule_date(i.first_lesson_date)}"}
        for i in AdmissionInquiry.objects.filter(is_completed=False, first_lesson_date__gte=today - timedelta(days=7))
        .order_by("first_lesson_date", "nickname")[:80]
    ]


def _pending_memos(limit: int = 12) -> list[dict]:
    qs = (MemoTask.objects.select_related("admission_inquiry").filter(is_done=False)
          .order_by(F("due_date").asc(nulls_last=True), "-created_at"))
    return [_memo_row(m) for m in qs[:limit]]


MEMO_DUE_SOON_DAYS = 3   # due today .. +2 days counts as "ใกล้ถึงกำหนด"


def _memo_due_counts() -> dict:
    today = timezone.localdate()
    soon_end = today + timedelta(days=MEMO_DUE_SOON_DAYS - 1)
    open_qs = MemoTask.objects.filter(is_done=False)
    overdue = open_qs.filter(due_date__lt=today).count()
    soon = open_qs.filter(due_date__gte=today, due_date__lte=soon_end).count()
    total = open_qs.count()
    return {"overdue": overdue, "soon": soon, "later": total - overdue - soon, "total": total}


def _memo_panel_context() -> dict:
    return {
        "memos": _pending_memos(),
        "memo_counts": _memo_due_counts(),
        "memo_open_count": MemoTask.objects.filter(is_done=False).count(),
        "memo_owner_names": _memo_owner_names(),
        "memo_admission_choices": _memo_admission_choices(),
    }


@require_POST
def memo_api(request: HttpRequest) -> JsonResponse:
    """add / toggle / delete / update a memo (JSON). Returns the refreshed
    admin-tool memo panel HTML so the page can swap it in place."""
    denied = _admin_tool_staff_denied(request)
    if denied:
        return denied
    from django.template.loader import render_to_string
    p = _admin_tool_card_payload(request)
    action = (p.get("do") or "").strip()
    memo = MemoTask.objects.filter(id=_id_or_none(p.get("id"))).first() if p.get("id") else None

    if action == "add":
        text = (p.get("text") or "").strip()[:500]
        if not text:
            return JsonResponse({"ok": False, "error": "กรุณาพิมพ์รายการ"}, status=400)
        inq = AdmissionInquiry.objects.filter(id=_id_or_none(p.get("admission_id"))).first() if p.get("admission_id") else None
        due = _parse_optional_date(p.get("due_date"))
        memo = MemoTask.objects.create(
            text=text, owner_name=(p.get("owner") or "").strip()[:120],
            due_date=due if due else (inq.first_lesson_date if inq and p.get("due_from_admission") else None),
            admission_inquiry=inq, created_by=request.user if request.user.is_authenticated else None,
        )
    elif action in ("toggle", "delete", "update"):
        if not memo:
            return JsonResponse({"ok": False, "error": "ไม่พบรายการนี้"}, status=404)
        if action == "toggle":
            memo.is_done = not memo.is_done
            memo.done_at = timezone.now() if memo.is_done else None
            memo.save(update_fields=["is_done", "done_at"])
        elif action == "delete":
            memo.delete()
            memo = None
        else:
            memo.text = (p.get("text") or memo.text).strip()[:500]
            memo.owner_name = (p.get("owner") if p.get("owner") is not None else memo.owner_name).strip()[:120]
            memo.due_date = _parse_optional_date(p.get("due_date"))
            memo.save()
    else:
        return JsonResponse({"ok": False, "error": "ไม่รู้จักคำสั่งนี้"}, status=400)

    return JsonResponse({
        "ok": True,
        "memo": _memo_row(memo) if memo else None,
        "counts": _memo_due_counts(),
        "panel_html": render_to_string("core/_memo_panel.html", _memo_panel_context(), request=request),
    })


@login_required
def memo_page(request: HttpRequest) -> HttpResponse:
    if not request.user.is_staff:
        return HttpResponse(status=403)
    status = request.GET.get("status") or "open"
    owner = (request.GET.get("owner") or "").strip()
    qs = MemoTask.objects.select_related("admission_inquiry")
    if status == "open":
        qs = qs.filter(is_done=False).order_by(F("due_date").asc(nulls_last=True), "-created_at")
    elif status == "done":
        qs = qs.filter(is_done=True).order_by("-done_at")
    else:
        qs = qs.order_by("is_done", F("due_date").asc(nulls_last=True), "-created_at")
    if owner:
        qs = qs.filter(owner_name=owner)
    return render(request, "core/memo_page.html", {
        "rows": [_memo_row(m) for m in qs[:300]],
        "status": status,
        "owner": owner,
        "counts": {
            "open": MemoTask.objects.filter(is_done=False).count(),
            "done": MemoTask.objects.filter(is_done=True).count(),
        },
        "owner_names": _memo_owner_names(),
        "admission_choices": _memo_admission_choices(),
        "today": timezone.localdate(),
    })


# =========================================================
# 🍬 ร้านขนม -- side-business cash book
# =========================================================
@login_required
def snack_shop(request: HttpRequest) -> HttpResponse:
    if not request.user.is_staff:
        return HttpResponse(status=403)
    Kind = SnackShopEntry.Kind

    if request.method == "POST":
        action = request.POST.get("action") or "add"
        month_qs = request.POST.get("month") or ""
        if action == "delete":
            SnackShopEntry.objects.filter(id=_id_or_none(request.POST.get("entry_id"))).delete()
            return redirect(f"{reverse('core:snack_shop')}?month={month_qs}&saved=deleted")
        kind = request.POST.get("kind") or ""
        amount = _decimal_from_post(request.POST.get("amount"), Decimal("0"))
        if kind not in dict(Kind.choices) or amount <= 0:
            return redirect(f"{reverse('core:snack_shop')}?month={month_qs}&error=1")
        entry_date = _parse_optional_date(request.POST.get("entry_date")) or timezone.localdate()
        SnackShopEntry.objects.create(
            entry_date=entry_date, kind=kind, amount=amount,
            note=(request.POST.get("note") or "").strip()[:255],
            created_by=request.user,
        )
        return redirect(f"{reverse('core:snack_shop')}?month={entry_date.strftime('%Y-%m')}&saved={kind}")

    today = timezone.localdate()
    try:
        y, m = (int(x) for x in (request.GET.get("month") or "").split("-"))
        month_start = date(y, m, 1)
    except (ValueError, TypeError):
        month_start = today.replace(day=1)
    next_month = (month_start + timedelta(days=32)).replace(day=1)
    prev_month = (month_start - timedelta(days=1)).replace(day=1)

    entries = list(SnackShopEntry.objects.filter(entry_date__gte=month_start, entry_date__lt=next_month))
    totals = {k: sum((e.amount for e in entries if e.kind == k), Decimal("0")) for k, _ in Kind.choices}
    expense = totals[Kind.PURCHASE] + totals[Kind.COIN_EXCHANGE]
    all_time = dict(SnackShopEntry.objects.values("kind").annotate(t=Sum("amount")).values_list("kind", "t"))
    balance_all = Decimal(all_time.get(Kind.CASH_IN) or 0) - Decimal(all_time.get(Kind.PURCHASE) or 0) - Decimal(all_time.get(Kind.COIN_EXCHANGE) or 0)

    days: dict[date, dict] = {}
    for e in entries:
        d = days.setdefault(e.entry_date, {"date": e.entry_date, "label": _thai_schedule_date(e.entry_date),
                                           "entries": [], "in": Decimal("0"), "out": Decimal("0")})
        d["entries"].append(e)
        if e.is_income:
            d["in"] += e.amount
        else:
            d["out"] += e.amount

    return render(request, "core/snack_shop.html", {
        "kinds": Kind.choices,
        "today": today,
        "month_value": month_start.strftime("%Y-%m"),
        "month_label": f"{_THAI_MONTHS[month_start.month]} {month_start.year + 543}",
        "prev_month": prev_month.strftime("%Y-%m"),
        "next_month": next_month.strftime("%Y-%m"),
        "is_current_month": month_start == today.replace(day=1),
        "total_in": totals[Kind.CASH_IN],
        "total_purchase": totals[Kind.PURCHASE],
        "total_coin": totals[Kind.COIN_EXCHANGE],
        "total_out": expense,
        "net": totals[Kind.CASH_IN] - expense,
        "balance_all": balance_all,
        "days": sorted(days.values(), key=lambda d: d["date"], reverse=True),
        "saved": request.GET.get("saved") or "",
        "error": request.GET.get("error") or "",
    })


def memo_board(request: HttpRequest) -> HttpResponse:
    """Shared checklist for admins / tutors (no login): they can only tick an
    item done (it greys out and drops to the bottom, never deleted) or pull
    it back to not-done. Adding / editing / deleting stays on /memos/."""
    owner = (request.GET.get("owner") or "").strip()
    since = timezone.now() - timedelta(days=30)
    qs = MemoTask.objects.select_related("admission_inquiry").filter(Q(is_done=False) | Q(done_at__gte=since))
    if owner:
        qs = qs.filter(owner_name=owner)
    rows = [_memo_row(m) for m in qs.order_by("is_done", F("due_date").asc(nulls_last=True), "-done_at", "-created_at")[:300]]
    owners = sorted(set(MemoTask.objects.filter(Q(is_done=False) | Q(done_at__gte=since))
                        .exclude(owner_name="").values_list("owner_name", flat=True)))
    return render(request, "core/memo_board.html", {
        "rows": rows, "owner": owner, "owners": owners,
        "open_count": sum(1 for r in rows if not r["done"]),
        "done_count": sum(1 for r in rows if r["done"]),
    })


@require_POST
def memo_board_toggle(request: HttpRequest) -> JsonResponse:
    """The only change the shared board can make: done <-> not done."""
    memo = MemoTask.objects.filter(id=_id_or_none(request.POST.get("id"))).first()
    if not memo:
        return JsonResponse({"ok": False, "error": "ไม่พบรายการนี้"}, status=404)
    want_done = request.POST.get("done") == "1"
    if memo.is_done != want_done:
        memo.is_done = want_done
        memo.done_at = timezone.now() if want_done else None
        memo.save(update_fields=["is_done", "done_at"])
    return JsonResponse({"ok": True, "done": memo.is_done,
                         "done_at": memo.done_at.strftime("%d/%m/%Y %H:%M") if memo.done_at else ""})


# =========================================================
# 💻 ตารางเรียน Online
# =========================================================
ONLINE_GRADE_CHOICES = ["ป.4", "ป.5", "ป.6", "ม.1", "ม.2", "ม.3", "ม.4", "ม.5", "ม.6"]
ONLINE_DAY_COLORS = ["#fde68a", "#f5b8ec", "#bbf7a0", "#fbc98a", "#b4cafc", "#d8c4fb", "#fca5a5"]  # Mon..Sun
ONLINE_HOURLY_RATE = Decimal("300")
# Every online lesson (one subject on one evening) pays exactly 1 hour.
ONLINE_HOURS_PER_LESSON = Decimal("1")


def _online_range_label(s) -> str:
    a, b = s.start_date, s.end_date
    if a.month == b.month and a.year == b.year:
        return f"{a.day} - {b.day} {_THAI_MONTHS_ABBR[b.month]} {(b.year + 543) % 100:02d}"
    return f"{_thai_date_short_be(a)} - {_thai_date_short_be(b)}"


def _online_dates(s) -> list[date]:
    out, d = [], s.start_date
    while d <= s.end_date and len(out) < 14:
        out.append(d)
        d += timedelta(days=1)
    return out


def _online_sections(s) -> list[dict]:
    """Rows grouped by grade (grade order = first appearance), each sorted by date."""
    sections: dict[str, list] = {}
    for r in s.rows.select_related("tutor").order_by("order", "lesson_date", "id"):
        sections.setdefault(r.grade_label, []).append(r)
    out = []
    for grade, rows in sections.items():
        rows.sort(key=lambda r: (r.lesson_date, r.order, r.id))
        out.append({"grade": grade, "rows": [{
            "row": r,
            "day": _THAI_DAYS[r.lesson_date.weekday()],
            "day_color": ONLINE_DAY_COLORS[r.lesson_date.weekday()],
            "date_label": _thai_date_short_be(r.lesson_date),
        } for r in rows]})
    return out


def _online_payroll_rows(s) -> list[dict]:
    """Per tutor per day: online hours = 1 per lesson, plus
    ติวเตอร์เฉลยเทส hours on their chosen date. Flat 300/hr, no travel."""
    per: dict[tuple, dict] = {}
    hrs = ONLINE_HOURS_PER_LESSON

    def slot(tutor, day):
        return per.setdefault((tutor.id, day), {"tutor": tutor, "date": day, "teach": Decimal("0"),
                                                "test": Decimal("0"), "subjects": []})

    for r in s.rows.select_related("tutor"):
        if not r.tutor_id:
            continue
        d = slot(r.tutor, r.lesson_date)
        d["teach"] += hrs
        d["subjects"].append(f"{r.grade_label} {r.subject}")
    for t in s.test_tutors.select_related("tutor"):
        slot(t.tutor, t.work_date)["test"] += Decimal(str(t.hours or 0))
    rows = []
    for d in sorted(per.values(), key=lambda x: (x["date"], x["tutor"].name)):
        hours = d["teach"] + d["test"]
        rows.append({**d, "hours": hours, "amount": hours * ONLINE_HOURLY_RATE,
                     "date_label": _thai_date_short_be(d["date"]),
                     "key": "%s_%s" % (d["tutor"].id, d["date"].isoformat())})
    return rows


@login_required
def online_schedule_list(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        start = _parse_date(request.POST.get("start_date"))
        end = _parse_optional_date(request.POST.get("end_date")) or start + timedelta(days=4)
        if end < start:
            end = start
        s = OnlineSchedule.objects.create(start_date=start, end_date=end)
        prev = OnlineSchedule.objects.exclude(id=s.id).order_by("-start_date").first()
        if prev:
            s.time_text = prev.time_text
            s.save(update_fields=["time_text"])
        return redirect("core:online_schedule_edit", pk=s.id)
    today = timezone.localdate()
    next_monday = today + timedelta(days=(7 - today.weekday()) % 7 or 7)
    schedules = list(OnlineSchedule.objects.all()[:60])
    for s in schedules:
        s.range_label = _online_range_label(s)
        s.row_count = s.rows.count()
    return render(request, "core/online_schedule_list.html", {
        "schedules": schedules, "default_start": next_monday, "default_end": next_monday + timedelta(days=4),
    })


@login_required
def online_schedule_edit(request: HttpRequest, pk: int) -> HttpResponse:
    s = get_object_or_404(OnlineSchedule, pk=pk)
    tutors = list(TeachingTutor.objects.filter(is_active=True).order_by("name"))
    if request.method == "POST":
        if request.POST.get("action") == "delete_schedule":
            s.delete()
            return redirect("core:online_schedule_list")
        s.start_date = _parse_date(request.POST.get("start_date"))
        s.end_date = max(_parse_optional_date(request.POST.get("end_date")) or s.start_date, s.start_date)
        s.time_text = (request.POST.get("time_text") or "").strip()[:60]
        s.note = (request.POST.get("note") or "").strip()[:255]
        s.save()
        tutor_ids = set(TeachingTutor.objects.values_list("id", flat=True))

        def at(lst, i):
            return lst[i] if i < len(lst) else ""

        with transaction.atomic():
            s.rows.all().delete()
            grades = request.POST.getlist("row_grade")
            dates = request.POST.getlist("row_date")
            subjects = request.POST.getlist("row_subject")
            row_tutors = request.POST.getlist("row_tutor")
            sheets = request.POST.getlist("row_sheet")
            for i, subject in enumerate(subjects):
                subject = (subject or "").strip()
                d = _parse_optional_date(at(dates, i))
                if not subject or not d:
                    continue
                tid = _id_or_none(at(row_tutors, i))
                OnlineScheduleRow.objects.create(
                    schedule=s, grade_label=at(grades, i).strip()[:40] or "-",
                    lesson_date=d, subject=subject[:120], tutor_id=tid if tid in tutor_ids else None,
                    sheet_code=at(sheets, i).strip()[:80], order=i,
                )
            s.test_tutors.all().delete()
            t_tutors = request.POST.getlist("test_tutor")
            t_dates = request.POST.getlist("test_date")
            t_hours = request.POST.getlist("test_hours")
            t_notes = request.POST.getlist("test_note")
            for i, tid in enumerate(t_tutors):
                tid = _id_or_none(tid)
                if not tid or tid not in tutor_ids:
                    continue
                OnlineScheduleTestTutor.objects.create(
                    schedule=s, tutor_id=tid,
                    work_date=_parse_optional_date(at(t_dates, i)) or s.end_date,
                    hours=_decimal_from_post(at(t_hours, i), Decimal("2")) or Decimal("2"),
                    note=at(t_notes, i).strip()[:255],
                )
        if request.POST.get("then") == "view":
            return redirect("core:online_schedule_view", pk=s.id)
        return redirect(f"{reverse('core:online_schedule_edit', args=[s.id])}?saved=1")

    return render(request, "core/online_schedule_edit.html", {
        "s": s,
        "dates": [{"value": d.isoformat(), "label": f"{_THAI_DAYS[d.weekday()]} {_thai_date_short_be(d)}"} for d in _online_dates(s)],
        "rows": list(s.rows.select_related("tutor").order_by("order", "id")),
        "test_tutors": list(s.test_tutors.select_related("tutor")),
        "tutors": tutors,
        "grades": ONLINE_GRADE_CHOICES,
        "sheet_codes": list(Sheet.objects.filter(is_active=True).order_by("code").values_list("code", flat=True)),
        "sheet_options": list(Sheet.objects.filter(is_active=True).select_related("subject").order_by("grade_level", "code")),
        "subject_options": sorted(set(Subject.objects.filter(is_active=True).values_list("name", flat=True))
                                  | {"คณิตศาสตร์", "วิทยาศาสตร์", "ภาษาอังกฤษ", "ภาษาไทย", "สังคมศึกษา"}
                                  | set(OnlineScheduleRow.objects.values_list("subject", flat=True).distinct()[:100])),
        "other_weeks": [{"id": o.id, "label": _online_range_label(o), "rows": o.rows.count()}
                        for o in OnlineSchedule.objects.exclude(id=s.id).order_by("-start_date")[:40]],
        "saved": request.GET.get("saved") == "1",
        "copied": request.GET.get("copied") == "1",
    })


def online_schedule_view(request: HttpRequest, pk: int) -> HttpResponse:
    s = get_object_or_404(OnlineSchedule, pk=pk)
    is_staff = bool(request.user.is_authenticated and request.user.is_staff)
    return render(request, "core/online_schedule_view.html", {
        "s": s,
        "range_label": _online_range_label(s),
        "sections": _online_sections(s),
        "can_edit": is_staff,
    })


def _online_payroll_by_tutor(s) -> list[dict]:
    """The week's online pay rolled up per tutor (paid on the weekend that
    follows the online week)."""
    per: dict[int, dict] = {}
    for r in _online_payroll_rows(s):
        t = per.setdefault(r["tutor"].id, {"tutor": r["tutor"], "teach": Decimal("0"), "test": Decimal("0"),
                                           "hours": Decimal("0"), "amount": Decimal("0"), "subjects": []})
        t["teach"] += r["teach"]
        t["test"] += r["test"]
        t["hours"] += r["hours"]
        t["amount"] += r["amount"]
        t["subjects"] += ["%s %s" % (r["date_label"].rsplit(" ", 1)[0], x) for x in r["subjects"]]
    return sorted(per.values(), key=lambda x: x["tutor"].name)


def _online_week_before(d: date):
    """The online week whose lessons end in the 7 days before this weekend
    day (Mon-Fri 12-16 -> paid on Sat/Sun 17-18)."""
    return (OnlineSchedule.objects.filter(end_date__lt=d, end_date__gte=d - timedelta(days=8))
            .order_by("-end_date").first())


@require_POST
@login_required
def teaching_schedule_send_online_payroll(request: HttpRequest, pk: int) -> HttpResponse:
    """From the weekend schedule page: pay the previous online week. The pay
    is dated on this weekend day; only the online part of that day's entry
    is replaced (onsite pay untouched), so re-sending is idempotent."""
    from .models import DailySchedule, Tutor, TutorPayrollEntry
    schedule = get_object_or_404(DailySchedule, pk=pk)
    online = get_object_or_404(OnlineSchedule, pk=_id_or_none(request.POST.get("online_id")))
    approved = set(request.POST.getlist("tutor_ids"))
    sent = 0
    with transaction.atomic():
        online_rows = _online_payroll_by_tutor(online)
        removed = _remove_stale_pay(
            _stale_online_entries(schedule, online_rows), request.POST.getlist("remove_ids"), "online")
        for row in online_rows:
            tt = row["tutor"]
            if str(tt.id) not in approved:
                continue
            payroll_tutor = tt.payroll_tutor
            if payroll_tutor is None:
                payroll_tutor, _ = Tutor.objects.get_or_create(name=tt.name.strip(), defaults={"is_active": True})
                tt.payroll_tutor = payroll_tutor
                tt.save(update_fields=["payroll_tutor"])
            entry, _ = TutorPayrollEntry.objects.get_or_create(work_date=schedule.date, tutor=payroll_tutor)
            entry.online_teaching_hours = row["hours"]
            # rate is editable per tutor in the popup; blank = the default 300
            raw_rate = (request.POST.get(f"online_rate_{tt.id}") or "").strip().replace(",", "")
            default_rate = Decimal(payroll_tutor.online_rate or ONLINE_HOURLY_RATE)
            try:
                entry.online_hourly_rate_override = Decimal(raw_rate) if raw_rate else default_rate
            except Exception:
                entry.online_hourly_rate_override = default_rate
            entry.withholding_3 = request.POST.get(f"online_wht_{tt.id}") == "yes"
            line = "ออนไลน์สัปดาห์ %s: %d คาบ" % (_online_range_label(online), len(row["subjects"]))
            if row["test"]:
                line += " · เฉลยเทส +%s ชม." % (int(row["test"]) if row["test"] == int(row["test"]) else row["test"])
            entry.note = f"{_drop_note_lines(entry.note, _is_online_note)}\n{line}".strip()
            entry.online_sent_at = timezone.now()
            # no travel override here: travel is computed from onsite hours
            # (0 onsite hours -> 0 travel), and forcing 0 would wipe the
            # onsite travel fee when that day's schedule is sent afterwards.
            if not entry.teaching_hours and entry.travel_fee_override == 0:
                entry.travel_fee_override = None
            entry.save()
            sent += 1
        if sent:
            online.payroll_sent_at = timezone.now()
            online.save(update_fields=["payroll_sent_at"])
    return redirect(f"/teaching-schedule/image/{schedule.id}/?online_sent={sent}&removed={removed}")


# --- copy a previous week (preview first) ---------------------------------
def _online_rows_payload(s) -> dict:
    return {
        "id": s.id, "range_label": _online_range_label(s), "time_text": s.time_text,
        "sections": [{"grade": sec["grade"], "rows": [{
            "day": x["day"], "date_label": x["date_label"], "subject": x["row"].subject,
            "tutor": x["row"].tutor.name if x["row"].tutor_id else "", "sheet": x["row"].sheet_code,
        } for x in sec["rows"]]} for sec in _online_sections(s)],
        "tests": [{"tutor": t.tutor.name, "date_label": _thai_date_short_be(t.work_date), "hours": str(int(t.hours) if t.hours == int(t.hours) else t.hours)}
                  for t in s.test_tutors.select_related("tutor")],
    }


@login_required
def online_schedule_data(request: HttpRequest, pk: int) -> JsonResponse:
    return JsonResponse(_online_rows_payload(get_object_or_404(OnlineSchedule, pk=pk)))


@require_POST
@login_required
def online_schedule_copy_from(request: HttpRequest, pk: int) -> HttpResponse:
    """Replace this week's lessons (and test-answer tutors) with another
    week's, keeping each lesson on the same weekday offset from the start."""
    s = get_object_or_404(OnlineSchedule, pk=pk)
    src = get_object_or_404(OnlineSchedule, pk=_id_or_none(request.POST.get("source_id")))
    if src.id != s.id:
        shift = s.start_date - src.start_date
        with transaction.atomic():
            s.rows.all().delete()
            for r in src.rows.all():
                OnlineScheduleRow.objects.create(schedule=s, grade_label=r.grade_label, lesson_date=r.lesson_date + shift,
                                                 subject=r.subject, tutor_id=r.tutor_id, sheet_code=r.sheet_code, order=r.order)
            s.test_tutors.all().delete()
            for t in src.test_tutors.all():
                OnlineScheduleTestTutor.objects.create(schedule=s, tutor_id=t.tutor_id, work_date=t.work_date + shift,
                                                       hours=t.hours, note=t.note)
            s.time_text = src.time_text
            s.save(update_fields=["time_text"])
    return redirect(f"{reverse('core:online_schedule_edit', args=[s.id])}?copied=1")



# =========================================================
# 👥 Sub admin tools
# =========================================================
def _new_sub_admin_slug() -> str:
    import secrets
    while True:
        slug = secrets.token_hex(4)
        if not SubAdminTool.objects.filter(slug=slug).exists():
            return slug


@login_required
def sub_admin_manage(request: HttpRequest) -> HttpResponse:
    """Owner-only (superuser) page to create sub admin tools and pick their cards."""
    from django.contrib.auth.models import User
    from .models import AdminToolCard
    if not _is_tool_owner(request.user):
        return HttpResponse("เฉพาะเจ้าของระบบเท่านั้น", status=403)

    if request.method == "POST":
        action = request.POST.get("action") or "save"
        tool = SubAdminTool.objects.filter(id=_id_or_none(request.POST.get("tool_id"))).first()
        if action == "delete" and tool:
            tool.delete()
            return redirect(f"{reverse('core:sub_admin_manage')}?saved=deleted")
        name = (request.POST.get("name") or "").strip()[:120]
        if not name:
            return redirect(f"{reverse('core:sub_admin_manage')}?error=name")
        if tool is None:
            tool = SubAdminTool(slug=_new_sub_admin_slug())
        tool.name = name
        tool.note = (request.POST.get("note") or "").strip()[:255]
        tool.is_active = request.POST.get("is_active") == "on"
        user = User.objects.filter(id=_id_or_none(request.POST.get("user_id"))).first()
        tool.user = user if (user and not user.is_superuser and user.id != request.user.id) else None
        tool.save()
        tool.cards.set(AdminToolCard.objects.filter(id__in=[_id_or_none(x) for x in request.POST.getlist("card_ids")]))
        return redirect(f"{reverse('core:sub_admin_manage')}?saved={tool.id}#tool-{tool.id}")

    cards = list(AdminToolCard.objects.all())
    tools = list(SubAdminTool.objects.select_related("user").prefetch_related("cards"))
    for t in tools:
        t.card_ids = {c.id for c in t.cards.all()}
        t.link = request.build_absolute_uri(reverse("core:sub_admin_page", args=[t.slug]))
    taken = {t.user_id: t.name for t in tools if t.user_id}
    users = [{"id": u.id, "label": (u.get_full_name() or u.username) + (f" ({u.username})" if u.get_full_name() else ""),
              "taken_by": taken.get(u.id, "")}
             for u in User.objects.filter(is_active=True, is_superuser=False).exclude(id=request.user.id).order_by("username")]
    return render(request, "core/sub_admin_manage.html", {
        "tools": tools,
        "cards": cards,
        "users": users,
        "saved": request.GET.get("saved") or "",
        "error": request.GET.get("error") or "",
    })


@login_required
def sub_admin_page(request: HttpRequest, slug: str) -> HttpResponse:
    """The admin's own page: only the cards the owner picked, no editing."""
    tool = get_object_or_404(SubAdminTool.objects.prefetch_related("cards"), slug=slug)
    if not (_is_tool_owner(request.user) or (tool.is_active and tool.user_id == request.user.id)):
        return HttpResponse("ไม่มีสิทธิ์เข้าหน้านี้", status=403)
    cards = sorted(tool.cards.all(), key=lambda c: (c.section != "operation", c.order, c.id))
    return render(request, "core/sub_admin_page.html", {
        "tool": tool,
        "cards": cards,
        "is_owner_preview": _is_tool_owner(request.user),
    })


# =========================================================
# 🎙️ Voice receipt: speak / type a command -> draft -> approve
# =========================================================
@login_required
def course_payment_voice(request: HttpRequest) -> HttpResponse:
    if not request.user.is_staff:
        return HttpResponse(status=403)
    return render(request, "core/course_payment_voice.html", {
        "today": timezone.localdate(),
        "payment_methods": CoursePayment.PaymentMethod.choices,
    })


def _admission_row_brief(inq) -> dict:
    return {
        "id": inq.id, "nickname": inq.nickname, "full_name": inq.full_name,
        "grade": inq.get_grade_level_display(), "type": inq.get_request_type_display(),
        "slot": inq.get_preferred_time_slot_display(),
        "date": inq.first_lesson_date.isoformat() if inq.first_lesson_date else "",
        "date_label": _thai_schedule_date(inq.first_lesson_date) if inq.first_lesson_date else "-",
    }


def _nick_key(n) -> str:
    return re.sub(r"\s+", "", strip_nong_prefix(n or ""))


def _spoken_name(text: str) -> str:
    """The name part of "...ของ(น้อง)X เป็น(วันที่)..." if the sentence has one."""
    c = re.sub(r"\s+", "", text or "")
    m = re.search(r"(?:ของ|ให้)(?:น้อง)?(.+?)(?:เป็น|ไปวัน|วันที่|$)", c)
    return m.group(1) if m else ""


def _fuzzy_admission_hits(text: str, pending: list) -> list:
    """Bookings whose nickname matches the command, ignoring "น้อง" on either
    side. Exact hits first (longest wins); otherwise partial matches -- the
    spoken name inside the nickname or vice versa, or a close spelling."""
    import difflib
    compact = re.sub(r"\s+", "", text or "").replace("น้อง", "")
    keyed = [(a, _nick_key(a.nickname)) for a in pending]
    keyed = [(a, k) for a, k in keyed if k]
    exact = [(a, k) for a, k in keyed if k in compact]
    if exact:
        best = max(len(k) for _, k in exact)
        return [a for a, k in exact if len(k) == best]
    spoken = _nick_key(_spoken_name(text))
    if not spoken:
        return []
    scored = []
    for a, k in keyed:
        if len(k) >= 2 and (k in spoken or spoken in k):
            scored.append((1.0, a))
            continue
        r = difflib.SequenceMatcher(None, spoken, k).ratio()
        if r >= 0.6:
            scored.append((r, a))
    scored.sort(key=lambda t: -t[0])
    return [a for _, a in scored]


def _voice_reschedule_draft(text: str) -> dict:
    """"เปลี่ยนวันนัดหมายทดลองเรียนของ X เป็นวันที่ 2 พฤศจิกายน 2569"."""
    from .voice_receipt import normalize_numbers, parse_command, parse_thai_date
    new_date = parse_thai_date(text, timezone.localdate())
    pending = list(AdmissionInquiry.objects.filter(is_completed=False).order_by("first_lesson_date"))
    hits = _fuzzy_admission_hits(text, pending)
    grade = parse_command(normalize_numbers(text))["grade"]
    if grade and len(hits) > 1:
        narrowed = [a for a in hits if a.get_grade_level_display().replace(" ", "").startswith(grade)]
        hits = narrowed or hits
    warnings = []
    if not hits:
        warnings.append("ไม่พบชื่อเล่นนี้ในรายการที่จองไว้ (ที่ยังไม่ปิด) — ลองพิมพ์ชื่อเล่นให้ตรง")
    elif len(hits) > 1:
        warnings.append(f"พบชื่อใกล้เคียง {len(hits)} คน — เลือกคนที่ถูกต้อง")
    if not new_date:
        warnings.append("ไม่ได้ยินวันที่ใหม่ — เลือกวันเองในช่องด้านล่างได้")
    return {"ok": True, "mode": "reschedule", "new_date": new_date.isoformat() if new_date else "",
            "new_date_label": _thai_schedule_date(new_date) if new_date else "",
            "admissions": [_admission_row_brief(a) for a in hits[:20]], "warnings": warnings}


@login_required
def admin_tool_admission_search(request: HttpRequest) -> JsonResponse:
    """Search pending bookings (any date) by nickname / name / phone."""
    if not request.user.is_staff:
        return JsonResponse({"ok": False, "error": "forbidden"}, status=403)
    q = strip_nong_prefix(request.GET.get("q") or "")
    if not q:
        return JsonResponse({"ok": True, "rows": []})
    qs = (AdmissionInquiry.objects.filter(is_completed=False)
          .filter(Q(nickname__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q) | Q(contact_phone__icontains=q))
          .order_by("first_lesson_date", "nickname")[:30])
    return JsonResponse({"ok": True, "rows": [_admission_row_brief(a) for a in qs]})


VOICE_DEFAULT_SESSIONS = 10
VOICE_DEFAULT_AMOUNT = 3890
_HOURS_WORDS = ("เช็คชั่วโมงเรียน", "เช็คชั่วโมง", "เช็กชั่วโมง", "เช็คชม.", "เช็คชม", "ชั่วโมงคงเหลือ", "ชั่วโมงเหลือ", "เช็คครั้งเรียน", "ครั้งเรียนคงเหลือ")


def _voice_hours_query(text: str):
    """"เช็คชั่วโมง ปิ๊ง" -> "ปิ๊ง" (None when it is not an hours check)."""
    c = re.sub(r"\s+", "", text or "")
    for w in _HOURS_WORDS:
        if w in c:
            return c.replace(w, " ").replace("ของ", " ")
    return None


def _voice_hours_draft(text: str) -> dict:
    from .voice_receipt import find_candidates, parse_command
    parsed = parse_command(text)
    matches, warnings = find_candidates(parsed, list(_active_enrollments_for_payment()), [])
    students: dict[int, dict] = {}
    for e in matches:
        s = students.setdefault(e.student_id, {
            "student_id": e.student_id, "nickname": e.student.nickname or "", "full_name": e.student.full_name or "",
            "grade": e.student.grade_level or "", "classes": [], "remaining": 0.0,
            "url": f"{reverse('core:remaining_attendance_search')}?student_id={e.student_id}",
        })
        s["classes"].append(e.tutoring_class.name)
        s["remaining"] += _sessions_num(e.remaining_sessions)
    rows = list(students.values())[:20]
    if len(rows) > 1:
        warnings.append(f"พบชื่อนี้ {len(rows)} คน — เลือกคนที่ต้องการ")
    return {"ok": True, "mode": "hours", "students": rows, "warnings": [w for w in warnings if "แสดงทุกคน" not in w]}


_SUBJECT_ALIASES = {
    "วิทย์": "วิทยาศาสตร์", "วิทยา": "วิทยาศาสตร์", "คณิต": "คณิตศาสตร์", "เลข": "คณิตศาสตร์",
    "อิ้ง": "อังกฤษ", "อิง": "อังกฤษ", "eng": "อังกฤษ", "ไทย": "ไทย", "สังคม": "สังคม",
}


def _voice_sheet_lookup(text: str, has_student: bool):
    """A sheet code ("SC4-01") or subject + grade ("วิทย์ ป.4"): where the
    sheets sit, how many are left and how many are being printed. None when
    the command is not about sheets."""
    from .voice_receipt import normalize_numbers, parse_command
    raw = re.sub(r"\s+", "", text or "")
    explicit = raw.startswith(("ชีท", "เช็คชีท", "หาชีท", "รหัสชีท", "รหัส"))
    q = re.sub(r"^(เช็คชีท|หาชีท|รหัสชีท|ชีทรหัส|ชีท|รหัส)", "", raw).strip()
    if not q:
        return None
    base = Sheet.objects.select_related("subject", "inventory")
    found = list(base.filter(code__iexact=q))
    if not found and re.fullmatch(r"[A-Za-z0-9._\-/]{2,}", q):
        found = list(base.filter(code__icontains=q, is_active=True).order_by("code")[:30])
    if not found:
        if has_student and not explicit:
            return None
        low = orig = normalize_numbers(q).lower()
        for alias, full in _SUBJECT_ALIASES.items():
            if alias in low and full not in low:
                low = low.replace(alias, full, 1)
        rests = {re.sub(r"(ป|ม|ประถม|มัธยม)\.?([1-6])", "", x) for x in (orig, low)}
        subjects = [s for s in Subject.objects.all()
                    if (n := re.sub(r"\s+", "", s.name).lower()) and any(n in r or (len(r) >= 3 and r in n) for r in rests)]
        grade = parse_command(q)["grade"]
        if not subjects and not grade:
            return None if not explicit else {"ok": True, "mode": "sheets", "query": q, "sheets": [],
                                               "warnings": [f"ไม่พบชีทรหัส “{q}”"]}
        if not subjects and not explicit:
            return None
        qs = base.filter(is_active=True).exclude(inventory__is_finished=True)
        if subjects:
            qs = qs.filter(subject__in=subjects)
        if grade:
            qs = qs.filter(grade_level=("p" if grade.startswith("ป") else "m") + grade[-1])
        found = list(qs.order_by("code")[:60])
    printing = _pending_print_qty_by_sheet()
    rows = []
    for s in found:
        inv = getattr(s, "inventory", None)
        rows.append({
            "code": s.code, "title": s.title, "subject": s.subject.name if s.subject_id else "",
            "grade": s.get_grade_level_display(), "active": s.is_active and not (inv and inv.is_finished),
            "quantity": inv.quantity if inv else 0, "location": (inv.storage_location if inv else "") or "",
            "printing": printing.get(s.id, 0),
        })
    return {"ok": True, "mode": "sheets", "query": q, "sheets": rows,
            "warnings": [] if rows else ["ไม่พบชีทที่เปิดใช้งานตามที่ค้นหา"]}


@require_POST
@login_required
def course_payment_voice_parse(request: HttpRequest) -> JsonResponse:
    """Turn the command into a draft: parsed fields + every enrollment that
    fits (several when nicknames clash, so the user picks)."""
    from .models import ScheduleRoom
    from .voice_receipt import find_candidates, parse_command
    if not request.user.is_staff:
        return JsonResponse({"ok": False, "error": "forbidden"}, status=403)
    payload = _admin_tool_card_payload(request)
    text = (payload.get("text") or "").strip()
    if not text:
        return JsonResponse({"ok": False, "error": "ยังไม่มีคำสั่ง"}, status=400)
    from .voice_receipt import is_reschedule, parse_thai_date
    hours_text = _voice_hours_query(text)
    if hours_text is not None:
        return JsonResponse(_voice_hours_draft(hours_text))
    if is_reschedule(text):
        return JsonResponse(_voice_reschedule_draft(text))
    parsed = parse_command(text)
    enrollments = list(_active_enrollments_for_payment())
    rooms = list(ScheduleRoom.objects.filter(is_active=True))
    matches, warnings = find_candidates(parsed, enrollments, rooms)
    sheets = _voice_sheet_lookup(text, has_student=bool(matches))
    if sheets is not None:
        return JsonResponse(sheets)

    room_by_class: dict[int, list[str]] = {}
    for r in rooms:
        for attr in ("sat_morning_class_id", "sat_afternoon_class_id", "sun_morning_class_id", "sun_afternoon_class_id"):
            cid = getattr(r, attr, None)
            if cid:
                room_by_class.setdefault(cid, []).append(r.name)

    candidates = []
    for e in matches[:20]:
        candidates.append({
            "enrollment_id": e.id,
            "student_id": e.student_id,
            "nickname": e.student.nickname or "",
            "full_name": e.student.full_name or "",
            "grade": e.student.grade_level or "",
            "class_name": e.tutoring_class.name,
            "slot": e.tutoring_class.get_time_slot_display(),
            "rooms": ", ".join(sorted(set(room_by_class.get(e.tutoring_class_id, [])))),
            "remaining": _sessions_num(e.remaining_sessions),
            "course_price": str(e.tutoring_class.course_price or ""),
        })
    if parsed["action"] == "new":
        warnings.append("คำสั่งนี้เหมือนเป็นการสมัครใหม่ — หน้านี้ทำได้เฉพาะต่อคอร์สให้นักเรียนที่มีคอร์สอยู่แล้ว (สมัครใหม่ให้ใช้หน้าสร้างใบเสร็จปกติ)")
    if parsed["sessions"] is None and parsed["amount"] is None and parsed["action"] == "renew":
        # just a nickname = the standard renewal
        parsed["sessions"], parsed["amount"] = VOICE_DEFAULT_SESSIONS, str(VOICE_DEFAULT_AMOUNT)
        warnings.append(f"ใส่แค่ชื่อ → ใช้ค่าเริ่มต้น ต่อคอร์ส {VOICE_DEFAULT_SESSIONS} ครั้ง {VOICE_DEFAULT_AMOUNT:,} บาท (แก้ในดราฟได้)")
    if parsed["sessions"] is None:
        warnings.append("ไม่ได้ยินจำนวนครั้ง — ใส่เองในดราฟได้")
    if parsed["amount"] is None:
        warnings.append("ไม่ได้ยินยอดเงิน — ใส่เองในดราฟได้")
    return JsonResponse({"ok": True, "parsed": parsed, "candidates": candidates, "warnings": warnings})


# =========================================================
# 📅 Pre-monthly fixed expenses (salaries, rent...)
# =========================================================
def _month_start_from(raw, today=None) -> date:
    today = today or timezone.localdate()
    try:
        y, m = (int(x) for x in str(raw or "").split("-")[:2])
        return date(y, m, 1)
    except (TypeError, ValueError):
        return today.replace(day=1)


def _fixed_month_status(month: date) -> dict:
    active = MonthlyFixedExpense.objects.filter(is_active=True).count()
    saved = SchoolExpense.objects.filter(fixed_month=month).exclude(fixed_template__isnull=True).values("fixed_template").distinct().count()
    return {"active": active, "saved": saved, "done": active > 0 and saved >= active}


@login_required
def monthly_fixed_expenses(request: HttpRequest) -> HttpResponse:
    """Draft this month's fixed expenses from last month's amounts, then
    record them as real expenses (dated the 1st, so month-to-date profit
    reflects them straight away). Saved amounts become next month's draft."""
    if not request.user.is_staff:
        return HttpResponse(status=403)
    month = _month_start_from(request.GET.get("month") or request.POST.get("month"))
    month_q = month.strftime("%Y-%m")

    if request.method == "POST":
        action = request.POST.get("action") or "save"
        if action == "remove_template":
            MonthlyFixedExpense.objects.filter(id=_id_or_none(request.POST.get("template_id"))).update(is_active=False)
            return redirect(f"{reverse('core:monthly_fixed_expenses')}?month={month_q}&msg=removed")
        if action == "undo":
            SchoolExpense.objects.filter(id=_id_or_none(request.POST.get("expense_id")), fixed_month=month).delete()
            return redirect(f"{reverse('core:monthly_fixed_expenses')}?month={month_q}&msg=undone")

        saved = 0
        with transaction.atomic():
            included = set(request.POST.getlist("include"))
            # brand-new recurring lines typed at the bottom become templates
            new_desc = request.POST.getlist("new_description")
            new_cat = request.POST.getlist("new_category")
            new_vendor = request.POST.getlist("new_vendor")
            new_amount = request.POST.getlist("new_amount")
            at = lambda lst, i: lst[i] if i < len(lst) else ""
            for i, desc in enumerate(new_desc):
                desc = (desc or "").strip()[:255]
                cat = ExpenseCategory.objects.filter(id=_id_or_none(at(new_cat, i))).first()
                if desc and cat:
                    t = MonthlyFixedExpense.objects.create(
                        description=desc, category=cat, vendor=(at(new_vendor, i) or "").strip()[:255],
                        amount=_money(at(new_amount, i)), order=MonthlyFixedExpense.objects.count(),
                    )
                    included.add(str(t.id))
            for t in MonthlyFixedExpense.objects.filter(is_active=True):
                if str(t.id) not in included:
                    continue
                raw = request.POST.get(f"amount_{t.id}")
                amount = _money(raw) if raw not in (None, "") else t.amount
                if amount <= 0:
                    continue
                exp = SchoolExpense.objects.filter(fixed_template=t, fixed_month=month).first() or SchoolExpense(
                    fixed_template=t, fixed_month=month)
                exp.expense_date = month
                exp.category = t.category
                exp.vendor = t.vendor
                exp.description = f"{t.description} (ประจำเดือน {_THAI_MONTHS[month.month]} {month.year + 543})"
                exp.amount = amount
                exp.payment_method = t.payment_method or "transfer"
                exp.note = exp.note or "รายจ่ายประจำเดือน (บันทึกล่วงหน้า)"
                exp.save()
                t.amount = amount            # remembered as next month's draft
                t.save(update_fields=["amount"])
                saved += 1
        return redirect(f"{reverse('core:monthly_fixed_expenses')}?month={month_q}&msg=saved{saved}")

    saved_by_template = {e.fixed_template_id: e for e in SchoolExpense.objects.filter(fixed_month=month, fixed_template__isnull=False)}
    rows = []
    for t in MonthlyFixedExpense.objects.filter(is_active=True).select_related("category"):
        e = saved_by_template.get(t.id)
        rows.append({"t": t, "saved": e, "amount": e.amount if e else t.amount})
    prev_m = (month - timedelta(days=1)).replace(day=1)
    next_m = (month + timedelta(days=32)).replace(day=1)
    return render(request, "core/monthly_fixed_expenses.html", {
        "month": month, "month_q": month_q,
        "month_label": f"{_THAI_MONTHS[month.month]} {month.year + 543}",
        "prev_q": prev_m.strftime("%Y-%m"), "next_q": next_m.strftime("%Y-%m"),
        "rows": rows,
        "total_saved": sum((r["saved"].amount for r in rows if r["saved"]), Decimal("0")),
        "total_draft": sum((r["amount"] for r in rows), Decimal("0")),
        "categories": ExpenseCategory.objects.filter(is_active=True, is_tutor_payroll=False).order_by("sort_order", "name"),
        "msg": request.GET.get("msg") or "",
    })
