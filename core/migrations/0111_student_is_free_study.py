from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0110_admin_tool_pay_cards"),
    ]

    operations = [
        migrations.AddField(
            model_name="student", name="is_free_study",
            field=models.BooleanField(default=False, verbose_name="เรียนฟรี",
                                      help_text="ติ๊กสำหรับนักเรียนที่ให้เรียนฟรี -- ไม่นำครั้งเรียนของคนนี้ไปคิดเป็นรายได้"),
        ),
    ]
