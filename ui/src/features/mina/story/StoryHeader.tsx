function filledHearts(affection: number, maxAffection: number): number {
  if (maxAffection <= 0 || affection <= 0) return 0;
  return Math.min(5, Math.max(1, Math.round((affection / maxAffection) * 5)));
}

export function StoryHeader({
  route,
  vi,
  affection,
  maxAffection,
}: {
  route: "friendship" | "romance";
  vi: boolean;
  affection: number;
  maxAffection: number;
}) {
  const hearts = filledHearts(affection, maxAffection);
  const meterWord =
    route === "romance"
      ? (vi ? "Tình cảm" : "Affection")
      : (vi ? "Độ thân thiết" : "Bond");

  return (
    <div className="mina-story-top">
      <h3 className="mina-story-title">
        {vi ? "Câu chuyện cùng Mina" : "Mina’s Story"}
      </h3>
      <div
        className="mina-story-meter"
        role="img"
        aria-label={`${meterWord}: ${affection} / ${maxAffection}`}
      >
        <span>{meterWord}</span>
        <span className="mina-story-hearts" aria-hidden="true">
          {[0, 1, 2, 3, 4].map((index) => (
            <span
              key={index}
              className={index < hearts ? "mina-story-heart-full" : "mina-story-heart-empty"}
            >
              ♥
            </span>
          ))}
        </span>
        <span>
          {affection}/{maxAffection}
        </span>
      </div>
    </div>
  );
}
