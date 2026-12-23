# docs/

Thư mục tài liệu của dự án: kế hoạch, đặc tả, tiến độ theo phase, bàn giao, ghi chú theo role, quy tắc làm việc và ADR.

| Thư mục | Nội dung |
|---|---|
| [APP_SPECIFICATION.md](APP_SPECIFICATION.md) | Đặc tả chi tiết |
| [UI_DESIGN_GUIDE.md](UI_DESIGN_GUIDE.md) | Hướng dẫn thiết kế giao diện |
| [SYSTEM_AUDIT_REPORT.md](SYSTEM_AUDIT_REPORT.md) | Báo cáo kiểm định toàn hệ thống (UI/UX, DB, Security, AI, Latency, Bugs & Đề xuất) |
| [roadmap/](roadmap/) | `PLAN.md` (kế hoạch 6 tuần) |
| [progress/](progress/) | Nhiệm vụ và kết quả theo phase |
| [handoff-and-review/](handoff-and-review/) | Tài liệu bàn giao và rà soát |
| [qa/](qa/lifecycle.md) | Kịch bản kiểm thử vòng đời (`#317`), Alpha Test & kịch bản demo `<= 10 phút` (`#319`) |
| [notes/](notes/) | Ghi chú theo role |
| [guidelines/](guidelines/README.md) | Quy tắc nhánh, Pull Request, commit |
| [adr/](adr/) | Architecture Decision Records: database, hosting, bố cục code, catalog đã kiểm chứng |
| [releases/](releases/) | Ghi chú phát hành, mỗi bản ứng với một tag `vX.Y` |
| [schedule/](schedule/) | Lịch trình trình bày |
| [wireframes/](wireframes/index.html), [screenshots/](#screenshots) | Wireframe và ảnh chụp màn hình |
| [openapi.json](openapi.json) | Hợp đồng API (`python scripts/export_openapi.py`) |

## progress/

- [phase1/](progress/phase1/README.md): nhiệm vụ Phase 1 (tuần 1) theo role: UI/UX, AI, DB & Security, QA/QC, DevOps.
- [phase2/AI.md](progress/phase2/AI.md): parser syllabus, benchmark 10 syllabus; [minh-syllabus-preview.md](progress/phase2/minh-syllabus-preview.md): API preview, đọc offline và kiểm tra nguồn bổ sung cho parser #59. Hai file `syllabus-*results.json` cạnh đó là kết quả đo được commit làm bằng chứng (`python eval/run_syllabus_preview.py`).
- [phase3/minh-role-issues.md](progress/phase3/minh-role-issues.md): phần AI và Security & Data: #96, #99, #100, #102, #115; cách chạy và điều kiện nghiệm thu còn lại.

## handoff-and-review/

- [frontend-integration-handoff.md](handoff-and-review/frontend-integration-handoff.md): learning-check API proposal, frontend verification and PR reviewer roles.
- [minh-handoff.md](handoff-and-review/minh-handoff.md): optional scheduling backend and Workspace setup.
- [minh-review.md](handoff-and-review/minh-review.md): scheduling regression review and pending acceptance checks.
- [dang-devops-handoff.md](handoff-and-review/dang-devops-handoff.md): DevOps handoff and implementation report.

## notes/

| Role | Nội dung |
|---|---|
| [uiux/](notes/uiux/) | Getting started, root graph, S3–S5 refactor, issue #56/#57, [#165 onboarding check và protocol thử với 5 người dùng](notes/uiux/ISSUE_165_VERIFICATION.md), UI release checklist, frontend integration PR |
| [ai/](notes/ai/README.md) | Ghi chú AI & bảng cổng Live Eval (`live-eval-279.md`, `kg-quality-334.md`, `live-eval-gate-319.md`); kết quả theo phase nằm trong `progress/` |
| [db-security/](notes/db-security/README.md) | Chưa có ghi chú riêng; kết quả nằm trong `progress/` và `adr/` |
| [qa/](notes/qa/) | `TEST_PLAN.md`, báo cáo QA hằng tuần trong `reports/` (`python dev.py qa report --week N`) |
| [devops/](notes/devops/DEPLOYMENT.md) | `DEPLOYMENT.md`: Docker Compose, staging, worker, phát hành |

## screenshots/

Ảnh chụp làm bằng chứng cho từng issue UI. PR và issue trên GitHub trỏ thẳng tới các đường dẫn này, nên không đổi tên hay di chuyển.

| Thư mục | Issue | Nội dung |
|---|---|---|
| [53/](screenshots/53/) | #53 | Điều hướng core loop: Courses, roadmap, drawer, demo home (desktop `-d`, mobile `-m`) |
| [56/](screenshots/56/) | #56 | Review syllabus với API thật, xem [ISSUE_56.md](notes/uiux/ISSUE_56.md) |
| [56-57/](screenshots/56-57/README.md) | #56, #57 | S3–S5: upload, chỉnh sửa, đề xuất roadmap |
| [57/](screenshots/57/) | #57 | Root roadmap, nhiều khóa học, tab roadmap |
| [graph-v0.4/](screenshots/graph-v0.4/) | #108 | Graph canvas: sáng, tối, đường học tập được chọn |

## Báo cáo sinh tự động

Không commit. `pnpm run test:e2e` (chạy trong `ui/`) ghi vào `ui/playwright-report/` và `ui/test-results/`; CI tải hai thư mục này lên artifact `frontend-browser-results` (giữ 7 ngày). `.gitignore` cũng chặn `htmlcov/`, `.coverage` và `ui/coverage/` cho ai tự chạy công cụ coverage.

Báo cáo được commit là bản đã chốt: `notes/qa/reports/week-N.md` (`python dev.py qa report --week N`), kết quả đo trong `progress/` và ghi chú phát hành trong `releases/`.
