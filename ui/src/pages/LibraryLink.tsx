import { call } from "../api/backend";

// Opening a resource must still work on servers without the #324 tracking route.
export function recordLibraryOpen(id: string) {
  void call("/library/" + encodeURIComponent(id) + ":open", { method: "POST" })
    .catch(() => undefined);
}

export function LibraryLink({ item, track }: {
  item: { id: string; title: string; url?: string | null };
  track: boolean;
}) {
  if (!item.url || !/^https?:\/\//i.test(item.url)) return <>{item.title}</>;
  const record = () => { if (track) recordLibraryOpen(item.id); };
  return (
    <a href={item.url} target="_blank" rel="noreferrer" onClick={record}
      onAuxClick={event => { if (event.button === 1) record(); }}>
      {item.title}
    </a>
  );
}
