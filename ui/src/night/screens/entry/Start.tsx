import { PathlyLogo } from "../../../components/PathlyLogo";
import { useState } from "react";
import { useApp } from "../../data/AppData";
import { useCrumb } from "../../shell/Shell";
import { SignOutButton } from "../../shell/SignOutButton";
import { Uploader } from "./Uploader";

/**
 * First run (#336): a blank page with only the upload box in the middle. The self-study gate
 * (goal → level → entry test, #330) opens from the secondary link under it.
 */
export default function Start() {
  const { vi, mode, token } = useApp();
  const [goal, setGoal] = useState(false);
  useCrumb([]);
  const title = goal ? (vi ? "Bắt đầu từ một mục tiêu" : "Start from a goal") : vi ? "Bắt đầu với một tài liệu" : "Start with a document";
  const sub = goal
    ? vi
      ? "Cho Pathly biết bạn muốn học gì. Một bài kiểm tra ngắn sẽ cho biết nên bắt đầu từ đâu."
      : "Tell Pathly what you want to learn. A short test finds where you should start."
    : vi
      ? "Đề cương một môn thành bản đồ môn học. Chương trình học thành cả lộ trình của bạn."
      : "A syllabus becomes a course map. A curriculum becomes your whole roadmap.";
  return (
    <div className={goal ? "start en-start-goal" : "start"}>
      {Boolean(token) && (
        <div className="start-bar">
          <SignOutButton variant="ghost" disabled={mode === "preview"} />
        </div>
      )}
      <div className="start-inner">
        <div className="brand" style={{ margin: goal ? "0 auto 14px" : "0 auto 22px" }} aria-hidden="true">
          <PathlyLogo />
        </div>
        <h1>{title}</h1>
        <p className="sub">{sub}</p>
        <Uploader variant="start" onGoalMode={setGoal} />
      </div>
    </div>
  );
}
