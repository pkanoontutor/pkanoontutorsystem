from django.urls import path
from . import views
from . import admission_board
from . import admission_links
from . import star_spend
from . import replays
from . import home_budget
from . import official_docs
from . import pretest
from . import pretest_results
from . import announcements
from . import tutor_pay
from . import payroll
from . import refunds
from . import print_supplies
from . import sheet_edit
from . import schedule_auto
from . import seat_bookings
from . import seat_reserve

app_name = "core"

urlpatterns = [
    # ✅ หน้าแรกของ core ให้เป็น Home (Public)
    path("", views.home, name="home_page"),

    # Redirect ไป dashboard
    path("go-dashboard/", views.home_redirect, name="home_redirect"),

    # Dashboard
    path("dashboard/", views.dashboard, name="dashboard"),
    path("super-dashboard/", views.super_dashboard, name="super_dashboard"),
    path("pkanoon-admin-tool/", views.pkanoon_admin_tool, name="pkanoon_admin_tool"),
    path("pkanoon-admin-tool/cards/save/", views.admin_tool_card_save, name="admin_tool_card_save"),
    path("pkanoon-admin-tool/cards/delete/", views.admin_tool_card_delete, name="admin_tool_card_delete"),
    path("pkanoon-admin-tool/cards/reorder/", views.admin_tool_card_reorder, name="admin_tool_card_reorder"),
    path("pkanoon-admin-tool/cards/reset/", views.admin_tool_card_reset, name="admin_tool_card_reset"),
    path("pkanoon-admin-tool/low-stock-sheets/dismiss/", views.admin_tool_dismiss_low_stock_sheet, name="admin_tool_dismiss_low_stock_sheet"),
    path("pkanoon-admin-tool/near-end/next-sheet/", views.admin_tool_set_next_sheet, name="admin_tool_set_next_sheet"),
    path("pkanoon-admin-tool/admissions/action/", views.admin_tool_admission_action, name="admin_tool_admission_action"),
    path("pkanoon-admin-tool/admissions/search/", views.admin_tool_admission_search, name="admin_tool_admission_search"),
    path("pkanoon-admin-tool/admissions/sheet/", views.admin_tool_admission_sheet, name="admin_tool_admission_sheet"),
    path("pkanoon-admin-tool/admissions/<int:pk>/sheet-checklist/", views.admission_sheet_checklist, name="admission_sheet_checklist"),
    path("pkanoon-admin-tool/low-stock-sheets/update-link/", views.admin_tool_update_sheet_link, name="admin_tool_update_sheet_link"),
    path("pkanoon-admin-tool/low-stock-sheets/print/", views.admin_tool_create_print_order, name="admin_tool_create_print_order"),
    path("pkanoon-admin-tool/admission-history/", views.admission_history, name="admission_history"),
    path("pkanoon-admin-tool/classes/save/", admission_board.class_save, name="admin_tool_class_save"),
    path("pkanoon-admin-tool/money/add/", views.admin_tool_money_add, name="admin_tool_money_add"),
    path("pkanoon-admin-tool/money/delete/", views.admin_tool_money_delete, name="admin_tool_money_delete"),
    path("learning-record/", views.learning_record, name="learning_record"),

    # Class video replay (ดูคลิปย้อนหลัง)
    path("class-videos/", views.class_video_admin, name="class_video_admin"),
    path("class-videos/edit/", views.class_video_edit, name="class_video_edit"),
    path("class-videos/watch-report/", views.class_video_watch_report, name="class_video_watch_report"),
    path("video-replay/", views.class_video_login, name="class_video_login"),
    path("video-replay/home/", views.class_video_home, name="class_video_home"),
    path("video-replay/class/<int:class_id>/", views.class_video_calendar, name="class_video_calendar"),
    path("video-replay/class/<int:class_id>/<str:lesson_date>/", views.class_video_watch, name="class_video_watch"),
    path("video-replay/mark-watched/", views.class_video_mark_watched, name="class_video_mark_watched"),

    # Attendance
    path("attendance/submit/", views.attendance_submit, name="attendance_submit"),
    path("attendance/move-submit/", views.attendance_move_submit, name="attendance_move_submit"),
    path("attendance/extra-submit/", views.attendance_extra_submit, name="attendance_extra_submit"),
    path("enrollment/mark-not-renewing/", views.enrollment_mark_not_renewing, name="enrollment_mark_not_renewing"),
    path("enrollment/return/", views.enrollment_return, name="enrollment_return"),
    path("attendance-details/", views.attendance_details, name="attendance_details"),
    path("remaining-attendance/", views.remaining_attendance_search, name="remaining_attendance_search"),
    path("session-adjustments/", views.session_adjustment_page, name="session_adjustment_page"),
    path("session-adjustments/<int:pk>/", views.session_adjustment_slip, name="session_adjustment_slip"),

    # Alerts
    path("alerts/", views.alerts_dashboard, name="alerts_dashboard"),
    path("alerts/mark/", views.alerts_mark, name="alerts_mark"),


    # Admission / Trial Booking
    path("admission/", views.admission_inquiry, name="admission_inquiry"),
    path("admission-links/", admission_links.links_page, name="admission_links"),
    path("admission/thank-you/<int:pk>/", views.admission_thank_you, name="admission_thank_you"),
    path("admission-report/", views.admission_report, name="admission_report"),
    path("admission-report/update/", views.admission_report_update, name="admission_report_update"),


    # School overview / finance
    path("school-overview/", views.school_overview, name="school_overview"),
    path("school-finance/", views.school_finance, name="school_finance"),
    path("revenue-analysis/", views.revenue_analysis, name="revenue_analysis"),
    path("revenue-analysis/weekly-data/", views.revenue_analysis_weekly_data, name="revenue_analysis_weekly_data"),
    path("school-finance/export/", views.school_finance_export, name="school_finance_export"),
    path("school-finance/delete-expense/<int:pk>/", views.school_expense_delete, name="school_expense_delete"),
    path("school-finance/delete-income/<int:pk>/", views.other_income_delete, name="other_income_delete"),
    path("school-finance/delete-payroll/<int:pk>/", views.tutor_payroll_delete, name="tutor_payroll_delete"),

    # Sheet Inventory

    # Weekly small test
    path("weekly-tests/", views.weekly_test_admin, name="weekly_test_admin"),
    path("weekly-tests/export/", views.weekly_test_export, name="weekly_test_export"),
    path("weekly-tests/attendance/", views.weekly_test_set_attendance, name="weekly_test_set_attendance"),

    path("sheet-inventory/", views.sheet_inventory_dashboard, name="sheet_inventory_dashboard"),
    path("sheet-inventory/sheet/<int:pk>/edit/", sheet_edit.sheet_edit, name="sheet_edit"),
    path("sheet-inventory/count/", views.sheet_inventory_count, name="sheet_inventory_count"),
    path("sheet-inventory/movements/", views.sheet_inventory_movements, name="sheet_inventory_movements"),
    path("sheet-inventory/scan/", views.sheet_inventory_scan, name="sheet_inventory_scan"),
    path("sheet-inventory/bulk-upload/", views.sheet_inventory_bulk_upload, name="sheet_inventory_bulk_upload"),
    path("sheet-inventory/export/", views.sheet_inventory_export, name="sheet_inventory_export"),
    path("sheet-inventory/sheet/<int:pk>/documents/upload/", views.sheet_document_upload, name="sheet_document_upload"),
    path("sheet-inventory/documents/<int:pk>/delete/", views.sheet_document_delete, name="sheet_document_delete"),
    path("sheet-inventory/bulk-pdf-import/", views.sheet_bulk_pdf_import, name="sheet_bulk_pdf_import"),
    path("sheet-inventory/continuous-upload/", views.sheet_inventory_continuous_upload, name="sheet_inventory_continuous_upload"),
    path("sheet-inventory/staging/", views.sheet_staging_page, name="sheet_staging_page"),
    path("sheet-inventory/staging/upload/", views.sheet_staging_upload, name="sheet_staging_upload"),
    path("sheet-inventory/staging/upload-chunk/", views.sheet_upload_chunk, name="sheet_upload_chunk"),
    path("sheet-inventory/staging/<int:pk>/link/", views.sheet_staging_link, name="sheet_staging_link"),
    path("sheet-inventory/staging/<int:pk>/delete/", views.sheet_staging_delete, name="sheet_staging_delete"),

    # Book library (คลังหนังสือ)
    path("books/", views.book_list, name="book_list"),
    path("homework-stars/", views.homework_stars, name="homework_stars"),
    path("homework-stars/spend/", star_spend.spend_page, name="star_spend"),
    path("homework-stars/report/", views.homework_stars_report, name="homework_stars_report"),
    path("memos/", views.memo_page, name="memo_page"),
    path("school-finance/monthly-fixed/", views.monthly_fixed_expenses, name="monthly_fixed_expenses"),
    path("official-docs/", official_docs.official_docs_home, name="official_docs"),
    path("official-docs/payslip/", official_docs.official_doc_payslip, name="official_doc_payslip"),
    path("official-docs/wht50/", official_docs.official_doc_wht50, name="official_doc_wht50"),
    path("home-budget/", home_budget.home_budget_page, name="home_budget"),
    path("extras/", home_budget.extras_hub, name="extras_hub"),
    path("tutor-pay/", tutor_pay.tutor_pay_page, name="tutor_pay"),
    path("tutor-rates/", payroll.tutor_rates, name="tutor_rates"),
    path("admin-pay/", payroll.admin_pay, name="admin_pay"),
    path("pay-report/", payroll.weekly_pay_report, name="weekly_pay_report"),
    path("pay-report/order/", payroll.pay_order_save, name="pay_order_save"),
    path("announcements/", announcements.announcement_builder, name="announcement_builder"),
    path("sheet-labels/", announcements.sheet_shelf_labels, name="sheet_shelf_labels"),
    # Online replay videos (student side signs in with the parent phone)
    path("replay/", replays.replay_home, name="replay_home"),
    path("replay/login/", replays.replay_login, name="replay_login"),
    path("replay/logout/", replays.replay_logout, name="replay_logout"),
    path("replay/<int:pk>/", replays.replay_confirm, name="replay_confirm"),
    path("replay/<int:pk>/watch/", replays.replay_watch, name="replay_watch"),
    path("reserve/", seat_reserve.reserve, name="seat_reserve"),
    path("seat-bookings/", seat_bookings.seat_bookings, name="seat_bookings"),
    path("replays/admin/", replays.replay_admin, name="replay_admin"),
    path("pretest-applications/", pretest.pretest_page, name="pretest_applications"),
    path("pretest-applications/<int:pk>/form.pdf", pretest.pretest_form_pdf, name="pretest_form_pdf"),
    path("pretest-applications/combined.pdf", pretest.pretest_combined_pdf, name="pretest_combined_pdf"),
    path("pretest-applications/api/", pretest.pretest_api, name="pretest_api"),
    path("pretest-applications/results/", pretest_results.results_page, name="pretest_results"),
    path("pretest-applications/results/upload/", pretest_results.results_upload, name="pretest_results_upload"),
    path("pretest-applications/results/api/", pretest_results.results_api, name="pretest_results_api"),
    path("pretest-applications/results/export/", pretest_results.results_export, name="pretest_results_export"),
    path("home-budget/api/", home_budget.home_budget_api, name="home_budget_api"),
    path("sub-admin/manage/", views.sub_admin_manage, name="sub_admin_manage"),
    path("sub-admin/<slug:slug>/", views.sub_admin_page, name="sub_admin_page"),
    path("snack-shop/", views.snack_shop, name="snack_shop"),
    path("online-schedule/", views.online_schedule_list, name="online_schedule_list"),
    path("online-schedule/<int:pk>/edit/", views.online_schedule_edit, name="online_schedule_edit"),
    path("online-schedule/<int:pk>/", views.online_schedule_view, name="online_schedule_view"),
    path("online-schedule/<int:pk>/data/", views.online_schedule_data, name="online_schedule_data"),
    path("online-schedule/<int:pk>/copy-from/", views.online_schedule_copy_from, name="online_schedule_copy_from"),
    path("memos/api/", views.memo_api, name="memo_api"),
    path("memos/board/", views.memo_board, name="memo_board"),
    path("memos/board/toggle/", views.memo_board_toggle, name="memo_board_toggle"),

    # ระบบชีทสำหรับติวเตอร์ (PDF reader)
    path("tutor-sheets/", views.tutor_sheet_login, name="tutor_sheet_login"),
    path("tutor-sheets/logout/", views.tutor_sheet_logout, name="tutor_sheet_logout"),
    path("tutor-sheets/change-pin/", views.tutor_sheet_change_pin, name="tutor_sheet_change_pin"),
    path("tutor-sheets/home/", views.tutor_sheet_home, name="tutor_sheet_home"),
    path("tutor-sheets/shelf/<int:class_id>/", views.tutor_sheet_shelf, name="tutor_sheet_shelf"),
    path("tutor-sheets/read/<int:class_id>/<int:sheet_id>/", views.tutor_sheet_read, name="tutor_sheet_read"),
    path("tutor-sheets/save-progress/", views.tutor_sheet_save_progress, name="tutor_sheet_save_progress"),
    path("tutor-sheets/markup/<int:document_id>/", views.tutor_sheet_markup_list, name="tutor_sheet_markup_list"),
    path("tutor-sheets/markup/<int:document_id>/<int:page>/", views.tutor_sheet_markup_save, name="tutor_sheet_markup_save"),
    path("sheet-allocation/", views.sheet_allocation_scan, name="sheet_allocation_scan"),
    path("sheet-allocation/save/", views.sheet_allocation_save, name="sheet_allocation_save"),
    path("sheet-allocation/report/", views.sheet_allocation_report, name="sheet_allocation_report"),

    # Sheet print orders
    path("sheet-print-orders/", views.sheet_print_order_admin, name="sheet_print_order_admin"),
    path("print-shop/", views.print_shop_order_list, name="print_shop_order_list"),
    path("print-shop/supplies/", print_supplies.print_supplies_page, name="print_supplies"),
    path("print-shop/supplies/update/", print_supplies.print_supply_update, name="print_supply_update"),
    path("print-shop/order/<int:pk>/spine/", print_supplies.print_shop_pick_spine, name="print_shop_pick_spine"),
    path("print-shop/queue-preview/", views.print_shop_queue_preview, name="print_shop_queue_preview"),
    path("print-shop/order/<int:pk>/ready/", views.print_shop_mark_ready, name="print_shop_mark_ready"),
    path("print-shop/order/<int:pk>/update/", views.print_shop_update_order, name="print_shop_update_order"),




    # Course renewal notices
    path("course-renewal-notices/", views.course_renewal_notice_list, name="course_renewal_notice_list"),
    path("course-renewal-notices/create/<int:enrollment_id>/", views.course_renewal_notice_create, name="course_renewal_notice_create"),
    path("course-renewal-notices/create-installment/<int:enrollment_id>/", views.course_installment_notice_create, name="course_installment_notice_create"),
    path("course-renewal-notices/<int:pk>/", views.course_renewal_notice_detail, name="course_renewal_notice_detail"),
    path("course-renewal-notices/<int:pk>/mark-sent/", views.course_renewal_notice_mark_sent, name="course_renewal_notice_mark_sent"),
    path("course-renewal-notices/<int:pk>/unmark-sent/", views.course_renewal_notice_unmark_sent, name="course_renewal_notice_unmark_sent"),

    path("new-student-payment-notices/", views.new_student_payment_notice_list, name="new_student_payment_notice_list"),
    path("new-student-payment-notices/create/<int:admission_inquiry_id>/", views.new_student_payment_notice_create, name="new_student_payment_notice_create"),
    path("new-student-payment-notices/create/", views.new_student_payment_notice_create_blank, name="new_student_payment_notice_create_blank"),
    path("new-student-payment-notices/<int:pk>/", views.new_student_payment_notice_detail, name="new_student_payment_notice_detail"),
    path("new-student-payment-notices/<int:pk>/mark-sent/", views.new_student_payment_notice_mark_sent, name="new_student_payment_notice_mark_sent"),
    path("new-student-payment-notices/<int:pk>/unmark-sent/", views.new_student_payment_notice_unmark_sent, name="new_student_payment_notice_unmark_sent"),

    # Promotions
    path("promotions/", views.promotions_home, name="promotions_home"),
    path("promotions/friend-referral/", views.promotions_friend_referral, name="promotions_friend_referral"),

    # Course payments / receipts
    path("course-payments/", views.course_payment_list, name="course_payment_list"),
    path("course-payments/new/", views.course_payment_create, name="course_payment_create"),
    path("course-payments/voice/", views.course_payment_voice, name="course_payment_voice"),
    path("course-payments/voice/parse/", views.course_payment_voice_parse, name="course_payment_voice_parse"),
    path("course-payments/quick-pick/<int:pk>/dismiss/", views.course_payment_dismiss_quick_pick, name="course_payment_dismiss_quick_pick"),
    path("course-payments/refunds/", refunds.refund_list, name="refund_list"),
    path("course-payments/refunds/<int:pk>/", refunds.refund_detail, name="refund_detail"),
    path("course-payments/refunds/<int:pk>/void/", refunds.refund_void, name="refund_void"),
    path("course-payments/<int:pk>/", views.course_payment_detail, name="course_payment_detail"),
    path("course-payments/<int:pk>/receipt-image/", views.course_payment_receipt_image, name="course_payment_receipt_image"),
    path("course-payments/<int:pk>/sessions-card-image/", views.course_payment_sessions_card_image, name="course_payment_sessions_card_image"),
    path("course-payments/<int:pk>/cancel/", views.course_payment_cancel, name="course_payment_cancel"),


    # Tutor teaching update
    path("teaching/templates/", views.teaching_template_manage, name="teaching_template_manage"),
    path("teaching/weekly-setup/", views.teaching_weekly_setup, name="teaching_weekly_setup"),
    path("teaching/report/", views.teaching_update_report, name="teaching_update_report"),
    path("tutor-teaching-update/", views.tutor_teaching_update, name="tutor_teaching_update"),


    # Test score announcement
    path("test-scores/", views.test_score_round_list, name="test_score_round_list"),
    path("test-scores/round/<int:round_id>/login/", views.test_score_login, name="test_score_login"),
    path("test-scores/round/<int:round_id>/participant-search/", views.test_score_participant_search, name="test_score_participant_search"),
    path("test-scores/round/<int:round_id>/result/", views.test_score_result, name="test_score_result"),
    path("test-scores/round/<int:round_id>/logout/", views.test_score_logout, name="test_score_logout"),
    path("test-score-admin/", views.test_score_admin, name="test_score_admin"),
    path("test-score-admin/round/<int:round_id>/", views.test_score_round_manage, name="test_score_round_manage"),
    path("test-score-admin/round/<int:round_id>/summary/", views.test_score_round_summary, name="test_score_round_summary"),
    path("test-score-admin/round/<int:round_id>/template/", views.test_score_import_template, name="test_score_import_template"),
    path("test-score-admin/student-search/", views.test_score_student_search, name="test_score_student_search"),
    path("test-score-admin/admission-search/", views.test_score_admission_search, name="test_score_admission_search"),

    # Student Portal
    path("portal/", views.student_hub, name="student_hub"),
    path("student-portal/", views.student_portal_login, name="student_portal_login"),
    path("student-portal/student-search/", views.student_portal_student_search, name="student_portal_student_search"),
    path("student-portal/add-phone/", views.student_portal_claim_phone, name="student_portal_claim_phone"),
    path("student-portal/add-phone/search/", views.student_portal_claim_search, name="student_portal_claim_search"),
    path("student-portal/home/", views.student_portal_home, name="student_portal_home"),
    path("student-portal/logout/", views.student_portal_logout, name="student_portal_logout"),

    # ✅ Online Course P6
    path("online-course-p6/", views.online_course_login, name="online_course_login"),
    path("online-course-p6/home/", views.online_course_home, name="online_course_home"),
    path("online-course-p6/videos/", views.online_course_video_manage, name="online_course_video_manage"),

    # ✅ Star Quiz system
    path("star-quiz/", views.star_quiz_login, name="star_quiz_login"),
    path("star-quiz/home/", views.star_quiz_home, name="star_quiz_home"),
    path("star-quiz/take/<int:quiz_id>/", views.star_quiz_take, name="star_quiz_take"),
    path("star-quiz/result/<int:attempt_id>/", views.star_quiz_result, name="star_quiz_result"),
    path("star-quiz/manage/", views.star_quiz_manage, name="star_quiz_manage"),
    path("star-quiz/manage/<int:quiz_id>/", views.star_quiz_edit, name="star_quiz_edit"),
    path("star-quiz/manage/scores/", views.star_quiz_scores, name="star_quiz_scores"),

    # Student ID List (Public)
    path("student-id-list/", views.student_id_list, name="student_id_list"),

    # Admin dashboard
    path("admin-dashboard/", views.admin_dashboard, name="admin_dashboard"),

    # Teaching schedule image generator
    path("teaching-schedule/", views.teaching_schedule_list, name="teaching_schedule_list"),
    path("tutor-schedule/", views.tutor_schedule_view, name="tutor_schedule_view"),
    path("teaching-schedule/edit/", views.teaching_schedule_editor, name="teaching_schedule_editor"),
    path("teaching-schedule/auto-fill/", schedule_auto.schedule_auto_fill, name="schedule_auto_fill"),
    path("teaching-schedule/image/<int:pk>/", views.teaching_schedule_image, name="teaching_schedule_image"),
    path("teaching-schedule/exam-dates/", views.teaching_schedule_exam_dates, name="teaching_schedule_exam_dates"),
    path("teaching-schedule/rooms/", views.teaching_schedule_rooms, name="teaching_schedule_rooms"),
    path("teaching-schedule/tutors/", views.teaching_schedule_tutor_profiles, name="teaching_schedule_tutor_profiles"),
    path("teaching-schedule/image/<int:pk>/send-payroll/", views.teaching_schedule_send_payroll, name="teaching_schedule_send_payroll"),
    path("teaching-schedule/image/<int:pk>/send-online-payroll/", views.teaching_schedule_send_online_payroll, name="teaching_schedule_send_online_payroll"),

    # Generate course notice
    path("generate/course-notice/", views.generate_course_notice, name="generate_course_notice"),

    # Export
    path("export/excel/", views.export_excel, name="export_excel"),
    path("export/excel/full/", views.export_full_excel, name="export_full_excel"),
]
