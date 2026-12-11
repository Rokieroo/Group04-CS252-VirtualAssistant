import { useApp } from "../../data/AppData";
import { useCrumb } from "../../shell/Shell";
import { Head } from "../../ui/kit";
import { Uploader } from "./Uploader";

/** "Add a course" (#417): the same uploader when courses exist, then genesis. */
export default function Upload() {
  const { k12 } = useApp();
  useCrumb([k12 ? "Môn mới" : "New course", k12 ? "Tải lên" : "Upload"]);
  const next = k12
    ? [
        ["Xem bản đồ hình thành", "Tệp của bạn thành một chòm sao: chủ đề, khái niệm và liên kết giữa chúng."],
        ["Một môn → lộ trình của môn", "Bạn vào thẳng lộ trình từng tuần. Mọi ô trích xuất đều kiểm tra lại được."],
        ["Chương trình học → lộ trình của bạn", "Tất cả các môn trên một bản đồ. Pathly hỏi tài liệu cho từng môn."],
      ]
    : [
        ["Watch it map", "Your file becomes a constellation: topics, concepts and the links between them."],
        ["One course → its roadmap", "You land on the week-by-week path. Every extracted cell stays checkable."],
        ["A curriculum → your roadmap", "All courses on one map. Pathly asks for each course’s materials."],
      ];
  return (
    <>
      <Head
        title={k12 ? "Thêm đề cương hoặc chương trình học" : "Add a syllabus or curriculum"}
        sub={k12 ? "Thả đề cương một môn, hoặc cả chương trình. Pathly dựng bản đồ ngay trước mắt bạn." : "Drop a course syllabus, or your whole program. Pathly maps it while you watch."}
      />
      <div className="split">
        <Uploader variant="page" />
        <div className="card">
          <div className="kicker">{k12 ? "Tiếp theo" : "What happens next"}</div>
          <div className="stack" style={{ marginTop: 14, fontSize: 13 }}>
            {next.map(([t, d], i) => (
              <div key={t} className="row" style={{ alignItems: "flex-start", flexWrap: "nowrap" }}>
                <span className="chip">0{i + 1}</span>
                <div>
                  <b>{t}</b>
                  <div className="muted">{d}</div>
                </div>
              </div>
            ))}
            <div className="alert lav" style={{ marginTop: 6 }}>
              <span aria-hidden="true">✓</span>
              <div>{k12 ? "Bạn luôn kiểm soát. Không gì là cuối cùng cho đến khi bạn xác nhận." : "You stay in control. Nothing is final until you confirm it."}</div>
            </div>
          </div>
        </div>
      </div>
    </>
  );
}
