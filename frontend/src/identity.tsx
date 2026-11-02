/** هوية المتجر للعرض: بطاقة بلون أو صورة مع طبقة تباين ليبقى النص مقروءاً. التوقيع خارجها. */
import { useEffect, useState, type CSSProperties } from "react";
import { get } from "./http";

export interface Identity {
  name: string;
  name_latin?: string;
  phone?: string;
  address?: string;
  welcome_text?: string;
  logo_url?: string | null;
  image_url?: string | null;
  identity_color?: string;
  identity_overlay?: number;
  language?: string;
  receipt_language?: string;
}

/** يجلب الهوية العامة؛ `version` يكسر ذاكرة الصور بعد الرفع. */
export function usePublicIdentity(): Identity | null {
  const [id, setId] = useState<Identity | null>(null);
  useEffect(() => {
    get<Identity>("/api/identity/")
      .then(setId)
      .catch(() => setId(null));
  }, []);
  return id;
}

export function IdentityCard({ identity, version = 0 }: { identity: Identity; version?: number }) {
  const overlay = Math.max(0, Math.min(80, identity.identity_overlay ?? 40)) / 100;
  const style: CSSProperties = {
    backgroundColor: identity.identity_color || undefined,
    backgroundImage: identity.image_url
      ? `linear-gradient(rgba(0,0,0,${overlay}), rgba(0,0,0,${overlay})), url(${identity.image_url}?v=${version})`
      : identity.identity_color
        ? `linear-gradient(rgba(0,0,0,${overlay}), rgba(0,0,0,${overlay}))`
        : undefined,
  };
  const branded = Boolean(identity.image_url || identity.identity_color);
  return (
    <section className="identity-card" data-branded={branded ? "true" : undefined} style={style}>
      {identity.logo_url && (
        <img className="identity-logo" src={`${identity.logo_url}?v=${version}`} alt="" />
      )}
      <div className="identity-text">
        <strong className="identity-name">{identity.name}</strong>
        {identity.welcome_text && <span>{identity.welcome_text}</span>}
        {(identity.address || identity.phone) && (
          <small>
            {identity.address}
            {identity.address && identity.phone ? " · " : ""}
            {identity.phone && <span className="ltr">{identity.phone}</span>}
          </small>
        )}
      </div>
    </section>
  );
}
