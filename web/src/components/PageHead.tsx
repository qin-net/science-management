import Link from "next/link";
import type { ReactNode } from "react";

export function PageHead({
  eyebrow,
  title,
  description,
  actions,
  anchors,
}: {
  eyebrow?: string;
  title: string;
  description?: string;
  actions?: ReactNode;
  anchors?: { href: string; label: string }[];
}) {
  return (
    <div className="page-head">
      <div className="page-head-copy">
        {eyebrow && <span className="eyebrow">{eyebrow}</span>}
        <h1>{title}</h1>
        {description && <p className="muted">{description}</p>}
      </div>
      {actions && <div className="page-head-actions">{actions}</div>}
      {anchors && anchors.length > 0 && (
        <nav className="page-anchors" aria-label="页内导航">
          {anchors.map((anchor) => (
            <Link key={anchor.href} href={anchor.href} className="page-anchor">
              {anchor.label}
            </Link>
          ))}
        </nav>
      )}
    </div>
  );
}
