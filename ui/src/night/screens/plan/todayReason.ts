/** Translate backend /today reasons and remove internal FSRS jargon in both EN and VI. */
export function formatTodayReason(raw: string, vi: boolean): string {
  if (!raw) return "";
  const translateSegment = (seg: string, index: number): string => {
    const s = seg.trim();
    const review = /^(\d+)\s+FSRS\s+review\s+cards?\s+due(?:,\s*oldest\s+overdue\s+by\s+(\d+)\s+days?)?$/i.exec(s);
    if (review) {
      const n = Number(review[1]);
      const overdue = review[2] ? Number(review[2]) : null;
      if (vi) return `${n} thẻ ôn tập đến hạn${overdue ? `, thẻ cũ nhất quá hạn ${overdue} ngày` : ""}`;
      return `${n} review ${n === 1 ? "card" : "cards"} due${overdue ? `, oldest overdue by ${overdue} ${overdue === 1 ? "day" : "days"}` : ""}`;
    }
    const fitCards = /^enough time today for (\d+)\/(\d+) cards$/i.exec(s);
    if (fitCards) return vi ? `đủ thời gian hôm nay cho ${fitCards[1]}/${fitCards[2]} thẻ` : s;
    const fitStudy = /^study (\d+)\/(\d+) min today$/i.exec(s);
    if (fitStudy) return vi ? `học ${fitStudy[1]}/${fitStudy[2]} phút hôm nay` : s;
    if (/^this stage's study week has started$/i.test(s)) {
      return vi ? "Tuần học của bước này đã bắt đầu" : "This stage's study week has started";
    }
    if (/^due today$/i.test(s)) {
      if (vi) return index === 0 ? "Hạn hôm nay" : "hạn hôm nay";
      return index === 0 ? "Due today" : "due today";
    }
    const dueIn = /^due in (\d+) days?$/i.exec(s);
    if (dueIn) {
      const n = Number(dueIn[1]);
      if (vi) return index === 0 ? `Hạn còn ${n} ngày` : `hạn còn ${n} ngày`;
      return `${index === 0 ? "Due" : "due"} in ${n} ${n === 1 ? "day" : "days"}`;
    }
    const overdueBy = /^overdue by (\d+) days?$/i.exec(s);
    if (overdueBy) {
      const n = Number(overdueBy[1]);
      if (vi) return index === 0 ? `Quá hạn ${n} ngày` : `quá hạn ${n} ngày`;
      return `${index === 0 ? "Overdue" : "overdue"} by ${n} ${n === 1 ? "day" : "days"}`;
    }
    if (/^prerequisites completed$/i.test(s)) {
      if (vi) return index === 0 ? "Đã hoàn thành điều kiện tiên quyết" : "đã hoàn thành điều kiện tiên quyết";
      return index === 0 ? "Prerequisites completed" : "prerequisites completed";
    }
    if (/^next stage on the roadmap$/i.test(s)) {
      return vi ? "Bước tiếp theo trong lộ trình" : "Next stage on the roadmap";
    }
    if (/^scheduled on your study plan for today$/i.test(s)) {
      return vi ? "Đã xếp trong lịch học hôm nay" : "Scheduled on your study plan for today";
    }
    const cpLeft = /^(.+?)\s+(today|in (\d+) days?),\s*(\d+)\s+prerequisite stages?\s+left$/i.exec(s);
    if (cpLeft) {
      const whenVi = cpLeft[3] ? `sau ${cpLeft[3]} ngày nữa` : "hôm nay";
      return vi ? `${cpLeft[1]} ${whenVi}, còn ${cpLeft[4]} bước tiên quyết` : s;
    }
    const cpReady = /^(.+?)\s+(today|in (\d+) days?):\s*prerequisites done,\s*review before the assessment$/i.exec(s);
    if (cpReady) {
      const whenVi = cpReady[3] ? `sau ${cpReady[3]} ngày nữa` : "hôm nay";
      return vi ? `${cpReady[1]} ${whenVi}: đã xong điều kiện tiên quyết, ôn lại trước bài kiểm tra` : s;
    }
    return s.replace(/\bFSRS\s+/gi, "");
  };
  return raw
    .split(" · ")
    .map((seg, i) => translateSegment(seg, i))
    .join(" · ");
}
