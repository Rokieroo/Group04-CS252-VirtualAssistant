import { useApp } from "../../data/AppData";
import { useCrumb } from "../../shell/Shell";
import { Uploader } from "./Uploader";

/** First run (#336): a blank page with only the upload box in the middle. */
export default function Start() {
  const { k12 } = useApp();
  useCrumb([]);
  return (
    <div className="start">
      <div className="start-inner">
        <div className="brand" style={{ margin: "0 auto 22px" }} aria-hidden="true">
          ✦
        </div>
        <h1>{k12 ? "Bắt đầu với một tài liệu" : "Start with a document"}</h1>
        <p className="sub">
          {k12
            ? "Đề cương một môn thành bản đồ môn học. Chương trình học thành cả lộ trình của bạn."
            : "A syllabus becomes a course map. A curriculum becomes your whole roadmap."}
        </p>
        <Uploader variant="start" />
      </div>
    </div>
  );
}
