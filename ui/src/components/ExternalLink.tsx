import type { AnchorHTMLAttributes } from "react";
import { safeUrl } from "../api/personalLibrary";

/**
 * A link to an outside source that opens in a new tab. URLs come from catalogs, crawls and
 * uploads, so only http(s) is linked; anything else (`javascript:`, `data:`) is plain text.
 */
export function ExternalLink({ href, children, className, ...rest }: AnchorHTMLAttributes<HTMLAnchorElement>) {
  const url = safeUrl(href);
  if (!url) return <span className={className}>{children}</span>;
  return (
    <a target="_blank" rel="noopener noreferrer" {...rest} className={className} href={url}>
      {children}
    </a>
  );
}
