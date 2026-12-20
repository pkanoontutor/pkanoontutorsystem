"""เติมตารางสอนอัตโนมัติ: fill a day's timetable from who is free.

The rule is "same as a recent week under the same conditions": take an earlier
timetable of the same weekday, keep every lesson whose tutor is free, move a
lesson inside its own class block when only the hour is a problem, and look for
a substitute only when the usual tutor cannot come. Nothing is saved to the
timetable here -- the editor shows the proposal and staff press save.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, timedelta
from itertools import permutations

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_POST

from .models import (
    DailySchedule, DailyScheduleCell, ScheduleRoom, TeachingClassSubjectTemplate,
    TeachingTutor, TeachingWeeklyAssignment, TutorDayAvailability,
)

BLOCKS = ((0, 1, 2, 3), (5, 6, 7, 8))
TEACH_SLOTS = BLOCKS[0] + BLOCKS[1]
RECENT_WEEKS = 8
BEAM = 300


def habit_map(d: date) -> dict:
    """{class_id: {tutor_id: template_id}} -- the subject each tutor taught most
    recently in each class, before day d."""
    active = set(TeachingClassSubjectTemplate.objects.filter(is_active=True).values_list("id", flat=True))
    out: dict[int, dict[int, int]] = defaultdict(dict)
    cells = (
        DailyScheduleCell.objects
        .filter(schedule__date__lt=d, schedule__date__gte=d - timedelta(days=365),
                tutor__isnull=False, subject_template__isnull=False)
        .order_by("-schedule__date", "-time_index")
        .values_list("subject_template__tutoring_class_id", "tutor_id", "subject_template_id")
    )
    # Weekly teaching updates cover the time before the timetable page existed.
    weekly = (
        TeachingWeeklyAssignment.objects
        .filter(week_start_date__lt=d - timedelta(days=1), tutor__isnull=False, is_teaching=True)
        .order_by("-week_start_date", "-updated_at")
        .values_list("tutoring_class_id", "tutor_id", "subject_template_id")
    )
    for rows in (cells, weekly):
        for class_id, tutor_id, template_id in rows:
            if template_id in active:
                out[class_id].setdefault(tutor_id, template_id)
    return {c: dict(v) for c, v in out.items()}


def recent_same_weekday(d: date) -> list:
    dates = [d - timedelta(days=7 * k) for k in range(1, 13)]
    found = DailySchedule.objects.filter(date__in=dates, cells__isnull=False).distinct().order_by("-date")
    return list(found[:RECENT_WEEKS])


def availability_defaults(d: date, bases: list) -> tuple[dict, str]:
    """({tutor_id: [slots]}, where it came from) for the availability table."""
    def load(day):
        return {a.tutor_id: a.slot_list() for a in TutorDayAvailability.objects.filter(date=day)}

    saved = load(d)
    if saved:
        return saved, "saved"
    days = [d - timedelta(days=7 * k) for k in range(1, 13)]
    last = (TutorDayAvailability.objects.filter(date__in=days)
            .order_by("-date").values_list("date", flat=True).first())
    if last:
        return load(last), last.isoformat()
    regulars = set(DailyScheduleCell.objects.filter(schedule__in=bases, tutor__isnull=False)
                   .values_list("tutor_id", flat=True))
    return {t: list(TEACH_SLOTS) for t in regulars}, "regulars"


def _base_lessons(base, rooms, is_sunday, templates, by_class_subject) -> dict:
    """{(room_id, block): [lesson, ...]} for the classes the rooms host now."""
    cells = list(base.cells.all())
    bound = {}
    for r in rooms:
        for b in (0, 1):
            cls = r.class_for(is_sunday=is_sunday, is_afternoon=bool(b))
            if cls:
                bound[(r.id, b)] = cls.id
    out = {}
    for (room_id, b), class_id in bound.items():
        mine = [c for c in cells if c.tutoring_class_id == class_id]
        in_block = [c for c in mine if c.time_index in BLOCKS[b]]
        pick = [c for c in in_block if c.room_id == room_id]
        if not pick and in_block:
            pick = [c for c in in_block if c.room_id == in_block[0].room_id]
        if not pick and mine and list(bound.values()).count(class_id) == 1:
            # The class moved between morning and afternoon.
            pick = [c for c in mine if c.room_id == mine[0].room_id]
        lessons = []
        for c in sorted(pick, key=lambda c: c.time_index):
            tid = c.subject_template_id
            if tid not in templates:
                tid = by_class_subject.get((class_id, c.subject_label))
            if not tid and not c.tutor_id:
                continue
            slot = c.time_index
            if slot not in BLOCKS[b]:
                slot = BLOCKS[b][BLOCKS[1 - b].index(slot)]
            lessons.append({"template": tid, "tutor": c.tutor_id, "slot": slot,
                            "subject": c.subject_label, "grade": c.grade_label})
        out[(room_id, b)] = lessons
    return out


def _pick_base(all_lessons: list, free: dict) -> int:
    """Index of the week to copy: the newest one, unless an older week fits who
    is free today clearly better."""
    sizes = sorted(sum(len(v) for v in les.values()) for les in all_lessons)
    typical = sizes[len(sizes) // 2] or 1
    best, best_score = 0, -1e9
    for i, les in enumerate(all_lessons):
        items = [x for v in les.values() for x in v]
        ok = sum(1 for x in items if x["tutor"] is None or x["slot"] in free.get(x["tutor"], ()))
        score = ok / max(len(items), typical) - 0.04 * i
        if score > best_score + 1e-9:
            best, best_score = i, score
    return best


def _history(d: date):
    """{tutor: {level: {key: (last_date, count)}}}; level 3 = this very class
    subject, 2 = same subject and grade, 1 = same subject."""
    hist = defaultdict(lambda: {3: {}, 2: {}, 1: {}})
    rows = (DailyScheduleCell.objects
            .filter(schedule__date__lt=d, schedule__date__gte=d - timedelta(days=365), tutor__isnull=False)
            .values_list("tutor_id", "subject_template_id", "subject_label", "grade_label", "schedule__date"))
    for tutor, tmpl, subject, grade, day in rows:
        for level, key in ((3, tmpl), (2, (subject, grade)), (1, subject)):
            if not key or not subject:
                continue
            last, n = hist[tutor][level].get(key, (day, 0))
            hist[tutor][level][key] = (max(last, day), n + 1)
    return hist


def _match(hist, tutor, lesson):
    for level, key in ((3, lesson["template"]), (2, (lesson["subject"], lesson["grade"])), (1, lesson["subject"])):
        if key and lesson["subject"] and tutor in hist and key in hist[tutor][level]:
            return level, *hist[tutor][level][key]
    return None


def _arrange(block: int, lessons_by_room: dict, fixed: dict, free: dict, can_cover) -> dict:
    """Beam search over the order of lessons inside each room's block.
    Returns {(room, slot): (lesson, served)} with the fewest broken lessons,
    then the fewest moves away from the earlier week."""
    seen = defaultdict(int)
    for les in lessons_by_room.values():
        for x in les:
            if x["tutor"]:
                seen[(x["tutor"], x["slot"])] += 1
    joint = {k for k, n in seen.items() if n > 1}   # one tutor, two rooms on purpose

    used0 = frozenset((t, s) for (_r, s), (_tmpl, t) in fixed.items() if t)
    states = [(0.0, used0, ())]
    for room_id, lessons in lessons_by_room.items():
        mine = {s: v for (r, s), v in fixed.items() if r == room_id}
        open_slots = [s for s in BLOCKS[block] if s not in mine]
        left = list(lessons)
        for tmpl, _t in mine.values():       # already placed by hand
            hit = next((x for x in left if x["template"] == tmpl), None)
            if hit:
                left.remove(hit)
        while len(left) > len(open_slots):
            left.remove(next((x for x in left if x["slot"] in mine), left[-1]))
        nxt = {}
        for cost, used, placed in states:
            for perm in permutations(open_slots, len(left)):
                c, now, add = cost, set(used), []
                for x, s in zip(left, perm):
                    t, moved = x["tutor"], s != x["slot"]
                    served = t is None or (s in free.get(t, ()) and (
                        (t, s) not in now or (not moved and (t, s) in joint)))
                    c += 1 if moved else 0
                    if not served:
                        c += 10 if can_cover(x, s) else 12
                    elif t:
                        now.add((t, s))
                    add.append(((room_id, s), (x, served)))
                for (a, sa), (b, sb) in zip(zip(left, perm), list(zip(left, perm))[1:]):
                    if (a["template"], a["tutor"]) == (b["template"], b["tutor"]) \
                            and b["slot"] - a["slot"] == 1 and abs(sb - sa) != 1:
                        c += 1.5     # do not split a two-hour lesson
                key = frozenset(now)
                if key not in nxt or c < nxt[key][0]:
                    nxt[key] = (c, key, placed + tuple(add))
        states = sorted(nxt.values(), key=lambda z: z[0])[:BEAM]
    return dict(states[0][2])


def build_plan(d: date, free: dict, fixed: dict | None = None, base_id: int | None = None) -> dict:
    """Propose the timetable for day d. free = {tutor_id: {slots}};
    fixed = {(room_id, slot): (template_id, tutor_id)} cells to leave alone."""
    fixed = fixed or {}
    is_sunday = d.weekday() == 6
    rooms = list(ScheduleRoom.objects.filter(is_active=True).select_related(
        "sat_morning_class", "sat_afternoon_class", "sun_morning_class", "sun_afternoon_class"))
    names = dict(TeachingTutor.objects.values_list("id", "name"))
    active = set(TeachingTutor.objects.filter(is_active=True).values_list("id", flat=True))
    free = {t: set(s) & set(TEACH_SLOTS) for t, s in free.items() if t in active}
    templates, by_class_subject = {}, {}
    for t in TeachingClassSubjectTemplate.objects.filter(is_active=True):
        templates[t.id] = t
        by_class_subject.setdefault((t.tutoring_class_id, t.subject_name), t.id)

    if base_id:
        bases = list(DailySchedule.objects.filter(id=base_id).exclude(date=d))
    else:
        bases = recent_same_weekday(d)
    if not bases:
        return {"ok": False, "error": "ยังไม่มีตารางของวันเดียวกันในสัปดาห์ก่อนๆ ให้ใช้เป็นต้นแบบ"}
    all_lessons = [_base_lessons(b, rooms, is_sunday, templates, by_class_subject) for b in bases]
    pick = 0 if base_id else _pick_base(all_lessons, free)
    lessons = dict(all_lessons[pick])
    # A class missing from the chosen week borrows its own newest week.
    for key, les in lessons.items():
        if not les and not base_id:
            lessons[key] = next((a[key] for a in all_lessons if a.get(key)), [])
    if not any(lessons.values()):
        return {"ok": False, "error": "ตารางต้นแบบไม่มีวิชาของคลาสที่ผูกกับห้องในวันนี้"}

    hist = _history(d)

    def can_cover(x, s):
        return any(s in slots and _match(hist, t, x) for t, slots in free.items())

    placed = {}
    for b in (0, 1):
        placed.update(_arrange(b, {r: l for (r, rb), l in lessons.items() if rb == b},
                               {k: v for k, v in fixed.items() if k[1] in BLOCKS[b]}, free, can_cover))

    busy = {(t, s) for (_r, s), (_tmpl, t) in fixed.items() if t}
    cells, open_lessons = {}, {}
    for (room, slot), (x, served) in placed.items():
        cells[(room, slot)] = {"template_id": x["template"], "tutor_id": x["tutor"] if served else None,
                               "mark": "moved" if slot != x["slot"] else "", "lesson": x}
        if served and x["tutor"]:
            busy.add((x["tutor"], slot))
        elif not served:
            open_lessons[(room, slot)] = x

    def options(key):
        x, slot, found = open_lessons[key], key[1], []
        today = {t for t, _s in busy}
        for t, slots in free.items():
            if slot in slots and (t, slot) not in busy:
                m = _match(hist, t, x)
                if m:
                    level, last, n = m
                    found.append(((-level, t not in today, -last.toordinal(), -n, names.get(t, "")), t, level))
        return sorted(found)

    while open_lessons:                       # hardest to cover goes first
        ranked = {k: options(k) for k in open_lessons}
        key = min(ranked, key=lambda k: (len(ranked[k]) == 0, len(ranked[k]), k[1], k[0]))
        x = open_lessons.pop(key)
        if ranked[key]:
            _rank, t, level = ranked[key][0]
            cells[key].update(tutor_id=t, mark="sub", level=level)
            busy.add((t, key[1]))
        else:
            cells[key].update(tutor_id=None, mark="empty")

    room_name = {r.id: r.name for r in rooms}
    notes = []
    for (room, slot), c in sorted(cells.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        x = c.pop("lesson")
        level = c.pop("level", None)
        old = names.get(x["tutor"], "-")
        head = {"slot": slot, "room": room_name.get(room, ""), "kind": c["mark"]}
        what = f"{x['subject'] or '(ไม่ระบุวิชา)'} {x['grade']}".strip()
        if c["mark"] == "moved":
            notes.append({**head, "text": f"{what} ({old}) ย้ายคาบมาช่องนี้"})
        elif c["mark"] == "sub":
            why = {3: "เคยสอนวิชานี้ในคลาสนี้", 2: "เคยสอนวิชานี้ระดับชั้นเดียวกัน", 1: "เคยสอนวิชานี้แต่คนละชั้น"}[level]
            notes.append({**head, "text": f"{what}: {names[c['tutor_id']]} แทน {old} ({why})"})
        elif c["mark"] == "empty":
            notes.append({**head, "text": f"{what}: {old} ไม่ว่าง และไม่มีใครที่เคยสอนวิชานี้ว่าง — เลือกเอง"})
    marks = [c["mark"] for c in cells.values()]
    return {
        "ok": True,
        "base_id": bases[pick].id, "base_date": bases[pick].date,
        "cells": {f"{r}_{s}": c for (r, s), c in cells.items()},
        "notes": notes,
        "same": marks.count(""), "moved": marks.count("moved"),
        "sub": marks.count("sub"), "empty": marks.count("empty"),
    }


def _int(raw):
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


@login_required
@require_POST
def schedule_auto_fill(request: HttpRequest) -> JsonResponse:
    if not request.user.is_staff:
        return JsonResponse({"ok": False, "error": "เฉพาะบัญชีเจ้าหน้าที่"}, status=403)
    from .views import _thai_schedule_date
    try:
        data = json.loads(request.body)
        d = date.fromisoformat(data["date"])
        free = {int(t): sorted({int(s) for s in slots} & set(TEACH_SLOTS)) for t, slots in data["free"].items()}
        fixed = {}
        for key, v in (data.get("keep") or {}).items():
            room, slot = key.split("_")
            fixed[(int(room), int(slot))] = (_int(v.get("template_id")), _int(v.get("tutor_id")))
    except (ValueError, KeyError, TypeError, AttributeError):
        return JsonResponse({"ok": False, "error": "ข้อมูลไม่ถูกต้อง"}, status=400)
    known = set(TeachingTutor.objects.filter(id__in=free).values_list("id", flat=True))
    with transaction.atomic():
        TutorDayAvailability.objects.filter(date=d, tutor_id__in=known).delete()
        TutorDayAvailability.objects.bulk_create([
            TutorDayAvailability(date=d, tutor_id=t, slots=",".join(map(str, free[t]))) for t in sorted(known)
        ])
    plan = build_plan(d, free, fixed, _int(data.get("base_id")))
    if plan["ok"]:
        plan["base_label"] = _thai_schedule_date(plan.pop("base_date"))
    return JsonResponse(plan)
