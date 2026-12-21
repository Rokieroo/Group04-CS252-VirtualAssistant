import { call } from "../api/backend";
import { safeUrl } from "../api/personalLibrary";
import { ExternalLink } from "../components/ExternalLink";

// Opening a resource must still work on servers without the #324 tracking route.
export function recordLibraryOpen(id: string) {
  void call("/library/" + encodeURIComponent(id) + ":open", { method: "POST" })
    .catch(() => undefined);
}

export function LibraryLink({ item, track }: {
  item: { id: string; title: string; url?: string | null };
  track: boolean;
}) {
  const href = safeUrl(item.url);
  if (!href) return <>{item.title}</>;
  const record = () => { if (track) recordLibraryOpen(item.id); };
  return (
    <ExternalLink href={href} onClick={record}
      onAuxClick={event => { if (event.button === 1) record(); }}>
      {item.title}
    </ExternalLink>
  );
}
