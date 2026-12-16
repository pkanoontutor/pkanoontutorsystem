from django.db import migrations


def copy_clips(apps, schema_editor):
    Lesson = apps.get_model("core", "ReplayLesson")
    Clip = apps.get_model("core", "ReplayClip")
    for lesson in Lesson.objects.all():
        for i in (1, 2, 3):
            url = getattr(lesson, f"video{i}")
            if url:
                Clip.objects.get_or_create(
                    lesson=lesson, position=i,
                    defaults={"url": url, "title": getattr(lesson, f"video{i}_label"), "created_at": lesson.created_at},
                )


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0115_replay_clips"),
    ]

    operations = [migrations.RunPython(copy_clips, migrations.RunPython.noop)]
